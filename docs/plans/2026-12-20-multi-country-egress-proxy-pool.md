# 多国节点出口代理池：客户端可切换与链路感知选路

> 日期: 2026-12-20
> 状态: 📐 设计（待讨论，未实施）
> 结论: 采用“出口层 / 调度层 / 客户端层”三层解耦：GOST 做节点出口，Mihomo 做统一网关与本机内核，WireGuard 或 Headscale 做私有网络，ZeroOmega 做浏览器 Profile 切换；Rota 只在需要 Web 管理台、多租户或轮换管理时再加入。网络质量按“节点健康 + 网关到节点 + 客户端端到端”三层测量，按国家严格 fail-closed，粘性会话与轮换池分离。
> 关联: [plans/README.md](README.md) · [networking-ingress.md](../reference/networking-ingress.md) · [tailscale-network.md](../reference/tailscale-network.md) · [security.md](../reference/security.md) · [add-service.md](../runbooks/add-service.md) · [新服务落点 ADR](../decisions/cluster-placement-for-new-services.md)

## 1. 目标与非目标

### 1.1 目标

- 把分布在不同国家的节点变成按国家/地区可选的出口代理池。
- Linux、Windows 主机可以通过本机 HTTP/SOCKS5 代理发送请求；浏览器通过 ZeroOmega 按 Profile 切换国家或自动选路。
- 支持“固定国家、粘性出口”和“随机/轮询出口”两类场景，避免一个池同时承担登录态业务和抓取业务。
- 根据节点健康、实际出口 IP、网关到节点链路、客户端端到端链路选择节点，并在节点故障时自动剔除。
- 指定国家不可用时返回明确错误，不静默切换到另一个国家。
- 所有代理入口有认证、加密和访问边界；出口代理不裸奔公网，不把远端凭据放进浏览器插件。
- 配置可声明式管理，指标可观测，故障有明确的降级和验收方式。

### 1.2 非目标

- 不用 Cilium Egress Gateway 或 CNI 路由表实现跨国家 L3 透明轮换。
- 不暴露无认证的 HTTP/SOCKS5 代理端口。
- 不把“网关侧 Ping 最低”当作客户端真实链路质量；不靠 ICMP 单指标选路。
- 不在会话中途无条件切换出口 IP；不在指定国家池不可用时回退到其他国家或网关本机直连。
- 不把代理节点凭据、网关密码或出口 IP 硬编码进浏览器扩展和 Git。
- 不承诺首版就做多区域 HA；先验证最小闭环，再按客户端分布扩展。

### 1.3 待确认前提

| 问题 | 影响 |
|---|---|
| 节点是单个跨国 K3s 集群，还是每个国家一个 K3s 集群 | 决定 DaemonSet 的部署边界、ArgoCD Application 粒度和控制面依赖 |
| 节点是否有公网入口、EIP，还是位于 NAT/VPC 后 | 决定 WireGuard 直连、Headscale/DERP 中继和实际出口 IP 探测方式 |
| 客户端是否允许安装 WireGuard/Tailscale/Headscale | 决定客户端是接入私有网络，还是只通过网关 TLS 入口访问 |
| 需要 SOCKS5、HTTP CONNECT、UDP 中的哪些能力 | 决定监听器类型、出口节点协议和是否需要单独 UDP 池 |
| 是否要求按域名分流、TUN 透明代理、Windows 服务级代理 | 决定本机 Mihomo 的配置和客户端落地方式 |
| 预计并发、带宽、每月流量和可接受的延迟 | 决定网关副本数、节点权重、限流和资源 requests/limits |
| 是否有合规、地区限制、IP 信誉或滥用审计要求 | 决定池边界、日志保留、租户隔离和是否禁止跨国回退 |
| 是否需要 Rota 这类 Web 管理台和用户配额 | 决定是否增加 PostgreSQL、额外 HTTP 入口和运维面 |

## 2. 推荐架构

```text
Linux / Windows 应用
       │
       ▼
本机 Mihomo（127.0.0.1:18081 / 18082 / 18083）── ZeroOmega 浏览器 Profile
       │
       │ WireGuard / Tailscale 私有网络，或 TLS + mTLS
       ▼
区域 Mihomo 网关（MVP 可单副本，后续按区域双副本）
       │
       │ 私有网络
       ├──────────────┬──────────────┐
       ▼              ▼              ▼
  GOST 出口 SG    GOST 出口 JP    GOST 出口 DE
       │              │              │
   SG 实际出口 IP  JP 实际出口 IP  DE 实际出口 IP
```

