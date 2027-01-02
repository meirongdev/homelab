# Tailnet 策略：服务器之间只开实测用到的端口（2026-12-19 起）。规则表、流量清单与加端口的办法见 docs/reference/tailscale-network.md「Tailscale Tags and ACL」。
# 策略放在 locals 里，`just validate` 用同一份定义离线跑 tests，不生效。
# 入网 key 不由 Terraform 托管：OAuth client 签不出无 tag 的 key（400），而本仓库的节点都是无 tag 的用户设备，
# 入网方式见 docs/reference/tailscale-network.md「节点入网与重新入网」。
#
# ☠️ 只有 allow、没有 deny：任何一条 src 覆盖某台服务器的宽规则都会让它收不紧，所以服务器一律按 IP 点名，
#    不用 autogroup:member。（2026-12-19 起所有节点都是用户设备、没有 tag：打 tag 的设备看不见共享进来的 DGX。）
# ☠️ 新增跨节点 / 跨集群端口：同时加 grant 和 test，否则上线即被拒。新增个人设备要进 ops 那条，否则什么都连不上。
# DGX（别人 tailnet 共享进来）不归这份策略管：它只能应答不能主动连我们，我们连它受它主人的策略约束。
locals {
  acl_policy = {
    hosts = {
      # 服务器（Tailscale IP）
      "k8s-node" = "100.94.186.7"
      "worker"   = "100.74.162.97"
      "node0"    = "100.107.166.37"
      "storage"  = "100.110.27.111"
      "pve"      = "100.118.193.51"
      "vps-1"    = "100.127.205.116"
      # agent 主机（2026-12-07 起不再是运维终端：只给只读 kubectl 用的 6443，另外作为 OMLX 等的服务端）
      # M2 于 2026-12-22 损坏下线，别名与全部授权一并删除；它的 IP 不再出现在任何规则里
      "studio" = "100.98.220.75"
      # M3 Pro 顶替 M2（2026-12-22）。目前只放指标口，OMLX 与 k8s 只读身份上线时再各加一条
      "m3" = "100.97.3.5"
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
      { src = ["studio"], dst = ["k8s-node", "node0"], ip = ["tcp:6443"] },
      # agent 主机 Studio → M3 的 SSH（2026-12-23）：只开 22，不开 OMLX / 指标 / mlx-serve。方向刻意单向：
      #   m3 → studio 仍然什么都不通（tests 里有 deny）。M3 上没有 role=agent 凭据，Studio 带去的只是舰队通用的那把 SSH key。
      { src = ["studio"], dst = ["m3"], ip = ["tcp:22"] },
      # A B homelab → oracle 的 NodePort（ClusterMesh、OTel 网关、Grafana 查 Loki / Tempo）与 cilium-health
      #   31318 = OTel 网关的 OTLP/HTTP 入口，两台节点的 Fluent Bit 经它写日志（2026-12-30 起）。
      #   31080 / 31320 = Grafana 查 Loki / Tempo，只给 k8s-node：Grafana 的数据卷是 local-path，钉在这台。
      #   2027-01-02 日志迁移收尾：删了 Tempo 的写入口 31317，worker 不再有 31080（它原来在那里直写 Loki），
      #   取舍见 docs/decisions/log-pipeline-otel-gateway-fluent-bit.md。
      { src = ["k8s-node"], dst = ["node0"], ip = ["tcp:32379", "tcp:31080", "tcp:31318", "tcp:31320", "tcp:4240", "icmp:*"] },
      { src = ["worker"], dst = ["node0"], ip = ["tcp:32379", "tcp:31318", "tcp:4240", "icmp:*"] },
      # C homelab → node0 的 VCN IP：健康探测与 VXLAN
      { src = ["k8s-node", "worker", "k8s-node-lan", "worker-lan"], dst = ["node0-vcn"], ip = ["tcp:4240", "udp:8472", "icmp:*"] },
      # D homelab → Mac：OMLX 推理、指标、Studio mineru
      { src = ["k8s-node", "worker"], dst = ["studio"], ip = ["tcp:8000", "tcp:9090", "tcp:9100", "tcp:11236"] },
      #   m3：macmon、node_exporter，加上 OMLX :8000（json-exporter 抓 /api/status 与 /v1/models/status）。
      #   k8s 只读身份（→ 6443）还没部署，部署时加一条并补 test。
      { src = ["k8s-node", "worker"], dst = ["m3"], ip = ["tcp:8000", "tcp:9090", "tcp:9100"] },
      # K oracle 的 LiteLLM → Mac 上的模型后端（2026-12-20 迁入 oracle）。DGX 不在这里：它是别人 tailnet 共享进来的，
      #   node0 去 tag 后已经能连，策略在对方 tailnet。Studio、M3：OMLX 8000（M3 接手原 M2 的 embedding / TTS / ASR 四个别名）。
      #   M2 的 mlx-serve / ltx-serve 两条随 M2 删除（对应的 m2/* 路由 2026-12-23 已从网关删除）。
      #   M3 另加 mlx-serve :11234（FLUX.2 klein 出图，macpro/flux.2-klein-4b）。
      { src = ["node0"], dst = ["studio"], ip = ["tcp:8000"] },
      { src = ["node0"], dst = ["m3"], ip = ["tcp:8000", "tcp:11234"] },
      # E oracle → homelab 的 API 与 NodePort（ArgoCD、otel 远程写、Alertmanager、LiteLLM、Vault、ClusterMesh）
      { src = ["node0"], dst = ["k8s-node"], ip = ["tcp:6443", "tcp:31090", "tcp:31093", "tcp:31952", "tcp:32379"] },
      # F oracle → homelab 节点的 LAN IP（经 pve 的路由）
      { src = ["node0", "node0-vcn"], dst = ["k8s-node-lan", "worker-lan"], ip = ["tcp:4240", "udp:8472", "icmp:*"] },
      # G oracle 夜备 → 106 的 restic sftp
      { src = ["node0"], dst = ["storage"], ip = ["tcp:22"] },
      # I 两台 PVE 宿主的审计日志（2027-01-01 起 fluent-bit-host-audit）→ oracle 的 OTel 网关（31318，2026-12-30 起）。
      #   原来直连 Loki 的 31080 2027-01-02 删。
      { src = ["pve", "storage"], dst = ["node0"], ip = ["tcp:31318"] },
      # J homelab 的 Prometheus → vps-1 的 node_exporter（只监听 Tailscale 地址）
      { src = ["k8s-node", "worker"], dst = ["vps-1"], ip = ["tcp:9100"] },
      # L vps-1 作为 oracle 的 k3s agent（2026-12-20）→ oracle：API（k3s agent 走 node0 的 Tailscale 地址；Cilium 写死
      #   k8sServiceHost 为 node0 的 VCN 地址 10.0.0.26，经 node0 通告的 /32 子网路由到达，所以 node0-vcn 也要 6443）、
      #   cilium-health、VXLAN 外层。方向与 C 相同，只是 vps-1 的节点 IP 就是它的 Tailscale 地址。
      { src = ["vps-1"], dst = ["node0"], ip = ["tcp:6443", "tcp:4240", "icmp:*"] },
      { src = ["vps-1"], dst = ["node0-vcn"], ip = ["tcp:6443", "tcp:4240", "udp:8472", "icmp:*"] },
      # M oracle → vps-1：kubelet（logs / exec / 指标）、cilium-health、VXLAN 外层
      { src = ["node0", "node0-vcn"], dst = ["vps-1"], ip = ["tcp:10250", "tcp:4240", "udp:8472", "icmp:*"] },
      # N homelab → vps-1：只有 Cilium 的健康探测与 ClusterMesh 隧道。**刻意不放 vps-1 → homelab**：公网 VPS 不该摸到家里内网，
      #   代价是 vps-1 上的 pod 够不到 homelab 的 pod / 全局 Service（所以别把要访问 homelab 的负载调度到 edge 节点）。
      { src = ["k8s-node", "worker", "k8s-node-lan", "worker-lan"], dst = ["vps-1"], ip = ["tcp:4240", "udp:8472", "icmp:*"] },
      # O 外部接受 vps-1 节点共享的账户（如 DGX 所在账户）→ vps-1 的 sing-box 出口代理端口（2026-12-27 验证方案 1）。
      #   只放 tcp:18080（代理自身另带强账密认证 + 双重私网/Tailscale/IMDS 封禁）；22 / 9100 / 10250 / 4240 等一律不放。
      #   注：Tailscale policy tests 不支持把 autogroup:shared 作为 src，且外部邮箱不进公开仓库，共享后在 DGX 侧实测正反向端口验收。
      { src = ["autogroup:shared"], dst = ["vps-1"], ip = ["tcp:18080"] },
    ]
    tests = [
      { src = "k8s-node",
        accept = ["node0:32379", "node0:31080", "node0:31318", "node0:31320", "node0:4240", "node0-vcn:4240",
        "studio:9100", "studio:11236", "m3:8000", "m3:9100", "m3:9090", "vps-1:9100", "vps-1:4240"],
      deny = ["node0:22", "node0:6443", "node0:31400", "node0:31317", "storage:22", "m3:22", "m3:11234", "studio:11234", "pve:8006", "192.168.50.4:8006", "node0:31082", "vps-1:22"] },
      { src = "worker", accept = ["node0:32379", "node0:31318", "node0:4240", "node0-vcn:4240", "m3:8000", "m3:9100", "vps-1:9100", "vps-1:4240"],
      deny = ["k8s-node:22", "storage:22", "studio:22", "studio:11234", "m3:22", "vps-1:22", "node0:31400", "node0:31080", "node0:31317", "node0:31320"] },
      { src = "node0",
        accept = ["k8s-node:6443", "k8s-node:31090", "k8s-node:31093", "k8s-node:31952",
          "k8s-node:32379", "storage:22", "k8s-node-lan:4240", "worker-lan:4240",
        "studio:8000", "m3:8000", "m3:11234", "vps-1:10250", "vps-1:4240"],
        deny = ["k8s-node:22", "k8s-node:10250", "k8s-node:31400", "k8s-node:31505", "storage:9100",
      "m3:9100", "studio:22", "studio:11236", "studio:11234", "192.168.50.4:8006", "k8s-node-lan:22", "vps-1:9100", "vps-1:22"] },
      { src = "node0", proto = "udp", accept = ["k8s-node-lan:8472", "vps-1:8472"], deny = ["k8s-node-lan:53", "vps-1:53"] },
      { src = "studio", accept = ["k8s-node:6443", "node0:6443", "m3:22"],
        deny = ["node0:31080", "node0:31318", "k8s-node:31952", "k8s-node:22", "node0:22", "storage:22", "pve:8006", "192.168.50.4:8006",
      "m3:8000", "m3:9100", "m3:11234"] },
      # m3 目前什么都连不上：没有 k8s 只读身份，不该有 6443。加 k8s_agents 时把这条改成 accept。
      { src = "m3", deny = ["k8s-node:6443", "node0:6443", "k8s-node:22", "node0:31080", "node0:31318", "studio:8000", "studio:11234"] },
      { src = "pve", accept = ["node0:31318"], deny = ["node0:22", "node0:31080", "k8s-node:6443"] },
      { src = "storage", accept = ["node0:31318"], deny = ["node0:22", "node0:31080", "k8s-node:22"] },
      { src = "mbpm5", accept = ["k8s-node:22", "node0:22", "storage:22", "studio:22", "studio:11234", "m3:22", "vps-1:22", "192.168.50.4:8006", "10.10.10.10:22"] },
      { src    = "vps-1",
        accept = ["node0:6443", "node0:4240", "node0-vcn:6443", "node0-vcn:4240"],
      deny = ["k8s-node:22", "k8s-node:6443", "k8s-node-lan:4240", "node0:22", "node0:31318", "node0:31400", "node0:32379", "storage:22", "studio:22", "pve:22", "worker:22", "192.168.50.4:8006"] },
      { src = "vps-1", proto = "udp", accept = ["node0-vcn:8472"], deny = ["k8s-node-lan:8472", "node0:8472"] },
    ]
    autoApprovers = {
      # ClusterMesh VXLAN underlay routes (pod-CIDR subnet routes 10.42/10.52 were
      # removed 2026-07-07: cross-cluster pod traffic rides Cilium ClusterMesh VXLAN):
      #   - oracle→homelab outer packets ride pve's existing 10.10.10.0/24 route;
      #   - homelab→oracle outer packets ride node0's self-advertised 10.0.0.26/32.
      # ⚠️ NEVER approve/advertise 10.10.10.10/32 (k8s-node's own IP) — nor the worker's own
      # 192.168.50.107/32, same mechanism (pve is the subnet router for 192.168.50.0/24): pve — a transit
      # router for that segment — learns it into table 52, which outranks its main
      # table, and hijacks ALL return traffic to the node into the tailnet. This took
      # homelab's entire v4 internet egress down on 2026-07-07. Advertising node0's
      # own /32 is safe because nothing in the tailnet transits traffic to the OCI VCN.
      routes = {
        "10.0.0.26/32" = ["meirongdev@gmail.com"] # node0 (oracle VCN IP)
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
