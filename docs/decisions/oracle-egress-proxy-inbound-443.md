# Oracle node0 开放 443/tcp 入站承载 DGX 日本出口代理（sing-box）

> 日期: 2026-12-27
> 状态: ✅ 已生效（2026-12-27 上线实测通过）

## 上下文 (Context)

两台 DGX（`S1` / `S2`）当前通过本机 `sing-box` 白名单分流访问海外模型仓库（HuggingFace / GitHub / PyPI）与搜索站点，唯一下游出口是洛杉矶 `vps-1`（公网 `443/tcp` `VLESS + Reality`）。单节点存在两个实际痛点：

1. **单点故障与跨太平洋晚高峰抖动**：DGX 到 `vps-1`（洛杉矶）直连 TCP RTT ~160 ms；若 `vps-1` 维护、封 IP 或跨境线路抖动，DGX 下载即刻中断。
2. **就近低延迟且配额充裕的已有节点就在手边**：`oracle-k3s` 主节点 `node0` 位于日本大阪（`ap-osaka-1`），2026-12-27 实测事实：
   - **链路延迟**：DGX `S1` 直连 `node0` 公网 TCP RTT **98.6–99.0 ms**（比洛杉矶低 ~60 ms）。
   - **IP 信誉**：从 `node0` 直连 Google Search `200 OK`（0.10 s、无 CAPTCHA）、HuggingFace `200 OK`（0.20 s）。
   - **免费出站流量余量**：Prometheus（14.5 天窗口）+ `enp0s3` 网卡累计计数器实测月出站约 **173–200 GB**，占 OCI Always Free **10 TB/月** 出站额度的 **< 2%**（剩余 ~9.8 TB/月；入站不计费）。
   - **资源约束**：`node0` 是不可逆缩容后的 2 OCPU / 12 GB ARM64 实例（[落点 ADR](cluster-placement-for-new-services.md)），当前内存 available ~2.5 GiB、CPU requests 80%、内存 requests 91%，承载 ArgoCD / ZITADEL / Loki / Tempo / LiteLLM。