### 2.1 分层职责

**出口层：每个国家节点一个 GOST 实例**

- 以 `hostNetwork: true` 运行，确保流量从该节点实际公网出口发出；节点公网 IP 与实际出口 IP 可能不同（云 NAT/EIP），必须实测。
- 只监听 WireGuard/Headscale 私有地址，或用 TLS/mTLS 暴露在公网并配合防火墙白名单。
- 使用 SOCKS5 + 认证作为内部出口；如需要 HTTP 兼容，可增加 HTTP 监听或在网关上转换。
- 关闭不必要的 UDP、BIND、透明代理能力；拒绝云元数据、RFC1918、Kubernetes Service CIDR 和控制面地址。
- 暴露 Prometheus 指标（监听私有地址），用于延迟、失败、连接数和流量观测。

**调度层：区域 Mihomo 网关**

- 维护按国家/地区/标签划分的 `proxy-groups`，负责健康检查、故障转移、粘性会话和轮换策略。
- 保留 `Pool-SG`、`Pool-JP`、`Pool-DE` 等固定国家池，另建 `Pool-Auto` 和 `Pool-Rotate`，不要把不同语义混在一个池里。
- 使用 `listeners` 暴露按池划分的 HTTP/SOCKS5 混合入口；每个入口配置 `users`，必要时启用监听器 TLS/mTLS。
- 不使用 Kubernetes Ingress 暴露 CONNECT/SOCKS5；使用 `hostNetwork`、L4 LoadBalancer、NodePort 或私有网络。
- 网关本身不承载业务出口 IP；它只负责认证、路由和健康调度。

**客户端层：本机 Mihomo + 浏览器 Profile**

- 本机 Mihomo 只监听 `127.0.0.1`，把远端网关凭据留在本机配置中；ZeroOmega 只看到本地端口。
- 每个国家池映射到独立本地端口（如 `18081=SG`、`18082=JP`、`18083=Auto`），浏览器一键切换 Profile。
- Linux/Windows 服务器设置 `HTTP_PROXY` / `HTTPS_PROXY` / `ALL_PROXY` 指向本机端口；Windows 不依赖所有程序都支持带认证的系统代理。
- 需要透明代理时再启用本机 TUN/TProxy，且必须单独验证 DNS、IPv6 和回环流量规则。

### 2.2 两种运行模式与推荐组合

| 模式 | 数据路径 | 优点 | 缺点 | 适用 |
|---|---|---|---|---|
| 网关集中模式 | 客户端 → 网关 → 出口节点 | 客户端简单，凭据集中，策略统一 | 客户端到网关是共同路径；跨国客户端可能绕路 | 少量客户端、浏览器为主 |
| 客户端直连模式 | 客户端本机 Mihomo → 出口节点 | 客户端可直接测速并选择节点 | 凭据下发到客户端，节点暴露面大 | 可信客户端、需要精确客户端到节点选路 |
| **推荐混合模式** | 本机 Mihomo → 区域网关 → 出口节点 | 兼顾凭据边界、统一调度与客户端端到端测速 | 需要网关与客户端两侧探针 | 多国节点、浏览器 + Linux/Windows |

客户端分布在不同大洲时，部署区域网关（例如亚洲、欧洲、北美各一个），或用 GeoDNS/Tailscale 把客户端引导到最近网关。一个位于新加坡的全局网关服务美国客户端时，会出现“美国客户端 → 新加坡网关 → 美国出口节点”的绕行。

### 2.3 K3s 与网络落点

- 出口代理优先使用独立主机网络，不依赖 CNI overlay；DaemonSet 只负责调度和生命周期。若跨国 K3s 控制面经常抖动，优先评估 systemd 或静态 Pod，数据面不要被集群控制面拖死。
- 节点标签至少包含 `topology.kubernetes.io/region`、`egress.country`、`egress.provider` 和 `egress.enabled`；真实公网 IP、ASN 和实际出口 IP 不硬编码进 Git。
- 出口代理只允许网关和必要的探针来源访问；主机防火墙或云安全组是最后一道边界，Cilium NetworkPolicy 不能替代 `hostNetwork` 流量防护。
- 新增代理服务若涉及证书、Secret 或跨集群访问，按 [add-service.md](../runbooks/add-service.md)、[security.md](../reference/security.md) 和 [tailscale-network.md](../reference/tailscale-network.md) 执行。

