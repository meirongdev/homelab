# 多国节点出口代理池：客户端可切换与链路感知选路

> 日期: 2026-12-20（2026-12-27 修订并完成 `vps-1` US + `oracle-k3s` JP 双节点 DGX 出口上线实测）
> 状态: 🚧 验证与推进中（`vps-1` US 主用 + `oracle-k3s` JP 备用双出口 `VLESS+Reality` + 双层防 SSRF 已在 `DGX S1/S2` 上线跑通显式主备切换；待上线 `homelab` 集群网关与 Mac 舰队本机 Mihomo）
> 结论: 贴合本仓单用户威胁模型与现有 Tailscale underlay，采用“出口层（`sing-box`，独立公网 VPS 走 Ansible + `systemd`、不入 K3s）+ 双轨调度层（Tailnet 内 Mac 舰队等个人终端走本机 Mihomo 直连出口 1 跳；集群内 Pod 与非 Tailnet 受限客户端经 `homelab` 控制面单端口 Mihomo 网关按 `IN-USER` 分池）+ 客户端层（回环多端口 + ZeroOmega）”架构。直接复用现有 Tailscale（不新建 WireGuard/Headscale），不引入 Rota。选路对齐 Mihomo 原生 `proxy-providers` 单次去重探活 + `load-balance` / `url-test`；按国家严格 fail-closed；出口靠“解析后 `ip_is_private` 路由阻断 + 宿主机内核 `uid-owner` netfilter”双重封禁私网/Tailscale/IMDS（根治 DNS Rebinding）。
> 关联: ROADMAP #33 · [plans/README.md](README.md) · [tailscale-network.md](../reference/tailscale-network.md) · [mac-fleet.md](../reference/mac-fleet.md) · [security.md](../reference/security.md) · [services.md](../reference/services.md) · [manifest-safety-checks.md](../reference/manifest-safety-checks.md) · [add-service.md](../runbooks/add-service.md) · [新服务落点 ADR](../decisions/cluster-placement-for-new-services.md) · [网络策略方案](2026-11-10-cilium-network-policy.md)

## 1. 目标、消费方与非目标

### 1.1 目标与两类真实消费方

把分布在不同国家/地区的公网 VPS 变成按国家可选、自动探活与严格隔离的出口代理池，服务现网两类消费方：

1. **轨道 A —— Tailnet 内个人终端（主力为 Mac 舰队 `m5` / `mac-studio` / `mbp-m3-pro`，兼顾其他 Linux/Windows 主机）**：
   - 本机运行 Mihomo 监听回环多端口（`127.0.0.1:18081..18084`），经 Tailscale **直连**各国出口节点（1 跳，省去网关中转延迟，测到的是客户端真实端到端 RTT）。
   - 浏览器通过 ZeroOmega 一键切换国家 Profile；CLI 通过本机回环 HTTP 代理按需指定出口。
2. **轨道 B —— 集群内工作负载与不便接入 Tailscale 的受限终端**：
   - 在 `homelab` 控制面部署一个轻量单端口 Mihomo 网关（`:18080`），按代理认证用户名（`IN-USER`）分流到对应国家池或轮换池。
   - 承接集群内已有出口痛点的负载：例如 `searxng`（避免家宽出口 IP 被通用搜索引擎弹 CAPTCHA，见 [services.md](../reference/services.md)）、`music-bot`（`yt-dlp`）、抓取类 CronJob 或一次性沙箱。

核心保证：
- **粘性与轮换物理分离**：“登录态/浏览器固定国家粘性池”与“搜索/抓取轮换池”隔离（高信誉 IP 不进抓取轮换池，防连带打黑）。
- **按国家严格 fail-closed**：指定国家池全部不可用时立即返回连接错误 / `502`，**绝不**静默切往其他国家、`DIRECT` 或网关本机出口。
- **凭据收口与零裸奔**：出口节点只监听 `tailscale0` 地址（或公网抗干扰 TLS/mTLS + 防火墙白名单）；远端凭据由 Vault/ESO 或 Ansible `0600` 文件下发，不进命令行 argv，不进浏览器插件，不入 Git。

### 1.2 非目标（明确不做）

- **不新建第二套原生 WireGuard 或自建 Headscale**：现网已有全去 tag、Terraform 托管 ACL 的 Tailscale underlay（[tailscale-network.md](../reference/tailscale-network.md)）；在跑着 `tailscaled` + Cilium 的节点上再叠一套 WG/Headscale 极易与 `table 52`、`ip rule 5200/5240/5260` 及 `fwmark 0x80000` 冲突。
- **不把多国出口 VPS 作为 `k3s-agent` 拉进集群**：[`vps-1` 入群实践](../../cloud/vps-1/ansible/playbooks/k3s-agent.yaml) 已证明，每台 K3s edge 节点仅 `k3s-agent + containerd + cilium + cilium-envoy + tetragon` 就占掉 **0.7–1.0GB 内存**（512MB/1GB 出口小机型直接 OOM），且跨洲高延迟抖动会拖累 `oracle node0` 控制面并引入 `agent-token` 注册风险。纯出口数据面直接走 Ansible + `systemd`。
- **不强制个人终端走“本机 → 集群网关 → 出口”三跳**：单用户威胁模型（[security.md §0](../reference/security.md)）下，可信个人终端已在 tailnet 内，多绕一跳集群网关既增加延迟又遮蔽客户端到各出口的真实链路质量。
- **不在网关按国家开一堆端口**：网关只暴露单一认证端口 `:18080`，用 `IN-USER` 路由选池，避免每加一个国家都要改 Service、防火墙和 `tailscale/terraform/main.tf`。
- **不自研外挂选路控制面**：不堆砌 Mihomo 原生不支持的五态状态机或多维加权评分公式，直接用足 Mihomo 原生 `proxy-providers` + `load-balance` / `url-test`。
- **不引入 Rota 管理台，不用 Cilium Egress Gateway**：单用户环境无需为代理池额外维护一套 Web UI + Postgres 租户；Cilium Egress Gateway 只解决 Pod SNAT 固定 IP，不解决按调用方认证选国与轮换。

