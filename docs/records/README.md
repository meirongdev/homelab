# Records

> 故障复盘、事故报告、排障记录。按日期倒序；按**域**列可快速检索同类事故（`网络` / `安全` / `存储` / `LLM` / `GitOps` / `可观测` / `硬件` / `应用`）。

| 日期 | 域 | 记录 | 内容 |
|---|---|---|---|
| 2026-12-12 | 硬件 | [pve-usb-nic-tx-eproto](2026-12-12-pve-usb-nic-tx-eproto.md) | pve 的 USB 上行网卡持续 `Tx status -71` 14 分钟不掉线也不重新枚举，人工重启恢复；加 r8152 看门狗 USB 复位 |
| 2026-12-07 | 硬件 | [pve-usb-uplink-late-enumeration](2026-12-07-pve-usb-uplink-late-enumeration.md) | pve 换硅脂后开机 USB 网卡晚到 ~90s，ifupdown2 错过配 bridge-ports 失联 20 分钟；加单元网卡出现即挂回 vmbr0 |
| 2026-12-04 | 网络 | [oracle-firewalld-boot-ordering-cycle](2026-12-04-oracle-firewalld-boot-ordering-cycle.md) | oracle firewalld 与 cloud-init 开机依赖环被 systemd 删停 10 天；☠️ `verify-node` 假绿；已停 cloud-init 并补检查 |
| 2026-12-02 | 安全 | [vault-dynamic-creds-revoked-by-token-ttl](2026-12-02-vault-dynamic-creds-revoked-by-token-ttl.md) | 切动态凭据后应用 10–25 分钟掉线：租约挂在登录 token 上而 `token_ttl=600`。☠️ 验收全做在 10 分钟内导致假绿 |
| 2026-11-24 | 安全 | [oracle-kernel-7-falco-to-tetragon](2026-11-24-oracle-kernel-7-falco-to-tetragon.md) | 换 7.0 内核后 Falco 加载 BPF memcg OOM（520Mi）；迁 Tetragon 时多源 App 渲染出半截配置致 redaction 写空 6 分钟 |
| 2026-11-20 | GitOps | [k3s-1-36-upgrade](2026-11-20-k3s-1-36-upgrade.md) | 升 1.36.6 挖出六坑：回滚 glob 空操作 · 重启 k3s 写回 `panic_on_oops=1` · Kyverno 停跑 legacy · `ssh` 吞脚本 · Cilium xDS 变 split |
| 2026-10-26 | 安全 | [litellm-keys-in-public-repo](2026-10-26-litellm-keys-in-public-repo.md) | 两把 LiteLLM 虚拟 key 明文推公仓 7h40m（零调用，已吊销重写历史）。☠️ 两道 gitleaks 默认规则不认 `sk-`+22 位，钩子未启 |
| 2026-10-24 | 安全 | [intrusion-sweep-argv-secrets-in-loki](2026-10-24-intrusion-sweep-argv-secrets-in-loki.md) | 双集群排查未见入侵；Tetragon 将 4 处 argv 密钥送进 Loki，两轮移出命令行 + redactionFilters 兜底；清 3 个手工遗留 |
| 2026-10-01 | 网络 | [oracle-firewalld-flushes-cilium-iptables](2026-10-01-oracle-firewalld-flushes-cilium-iptables.md) | needrestart 重启 firewalld 清空 iptables 致 Cilium masquerade 丢失，出站断 30min。☠️ 08-01「OCI DNS 故障」同根因 |
| 2026-09-30 | 可观测 | [uptime-kuma-telegram-happy-eyeballs](2026-09-30-uptime-kuma-telegram-happy-eyeballs.md) | oracle Kuma 9 月丢 61/118 条 Telegram（含死人开关），监控全绿。Node ≥20 Happy Eyeballs 250ms 竞态；关 autoselection 修复 |
| 2026-09-29 | LLM | [omlx-07-no-api-key-crashloop](2026-09-29-omlx-07-no-api-key-crashloop.md) | OMLX 0.7 无 API key 拒听非回环，M2 重启后崩循环 34h；修法 key + `allow_unauthenticated_inference`；☠️ `TargetDown` 别当抖动 |
| 2026-09-26 | GitOps | [render-check-red-on-main](2026-09-26-render-check-red-on-main.md) | 渲染检查在 main 红 18 天：去 `skipCrds` 后 CRD 裸 `=` 被 PyYAML 1.1 解析失败；修法 `RenderedLoader`，本地复现需空 helm 环境 |
| 2026-09-19 | LLM | [litellm-fallbacks-never-active](2026-09-19-litellm-fallbacks-never-active.md) | 网关兜底七周未生效：`fallbacks` 错写在 `litellm_params` 非 `router_settings`。判据看 `run_async_fallback`；白名单不挡兜底 |
| 2026-09-12 | 安全 | [falco-syscall-drops-apt-upgrade](2026-09-12-falco-syscall-drops-apt-upgrade.md) | Falco 一分钟丢 402,586 个 syscall（零 CPU throttle）：`unattended-upgrades` 灌满 8MB 共用环形缓冲区；已改 32MB |
| 2026-09-08 | LLM | [codex-subagent-agent-message-400](2026-09-08-codex-subagent-agent-message-400.md) | codex 派 subagent 400：v2 私有 item `agent_message` 不在上游 union 内；网关 hook 降级 4 种 type（v2 payload 仍空） |
| 2026-09-04 | LLM | [jobs-sg-enrich-runaway-reasoning](2026-09-04-jobs-sg-enrich-runaway-reasoning.md) | enrich 超时 1.2%→7.8%：非 DGX 慢，是长岗位思考跑飞；`chat_template_kwargs` 预算键静默无效，顶层 `reasoning_effort: medium` 封顶 |
| 2026-09-01 | 硬件 | [oracle-apparmor-af-unix-panic](2026-09-01-oracle-apparmor-af-unix-panic.md) | oracle 三个月「硬重置」实为内核 AppArmor 空指针（`panic_on_oops=1` 致无日志），触发方是 uptime-kuma 容器 nscd，关闭后归零 |
| 2026-08-31 | 安全 | [trivy-stale-replicaset-reports](2026-08-31-trivy-stale-replicaset-reports.md) | `TrivyExposedSecretFound` 烧 25h/42 条假警报：报告挂在 `replicas=0` 旧 ReplicaSet 上，24h TTL 只重扫有副本者，永不自愈 |
| 2026-08-30 | 可观测 | [memory-alert-page-cache-false-alarm](2026-08-30-memory-alert-page-cache-false-alarm.md) | `ContainerMemoryNearLimit` 报 99.45% 但 RSS 仅 26.4%（峰值 87% 是页缓存），读数由节点页缓存冷热决定，不触发 OOM |
| 2026-08-26 | 网络 | [cloudflared-zombie-connections-530](2026-08-26-cloudflared-zombie-connections-530.md) | homelab 隧道公网 530 持续 15 分钟，`ha_connections` 恒为 4（僵尸连接），仅靠 oracle 跨集群黑盒探测捕获 |
| 2026-08-24 | 应用 | [jobs-sg-tech-alias-false-positives](2026-08-24-jobs-sg-tech-alias-false-positives.md) | 规则别名撞普通英文词（`express` 精度 25%）；☠️ 删别名对旧库空操作（`Seed()` 只 upsert），靠词义门 + `retech` 重算 |
| 2026-08-22 | LLM | [podcast-tts-unload-pending](2026-08-22-podcast-tts-unload-pending.md) | 播客整集败于 Mac 换模型 `is busy`（重试仅等 15s）；实测 5 路并发比串行快一倍，病因是等待耐心而非并发 |
| 2026-08-19 | 可观测 | [opencost-bingen-replay-crashloop](2026-08-19-opencost-bingen-replay-crashloop.md) | collector WAL 积 5.5GB，启动重放 3m43s > 探针预算 160s 致节点重启后永久崩循环；`retention` 即重放窗口 |
| 2026-08-18 | 应用 | [multica-frontend-idle-rightsizing-oom](2026-08-18-multica-frontend-idle-rightsizing-oom.md) | 按空载实测把 frontend 收至 512Mi 致 OOM 崩循环（sharp 单任务 +68Mi）；CPU 500m 节流 66% 首页 4.5s 但全程 200 无告警 |
| 2026-08-18 | 存储 | [calibre-dedup-stale-paths](2026-08-18-calibre-dedup-stale-paths.md) | 过期 `books.path` 被当空壳误删 20 本（已从快照全数恢复）；`cat` WAL 库是假备份；重写归一化去重脚本 |
| 2026-08-14 | 可观测 | [oracle-reboot-loop-and-blind-dead-mans-switch](2026-08-14-oracle-reboot-loop-and-blind-dead-mans-switch.md) | oracle 6 天硬重启 6 次且死人开关静默失明（缺模式非缺信号）；补 `NodeRebootLoop` + `DeadMansSwitchReceiverDown` |
| 2026-08-13 | 网络 | [iprule-guard-render-bug](2026-08-13-iprule-guard-render-bug.md) | Jinja `join('\n')` 渲染出字面 `\n` 致 ip rule 收敛器断言塌行；修渲染 + 规则清单统一 + 对账指标 |
| 2026-08-13 | 网络 | [k3s-worker-join-106](2026-08-13-k3s-worker-join-106.md) | 106 入编 worker 四坑：`tailscale up` 致命窗口 · 5250 被占 · `disable-kube-proxy` 仅 server · k8s-node 缺 ip rule |
| 2026-08-13 | 网络 | [oracle-musl-dns-servfail](2026-08-13-oracle-musl-dns-servfail.md) | DNS 上游让 OCI 私有域 SERVFAIL → musl 放弃整轮 search，Alpine 外网解析变抽签（glibc 免疫） |
| 2026-08-13 | 网络 | [macos-local-network-tcc](2026-08-13-macos-local-network-tcc.md) | 本机 terraform/kubectl 连 LAN 报 "no route to host" → macOS 本地网络隐私授权，与真路由故障同形 |
| 2026-08-12 | 网络 | [tailscale-iprule-guard-drift](2026-08-12-tailscale-iprule-guard-drift.md) | networkd 清扫外来 ip rule 抹掉 fwmark 防护，homepage 断连 33h 无告警；修成两道防线 + 5 条告警 |
| 2026-08-12 | 可观测 | [slo-nan-poisoning](2026-08-12-slo-nan-poisoning.md) | SLI `0/0` 产出 NaN 写入 TSDB 传染 30d 序列 → 5 个错误预算面板全 N/A 而告警链全绿 |
| 2026-08-11 | 网络 | [gateway-api-crd-stall](2026-08-11-gateway-api-crd-stall.md) | Cilium 1.20 漏配 Gateway API CRD → 控制器静默未初始化 30h；旧路由照常 200，仅新增路由 503 |
| 2026-08-10 | 安全 | [zitadel-ns-without-psa-labels](2026-08-10-zitadel-ns-without-psa-labels.md) | `zitadel` ns 缺 PSA 标签静默吃默认 `privileged` 月余；收到 restricted 并加 CI H5（☠️ 先补 securityContext 再翻 enforce） |
| 2026-08-09 | 应用 | [jobs-sg-reconcile-never-succeeded](2026-08-09-jobs-sg-reconcile-never-succeeded.md) | 全量 reconcile 从未成功、2770 条过期岗位未关；峰值 total 与逐页累加口径不匹配，闸门改覆盖率 ≥80% |
| 2026-08-09 | 网络 | [cilium-identity-fwmark-collision](2026-08-09-cilium-identity-fwmark-collision.md) | 单 pod 访问 `100.64/10` 超时：Cilium identity 撞 Tailscale fwmark（1/256 中签）；修法 ip rule 5200 钉死 table 52 |
| 2026-08-06 | GitOps | [priorityclass-missing-pods-rejected](2026-08-06-priorityclass-missing-pods-rejected.md) | homelab 缺 `meirong-bulk` 致滚动时新 pod 被拒 25 分钟、ArgoCD 全程 Synced；两份 priorityclasses.yaml 须逐字段同步 |
| 2026-08-05 | 应用 | [jobs-sg-daily-partial](2026-08-05-jobs-sg-daily-partial.md) | `/daily` 连续 partial：`newPostingDate` 纯日期按 RFC3339 解析致增量早停成死代码；fixture 与实现错得一致 CI 全绿 |
| 2026-08-05 | 网络 | [clustermesh-up-but-stuck](2026-08-05-clustermesh-up-but-stuck.md) | ClusterMesh 双向断开零告警：apiserver 卡死不自愈，配置未丢；以 helm release 历史定根因并补 kvstoremesh 告警 |
| 2026-08-03 | GitOps | [namespace-prune-cascade](2026-08-03-namespace-prune-cascade.md) | Namespace 内嵌清单被 prune 级联删光同 ns 数据（`Prune=false` 拦不住）；已从 restic 恢复，催生 CI H1 |
| 2026-08-03 | 应用 | [jobs-sg-launch-defects](2026-08-03-jobs-sg-launch-defects.md) | 上线当天七缺陷：scratch 无 zoneinfo panic、字段建模错、超时 60s<66.5s、ESO 空路径、只读 WAL、`/tmp` 不可写 |
| 2026-08-03 | 安全 | [trivy-scan-queue-stall](2026-08-03-trivy-scan-queue-stall.md) | oracle 首扫停在 7/46 零报错：Complete Job 在 TTL 内占并发槽（吞吐 = limit ÷ TTL）；两集群 scanJobTTL 1h→5m |
| 2026-08-02 | 可观测 | [oracle-otel-config-not-reloaded](2026-08-02-oracle-otel-config-not-reloaded.md) | oracle otel-collector 改 ConfigMap 后 DaemonSet 不滚动，日志仍发旧地址、ArgoCD Synced；改 `configMapGenerator` 根治 |
| 2026-08-01 | 网络 | [oracle-k3s-dns-outage](2026-08-01-oracle-k3s-dns-outage.md) | cloudflared 崩溃致公网不可达 ~20min。⚠️ 原定性「OCI DNS 上游故障」有误，真因见 2026-10-01 firewalld |
| 2026-07-12 | 硬件 | [pve-screen-backlight-always-on](2026-07-12-pve-screen-backlight-always-on.md) | pve 屏幕常亮：`setterm --powersave` 缺 `StandardInput` 静默失败 |
| 2026-07-04 | 存储 | [grafana-prometheus-nfs-crashloop](2026-07-04-grafana-prometheus-nfs-crashloop.md) | Grafana sqlite 撞 NFS NLM 锁崩 8 天、Prometheus WAL 挂死 NFS；全迁 `local-path`，sqlite/PG 禁上 NFS |
| 2026-06-07 | 网络 | [zitadel-console-grpc-404](2026-06-07-zitadel-console-grpc-404.md) | ZITADEL Console v1 gRPC 经 Cilium Gateway 404 → 开 `enableAppProtocol` 走 h2c |
| 2026-03-15 | 网络 | [cilium-hubble-tls-issue](2026-03-15-cilium-hubble-tls-issue.md) | Hubble Relay TLS 证书域名不匹配排查（残留 Helm 值与旧 Secret） |
| 2026-03-09 | 网络 | [oracle-k3s-outage-report](2026-03-09-oracle-k3s-outage-report.md) | oracle-k3s 宕机致多公网站点 530 复盘 |

## 约定

新增复盘：`YYYY-MM-DD-<topic>.md`，文首标明日历日期 / 影响 / 根因（R3），并更新上表（选准域标签、单行 ≤ 300 字符）。