## 3. 选型结论

> 以下版本与仓库状态在 2026-12-20 查询；生产部署应钉镜像 digest，不跟随浮动标签。

| 角色 | 首选 | 备选/说明 |
|---|---|---|
| 节点出口 | GOST v3.3.3（MIT） | 支持 HTTP/SOCKS/Relay、TLS/mTLS、认证、转发链、选择器、Prometheus 指标；适合轻量出口 |
| 网关 + 本机内核 | Mihomo v1.19.35（MIT） | 支持 `url-test`、`fallback`、`load-balance`（round-robin / consistent-hashing / sticky-sessions）、`hash-key: in-user`、监听器认证与 TLS/mTLS |
| 通用代理内核备选 | sing-box v1.14.10（GPL-3.0-or-later，含名称限制） | 多协议、TUN、跨平台好；出站组以 `selector` / `urltest` 为主，没有 Mihomo 那套内置负载均衡与粘性策略 |
| 私有网络 | WireGuard 或 Headscale v0.29.8（BSD-3）+ Tailscale 客户端 | 节点有公网入口时优先原生 WireGuard；NAT 后或需要统一身份时用 Headscale |
| 浏览器切换 | ZeroOmega（GPL-3.0 社区 MV3 分支） | 原 SwitchyOmega 已停止维护；ZeroOmega 只负责 Profile/规则切换，不负责健康检查 |
| 可观测性 | Prometheus + Grafana + Alertmanager | 复用现有观测栈；网关 API 可补充节点延迟和连接指标 |
| 可选管理台 | Rota v3.0.2（Apache-2.0） | 需要 Web UI、用户池、配额和抓取轮换时再加；其客户端入口是 HTTP 代理，不替代 Mihomo 的链路调度 |

**为什么不把 Rota 作为唯一核心**

- Rota 的定位是自托管代理轮换平台，支持 HTTP/HTTPS/SOCKS4/SOCKS5 上游、池、健康检查、按用户回退和 PostgreSQL 仪表盘；
- 但它的客户端入口是 HTTP 代理，轮换策略以 random/round-robin/least-connections/time-based 为主，不是“按客户端链路质量选节点”的完整内核；
- 对浏览器、Windows 主机和按国家粘性会话场景，Mihomo 的监听器认证、`url-test`、`load-balance` 和 `hash-key: in-user` 更贴合。

**为什么不把 Cilium Egress Gateway 当通用代理池**

- Cilium Egress Gateway 解决的是固定 egress IP / SNAT 白名单，不提供 HTTP/SOCKS5 认证、按国家路由、请求级轮换和会话粘性；
- 跨国节点位于不同公网路径时，CNI 级方案的可观测性和故障隔离成本高于应用层代理；
- 只有“特定 Pod 必须固定从某个节点 IP 出去”的需求才考虑它，且应与本方案分离。

## 4. 网络、安全与失败语义

### 4.1 入口与传输

- 节点到网关：优先 WireGuard/Headscale 私有地址；若必须走公网，使用 GOST TLS/mTLS + 防火墙白名单，禁止裸 TCP 代理。
- 客户端到网关：私有网络、TLS + 认证或 mTLS 三选一；浏览器链路优先让本机 Mihomo 终止远端连接，ZeroOmega 只指回环端口。
- 只允许必要的源地址访问代理端口；公网扫描不应发现 SOCKS5/HTTP 监听。
- 所有入口使用独立用户或客户端标识，至少能按调用方限流、审计和吊销。

### 4.2 出口安全

- 出口节点禁止访问云元数据 `169.254.169.254`、`fd00:ec2::254`、链路本地、RFC1918、Kubernetes Service CIDR 和控制面网段；默认拒绝，只放行业务需要的目标。
- 明确 DNS 归属：由出口节点解析目标域名（SOCKS5 远程 DNS 或 HTTP CONNECT），不要让客户端本地解析后泄露真实来源。
- 明确 IPv6 策略：如果节点 IPv6 出口与 IPv4 国家/ASN 不一致，禁用 AAAA 或单独建池。
- 不记录明文密码；代理认证、访问日志和指标脱敏；凭据通过 Secret 注入，不进入命令行参数、GitHistory 或浏览器扩展。
- 按用户/池做限流和并发上限，监控异常流量和出口 IP 信誉变化，避免一个业务把整批节点 IP 打黑。