## 2. 推荐架构与落点

```text
【轨道 A：Tailnet 内个人终端（Mac 舰队 M5 / Studio / M3 及 Linux/Windows）】
  浏览器 ZeroOmega / CLI (HTTP_PROXY=http://127.0.0.1:18081..18084)
         │
         ▼
  本机 Mihomo（仅监听 127.0.0.1:18081=SG, 18082=JP, 18083=Auto, 18084=Rotate）
         │
         │ Tailscale 直连（1 跳，HTTP CONNECT / Shadowsocks-2022 / VLESS + mux）
         ├─────────────────────────┬─────────────────────────┐
         ▼                         ▼                         ▼
   sing-box 出口 SG          sing-box 出口 JP          sing-box 出口 DE
  (独立 VPS · systemd)      (独立 VPS · systemd)      (独立 VPS · systemd)
         ▲                         ▲                         ▲
         └─────────────────────────┼─────────────────────────┘
                                   │ Tailscale（节点级 underlay，不走 ClusterMesh VXLAN）
  集群内 Mihomo 网关（homelab 控制面 k8s-node，单端口 :18080，按 IN-USER 分池）
         ▲
         │ 集群内 Service（ClusterIP）或受限设备 Tailscale 接入
【轨道 B：集群内负载（SearXNG / music-bot / 抓取 Job）及非 Tailnet 受限客户端】
```

### 2.1 各层职责与落点依据

1. **出口层：每台跨国 VPS 一个 `sing-box` 实例（Ansible + `systemd`）**
   - 沿用 [`cloud/vps-1`](../../cloud/vps-1/README.md) 的主机纳管基线：`sshd` 仅认 key、`ufw` 入站默认拒绝（仅放 `22/tcp`、`41641/udp`、`tailscale0`）、`fail2ban`、`unattended-upgrades`（`-security`）、`node_exporter`（仅监听本机 Tailscale IP `:9100`）。
   - `sing-box` 以独立无特权系统用户运行，内存占用 `< 30MB`，完全不依赖 K3s 控制面存活。
   - 若复用已在集群内的节点顺手充当某地区出口，同样优先走主机 `systemd`；若确需以 K3s Pod 运行，**禁止开 `hostNetwork: true`**（普通 Pod 出公网经 Cilium Masquerade SNAT 后同样走该节点公网出口 IP，且能完整保留 PSA `restricted` 与 Cilium NetworkPolicy `egressDeny` 保护）。

