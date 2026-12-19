# Tailnet 策略：服务器之间只开实测用到的端口（2026-12-19 起）。规则表、流量清单与加端口的办法见 docs/reference/tailscale-network.md「Tailscale Tags and ACL」。
# 策略放在 locals 里，`just validate` 用同一份定义离线跑 tests，不生效。
#
# ☠️ 只有 allow、没有 deny：任何一条 src 覆盖某台服务器的宽规则都会让它收不紧，所以服务器一律按 IP 点名，
#    不用 autogroup:member（k8s-node、pve 都是用户设备，打了 tag 就看不见共享进来的 DGX）。
# ☠️ 新增跨节点 / 跨集群端口：同时加 grant 和 test，否则上线即被拒。新增个人设备要进 ops 那条，否则什么都连不上。
# DGX（别人 tailnet 共享进来）不归这份策略管：它只能应答不能主动连我们，我们连它受它主人的策略约束。
locals {
  acl_policy = {
    tagOwners = {
      "tag:homelab" = []
      "tag:oracle"  = []
    }
    hosts = {
      # 服务器（Tailscale IP）
      "k8s-node" = "100.94.186.7"
      "worker"   = "100.74.162.97"
      "node0"    = "100.107.166.37"
      "storage"  = "100.110.27.111"
      "pve"      = "100.118.193.51"
      # agent 主机（2026-12-07 起不再是运维终端：只给只读 kubectl 用的 6443，另外作为 OMLX 等的服务端）
      "m2"     = "100.89.15.120"
      "studio" = "100.98.220.75"
      # subnet route 后面的节点地址（cilium-health / VXLAN 用节点 IP，不用 Tailscale IP）
      "k8s-node-lan" = "10.10.10.10"
      "worker-lan"   = "192.168.50.107"
      "node0-vcn"    = "10.0.0.26"
      # 运维终端
      "mbpm5" = "100.114.53.49"
      "phone" = "100.123.107.4"
    }
    grants = [
      # H 运维终端：全通（含 pve 通告的两段 LAN）
      { src = ["mbpm5", "phone"], dst = ["*"], ip = ["*"] },
      # agent 主机 → 两个集群的 API（OIDC 只读身份）。只给 6443，不给 22 与 NodePort。
      { src = ["m2", "studio"], dst = ["k8s-node", "node0"], ip = ["tcp:6443"] },
      # A B homelab → oracle 的 NodePort（ClusterMesh、Loki、Tempo 写入与查询）与 cilium-health
      { src = ["k8s-node", "worker"], dst = ["node0"], ip = ["tcp:32379", "tcp:31080", "tcp:31317", "tcp:31320", "tcp:4240", "icmp:*"] },
      # C homelab → node0 的 VCN IP：健康探测与 VXLAN
      { src = ["k8s-node", "worker", "k8s-node-lan", "worker-lan"], dst = ["node0-vcn"], ip = ["tcp:4240", "udp:8472", "icmp:*"] },
      # D homelab → Mac：OMLX 推理、指标、M2 出图（mlx-serve / ltx-serve）、Studio mineru
      { src = ["k8s-node", "worker"], dst = ["m2"], ip = ["tcp:8000", "tcp:9090", "tcp:9100", "tcp:11234", "tcp:11235"] },
      { src = ["k8s-node", "worker"], dst = ["studio"], ip = ["tcp:8000", "tcp:9090", "tcp:9100", "tcp:11236"] },
      # E oracle → homelab 的 API 与 NodePort（ArgoCD、otel 远程写、Alertmanager、LiteLLM、Vault、ClusterMesh）
      { src = ["tag:oracle"], dst = ["k8s-node"], ip = ["tcp:6443", "tcp:31090", "tcp:31093", "tcp:31400", "tcp:31952", "tcp:32379"] },
      # F oracle → homelab 节点的 LAN IP（经 pve 的路由）
      { src = ["tag:oracle", "node0-vcn"], dst = ["k8s-node-lan", "worker-lan"], ip = ["tcp:4240", "udp:8472", "icmp:*"] },
      # G oracle 夜备 → 106 的 restic sftp
      { src = ["tag:oracle"], dst = ["storage"], ip = ["tcp:22"] },
      # I 两台 PVE 宿主的审计日志（otelcol-host-audit）→ oracle Loki
      { src = ["pve", "storage"], dst = ["node0"], ip = ["tcp:31080"] },
    ]
    tests = [
      { src = "k8s-node",
        accept = ["node0:32379", "node0:31080", "node0:31317", "node0:31320", "node0:4240", "node0-vcn:4240",
        "m2:8000", "m2:11234", "m2:11235", "studio:9100", "studio:11236"],
      deny = ["node0:22", "node0:6443", "storage:22", "m2:22", "pve:8006", "192.168.50.4:8006", "node0:31082"] },
      { src = "worker", accept = ["node0:32379", "node0:31080", "node0:4240", "node0-vcn:4240"],
      deny = ["k8s-node:22", "storage:22", "studio:22"] },
      { src = "tag:oracle",
        accept = ["k8s-node:6443", "k8s-node:31090", "k8s-node:31093", "k8s-node:31400", "k8s-node:31952",
        "k8s-node:32379", "storage:22", "k8s-node-lan:4240", "worker-lan:4240"],
        deny = ["k8s-node:22", "k8s-node:10250", "k8s-node:31505", "storage:9100", "m2:8000",
      "192.168.50.4:8006", "k8s-node-lan:22"] },
      { src = "tag:oracle", proto = "udp", accept = ["k8s-node-lan:8472"], deny = ["k8s-node-lan:53"] },
      { src = "studio", accept = ["k8s-node:6443", "node0:6443"],
      deny = ["node0:31080", "k8s-node:31952", "k8s-node:22", "node0:22", "storage:22", "pve:8006", "192.168.50.4:8006", "m2:8000"] },
      { src = "m2", accept = ["k8s-node:6443", "node0:6443"], deny = ["node0:31080", "k8s-node:22", "studio:8000"] },
      { src = "pve", accept = ["node0:31080"], deny = ["node0:22", "k8s-node:6443"] },
      { src = "storage", accept = ["node0:31080"], deny = ["node0:22", "k8s-node:22"] },
      { src = "mbpm5", accept = ["k8s-node:22", "node0:22", "storage:22", "studio:22", "m2:22", "192.168.50.4:8006", "10.10.10.10:22"] },
    ]
    autoApprovers = {
      # ClusterMesh VXLAN underlay routes (pod-CIDR subnet routes 10.42/10.52 were
      # removed 2026-07-07: cross-cluster pod traffic rides Cilium ClusterMesh VXLAN):
      #   - oracle→homelab outer packets ride pve's existing 10.10.10.0/24 route;
      #   - homelab→oracle outer packets ride node0's self-advertised 10.0.0.26/32.
      # ⚠️ NEVER approve/advertise 10.10.10.10/32 (k8s-node's own IP): pve — a transit
      # router for that segment — learns it into table 52, which outranks its main
      # table, and hijacks ALL return traffic to the node into the tailnet. This took
      # homelab's entire v4 internet egress down on 2026-07-07. Advertising node0's
      # own /32 is safe because nothing in the tailnet transits traffic to the OCI VCN.
      routes = {
        "10.0.0.26/32" = ["tag:oracle", "meirongdev@gmail.com"] # node0 (oracle VCN IP)
      }
    }
  }
}