### 4.3 失败语义

- 指定国家池全部不可用：返回 `502/503` 并记录原因，**不得**回退到其他国家、`DIRECT` 或网关本机出口。
- `Pool-Auto` 可以在明确允许的国家集合内回退，但必须遵守合规白名单。
- 当前粘性节点连续失败达到阈值后才迁移新连接；不强制切断已有长连接。
- 节点恢复采用 half-open 探测；不要因一次超时永久剔除，也不要把已失败节点继续放进正常轮换。

## 5. 网络测试与选路设计

### 5.1 三层测量

| 层次 | 观察者 | 测什么 | 用途 |
|---|---|---|---|
| 节点健康与身份 | 网关 / 专用探针 | 代理端口建连、认证、TLS、目标 204、实际出口 IP、ASN | 决定节点是否可进入池，发现出口漂移 |
| 网关 → 节点 | 每个网关副本 | TCP/TLS/CONNECT、TTFB、失败率、当前连接数 | 网关侧调度与故障转移 |
| 客户端 → 网关 → 节点 | 本机 Mihomo / 本机探针 | 每国家本地端口端到端 TTFB、TLS、成功率、抖动 | 按客户端真实路径切换 Profile 或池 |

注意：如果采用“客户端 → 网关 → 出口节点”，客户端到网关这一段对所有节点是共同的；客户端探针必须走“每池本地端口”做端到端测量，不能把网关到节点的 Ping 冒充客户端到节点的链路质量。若业务确实需要客户端直连出口节点，再使用本机 Mihomo 直连模式，并单独评估凭据下发风险。

### 5.2 指标与健康状态

每条探针至少记录：

- `success`、错误分类（DNS、TCP、TLS、认证、上游超时、目标 5xx）；
- `connect_ms`、`tls_ms`、`ttfb_ms`、`total_ms`；
- 最近 1 分钟 / 5 分钟窗口的成功率、p50、p95、抖动（p95-p50 或连续采样标准差）；
- 实际 `egress_ip`、国家、ASN 是否与库存一致；
- 节点当前连接数、吞吐、限流/拒绝计数。

建议健康状态机：

- `healthy`：最近窗口成功率 ≥ 98%，连续失败 < 3，p95 未超过池阈值；
- `degraded`：成功率下降或 p95 超阈值，但仍有可用请求；降低权重，不立即剔除；
- `unhealthy`：连续 3 次探针失败或健康成功率低于池阈值；从新连接调度中移除；
- `half-open`：指数退避后放少量探针，成功再恢复；
- `draining`：人工维护或滚动更新，停止新连接，保留已有连接直到超时。

不要只看一次超时；不要只看平均延迟。用滑动窗口/EWMA 避免抖动导致池反复切换。

### 5.3 选路顺序

1. **硬过滤**：国家/地区/ASN、协议能力、目标类别、合规范围、节点维护状态。
2. **健康过滤**：剔除 `unhealthy`、超过并发上限、最近失败率过高的节点。
3. **候选评分**（越低越好，示例）：

```text
cost = 0.55 * norm(p95_ttfb)
     + 0.20 * norm(jitter)
     + 0.20 * norm(fail_rate)
     + 0.05 * norm(node_load)
```

4. **选择策略**：
   - 浏览器/登录态：`consistent-hashing` + `hash-key: in-user`，或 `sticky-sessions`（Mihomo 缓存约 10 分钟）；
   - 抓取/轮换：`round-robin` 或每请求随机，单独建 `Pool-Rotate`；
   - 自动低延迟：`url-test`，设置 `tolerance` 和最小驻留时间；
   - 有序故障转移：`fallback`，只在允许的国家集合内使用。
5. **迟滞**：当前节点健康时，候选节点需明显优于当前节点（例如 >15%）才切换；新节点只影响新连接。
6. **分散负载**：在 Top-K 健康节点之间加权随机，避免所有客户端集中到单一最低延迟节点。

Mihomo 的控制 API 可用于集成探针：