2. **集群网关层：`homelab` 控制面 `k8s-node` 上的单副本 Mihomo Deployment**
   - **为什么落 `homelab` 控制面而非 `oracle node0` 或 `k8s-worker-106`**：按 [新服务落点 ADR](../decisions/cluster-placement-for-new-services.md)，`oracle node0`（2 OCPU / 12GB ARM64）余量紧且承载 ArgoCD / ZITADEL / Loki，`k8s-worker-106` 内存天花板已满；`k8s-node`（amd64）CPU 与内存余量充足，且 `searxng`、`jobs-sg`、`open-notebook` 等主要集群内消费方本就在 `homelab`。
   - **不跨 ClusterMesh VXLAN**：`tailscale0` MTU 为 `1280`，而跨集群 VXLAN 内层上限仅 `1230`（[tailscale-network.md](../reference/tailscale-network.md#mtu--do-not-set-it-explicitly)）。网关落 `homelab` 后，本集群消费方走本地 Service ClusterIP → 节点 `tailscale0` 直达出口 VPS，避开 VXLAN 双重封装。
   - **单端口多池**：网关只监听 `:18080`，客户端靠不同用户名（如 `searxng-rotate`、`svc-sg`、`svc-jp`）由 `IN-USER` 规则路由到对应池；新增国家出口时只需更新 `nodes.yaml` Secret，Service 与 Tailscale ACL 零改动。

3. **客户端层：Mac 舰队 / PC 本机 Mihomo + ZeroOmega**
   - Mac 舰队通过 `macbook/ansible` 部署 `mihomo` LaunchAgent，**只绑定 `127.0.0.1`**（不暴露局域网或 tailnet，不涉及入站防火墙放行；若日后某台机器需对非回环开放，须按 [mac-fleet.md](../reference/mac-fleet.md) 在每次 `brew upgrade` 后重刷应用防火墙签名）。
   - 远端凭据留在主机 `0600` 配置文件中，ZeroOmega 只切本地回环无密端口；CLI 优先使用 `http://127.0.0.1:<port>`（HTTP `CONNECT` 远端解析域名，兼容性优于 `socks5h://`）。

## 3. 组件与协议选型

> 生产部署一律钉具体版本号（Ansible 二进制校验 sha256；K8s 镜像钉多架构 `@sha256:` digest，遵守 Kyverno `disallow-latest-tag`）。

| 角色 | 选型 | 取舍理由 |
|---|---|---|
| **出口节点内核** | **`sing-box`**（MIT/GPLv3 生态主流，替代原草案 GOST） | ① 路由层支持先 `resolve` 目标域名再匹配 `ip_is_private: true` 及自定义私网/Tailscale CIDR `reject`，从机制上堵死 GOST 默认 `bypass` 解析前匹配带来的 `nip.io` / DNS Rebinding SSRF 绕过；② 支持 HTTP CONNECT、Shadowsocks-2022、VLESS、AnyTLS 与 `sing-mux` 多路复用（消除跨国裸 SOCKS5 的 3-RTT 握手放大，且兼容未来无 Tailscale 公网抗干扰直连）；③ 单二进制轻量，自带 Clash/Prometheus 统计接口 |
| **网关 + 本机内核** | **Mihomo** | 原生支持 `proxy-providers` 集中去重健康检查、`load-balance`（`consistent-hashing` + `hash-key: in-user` / `round-robin`）、`url-test`（`tolerance` 迟滞）及 `listeners` 单端口多用户认证与 `IN-USER` 分流 |
| **私有传输网络** | **现有 Tailscale** | 复用 [`tailscale/terraform/main.tf`](../../tailscale/terraform/main.tf) 的主机级最小端口 ACL + `tests` 离线校验，零额外 overlay 维护成本 |
| **节点间代理协议** | Tailnet 内：**HTTP CONNECT** 或 **SS-2022 + `mux`**；公网直连备选：**VLESS + TLS/Reality** 或 **AnyTLS** | Tailnet 已由 WireGuard 加密，避免内层重复 TLS（防 TLS-in-TLS 开销与 MTU 膨胀）以及裸 SOCKS5 的多轮认证往返；确需裸走跨境公网时切抗指纹协议，不要用特征明显的 `socks5+tls` |
| **浏览器切换** | **ZeroOmega**（MV3） | 原 SwitchyOmega 停更后的活跃 MV3 分支；只负责按域名/Profile 切本地回环端口 |
| **密钥与配置交付** | 集群内：**Vault + ESO**；主机侧：**Ansible（Vault 取值落 `0600` 文件）** | 严守本仓红线：密钥不入 Git、不进命令行 argv（防 Tetragon 送 Loki）、Secret 打 `reloader` 标签自动滚动 |

## 4. 安全边界、防泄漏与失败语义

### 4.1 信任边界与 Tailscale ACL（按“出口 VPS root 可能失守”设防）

公网出口 VPS 与 `vps-1` 采用同一信任假设（[security.md §7](../reference/security.md)）：**假设其 root 可能被攻陷，绝不允许它反向触碰家里内网或集群控制面**。

- **单向放行**：在 [`tailscale/terraform/main.tf`](../../tailscale/terraform/main.tf) 中按主机 IP 点名（绝不用 `autogroup:member`），只放行：
  - `mbpm5`、`phone`（已在运维终端全通规则内）；
  - 需要本机代理的 `studio` / `m3` → `egress-*` 的 `tcp:<exit_port>`；
  - `k8s-node` → `egress-*` 的 `tcp:<exit_port>` 与 `tcp:9100`（Prometheus 抓 `node_exporter`）。
  - **刻意不放任何 `egress-* → homelab / oracle / studio / m3` 的规则**，并在 `tests` 的 `deny` 列表中显式断言。
- **出口监听绑定**：`sing-box` 监听地址显式写成该 VPS 的 Tailscale IP（不写 `0.0.0.0`），systemd unit 声明 `After=tailscaled.service` 并校验 Tailscale IP 就绪后再起；宿主机 `ufw` 入站默认拒绝作第二道防线。

### 4.2 出口双重 SSRF / 私网封禁（根治 DNS Rebinding）

代理池对集群内抓取类服务开放后，出口节点本身就是潜在 SSRF 放大器，必须设**应用层解析后校验 + 内核 netfilter**双保险：

1. **应用层（`sing-box` 路由解析后阻断）**：入站流量先执行 `action: resolve`（远端解析成目标 IP），随后匹配 `ip_is_private: true` 及显式黑名单 CIDR（`100.64.0.0/10`、`169.254.0.0/16`、`fd7a:115c:a1e0::/48`）直接 `reject`。即使攻击者传入 `169.254.169.254.nip.io` 或动态 DNS Rebinding 域名，解析出私网 IP 后也会在拨号前被拒。
2. **内核层（宿主机 `uid-owner` 硬隔离）**：Ansible 在出口 VPS 的 `OUTPUT` 链对 `--uid-owner sing-box` 强制丢弃发往 `127.0.0.0/8`（仅放行本机受控 DNS stub 如 `127.0.0.53:53`）、`10.0.0.0/8`、`172.16.0.0/12`、`192.168.0.0/16`、`100.64.0.0/10`、`169.254.0.0/16` 及 IPv6 `::1/128`、`fe80::/10`、`fc00::/7` 的数据包。
   - ☠️ **OCI 节点特例**：若某台出口跑在 Oracle Cloud 实例上，`169.254.169.254:53` 是 VCN DNS，只能封 `169.254.169.254` 的 `tcp:80`（不能整段封 `:53`），且 OCI `node0` 严禁写 firewalld direct 规则。
3. **集群网关侧 Cilium NetworkPolicy**：`homelab` 上的 `proxy-pool` Namespace（独立 `namespace.yaml`，PSA `restricted`）配两条 CNP（遵守 [网络策略方案 §3.3](2026-11-10-cilium-network-policy.md) 显式写 `enableDefaultDeny`）：
   - `ingress`：只放行本集群允许消费代理的白名单 Pod（如 `personal-services/searxng`、`media/music-bot`）及必要的受限客户端入口；
   - `egress`：只放行 `kube-dns:53` 与各出口 VPS 的 Tailscale `/32:<exit_port>`，**网关 Pod 自身禁止直接出公网**（从物理路径上杜绝网关配置写错导致流量从家宽 `DIRECT` 漏出）。

### 4.3 DNS、IPv6、浏览器与 CLI 防泄漏

- **DNS 远端解析**：全程把域名原样送到出口节点解析，不在客户端或网关本地解析目标域名，避免 DNS 泄露真实归属地或把目标 CDN 解析到错误国家。
- **IPv6 一致性**：若某出口 VPS 无原生 IPv6，或其 IPv6 GeoIP/ASN 与 IPv4 所属国家不一致，在该节点 `sing-box` DNS 中强制 `strategy: ipv4_only` 并在内核 `ip6tables` 拒绝 `sing-box` 出站，禁止双栈随机漂移。
- **现代浏览器三项防漏基线**（仅装 ZeroOmega 不够）：
  1. **WebRTC**：扩展级代理 API 管不住 WebRTC STUN UDP，浏览器必须固定 `WebRTC IP Handling Policy = Disable non-proxied UDP`；
  2. **内置 DoH**：关闭浏览器独立跨区 Secure DNS（或确保其走代理通道），防止 `HTTPS/SVCB` 记录在本地直连抢跑；
  3. **QUIC / HTTP3**：本方案首期只代理 TCP（`udp: false`），浏览器通过 HTTP 代理访问 HTTPS 时默认走 TCP `CONNECT`（正常回退 H2），实测验收需确认无直连 UDP 旁路。
- **CLI 代理变量**：许多 Go / Node.js（`undici`）/ Python 库不识别 `socks5h://`（会报错或退化为本地解析 DNS 的 `socks5://`）。本机与网关均提供 `mixed`（HTTP + SOCKS5）监听，CLI 一律优先配置 `HTTP_PROXY=http://...` 与 `HTTPS_PROXY=http://...`。

### 4.4 失败语义（Fail-Closed）

- 指定国家池（`Pool-SG`、`Pool-JP` 等）只包含该国节点；网关与本机 Mihomo 的兜底规则一律写 `MATCH,REJECT`，加上网关 CNP 禁止直出公网，双重确保**绝不回退 `DIRECT` 或跨国串池**。
- `Pool-Auto` 仅通过正则 `filter` 纳入明确允许自动互备的合规国家集合。
- ⚠️ **P1 必测边界**：人工停掉某国全部出口 `sing-box`，验证 Mihomo 在该 `load-balance` 组 `alive` 节点数为 0 时的真实返回码与耗时，确认不会因默认 `empty-fallback` 逃逸。

## 5. 健康检查、选路与可观测性（对齐 Mihomo 原生机制）

不维护外挂评分守护进程，直接把 Mihomo 原生原语与现有 Prometheus/Alertmanager 观测栈组合到位：

### 5.1 Provider 层单次去重探活

- 全部出口节点统一定义在一个或按信誉拆分的两个 `proxy-providers`（`type: file`）中，在 provider 层开启 `health-check`（`enable: true`、`lazy: false`、`interval: 30`、`timeout: 3000`、`expected-status: 204`）。
- **为什么不写在 `proxy-groups` 内联节点上**：Mihomo 的 `proxy-groups` 默认 `lazy: true`（空闲不测速，冷启动首包会撞死节点）；而若在多个 group 上都设 `lazy: false`，同一个节点同时属于 `Pool-SG`、`Pool-Auto`、`Pool-Rotate` 时会被 **3 个独立定时器重复探测**。下沉到 `proxy-providers` 后，每个出口节点全局只探活 1 次。
- **探针端点**：使用轻量、高可用的 `204` 端点（自建边缘 `/204` 或稳定 `generate_204`），不高频请求业务目标站；不拿 `tailscale ping` 当存活依据（它不经 ACL 包过滤，也测不到代理进程与上游出口）。

### 5.2 池划分与选路策略

| 池名称 | Mihomo 类型与参数 | 包含节点范围 | 适用消费方 |
|---|---|---|---|
| `Pool-<CC>`（如 `Pool-SG`、`Pool-JP`） | `load-balance` + `strategy: consistent-hashing` + `hash-key: in-user` | 仅该国高信誉出口（`filter: "^clean-sg-"`） | 浏览器 Profile、带登录态业务、需要固定国家出口的 API 调用 |
| `Pool-Auto` | `url-test` + `tolerance: 50`（50ms 迟滞防抖） | 合规白名单国家的高信誉出口（`filter: "^clean-(sg\|jp)-"`） | 日常低延迟浏览、对具体国家无硬约束但禁回退家宽的请求 |
| `Pool-Rotate` | `load-balance` + `strategy: round-robin` | 仅允许轮换消耗的普通机房出口（`filter: "^rot-"`） | `searxng`、公开页面抓取等高频无登录态请求（**与 `clean-*` 隔离**） |

> 注：在本机 Mihomo（单人使用、回环无认证）上，若同国有多台节点，`Pool-<CC>` 可改用 `url-test`（`tolerance: 50`）直接选本机到该国延迟最低的一台，保留节点故障自动切同国次优节点的能力。

### 5.3 可观测性与出口身份漂移告警

1. **主机与进程指标**：每台出口 VPS 部署仅监听 Tailscale `:9100` 的 `node_exporter`（并入 `homelab` Prometheus 抓取与 `MetalNodeFilesystem*` / 存活告警）；网关与出口的流量、连接数、错误数接入 Prometheus。
2. **出口身份与漂移巡检**（低频旁路，不阻塞数据面）：云厂商换宿主机、NAT 网关切换或 IPv6 抢跑都可能让“节点实际出口 IP / 国家 / ASN”与库存标签漂移。在 `homelab` 部署一个低频探测（如每 10–15 分钟经网关各池请求一次 IP/ASN 回显接口），将实测 `egress_country` 与池期望国家比对：
   - 国家不符（出口漂移）→ 立即触发 Telegram 告警；
   - 指定国家池健康节点数 = 0 持续超过 5 分钟 → 触发池不可用告警。

## 6. 参考配置

### 6.1 出口节点：`sing-box` 配置与内核 `uid-owner` 防护（独立 VPS，Ansible 下发）

`/etc/sing-box/config.json`（`0600`，属主 `sing-box:sing-box`，密码由 Ansible 从 Vault 读取渲染，`no_log: true`）：

```json
{
  "log": { "level": "warn" },
  "dns": {
    "servers": [
      { "type": "https", "tag": "dns-remote", "server": "1.1.1.1" }
    ],
    "strategy": "ipv4_only"
  },
  "inbounds": [
    {
      "type": "mixed",
      "tag": "tailnet-in",
      "listen": "100.64.0.21",
      "listen_port": 18080,
      "users": [
        { "username": "homelab-gw", "password": "REPLACE_ME" },
        { "username": "mbpm5",      "password": "REPLACE_ME" }
      ]
    }
  ],
  "outbounds": [
    { "type": "direct", "tag": "egress-direct" }
  ],
  "route": {
    "default_domain_resolver": "dns-remote",
    "rules": [
      { "action": "resolve" },
      { "network": ["udp"], "action": "reject" },
      { "ip_is_private": true, "action": "reject" },
      {
        "ip_cidr": [
          "100.64.0.0/10",
          "169.254.0.0/16",
          "fd7a:115c:a1e0::/48"
        ],
        "action": "reject"
      }
    ],
    "final": "egress-direct"
  }
}
```

宿主机内核 `OUTPUT` 链硬兜底（防任何应用层解析绕过，Ansible 持久化）：

```bash
# 放行入站代理连接的回包（--ctdir REPLY），拒绝 sing-box 主动向私网 / Tailscale / link-local / IMDS 发起出站连接
iptables -N SINGBOX_EGRESS_GUARD 2>/dev/null || true
iptables -F SINGBOX_EGRESS_GUARD
iptables -A SINGBOX_EGRESS_GUARD -m conntrack --ctdir REPLY -j RETURN
iptables -A SINGBOX_EGRESS_GUARD -d 127.0.0.53/32 -p udp --dport 53 -j ACCEPT
iptables -A SINGBOX_EGRESS_GUARD -d 127.0.0.53/32 -p tcp --dport 53 -j ACCEPT
for cidr in 0.0.0.0/8 127.0.0.0/8 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16 224.0.0.0/4; do
  iptables -A SINGBOX_EGRESS_GUARD -d "$cidr" -j REJECT --reject-with icmp-port-unreachable
done
iptables -I OUTPUT 1 -m owner --uid-owner sing-box -j SINGBOX_EGRESS_GUARD

ip6tables -N SINGBOX_EGRESS_GUARD 2>/dev/null || true
ip6tables -F SINGBOX_EGRESS_GUARD
ip6tables -A SINGBOX_EGRESS_GUARD -m conntrack --ctdir REPLY -j RETURN
ip6tables -A SINGBOX_EGRESS_GUARD -j REJECT --reject-with icmp6-port-unreachable
ip6tables -I OUTPUT 1 -m owner --uid-owner sing-box -j SINGBOX_EGRESS_GUARD
```

### 6.2 集群内 Mihomo 网关（`homelab` 控制面 `k8s-node`）

清单须遵守仓库 CI 护栏（[manifest-safety-checks.md](../reference/manifest-safety-checks.md)）：
- `namespace.yaml` 独占文件（**H1**），标 `pod-security.kubernetes.io/enforce: restricted`（**H5**）；
- 凭据放 Vault `secret/homelab/proxy-pool`，由 ESO `ExternalSecret` `template` 渲染出含 `config.yaml` 与 `nodes.yaml` 的 `Secret`（同文件附 `eso-token-<sa>` Role + RoleBinding，**H6**），Secret 打 `reloader.stakater.com/watch: "true"` 标签实现改凭据/改节点自动滚动；
- Deployment 钉 `nodeSelector: {kubernetes.io/hostname: k8s-node}`，镜像钉 `@sha256:` digest，显式声明 `resources.requests.{cpu,memory}` 与 `resources.limits.{cpu,memory}`（满足 Kyverno `require-requests-limits` 与控制面控温要求），`automountServiceAccountToken: false`，非 root + `drop: [ALL]` + `seccompProfile: RuntimeDefault`，**不开 `hostNetwork`**。

网关 `config.yaml` 模板：

```yaml
allow-lan: false
mode: rule
log-level: warning
ipv6: false
external-controller: 127.0.0.1:9090
secret: REPLACE_ME

proxy-providers:
  egress-nodes:
    type: file
    path: /etc/mihomo/nodes.yaml
    health-check:
      enable: true
      url: https://cp.cloudflare.com/generate_204
      interval: 30
      timeout: 3000
      lazy: false
      expected-status: 204

proxy-groups:
  - name: Pool-SG
    type: load-balance
    strategy: consistent-hashing
    hash-key: in-user
    use: [egress-nodes]
    filter: "^clean-sg-"

  - name: Pool-JP
    type: load-balance
    strategy: consistent-hashing
    hash-key: in-user
    use: [egress-nodes]
    filter: "^clean-jp-"

  - name: Pool-Auto
    type: url-test
    tolerance: 50
    use: [egress-nodes]
    filter: "^clean-(sg|jp)-"

  - name: Pool-Rotate
    type: load-balance
    strategy: round-robin
    use: [egress-nodes]
    filter: "^rot-"

listeners:
  - name: gateway-in
    type: mixed
    port: 18080
    listen: 0.0.0.0
    udp: false
    users:
      - { username: searxng-rotate, password: REPLACE_ME }
      - { username: svc-sg,         password: REPLACE_ME }
      - { username: svc-jp,         password: REPLACE_ME }
      - { username: svc-auto,       password: REPLACE_ME }

rules:
  - IP-CIDR,127.0.0.0/8,REJECT
  - IP-CIDR,10.0.0.0/8,REJECT
  - IP-CIDR,172.16.0.0/12,REJECT
  - IP-CIDR,192.168.0.0/16,REJECT
  - IP-CIDR,100.64.0.0/10,REJECT
  - IP-CIDR,169.254.0.0/16,REJECT
  - IP-CIDR6,::1/128,REJECT
  - IP-CIDR6,fc00::/7,REJECT
  - IP-CIDR6,fe80::/10,REJECT
  - NETWORK,udp,REJECT
  - IN-USER,searxng-rotate,Pool-Rotate
  - IN-USER,svc-sg,Pool-SG
  - IN-USER,svc-jp,Pool-JP
  - IN-USER,svc-auto,Pool-Auto
  - MATCH,REJECT
```

配套 `nodes.yaml` 片段：

```yaml
proxies:
  - name: clean-sg-01
    type: http
    server: 100.64.0.21
    port: 18080
    username: homelab-gw
    password: REPLACE_ME

  - name: clean-jp-01
    type: http
    server: 100.64.0.22
    port: 18080
    username: homelab-gw
    password: REPLACE_ME

  - name: rot-de-01
    type: http
    server: 100.64.0.23
    port: 18080
    username: homelab-gw
    password: REPLACE_ME
```

### 6.3 本机客户端（Mac 舰队 / Linux / Windows）与 ZeroOmega

本机 Mihomo 只监听 `127.0.0.1` 多端口，直接引用同一份 Tailnet 出口 `nodes.yaml`（凭据为该主机专属账号如 `mbpm5`，便于出口按机器吊销与审计）：

```yaml
allow-lan: false
mode: rule
ipv6: false
external-controller: 127.0.0.1:19090
secret: REPLACE_ME

# proxy-providers / proxy-groups 与网关同构（同国多节点时本机 Pool-<CC> 可用 url-test 选本机最低延迟）

listeners:
  - { name: local-sg,     type: mixed, port: 18081, listen: 127.0.0.1, udp: false }
  - { name: local-jp,     type: mixed, port: 18082, listen: 127.0.0.1, udp: false }
  - { name: local-auto,   type: mixed, port: 18083, listen: 127.0.0.1, udp: false }
  - { name: local-rotate, type: mixed, port: 18084, listen: 127.0.0.1, udp: false }

rules:
  - IP-CIDR,127.0.0.0/8,REJECT
  - IP-CIDR,10.0.0.0/8,REJECT
  - IP-CIDR,172.16.0.0/12,REJECT
  - IP-CIDR,192.168.0.0/16,REJECT
  - IP-CIDR,100.64.0.0/10,REJECT
  - IP-CIDR,169.254.0.0/16,REJECT
  - NETWORK,udp,REJECT
  - IN-NAME,local-sg,Pool-SG
  - IN-NAME,local-jp,Pool-JP
  - IN-NAME,local-auto,Pool-Auto
  - IN-NAME,local-rotate,Pool-Rotate
  - MATCH,REJECT
```

- **ZeroOmega Profile**：`Profile-SG` → `http://127.0.0.1:18081`、`Profile-JP` → `http://127.0.0.1:18082`、`Profile-Auto` → `http://127.0.0.1:18083`、`Profile-Direct` → 直连；`AutoSwitch` 把 `*.meirong.dev`、内网与直连名单指到 `Direct`，其余按需指 `Profile-Auto` 或指定国家。
- **CLI 按需调用**（用 HTTP 代理协议保证远端 DNS 解析与跨语言兼容）：
  ```bash
  export HTTP_PROXY="http://127.0.0.1:18081"
  export HTTPS_PROXY="http://127.0.0.1:18081"
  export NO_PROXY="localhost,127.0.0.1,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,.meirong.dev"
  ```

### 6.4 外部共享节点（DGX）双出口接入、启用与关闭方式（2026-12-27 已实测上线）

- **双出口交付链路**：
  - **美国洛杉矶 `vps1-us`**：[`cloud/vps-1/ansible/playbooks/egress-proxy.yaml`](../../cloud/vps-1/ansible/playbooks/egress-proxy.yaml) 部署 `sing-box`（Tailscale `:18080` + 公网 `:443` `VLESS+Reality` + 内核 `SINGBOX_EGRESS_GUARD`），[`tailscale/terraform/main.tf`](../../tailscale/terraform/main.tf) 放行 `autogroup:shared → vps-1 tcp:18080`。
  - **日本大阪 `oracle-jp`**：GitOps 应用 `oracle-egress-proxy`（`cloud/oracle/manifests/egress-proxy/`，非 `hostNetwork`，`hostPort: 443` 仅绑 `10.0.0.26`，`bulk` 优先级，Cilium `egress-proxy-lockdown` 默认拒绝非公网 IPv4 TCP + 原生 `firewalld` policy `egress-proxy-fwd` 零 direct 规则，凭据在 Vault `secret/oracle-k3s/egress-proxy` → ESO；详见 [ADR](../decisions/oracle-egress-proxy-inbound-443.md)）。
- **实测结论与速度基线（2026-12-27 晚高峰）**：
  - **隔离与安全**：两条出口均通过 7 项 SSRF / DNS Rebinding / Tailscale / IMDS 拦截实测（`169.254.169.254`、`169.254.169.254.nip.io`、`10.0.0.26:6443`、`100.94.186.7:6443`、`100.97.87.120:8001`、`10.53.0.1:443`、`127.0.0.1:8443` 均在 `<1s` 内回 `502`/断开）；`oracle-k3s` 上 `sing-box` 25 MiB 测速后实占 `7m CPU / 54Mi 内存`，`just oracle verify-node` 37/37 通过。
  - **出口信誉与吞吐**：`oracle-jp`（大阪 `KIX`）Google `200` 无验证码（`0.93s`）、HF 1.3 MB `2.21–2.36s`、CF 25 MiB **`3.21 MB/s`（`25.6 Mbps`）**；`vps1-us`（洛杉矶 `LAX`）Google `200` 无验证码（`1.36s`）、CF 25 MiB **`6.04 MiB/s`（`50.7 Mbps`）**（对比旧 Tailscale `DERP(lax)` 9–18 KB/s 提速 300 倍以上；另测一台国内腾讯云节点到美西仅 `350 KB/s`，确认无需绕国内中转）；经 `:18080` 走国内直连分流达 **`24.2 MB/s`**（百度 `0.13s`、阿里云 PyPI `0.067s`）。
- **DGX 本机双节点分流与主备切换**：已在 `DGX S1` / `DGX S2`（`aarch64`）部署本机 `sing-box v1.14.11`（仅听回环 `:18080` `selector` 默认走 `vps1-us` 不做测速切换、`:18081` 固定备用日本 `oracle-jp`、`:18082` 固定美国、`:19090` 回环切换口；实占 `15–21 MiB`），实测 `proxy_switch jp/us` 免重启秒级热切主备，配合无密 `/etc/dgx-proxy.sh` 与 `/etc/dgx-proxy.env`；启用、切换、关闭及撤权操作见唯一说明 [`cloud/vps-1/README.md`「DGX 侧如何启用与关闭代理」](../../cloud/vps-1/README.md#dgx-侧如何启用与关闭代理及服务端关停)。

## 7. 分阶段实施

| 阶段 | 内容 | 完成判据 |
|---|---|---|
| **P0 节点清点与拍板** | 确认首批出口 VPS 清单（国家、`clean-*` vs `rot-*` 归属、是否全能装 Tailscale）、首个接入的集群内消费方（如 `searxng`） | 回答 §9 四个输入项；若有影响长期边界的取舍写 ADR |
| **P1 最小闭环（2 国出口 + Mac 直连 + 集群网关）** | ① Ansible 纳管 2 台出口 VPS（`tailscaled` + `ufw` + `sing-box` + `uid-owner` 私网封禁 + `node_exporter`）；② `tailscale/terraform/main.tf` 加单向 `grants` + `tests`；③ `M5` 起本机回环 Mihomo + ZeroOmega；④ `homelab` 上线 `proxy-pool` Mihomo 网关 + CNP + Vault/ESO Secret | `just check` 全绿；各池返回预期国家出口 IP/ASN；停掉某国出口后严格 fail-closed（不直连、不跨国）；反向测 SSRF（含 `169.254.169.254.nip.io`、`100.94.186.7`、`192.168.50.106`）与出口 VPS 反向连 `homelab` 全部被拒 |
| **P2 业务接入与巡检告警** | ① 将指定集群内负载（如 `searxng` 的上游请求）切入 `Pool-Rotate`（同步更新对应 ns 的 CNP 放行到 `proxy-pool:18080`）；② 上线低频出口身份漂移与池全灭告警；③ 按需铺开到 `mac-studio` / `mbp-m3-pro` | 消费方走代理稳定运行 24h；人为制造出口停机与国家不匹配时告警在预期窗口内达 Telegram |
| **P3 扩展与抗干扰备选（按需）** | 新增国家节点（只加 VPS Ansible 主机、Tailscale 单向 grant 与 Vault `nodes.yaml`，不动网关端口）；若出现无法装 Tailscale 的节点，单点启用 `VLESS + TLS/Reality` + 源 IP 白名单 | 新增国家无需重启无关组件（Reloader 自动滚动网关）；长连接与并发压测记录单节点容量基线 |

## 8. 验收清单

- [ ] **正向归属**：从本机回环各端口及集群网关各 `IN-USER` 请求 IP 回显服务，返回的 IP、国家、ASN 与库存一致，且无 IPv6 跨国漂移。
- [ ] **Fail-Closed**：停掉 SG 全部出口节点后，`Pool-SG` 请求立即失败（不切 JP、不走 `k8s-node` 家宽或客户端本地直连），`Pool-Auto` 在阈值内切到白名单内健康国家。
- [ ] **粘性与轮换隔离**：同一 `IN-USER` 连续请求在节点健康期间保持同一出口 IP；`Pool-Rotate` 按请求轮换，且不包含 `clean-*` 登录态节点。
- [ ] **SSRF 与 DNS Rebinding 防护**：经代理请求 `http://169.254.169.254/`、`http://169.254.169.254.nip.io/`、`http://10.10.10.10:6443/`、`http://100.94.186.7:6443/`、`http://192.168.50.106/` 全部立即拒绝。
- [ ] **单向网络边界**：公网扫描出口 VPS 看不到代理端口；从出口 VPS 向 `k8s-node`、`node0`、`storage`、`studio`、`m3` 发起连接全部被 Tailscale ACL 拦截（超时）。
- [ ] **网关自锁**：即使人为把网关 Mihomo 规则误改成 `MATCH,DIRECT`，网关 Pod 的 Cilium `egress` 白名单也会把直出公网流量直接丢弃（`just helm netpol-verdicts` 可见 DROPPED）。
- [ ] **浏览器防漏**：ZeroOmega 切到代理 Profile 后，DNS 泄露测试（解析器所在国 = 出口国）与 WebRTC 泄露测试（无本地公网/局域网 IP 暴露）均通过。
- [ ] **仓库护栏**：`just check` 全绿（无公网 IP 入库、无密钥泄露、H1/H5/H6 通过、Kyverno 零违规、Tetragon/Loki 中无明文凭据 argv）。

## 9. P0 开工前待确认的 4 个输入

| # | 待确认项 | 默认建议 |
|---|---|---|
| 1 | **首批出口节点清单**：有哪些现成或计划采购的地区 VPS？是否复用现网 `vps-1`（若是，需确认是跑主机 `systemd` 还是迁出 K3s agent）？ | 新增出口 VPS 一律独立不入 K3s，目录按 `cloud/<vps-name>/ansible`（或合并为 `cloud/egress/ansible` 多主机 inventory）管理 |
| 2 | **信誉分层（`clean-*` vs `rot-*`）**：首期节点够不够拆成“浏览器/登录态专用”和“搜索/抓取轮换专用”两组？ | 节点少时先按国家各 1 台跑 `clean-*` 只供个人终端与低频任务；高频抓取单独买廉价机房 IP 进 `rot-*` |
| 3 | **集群内首批接入方**：P2 先给谁用？（`searxng` / `music-bot` `yt-dlp` / 仅留给一次性任务？） | 先在 P1 跑通个人终端（M5）+ 网关空载验收，P2 第一个切 `searxng` 验证 CAPTCHA 改善效果 |
| 4 | **是否有无法装 Tailscale 的出口环境**（例如纯容器托管或受限网络）？ | 默认全走 Tailscale 内网 HTTP CONNECT；出现非 Tailnet 节点时再按单节点启用 `sing-box` `VLESS + Reality/TLS` |

## 10. 参考来源

- [sing-box Route Rules（`resolve` / `ip_is_private`）](https://sing-box.sagernet.org/configuration/route/rule/)
- [sing-box Mixed Inbound](https://sing-box.sagernet.org/configuration/inbound/mixed/)
- [Mihomo Proxy Providers](https://wiki.metacubex.one/en/config/proxy-providers/)
- [Mihomo Proxy Groups & Load-Balance](https://wiki.metacubex.one/en/config/proxy-groups/load-balance/)
- [Mihomo Listeners & Routing Rules](https://wiki.metacubex.one/en/config/inbound/listeners/)
- [ZeroOmega（MV3）](https://github.com/sn-o-w/ZeroOmega)