`cloud/oracle/terraform/main.tf` 与 [security.md §2](../reference/security.md#2-边缘安全-edge--cloudflare) 约定：**OCI Security List 新增入站规则前必须先过 ADR**。

### 被评估的备选方案

| 方案 | 结论 | 原因 |
|---|---|---|
| **A. 把 `node0` 通过 Tailscale Node Sharing 共享给 DGX** | ❌ 否决 | `node0` 是 ArgoCD / ZITADEL / LiteLLM 宿主机；虽然 ACL 可按端口限制，但共享主控节点给外部账号扩大了主控面信任半径，且仍受限于 Tailscale UDP 穿透稳定性 |
| **B. 在 `node0` 宿主机直接装 systemd `sing-box` + `firewalld` direct 规则防 SSRF** | ❌ 否决 | ☠️ `node0` 上任何 `firewalld` direct 规则在 reload 时都会冲掉 Cilium iptables（[2026-10-01 事故](../records/2026-10-01-oracle-firewalld-flushes-cilium-iptables.md)）；且宿主机进程绕过 K8s QoS/驱逐优先级与 Cilium eBPF 策略 |
| **C. K8s 非 `hostNetwork` Pod + `hostPort: 443`（仅绑 `10.0.0.26`）+ OCI Security List 放行 `443/tcp`** | ✅ 采纳 | 全 GitOps 托管、不写 `firewalld` direct 规则（跨区转发只加一条原生 policy，见决策 1）、不共享 `node0` 的 Tailscale、与现有 Cloudflare Tunnel（出站连接，不占 `:443`）零冲突、原生受 Cilium eBPF 默认拒绝出口策略与 `bulk` 驱逐优先级约束 |

## 决策 (Decision)

在 `cloud/oracle/terraform/main.tf` 的 `oci_core_security_list.main` 新增一条 `443/tcp`（`0.0.0.0/0`）入站规则，专门承载 GitOps 托管的 `oracle-egress-proxy` 应用（`cloud/oracle/manifests/egress-proxy/`），作为 DGX 双机 `sing-box` 的日本备用出口节点（`oracle-jp`；DGX 侧采用显式 `selector` 默认走 `vps1-us`、不做测速自动切换，平时不消耗 `node0` 控制面算力，需要时经 `proxy_switch jp` 或 `:18081` 秒级切换）。

同时强制以下五条安全与资源护栏（缺一不可）：

1. **零宿主机特权、零 `firewalld` direct 规则**：Pod 必须 `hostNetwork: false`，容器监听非特权端口 `8443`，通过 `hostPort: 443` + `hostIP: "10.0.0.26"` 由 Cilium eBPF 承接公网 `enp0s3:443`（不绑 `tailscale0`；`cloud/oracle/values/cilium.yaml` 的 `nodePort.addresses` 保持仅 `100.64.0.0/10` 不变）。实测 Cilium DNAT 后跨区转发（`public → trusted`）需一条**原生 nftables `firewalld` policy**（`/etc/firewalld/policies/egress-proxy-fwd.xml`，固化在 `cloud/oracle/ansible/playbooks/setup-k3s.yaml`，仅放行目的 `10.52.0.0/16:8443/tcp`，零 direct 规则，reload 不冲刷 Cilium 44 条 iptables）。独立命名空间 `egress-proxy` 仅因 `hostPort` 显式标 `pod-security.kubernetes.io/enforce: privileged`（`warn/audit: baseline`），容器本身严格遵守 `restricted` 基线（`runAsNonRoot: true` / `65532` / `readOnlyRootFilesystem: true` / `drop: [ALL]` / `RuntimeDefault` / `automountServiceAccountToken: false`）。
2. **协议隐身与零明文入库**：仅开放单一 `VLESS + Reality`（`xtls-rprx-vision`）入站，不开放 HTTP/SOCKS 明文代理；未持有效 UUID/Reality 公钥的公网扫描连接被原样回退至合法 TLS 握手目标，对外不可探测为代理。私钥、UUID 与 `short_id` 存 Vault `secret/oracle-k3s/egress-proxy`，经 ESO 渲染进 Secret（打 `reloader.stakater.com/watch: "true"` 支持无手工重启轮换）。
3. **双层防 SSRF / 横向移动（零私网、零 Tailscale、零 IMDS、零 UDP）**：
   - 应用层（`sing-box`）：DoH `1.1.1.1`（`ipv4_only`）强制先 `resolve`，拒绝所有 `udp`、`ip_is_private`、`100.64.0.0/10`、`169.254.0.0/16`、`fd7a:115c:a1e0::/48`。
   - 数据面（Cilium eBPF `CiliumNetworkPolicy` `egress-proxy-lockdown`，`enableDefaultDeny.egress: true`）：只放行公网 IPv4 TCP（`0.0.0.0/0` 排除 `0.0.0.0/8`、`10.0.0.0/8`、`100.64.0.0/10`、`127.0.0.0/8`、`169.254.0.0/16`、`172.16.0.0/12`、`192.168.0.0/16`、`224.0.0.0/4`、`240.0.0.0/4`），叠加全局 CCNP `deny-oci-imds` 与实例侧禁用 IMDSv1；无需放行 CoreDNS。
4. **不抢主控面资源**：固定调度到 `oracle-k3s`（`node0`，`linux/arm64` 多架构 digest 固定），`strategy.type: Recreate`（避免滚动更新抢 `hostPort: 443`），`priorityClassName: bulk`，硬上限 `limits: {cpu: 400m, memory: 128Mi}` + `GOMEMLIMIT=96MiB`（上线 25 MiB 测速后实测 `7m / 54Mi`，`requests` 按实测设为 `20m / 64Mi`）。内存承压时最先牺牲，不拖累 ArgoCD / ZITADEL / LiteLLM。
5. **合规使用边界**：仅限个人与受信 DGX 机器的海外开发/模型下载与常规检索，**严禁**公开分享、BT/P2P 版权下载或对外扫描；单实例无公开域名解析（不向 Cloudflare 暴露 `A` 记录）。

## 后果 (Consequences)

- **正面**：DGX 双机获得美西默认主用（`vps1-us`）+ 日本大阪随时热备（`oracle-jp`，~99 ms，Google 干净 IP）双节点架构：`vps-1` 出故障时在 DGX 上手动 `proxy_switch jp` 秒级切走（不自动切换，故障由 `EgressProxyVps1NotActive` 告警发现），同时避免日常大流量长期占满 `node0` 控制面 CPU；新增配置全量 GitOps 化且不破坏 `node0` 的 `firewalld` / ClusterMesh / Tailscale 边界。
- **代价与运维注意**：
  - `oracle-k3s` OCI Security List 公网入站从 3 条增至 4 条（新增 `443/tcp`），但后端无 Web 应用面、无静态公网域名指向。
  - `strategy: Recreate` 意味着轮换 Secret 或升镜像时 `oracle-jp` 会中断 2–5 秒（日常默认走 `vps1-us` 不受影响）。
  - `egress-proxy` 命名空间 PSA 为 `privileged`（显式豁免 `hostPort`），目录源 App `oracle-egress-proxy` 与其余 `oracle-*` App 一致，通过 `directory.exclude: namespace.yaml` 把 `namespace.yaml` 留在 `oracle-k3s` 根树防级联 prune。
- **上线实测（2026-12-27 21:23 晚高峰）**：
  - `just oracle verify-node` 37/37 全过（`firewalld` 零 direct 规则、44 条 Cilium iptables 不变、ClusterMesh 双向正常）；
  - 两台 DGX 经 `oracle-jp`（`:18081`）出口为大阪 `colo=KIX loc=JP`：Google Search `200` 无验证码（`0.93s`，快于 `vps-1` 1.36s）、HuggingFace 1.3 MB `2.21–2.36s`、Cloudflare 25 MiB **`3.21 MB/s`（`25.6 Mbps`）**；
  - 7 项 SSRF / 横向隔离（OCI IMDS、`.nip.io` DNS Rebinding、`10.0.0.26:6443`、`100.94.186.7:6443`、`100.97.87.120:8001`、`10.53.0.1:443`、`127.0.0.1:8443`）全部在 `0.29–0.92s` 内拒绝；
  - `:18080` `selector` 默认稳态走 `vps1-us`（`colo=LAX loc=US`，无后台测速抖动），`proxy_switch jp` / `proxy_switch us` 实测秒级热切（`colo=KIX loc=JP` ↔ `colo=LAX loc=US`），`:18081` 固定直达 `oracle-jp`，国内站（百度 `0.13s`、阿里云 PyPI `0.067s`）保持直连。
- **回滚与重评条件**：
  - 随时可回滚：从 `DGX` 摘除 `oracle-jp`、删除 `oracle-egress-proxy` App 与目录、从 `cloud/oracle/terraform/main.tf` 删去 `443/tcp` 规则并 `just apply`（数分钟内完全恢复原状）。
  - **重评 / 立即下线触发**：① `node0` 月出站逼近 **5 TB**（Always Free 上限的一半；`OracleNode0EgressBudgetHigh` 在按近 7 天速度推算超过 4 TB 时提醒，规则在 `k8s/helm/manifests/monitoring/alerts/egress-proxy-alerts.yaml`）；② `node0` 因代理加密持续拉高负载影响 ZITADEL/LiteLLM 延迟；③ OCI 出现合规警告或独立日本低价 VPS 成为更优替代。