- `GET /proxies/{name}/delay?url=...&timeout=...`：单节点/组延迟；
- `GET /group/{group}/delay`：整组测速；
- `PUT /proxies/{group}`：固定选择某节点（需谨慎，避免覆盖自动策略）；
- `GET /connections`：连接级观测。

### 5.4 探针策略

- 网关到节点：15–30 秒一次，加入随机抖动；连续失败后指数退避到 1–5 分钟。
- 客户端端到端：30–60 秒一次，只探测本机正在使用的国家池；失败退避到 5–10 分钟。
- 使用轻量、稳定的探针接口（优先自建 204/健康端点），不要高频请求业务页面或第三方公共站点。
- 限制并发，避免把探针变成目标站压力或触发风控；不要把 ICMP 当作唯一指标。
- 区分“节点故障”和“目标站故障”：目标 5xx/403 不应直接判节点死亡，应有独立错误分类和降权策略。

## 6. 参考配置

### 6.1 出口节点 GOST

```yaml
# /etc/gost/gost.yml
services:
  - name: exit-socks5
    addr: "10.88.1.11:18080"       # 绑定 WireGuard 私有地址；如必须公网暴露，改用 TLS/mTLS + 防火墙
    handler:
      type: socks5
      auth:
        username: exit-client
        password: REPLACE_ME        # 由 Secret/模板注入
      metadata:
        udp: true
        notls: true                 # 外层已有 WireGuard/TLS，关闭 GOST 内层协商加密
    listener:
      type: tcp

metrics:
  addr: "10.88.1.11:19000"
  path: /metrics
```

公网直连时，把 `listener.type` 改为 `tls`，配置 `certFile/keyFile/caFile`，开启 mTLS；Mihomo 侧对应设置 `tls: true`、`sni` 和客户端证书。

### 6.2 出口 DaemonSet 片段

```yaml
apiVersion: apps/v1
kind: DaemonSet
metadata:
  name: gost-egress
  namespace: proxy-pool
spec:
  selector:
    matchLabels:
      app: gost-egress
  template:
    metadata:
      labels:
        app: gost-egress
    spec:
      hostNetwork: true
      dnsPolicy: ClusterFirstWithHostNet
      nodeSelector:
        egress.example.com/enabled: "true"
      tolerations:
        - operator: Exists
      containers:
        - name: gost
          image: gogost/gost:3.3.3
          args: ["-C", "/etc/gost/gost.yml"]
          securityContext:
            runAsNonRoot: true
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
          volumeMounts:
            - name: config
              mountPath: /etc/gost
              readOnly: true
      volumes:
        - name: config
          configMap:
            name: gost-egress
```

### 6.3 区域 Mihomo 网关

```yaml
allow-lan: true
bind-address: "*"
mode: rule
log-level: info
external-controller: 127.0.0.1:9090
secret: REPLACE_ME

proxies:
  - name: sg-01
    type: socks5
    server: 10.88.1.11
    port: 18080
    username: exit-client
    password: REPLACE_ME
    # 公网直连时再加：
    # tls: true
    # sni: sg-01.exit.example.com
    # skip-cert-verify: false

  - name: jp-01
    type: socks5
    server: 10.88.2.11
    port: 18080
    username: exit-client
    password: REPLACE_ME

  - name: de-01
    type: socks5
    server: 10.88.3.11
    port: 18080
    username: exit-client
    password: REPLACE_ME

proxy-groups:
  - name: Pool-SG
    type: load-balance
    strategy: consistent-hashing
    hash-key: in-user
    url: https://probe.example.com/204
    interval: 30
    timeout: 3000
    max-failed-times: 3
    expected-status: 204
    proxies: [sg-01]

  - name: Pool-JP
    type: load-balance
    strategy: consistent-hashing
    hash-key: in-user
    url: https://probe.example.com/204
    interval: 30
    timeout: 3000
    max-failed-times: 3
    expected-status: 204
    proxies: [jp-01]

  - name: Pool-DE
    type: load-balance
    strategy: consistent-hashing
    hash-key: in-user
    url: https://probe.example.com/204
    interval: 30
    timeout: 3000
    max-failed-times: 3
    expected-status: 204
    proxies: [de-01]

  - name: Pool-Rotate
    type: load-balance
    strategy: round-robin
    url: https://probe.example.com/204
    interval: 30
    timeout: 3000
    max-failed-times: 3
    expected-status: 204
    proxies: [sg-01, jp-01, de-01]

  - name: Pool-Auto
    type: url-test
    url: https://probe.example.com/204
    interval: 60
    tolerance: 50
    timeout: 3000
    max-failed-times: 3
    expected-status: 204
    proxies: [Pool-SG, Pool-JP, Pool-DE]

listeners:
  - name: http-sg
    type: mixed
    port: 18081
    listen: "0.0.0.0"
    proxy: Pool-SG
    users:
      - username: svc-sg
        password: REPLACE_ME
    # 公网暴露时再启用 TLS/mTLS：
    # certificate: ...
    # private-key: ...
    # client-auth-type: require-and-verify
    # client-auth-cert: ...

  - name: http-jp
    type: mixed
    port: 18082
    listen: "0.0.0.0"
    proxy: Pool-JP
    users:
      - username: svc-jp
        password: REPLACE_ME

  - name: http-auto
    type: mixed
    port: 18083
    listen: "0.0.0.0"
    proxy: Pool-Auto
    users:
      - username: svc-auto
        password: REPLACE_ME

  - name: http-rotate
    type: mixed
    port: 18084
    listen: "0.0.0.0"
    proxy: Pool-Rotate
    users:
      - username: svc-rotate
        password: REPLACE_ME

rules:
  - MATCH,Pool-Auto
```