resource "tailscale_acl" "main" {
  acl = jsonencode(local.acl_policy)
}

# Global DNS nameservers for the tailnet. AliDNS (223.5.x) is reachable from both
# mainland China and abroad and resolves global domains, so MagicDNS (100.100.100.100)
# has a working upstream on every node. Fixes the GB10 DGX Spark nodes (in CN) where
# MagicDNS had no upstream and dockerd could not resolve the daocloud/quay registry
# mirrors. 1.1.1.1 / 8.8.8.8 are intentionally NOT used — they are blocked in CN.
#
# ⚠️ ACTIVATION CAVEAT: setting the nameserver list is necessary but NOT sufficient.
# Tailscale only pushes these to clients as their resolver when "Override local DNS"
# is enabled (Admin console → DNS → Global nameservers → toggle "Override local DNS").
# That flag is NOT exposed by this provider or the public v2 API, so it must be toggled
# once by hand in the admin console. Until then `tailscale dns status` on a client shows
# "(no resolvers configured)" and external names won't resolve via 100.100.100.100.
resource "tailscale_dns_nameservers" "global" {
  nameservers = [
    "223.5.5.5",
    "223.6.6.6",
  ]
}

resource "tailscale_tailnet_key" "homelab" {
  reusable      = false
  ephemeral     = false
  preauthorized = true
  expiry        = 7776000 # 90 days
  tags          = ["tag:homelab"]
  description   = "homelab k3s node"
}

# 106 上的 k3s worker（2026-08-13 入编 homelab 集群）。单独一把是因为上面那把
# reusable=false 且已被 k8s-node 消费；共用会让任一节点重装时抢不到密钥。
# ⚠️ 本节点同样 advertise 空 —— 它在 192.168.50.0/24 上，而 pve 是该段的 tailnet
# subnet router，通告自己的 /32 会被 pve 学进 table 52 并劫持回程（同 10.10.10.10/32
# 那次，2026-07-07 打掉过 homelab 整条 v4 出网）。
resource "tailscale_tailnet_key" "homelab_worker" {
  reusable      = false
  ephemeral     = false
  preauthorized = true
  expiry        = 7776000 # 90 days
  tags          = ["tag:homelab"]
  # ⚠️ 描述只能用字母数字和空格：括号/连字符会被 Tailscale API 以
  # `keys: description had invalid characters (400)` 拒绝（2026-08-13 实踩）。
  description = "homelab k3s worker on storage 106"
}

resource "tailscale_tailnet_key" "oracle" {
  reusable      = false
  ephemeral     = false
  preauthorized = true
  expiry        = 7776000 # 90 days
  tags          = ["tag:oracle"]
  description   = "oracle k3s node"
}
