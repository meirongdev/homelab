# VCN
resource "oci_core_vcn" "main" {
  compartment_id = var.compartment_ocid
  cidr_block     = var.vcn_cidr
  display_name   = var.vcn_display_name

  lifecycle {
    # dns_label is immutable — keep existing value on import
    ignore_changes = [dns_label]
  }
}

# Internet Gateway
resource "oci_core_internet_gateway" "main" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "k3s-igw"
  enabled        = true
}

# Route Table (public — routes all egress via IGW)
resource "oci_core_route_table" "public" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "k3s-public-rt"

  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.main.id
  }
}

# Security List
resource "oci_core_security_list" "main" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "k3s-security-list"

  # Allow all egress
  egress_security_rules {
    destination = "0.0.0.0/0"
    protocol    = "all"
    stateless   = false
  }

  # SSH (port 22)
  ingress_security_rules {
    protocol  = "6"
    source    = "0.0.0.0/0"
    stateless = false
    tcp_options {
      min = 22
      max = 22
    }
  }

  # 2026-08-10 删掉了三条 0.0.0.0/0 的 TCP 入站规则：80 / 443 / 6443（80 与 6443 仍保持关闭）：
  #
  # · 80 —— 节点上无进程监听。应用入口是 Cloudflare Tunnel（出站连 CF 边缘），无 A 记录指向公网 IP。
  #
  # · 6443 —— k3s-server 在 `*:6443` 监听，但客户端全走 Tailscale（`tailscale0` 属 firewalld `trusted` zone），
  #   绝不经公网暴露 API；setup-k3s.yaml 的 tls-san 也只含 Tailscale IP。
  #
  # 保留 22/tcp：tailnet 整个挂掉时唯一的进入手段（密钥认证，无口令登录）。
  # 想连它也关掉的话，破窗改用 OCI 控制台的 Instance Console Connection（串口）。
  #
  # 2026-12-27 经 ADR 重新开放 443/tcp，**专供** GitOps 托管的 `egress-proxy/sing-box`（VLESS+Reality，
  # 非 hostNetwork，经 Cilium hostPort 仅绑 10.0.0.26:443，Cilium 默认拒绝私网/Tailscale/IMDS 出口，
  # priorityClassName: bulk）。不指向任何公网域名，不改 firewalld direct 规则。
  # 决策依据与回滚条件：docs/decisions/oracle-egress-proxy-inbound-443.md。
  ingress_security_rules {
    protocol  = "6"
    source    = "0.0.0.0/0"
    stateless = false
    tcp_options {
      min = 443
      max = 443
    }
  }

  # ⚠️ OS 层 firewalld 的规则还待收口（docs/reference/security.md §11 第 6 条）。在那之前这份 Security List
  #    只按现有几条维护，**加入站规则前先过 ADR**。

  # Tailscale WireGuard (UDP 41641). Without this node0 never receives NAT-traversal
  # packets, so every tailnet path to it rides a DERP relay (observed 2026-07-07:
  # telemetry push + ClusterMesh VXLAN over relay "sin", 4GB+). WireGuard is
  # authenticated end-to-end; exposing the port is standard practice.
  ingress_security_rules {
    protocol  = "17"
    source    = "0.0.0.0/0"
    stateless = false
    udp_options {
      min = 41641
      max = 41641
    }
  }

  # ICMP type 3 code 4 — Path MTU Discovery (required for OCI)
  ingress_security_rules {
    protocol  = "1"
    source    = "0.0.0.0/0"
    stateless = false
    icmp_options {
      type = 3
      code = 4
    }
  }
}

# Public Subnet
resource "oci_core_subnet" "public" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.main.id
  cidr_block                 = var.subnet_cidr
  display_name               = var.subnet_display_name
  route_table_id             = oci_core_route_table.public.id
  security_list_ids          = [oci_core_security_list.main.id]
  prohibit_public_ip_on_vnic = false

  lifecycle {
    # dns_label is immutable — keep existing value on import
    ignore_changes = [dns_label]
  }
}

# Cloud-init script (for reference; does not re-run on imported instances)
locals {
  cloud_init = <<-EOT
    #cloud-config
    package_update: true
    package_upgrade: false
    packages:
      - curl
      - git
      - nfs-common
    runcmd:
      - mkdir -p /root/.ssh
      - cp /home/ubuntu/.ssh/authorized_keys /root/.ssh/authorized_keys
      - chmod 700 /root/.ssh
      - chmod 600 /root/.ssh/authorized_keys
  EOT
}

# Compute Instance (VM.Standard.A1.Flex — Free Tier ARM)
# 重建用的系统镜像：按 var.ubuntu_version 取 Canonical 最新的 aarch64 平台镜像，不再手抄 OCID
# （以前的 OCID 只写在 gitignored 的 tfvars 里，换发行版在仓库里看不出来）。要钉死某一份就设 instance_image_ocid。
# 只对新建实例生效：现有实例的 source_id 在下面的 ignore_changes 里，换版本不会触发替换。
data "oci_core_images" "ubuntu" {
  compartment_id           = var.compartment_ocid
  operating_system         = "Canonical Ubuntu"
  operating_system_version = var.ubuntu_version
  shape                    = "VM.Standard.A1.Flex"
  state                    = "AVAILABLE"
  sort_by                  = "TIMECREATED"
  sort_order               = "DESC"
}

locals {
  instance_image_id = var.instance_image_ocid != "" ? var.instance_image_ocid : data.oci_core_images.ubuntu.images[0].id
}

resource "oci_core_instance" "k3s" {
  availability_domain = var.availability_domain
  compartment_id      = var.compartment_ocid
  display_name        = var.instance_display_name
  shape               = "VM.Standard.A1.Flex"

  shape_config {
    ocpus         = var.ocpus
    memory_in_gbs = var.memory_gb
  }

  source_details {
    source_type             = "image"
    source_id               = local.instance_image_id
    boot_volume_size_in_gbs = var.boot_volume_size_gb
  }

  create_vnic_details {
    subnet_id              = oci_core_subnet.public.id
    display_name           = "k3s-vnic"
    assign_public_ip       = true
    hostname_label         = var.instance_hostname
    skip_source_dest_check = false
  }

  metadata = {
    ssh_authorized_keys = var.ssh_public_key
  }

  # 关掉 IMDSv1（2026-11-10）。v1 不需要任何请求头，pod 经节点 SNAT 后发一个普通 GET
  # 就能拿到实例主体的证书和私钥（/opc/v1/identity/key.pem），SSRF 也能做到。
  # v2 必须带 `Authorization: Bearer Oracle`，SSRF 一般带不上这个头。
  # 关之前在节点上抓了 5 分钟包：4 个请求全是 v2（oracle-cloud-agent），cloud-init 26.1 也先试 v2。
  # 拿到 RCE 的 pod 能自己加头，那条路由 CCNP deny-oci-imds 拦
  # （cloud/oracle/manifests/base/deny-oci-imds.yaml）。
  instance_options {
    are_legacy_imds_endpoints_disabled = true
  }

  # Prevent boot volume deletion on instance termination
  preserve_boot_volume = true

  lifecycle {
    # metadata、镜像改了都会强制替换实例；镜像只在新建时用，现有实例原地升级（docs/runbooks/os-release-upgrade.md）
    ignore_changes = [metadata, defined_tags, create_vnic_details[0].defined_tags, source_details[0].source_id]
  }
}