说明：`consistent-hashing + hash-key: in-user` 让同一认证用户在节点健康时保持出口稳定；如果需要短时粘性且允许超时后切换，可改用 `sticky-sessions`。每个客户端尽量使用独立用户名，否则 `in-user` 无法区分客户端。

### 6.4 本机客户端与 ZeroOmega

本机 Mihomo 只监听回环地址，代理到区域网关：

```yaml
listeners:
  - name: local-sg
    type: mixed
    port: 18081
    listen: 127.0.0.1
    proxy: Pool-SG

  - name: local-auto
    type: mixed
    port: 18083
    listen: 127.0.0.1
    proxy: Pool-Auto
```

ZeroOmega 只配置本地端口：

- `Profile-SG` → `127.0.0.1:18081`
- `Profile-JP` → `127.0.0.1:18082`
- `Profile-Auto` → `127.0.0.1:18083`
- `Profile-Direct` → 直连
- `AutoSwitch`：本地/内网域名走 Direct，其他流量走 Auto 或指定国家 Profile

Linux 服务器可直接让应用走本机端口：

```bash
export HTTP_PROXY="http://127.0.0.1:18083"
export HTTPS_PROXY="http://127.0.0.1:18083"
export ALL_PROXY="socks5h://127.0.0.1:18083"
export NO_PROXY="localhost,127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
```

Windows 上建议把 Mihomo 作为本机服务运行，由应用/浏览器指向 `127.0.0.1:端口`；不要假设所有程序都完整支持带认证的系统代理。

### 6.5 本机端到端探针

本机监听只绑定回环地址且由本机 Mihomo 负责远端认证时，脚本可以不带密码：

```bash
for port in 18081 18082 18083; do
  curl -sS --max-time 4 -o /dev/null \
    -w "port=${port} code=%{http_code} connect=%{time_connect} tls=%{time_appconnect} ttfb=%{time_starttransfer}\n" \
    -x "http://127.0.0.1:${port}" \
    "https://probe.example.com/204"
done
```

探针结果应写入本地状态或导出到观测系统；如果由脚本动态切换 Mihomo 节点，优先通过 `external-controller` 的受保护本机 API，不要修改正在运行的配置文件。

## 7. 分阶段实施

| 阶段 | 内容 | 完成判据 |
|---|---|---|
| P0 设计评审 | 回答 §1.3 待确认前提；确定网关部署位置、私有网络方案、客户端范围和 Rota 是否需要 | 形成决议；影响长期架构的取舍写 ADR |
| P1 最小闭环 | 2–3 个出口节点 + 1 个网关 + 1 台 Linux/Windows 客户端 + ZeroOmega；私有网络、认证、按国家池、出口 IP 实测 | 每个池能返回预期国家出口；指定国家池空时 fail-closed；无公开未认证代理端口 |
| P2 质量选路 | 网关探针、本机端到端探针、健康状态机、粘性池与轮换池分离、阈值和迟滞 | 人为关闭节点后新连接切换符合预期；错误分类可区分节点/目标站；p95、失败率、抖动告警可用 |
| P3 稳定性与 HA | 区域网关、双副本或主备、私有网络故障演练、24 小时 soak、限流和配额 | 单个网关或节点故障不影响可用池；已有长连接行为符合预期；无健康检查误杀 |
| P4 可选管理面 | 如确有需求再引入 Rota；接入用户/池/配额/导出 API；与 Mihomo 唯一配置源划清边界 | 管理面故障不影响数据面；不出现两套互相漂移的池配置 |

## 8. 验收清单

- [ ] 从 SG/JP/DE 池请求回显接口，返回的实际出口 IP、国家、ASN 与节点库存一致。
- [ ] 关闭某个出口节点后，新连接在阈值时间内切换到同池健康节点；指定国家池全灭时返回明确错误，不直连、不跨国家。
- [ ] 同一用户在节点健康期间保持同一出口 IP；长时间连接不被探针误断。
- [ ] 轮换池按预期轮换，登录态/浏览器池不误用轮换池。
- [ ] 网关无认证访问返回 `407/403`；公网扫描看不到出口代理监听；元数据、RFC1918、Service CIDR 访问被拒绝。
- [ ] 私有网络断开、TLS 证书错误、目标站 5xx、代理认证失败能被区分为不同错误，不误杀健康节点。
- [ ] DNS 不泄露；IPv6 出口策略与池标签一致；浏览器 WebRTC/DNS 泄露测试通过。
- [ ] 网关和出口节点的 CPU、内存、连接数、p95 和错误率有指标和告警。
- [ ] 通过 24 小时稳定性、限流和并发测试；记录节点容量与单网关瓶颈。
- [ ] 所有配置和 Secret 来源清晰：GitOps 管声明，Secret 管凭据，浏览器插件不含远端密码。

## 9. 后续讨论需拍板的问题

| 问题 | 选项 | 建议 |
|---|---|---|
| 采用哪种数据路径 | 网关集中 / 客户端直连 / 混合 | 先混合：本机 Mihomo → 区域网关，客户端只做池级端到端测速 |
| 私有网络用什么 | 现有 Tailscale/Headscale / 新建 WireGuard / TLS+mTLS | 节点有公网入口优先 WireGuard；NAT 后或需统一身份用 Headscale |
| 网关放几个 | 单点 MVP / 每区域一个 / 双副本 | MVP 单点 + 告警；跨洲客户端出现后再按区域铺网关 |
| 粘性策略 | `consistent-hashing` / `sticky-sessions` | 登录态优先 `in-user + consistent-hashing`；短任务可用 10 分钟粘性 |
| 是否需要 UDP | 不需要 / 独立 UDP 池 | 先只做 TCP/HTTP/SOCKS5；UDP 需求出现后单独建池并测丢包 |
| 探测目标 | 公共服务 / 自建探针 | 优先自建轻量 204/echo 端点；避免高频打业务站 |
| Rota 是否进入 | 否 / 仅管理台 / 作为 HTTP 前端 | 除非需要 Web UI、配额和抓取轮换，否则先不加 |
| 跨国回退 | 禁止 / 仅 Auto 池允许 | 指定国家严格禁止；Auto 池写在明确白名单内 |

## 10. 参考来源（2026-12-20 核对）

- [Mihomo Proxy Groups](https://wiki.metacubex.one/en/config/proxy-groups/)
- [Mihomo Load-Balance](https://wiki.metacubex.one/en/config/proxy-groups/load-balance/)
- [Mihomo Proxy Providers](https://wiki.metacubex.one/en/config/proxy-providers/)
- [Mihomo Listeners](https://wiki.metacubex.one/en/config/inbound/listeners/)
- [Mihomo API](https://wiki.metacubex.one/en/api/)
- [GOST v3 文档](https://gost.run/)
- [GOST 认证](https://github.com/go-gost/docs/blob/master/en/docs/concepts/auth.md)
- [GOST SOCKS5 / TLS](https://github.com/go-gost/docs/blob/master/en/docs/tutorials/protocols/socks.md)
- [Rota README](https://github.com/alpkeskin/rota)
- [sing-box 文档](https://sing-box.sagernet.org/)
- [ZeroOmega](https://github.com/sn-o-w/ZeroOmega)
- [Headscale](https://github.com/juanfont/headscale)
