# Homelab Changelog

> Last updated: 2027-01-01
> 已经做完的事，一条一行，按阶段/时间倒着找。**这里只回答「做过什么」**——
> 还剩什么没做看 [ROADMAP.md](ROADMAP.md)，现在是什么样看 [reference/](reference/README.md)。
> 2026-09-02 从 ROADMAP 拆出：那份文件长到 23.8KB，9 条开放项被 65 条历史淹没，
> 而 R1 说 ROADMAP 只收开放项、不收实施细节。
>
> 展开细节看链接：复盘在 `records/`，取舍在 `decisions/`，现状在 `reference/`，
> 当时的执行过程在 `plans/`。


### Phase 1：基础设施 ✅

Proxmox Terraform 预配 · Ansible 装 K3s · Helm 应用部署 · LGTM 可观测栈 ·
OTel Collector 替换 Promtail · Loki 面板 4 张（GitOps）· log-exporter sidecar 模式 ·
Oracle Cloud Free Tier K3s · 双集群 OTLP traces → Tempo

### Phase 2：密钥与 GitOps ✅

Vault 部署/初始化/解封 · ESO + `vault-backend` ClusterSecretStore · 全部应用密钥迁入 Vault ·
ArgoCD（auto-sync + selfHeal）· ArgoCD Image Updater（已于 2026-08-03 退役）

### Phase 3：多云与边缘安全 ✅

Tailscale 跨集群 Pod CIDR 路由 · 身份简化（保留 ZITADEL，移除共享入口层 SSO）·
信息管道 Miniflux → Redpanda Connect → KaraKeep（已于 2026-08-14 退役）·
Cloudflare Zone 级 WAF · Uptime Kuma · 双集群从 Flannel 迁 Cilium

### Phase 4：可靠性与备份 ✅

| 时间 | 项目 |
|------|------|
| 2026-03-08 | homelab Ubuntu 24.04 重建（K3s v1.34.5+k3s1 + Cilium 1.19.1）+ Cilium Gateway 恢复 |
| 2026-03-08 | Cilium ClusterMesh 双集群 connected + failover 验证 |
| 2026-03-19 | Loki compactor + retention 168h |
| 2026-06-04 | oracle-k3s 纳入 GitOps（hub-and-spoke，经 Tailscale） |
| 2026-07-05 | Kopia 整体移除（server + CronJob + PVC + Vault secret） |
| 2026-07-06 | **restic 备份上线**：双集群 CronJob 逻辑 dump → 106 ZFS 加密仓库；恢复演练同日通过 ([storage.md](reference/storage.md)) |
| 2026-07-06 | zpool/SMART 告警上线（`storage-alerts.yaml` 5 条） |
| 2026-07-11 | **存储本地化完成**：106 宕机 3 天后，剩余 PVC + 书库 24G 全迁 `local-path`，nfs-client 卸载 ([storage.md](reference/storage.md)) |
| 2026-07-18 | Alertmanager → 原生 `telegramConfigs`，gotify-bridge 下线 ([决策](decisions/alerting-telegram-migration.md)) |
| 2026-07-19 | **dead-man's switch 打通**：Watchdog → webhook → Uptime Kuma push → Telegram ([dead-mans-switch.md](reference/dead-mans-switch.md)) |
| 2026-07 | **Gotify 彻底退役**：三个消费者处理完后本体 + 路由 + DNS + SLO + backup 条目全删 ([决策](decisions/alerting-telegram-migration.md)) |

### Phase 5：生产加固 ✅

| 时间 | 项目 |
|------|------|
| 2026-06 | **集群内部安全加固**：PSA + Kyverno(Audit) + Trivy + kube-bench + 节点 CIS ([security.md](reference/security.md)) |
| 2026-06 | **运行时检测**：Tetragon(homelab) + Falco(oracle) ([security.md](reference/security.md)) |
| 2026-06-15 | Grafana 面板整改：按 folder 分组、多集群选择器、稳定 datasource uid ([约定](reference/observability-alerting-slo.md)) |
| 2026-07-06 | **服务重定位脱离 homelab 故障域**：Gotify + ZITADEL → oracle-k3s ([identity.md](reference/identity.md)) |
| 2026-07-18 | **ZITADEL DB → CloudNativePG**：PG 15.4 → CNPG 1.30.0 + PG 17.6，停机 ~4.5 分钟 ([identity.md](reference/identity.md)) |
| 2026-07-19/20 | **external-dns 双集群全量** + 隧道改 `*.meirong.dev` 通配 → **新增子域名从此只写一个 HTTPRoute** ([决策](decisions/external-dns-adoption.md)) |
| 2026-07-30 | OpenCost 双集群成本归因 + KRR 周报右尺寸 ([现状](reference/cost-and-rightsizing.md) · [决策](decisions/opencost-krr-data-sources.md)) |
| 2026-07-31 | **manual-helm → ArgoCD 采纳**：`kube-prometheus-stack` + `external-dns` ×2；chart 版本唯一真源改为 Application 的 `targetRevision` ([决策](decisions/manual-helm-to-argocd-adoption.md)) |
| 2026-07-31 | **OTel 2026 对齐**：homelab collector 首次落地（此前根本没部署，容器日志从未进 Loki）([决策](decisions/otel-2026-alignment.md)) |
| 2026-07-31 | `manifests/` 目录化（一目录一 App）+ `gateway.yaml` 按路由拆 5 文件 ([决策](decisions/manifests-directory-per-app.md)) |
| 2026-08-02 | **负载迁 oracle-k3s**：Loki+Tempo + ArgoCD 控制面（打破「homelab 死了 ArgoCD 也死了」的鸡生蛋）；途中修掉 tempo 跑在 emptyDir、oracle otel-collector 改 ConfigMap 不重启两个静默 bug ([runbook](runbooks/argocd-control-plane-on-oracle.md)) |
| 2026-08-02 | **OOM 盲区闭环**（起因：ArgoCD controller 静默 OOMKilled 无告警）：抬 limit + 新增 `ContainerOOMKilled` + `metal-nodes-resources` 组补齐 pve/106/DGX ([告警](reference/observability-alerting-slo.md) · [QoS](reference/k8s-qos-resource-management.md)) |
| 2026-08-03 | **calibre 迁 oracle-k3s**：书库 23G，homelab 磁盘 65%→32%。⚠️ 退役步骤触发级联删除事故，已从 restic 完整恢复并把 4 处内嵌 Namespace 拆成专职文件 ([复盘](records/2026-08-03-namespace-prune-cascade.md)) |
| 2026-08-03 | **PSA `backup` ns 定级闭环**：双集群均 `enforce: privileged`（走特权/豁免路径），从开放项移除（原 #7） |
| 2026-08-03 | **DGX vLLM metrics 探明**（供 #5 入编用）：DGX1 `:8000/metrics` live，DGX2 引擎未起；实测端口与 `vllm.env` 声明不符（详见开放项 #5） |
| 2026-08-06 | **共享 PostgreSQL 平台**：手搓 `rss-postgres` → CNPG `apps-pg`（PG17），逐表对账。刻意不并入 `zitadel-pg`（SSO 库带 `critical`，合库=让 RSS 抢同一个 limit）([决策](decisions/shared-postgres-platform.md)) |
| 2026-08-06 | **PriorityClass 去个人前缀**：`meirong-*` → `critical`/`high`/`bulk`，33 处引用，三步走（PriorityClass 与工作负载分属不同 App，同步无先后保证）([QoS](reference/k8s-qos-resource-management.md)) |
| 2026-08-08 | **jobs-sg 缺陷收口**：修掉 `JobsSgReconcileStale`/`JobsSgIngestStale` 结构性哑火、`work_mode` 拿排班冒充办公地点、写事务撞锁重跑 ([jobs-sg.md](reference/jobs-sg.md)) |
| 2026-08-08 | **旧 LLM 网关注册退役**：整个 ArgoCD App（网关 + oauth2-proxy + dgx-proxy）删除，由 LiteLLM 接替 ([决策](decisions/litellm-llm-gateway.md)) |
| 2026-08-09 | **探针误杀修复 ×2**：Uptime Kuma（4 天 11 次重启）与 ZITADEL login（27 次）补 `startupProbe` |
| 2026-08-09 | **readlist v0.5.0**：修掉 C/F 两个「静默为 0」结构性缺陷；补 2 条判别力告警（7→9 条） |
| 2026-08-09 | **Cilium identity-mark 撞 Tailscale fwmark**：位段冲突（单 pod 到 `100.64/10` 全超时的 1/256 抽签）([tailscale-network.md](reference/tailscale-network.md)) |
| 2026-08-09 | **oracle journald 持久化**：非正常重启的现场不再每次蒸发 |
| 2026-08-09 | **告警盲区闭环**：DGX 内存告警改 PSI+OOM、补 `NodeRebooted`；dead-man's switch 投递失败不再冒充「告警链路坏了」 |
| 2026-08-10 | **PSA 收口**：`zitadel` ns 从无标签推到 restricted（先补 `securityContext` 再翻 enforce，顺序反了会挡住 Job）+ 清单外 ns 全补齐 + `just psa-check` 漂移哨兵 + CI 规则 H5 ([security.md §5.1](reference/security.md) · [H5](reference/manifest-safety-checks.md)) |
| 2026-08-10 | **KRR 首轮完整分诊**：BestEffort pod oracle 15→5 / homelab 9→1，oracle CPU requests 83%→71%。真正的收获是照出**三处「配置在 git 里却从未生效」**（Helm 静默忽略写错层级的键）([runbook](runbooks/krr-report-triage.md)) |
| 2026-08-10 | **QoS 与 Pod Priority 两条实测推论**：BestEffort 会让 `priorityClassName` 整行失效；带 `system-*-critical` 的 Pod 即使 BestEffort 也排最后 ([QoS](reference/k8s-qos-resource-management.md)) |
| 2026-08-10 | **OOM 告警补齐事前一环**：新增 `ContainerMemoryNearLimit` + `ContainerOOMKilledCadvisor`。⚠️ 同时记录覆盖口径：oracle 侧部分 `container_*` 不进中枢 Prometheus，空结果与「值为 0」外观一致，当天据此误判过一次 ([QoS](reference/k8s-qos-resource-management.md)) |
| 2026-08-10 | **Cilium 双集群 1.19.1→1.20.0**（计划外）：oracle 的 `deploy-cilium` 缺 `--version`，例行部署随 `helm repo update` 静默升版；连带发现 `--reset-values` 会冲掉 clustermesh 的跨集群 CA 信任，唯一真判据是 `cilium status` 的 `retrieved=false` ([tailscale-network.md](reference/tailscale-network.md)) |
| 2026-08-10 | **homelab PriorityClass 分档补齐**（原 #9）：15/36 → 27/36。kyverno 敢归 `bulk` 的判据是实测 webhook `failurePolicy` 为 Ignore = 真 fail-open；sloth 是「设不了」那一类 ([QoS](reference/k8s-qos-resource-management.md)) |
| 2026-08-10 | **CPU limit 的反向陷阱**：node-exporter 配 `200m` 后节流 31%（1m 峰值仅 3m，采集型是亚秒突发，CFS 掐得住而 1m rate 看不见），已撤回；kube-state-metrics 同 limit 实测 0% 故保留。**必须逐个实测** ([runbook](runbooks/krr-report-triage.md)) |
| 2026-08-12 | **oracle DNS 上游冗余真正生效**（原 #8）：此前的 `FallbackDNS=` 是无效修复（不进 `resolv.conf`，而 kubelet 喂 CoreDNS 的正是该文件），与「已修」的自我认知并存了十来天。改 `DNS=` + 重建 CoreDNS pod，并做了掐断演练实证 ([复盘](records/2026-08-01-oracle-k3s-dns-outage.md)) |
| 2026-08-16 | **LiteLLM LLM 网关落地**：`llm.meirong.dev` 上线（DGX 主 + Mac 兜底 fallback），旧网关全线退役 ([决策](decisions/litellm-llm-gateway.md) · [网关事实](reference/litellm-gateway.md)) |
| 2026-08-23 | **集群外三站点补上可用性监控**（原 #13）。☠️ 顺带揪出 uptime-kuma provisioner 一个静默滞后 bug：`add_monitor()` 后 `get_monitors()` 看不见刚建的监控，状态页**落后一次运行**而三条日志全绿 ([决策](decisions/home-stack-repo-boundary.md) · [services.md](reference/services.md)) |
| 2026-08-24 | **capacity 两条告警改为覆盖两集群**（原 #14）：`Homelab*` → `Cluster*RequestsSaturated`，`sum()` 改 `sum by (cluster)`。**教训：写死集群的选择器会在采集面变化后静默失效** ([告警](reference/observability-alerting-slo.md)) |
| 2026-08-24 | **external-dns 元故障告警改为覆盖两集群**（原 #7）：改法刻意不是加一条 `absent(...)`（覆盖 N 集群要硬编码 N 个名字），而是 `count by (cluster) … unless …` 拿 deployment 副本数作参照，自维护且语义更准 ([决策](decisions/external-dns-adoption.md)) |
| 2026-08-25 | **Nakama 游戏后端上线**：3.40.0，**无 PVC**，状态全在 `apps-pg` 第三个租户。密钥走 ESO 渲染整份 `config.yml` 挂成文件，不进命令行（Nakama 的密钥都是 flag）。管理台用自带口令（随机值），记入 [security.md §11](reference/security.md) · [services.md](reference/services.md) |
| 2026-08-25 | **homelab 两个 Postgres 收敛成一个**：`litellm-pg` + `multica-postgres` → `databases/apps-pg`，逐表对账。**刻意不装 CNPG**（operator 自身开销比省下的 postmaster 还贵），所以两集群的 `apps-pg` 同名同角色但形态不同 ([决策四](decisions/shared-postgres-platform.md)) |
| 2026-08-26 | **接上 godot-games**：Nakama 挂服务端 Lua 模块（initContainer 从 OCI 镜像拷入，换 tag 即发版）+ 按契约设 `runtime.lua_{min,max}_count`（**必须成对**，只调 max 直接启动失败）+ 新服务 `game.meirong.dev` ([services.md](reference/services.md)) |
| 2026-08-27 | **游戏大厅打通**：`game.meirong.dev` 的 HTTPRoute 变三条规则（`/v2/*` + `/ws` → nakama，其余静态站）。☠️ **上游 e2e 直连 nakama 域名、结构上绕过这两条**，路由漏写 e2e 照样全绿，唯一判据是用浏览器真开一次 ([services.md](reference/services.md)) |
| 2026-09-03 | **jobs-sg 升到 `0632049` + `LLM_RETRIES=0`**：上游把模型参数下沉成 `LLM_*`，换模型不再发版；约 1.3% 调用超 300s，对策是关掉当场重试而不是加大超时。刻意不设 `LLM_THINKING`（积压已排空） ([jobs-sg.md](reference/jobs-sg.md)) |
| 2026-09-03 | **DGX 主力模型全线换引用**：上游 :8000 从 `deepseek-v4-flash` 换成 `qwen38-flash-next`，网关别名、jobs-sg、Open Notebook、oracle calibre 作业跟改，`DgxSparkVllmDown` 的 `for` 10m→15m。☠️ 8 把虚拟 key 的白名单要同步改 ([网关事实](reference/litellm-gateway.md) · [决策修订](decisions/litellm-llm-gateway.md)) |
| 2026-09-04 | **jobs-sg enrich 稳态给推理封顶**（`LLM_EXTRA_BODY={"reasoning_effort":"medium"}`）：超时一夜从 1.2% 变 7.8%，根因是生成长度没有上界，不是 DGX 慢。☠️ `chat_template_kwargs` 的推理预算键全部静默无效，生效的是顶层 `reasoning_effort` ([jobs-sg.md](reference/jobs-sg.md)) |
| 2026-09-07 | **博客按文章的访问量**：cf-analytics-exporter 加 `clientRequestPath` 维度 + `/pages.csv`，`blog-stats-rollup` CronJob 每天 UPSERT 进 `apps-pg` 租户 `blogstats`，把 Cloudflare 的 8 天窗口变成长期表。☠️「浏览器请求」是真人近似不是真人数 ([决策](decisions/blog-pageview-rollup-store.md) · [口径](reference/public-traffic-analysis.md)) |
| 2026-09-08 | **博客访问量管道激活**：三步激活跑完，CronJob 转 `suspend: false`。☠️ 首轮失败：内联进 `args` 的 `DO $$` 被 kubelet 的 `$(VAR)` 展开吃掉一个 `$`，git 与对象里都对、只有真跑才现形，修法是 SQL 挪进 ConfigMap；Grafana 的 `optional` env 在 Secret 后到时不刷新，收口判据是面板真出数 ([决策](decisions/blog-pageview-rollup-store.md)) |
| 2026-09-08 | **opsx / OpenSpec 整套移除**（ROADMAP #14）：50 个文件，横跨 6 个 agent 目录。判据是 `openspec/` 整体 gitignore、产物不落库，而设计产物只认 `docs/plans/` + `docs/decisions/`。删的全是 gitignore 文件，不可由 git 还原 ([边界](reference/agent-tooling.md)) |
| 2026-09-08 | **`sync-ebooks` 两份实现合一**（ROADMAP #15）：python 版删除，能力并入 `scripts/sync-ebooks.sh`。☠️ 合并时才发现 bash 版此前根本跑不通，三个静默缺陷叠加（`set -e`、裸 `except` 吞 `SystemExit`、漏 `local`），四条 `just sync-ebooks*` 一直空转 ([指南](guides/ebook-sync.md)) |
| 2026-09-08 | **oracle 单体 kustomize 树拆成一目录一个 App**（ROADMAP #13）：`oracle-k3s` 从 141 个对象降到 45，五组工作负载各成 App，74 个 pod 零重启。☠️ 原 runbook 步骤会死锁（ArgoCD 不让出别的 App 的对象），零停机路径是先把旧 App 的 prune 临时改 false ([runbook](runbooks/oracle-manifests-split-to-apps.md) · [所有权地图](../cloud/oracle/manifests/README.md)) |
| 2026-09-08 | **prometheus-operator 的 10 个 CRD 交 ArgoCD 接管**（ROADMAP #4）：去掉 `skipCrds: true`，CRD 随 chart 跟进（此前停在 v0.89.0）。前置检查是 chart 的 versions 须含 live 的 storedVersions，72 个 CR 一个没少。☠️ 该 App `prune: true`，chart 删 CRD 会级联删 CR，大版本前要 diff `crds/` ([决策二](decisions/manual-helm-to-argocd-adoption.md)) |
| 2026-09-08 | **网关加 codex 多 agent 兼容层**：codex v2 的私有 `agent_message` 等 4 种 item 让自托管上游回 400，`codex_compat.py` 在转发前改写它们（`agent_message` 降级成 `role=user` message）。☠️ 修掉 400 不等于 v2 能用，别给自托管模型写 catalog 条目 ([坑 D](reference/litellm-gateway.md)) |
| 2026-09-09 | **Proxmox 层体检与收口**：两台 VM 的盘 `discard=ignore` 让客户机 fstrim 全被丢弃，改 `discard=on` 等，pending 到下次重启；两台 VM 加 `protection=1`；vzdump 周备补采集器与四条告警。106 的 vzdump 归档被 sanoid 快照钉住，留作开放项 #16 ([storage.md](reference/storage.md) · [runbook](runbooks/proxmox-host-upgrade.md)) |
| 2026-09-10 | **Next.js 两条 Critical 的分诊与收口**：逐个拉镜像读 `node_modules` 才知道追新只救得了 homepage（v2.3.0），其余按实测判不可达。☠️ homepage v2 严格强制 `HOMEPAGE_ALLOWED_HOSTS`，探针的 Host 不在白名单 → CrashLoop，修法是探针带 Host 头而不是加通配 ([豁免与实测](../k8s/helm/values/trivy-operator.yaml)) |
| 2026-09-14 | **oracle 的 15 条 Critical 只对应 3 个 perl CVE**：rsshub 上游已重建，升 digest；`python:3.11-slim` 无已修版，先挂豁免（当天被下一条的 alpine 根除取代）。☠️ 要逐架构 `dpkg -l`（trivy 默认只解析 amd64）；豁免按 CVE ID 全集群生效，验收要核 rsshub 新 digest 的 `criticalCount=0` ([豁免与实测](../cloud/oracle/values/trivy-operator.yaml)) |
| 2026-09-14 | **perl 三条 Critical 收尾：calibre-web 的 init 容器换 alpine 基底，根除而不是豁免**：`python:3.11-slim` → `python:3.11-alpine`，oracle 的三条豁免删掉。⚠️ homelab values 仍为 open_notebook 留着同三个 ID，「homelab 有、oracle 没有」才是正确状态 ([根除与实测](../cloud/oracle/manifests/personal-services/calibre-web.yaml)) |
| 2026-09-17 | **Aiven free-tier PostgreSQL 落为独立 terraform root**（`aiven/terraform`，纯加法）：计划名 `free-1-1gb`（`hobbyist`、`startup-4` 都是付费档），项目用 `data` 只读不拥有。与集群内 `apps-pg` 无关（[决策](decisions/shared-postgres-platform.md)），不在 restic 面内；state 留本地，待随全部 root 迁 R2（当时的开放项 #2）。已于 2026-12-29 退役 |
| 2026-09-17 | **Aiven 库的连通性与延迟实测**（只读）：笔记本与两集群节点 `SELECT 1` 往返 176–257ms，冷连接约 1.3s。☠️ 延迟全是网络不是 PG，可用性取决于每次请求几个往返；TLS 默认校验必失败（项目自签 CA）。实测细节见 git 历史里的 `aiven/README.md` |
| 2026-09-17 | **Aiven root 的 review 修复（5 条，云上仍未 apply）**：示例里的错服务名会触发 replace、`ip_filter_string` 看不见 `0.0.0.0/0`、删库名会真销毁库（加 `prevent_destroy`）、删掉一个假保证 output、订正密码落 state 的说法。服务当天已自行 POWEROFF |
| 2026-09-20 | **两集群 Trivy 告警又烧，加 5 条豁免**：22 条 Critical（anyio IDNA、amqp091-go、32 位 openssl）逐条按触发条件判不可达。⚠️ Alertmanager 首次投递成功只打 DEBUG，日志空白不是卡滞 ([豁免](../k8s/helm/values/trivy-operator.yaml) · [oracle 侧](../cloud/oracle/values/trivy-operator.yaml) · [告警](reference/observability-alerting-slo.md)) |
| 2026-09-20/21 | **DGX 双机 k3s 退役 + S2 常驻新栈，监控改双引擎**：上游两台 GB10 改纯 docker，S2 新落 `fndgx`（vLLM），与主力 `qwen38un`（SGLang）并跑；`dgx-inference` 加 S2 target，5 条告警与面板改双引擎。⚠️ `fndgx` 未入 LiteLLM 网关 ([SOP](runbooks/dgx-model-swap-homelab-followup.md) · [采集面](reference/observability-multicluster.md)) |
| 2026-09-26 | **对标 Mafyuh/iac 补两块静默面**：① ArgoCD/GitOps 失效告警（oracle otel 抓 application-controller，4 条规则）② gitleaks 密钥扫描（pre-push + CI 扫全历史）③ static-checks 补 `*.just` 路径 ([告警](reference/observability-alerting-slo.md) · [版本配对](reference/manifest-safety-checks.md) · [安全矩阵](reference/security.md)) |
| 2026-09-30 | **Telegram 告警三处静默失明，一起收口**：① oracle Kuma 通知 9 月丢了一半，根因 Node 22 的 Happy Eyeballs 250ms ② Homepage 监控红了 20 天，探测改带 Host 头 ③ `TargetDown @ macbook` 是真故障（OMLX 0.7 没 key 拒绝监听） ([死人开关](reference/dead-mans-switch.md) · [OMLX 鉴权](reference/omlx-inference-metrics.md#鉴权omlx-07-起)) |
| 2026-09-30 | **DGX 换栈全线跟进 (hibrid48tp2)**：主力从 `qwen38un`（SGLang）换成 vLLM TP=2 的 `qwen3.8-flash-next-tp2`，入口 `100.97.87.120:8000`；网关 `api_base`、jobs-sg 直连、scrape target 跟改，Postgres 里 8 把 key 的白名单同步改，已有的 `vllm:*` 告警继续生效 |
| 2026-10-03 | **Mac Studio（M5 Max / 128G）入列，第二个 OMLX 推理节点**：`macbook/ansible` 改成按组管两台，新增 `omlx.yaml` 纳管 OMLX 本体（key 从 Vault 取）；集群侧新 job `node-exporter-mac-studio`，`omlx-*` 每台一个 target，面板按机器过滤 ([OMLX 采集](reference/omlx-inference-metrics.md) · [外部主机](reference/observability-multicluster.md)) |
| 2026-10-03 | **Mac Studio 文生图 Qwen-Image-2.1，接进 LiteLLM（`studio/qwen-image-2.1`）**：mflux-server + 自写的 OpenAI 转接层，新抓取 job `mflux-mac-studio` + 告警 `MfluxUpstreamDown`。实测 1024²/40 步 63s、峰值 68.5 GiB ([ADR](decisions/studio-image-generation.md) · [网关](reference/litellm-gateway.md)) |
| 2026-10-03 | **Studio 文生图同日撤下**：实测生成一张 1024² 的那一分钟，同机 Qwen3.8-27B 解码从 111 掉到 18–26 tok/s；首次出图后常驻 29–68 GB 直到重启。Studio 的本职是对话推理，偶尔出图撑不起这个代价和维护面。移除 LaunchAgent、权重（33 GB）、网关别名与 key 白名单、抓取 job、告警与 ansible 部署；ADR 标为已退役并记下恢复路径 ([ADR](decisions/studio-image-generation.md)) |
| 2026-10-04 | **LiteLLM 删除 NVIDIA 路由 `nvidia/*`**：自 08-25 起全部 404、没有消费方，还给 `/v1/models` 灌进 203 个假条目；路由、key 与 ExternalSecret 一并删。Vault 的 `secret/homelab/litellm-nvidia` 与 key 白名单里的 `nvidia/*` 未动 ([网关](reference/litellm-gateway.md)) |
| 2026-10-05 | **Mac Studio 功耗 / 温度 / 风扇进 Grafana**：Darwin 版 node_exporter 没有这些指标，改用 macmon（`just macmon` 装成 LaunchAgent）→ job `macmon` → 面板新增「功耗 / 温度」行。整机空闲 4.3W / CPU 满载 74W / GPU 满载 104W ([observability-multicluster.md](reference/observability-multicluster.md)) |
| 2026-10-05 | **M2 MacBook 也接入 macmon**：CPU/内存/ANE 功耗读 0 是 macOS 27 的问题而不是 M5，drop 改为对所有 Mac；M2 的 CPU 温度是坏的，只丢 M2 的，芯片温度看 GPU ([observability-multicluster.md](reference/observability-multicluster.md)) |
| 2026-10-11 | **Mac 开发环境纳入 `macbook/ansible`，三台逐台跑通**：按 `base`/`dev`/`ops` 分层，M5 入 inventory 但刻意不进 `macs`；Ansible 只装软件，配置与凭据归 chezmoi。☠️ GUI 应用把 mise shims 拼到 PATH 最前、改了会话的 node，修法是挪走 `shims_dir`；同日卸载 hermes ([README](../macbook/ansible/README.md) · [bootstrap](guides/dev-machine-bootstrap.md)) |
| 2026-10-22 | **M2 显示器恢复空闲休眠**：Amphetamine 默认 `Allow Display Sleep = 0`，合盖后系统仍认为屏亮着；改沙盒偏好后整机功耗中位数 8.2W → ~4W。掉线只在整机睡眠时发生，与显示器无关 ([README](../macbook/ansible/README.md)) |
| 2026-10-24 | **双集群入侵排查 + P0 加固**：未发现入侵迹象。卸掉 oracle 节点的手工遗留（无认证 SOCKS、闲置 WireGuard、root 跑的 node_exporter），删闲置的 cluster-admin SA `argocd-manager`；Tetragon 送进 Loki 的 argv 里有明文密钥，源头改 curl `--variable` + `redactionFilters` ([security.md](reference/security.md)) |
| 2026-10-25 | **Trivy 105 条 Critical 分诊，两份 values 加豁免让告警熄灭**：实为 4 组 9 个唯一 CVE（certifi、Pillow、Next.js、brotli），逐组判不可达；清报告重扫后两集群 Critical 归 0，Telegram 送达 RESOLVED ([豁免与实测](../k8s/helm/values/trivy-operator.yaml) · [oracle 侧](../cloud/oracle/values/trivy-operator.yaml)) |
| 2026-10-27 | **两把 LiteLLM key 泄露的收口**：10-26 的 `magpie.yaml` 把两把虚拟 key 明文推上公开仓库，本地与 CI 两道 gitleaks 全绿。已吊销重发（spend log 零调用）并改由 Vault 现取，`.gitleaks.toml` 加规则，泄露提交已改写并 force push ([复盘](records/2026-10-26-litellm-keys-in-public-repo.md)) |
| 2026-10-27 | **Multica 0.4.28 → 0.7.0，Studio 加受限 daemon**：关掉 daemon 默认的自动追新版；Studio 用专用标准用户 `multica` 跑受限 daemon（只读 kubeconfig、无 git 写权限），另起一份 `--profile full` 的全权限 daemon ([runbook](runbooks/multica-install.md) · [playbook](../macbook/ansible/playbooks/multica-daemon-restricted.yaml)) |
| 2026-10-27 | **cloudflared 2026.8.2 → 2026.10.5（双集群），token 移出 argv**：应 eMudhra 中间证书通告（connector 须 ≥2026.10.2），同时堵上 VULN-176088（旧版 `:2000/debug/vars` 吐出含 `--token` 的 argv）；token 改由 `TUNNEL_TOKEN` 注入 ([清单](../k8s/helm/manifests/cloudflare/cloudflare-tunnel.yaml)) |
| 2026-10-27 | **argv 泄密收口第二轮：夜备 Vault token 移出命令行，Tetragon 脱敏补两条**：夜备的 `X-Vault-Token` 头每晚进 Loki，源头改 curl `--variable`；拿 7 天真实 argv 回放，密钥形态 30 条 → 0。该 token 已于 12-04 吊销，夜备改为每次 SA 登录 ([security.md](reference/security.md)) |
| 2026-10-27 | **两条隧道去掉 `no_tls_verify`**：eMudhra 通告点名别靠它绕过源站证书错误。两边源站都是 `http://` 的 Cilium gateway，这个开关从没起过作用，但留着它，将来加 https 源站时就会静默不校验证书。两个 root 的 plan 都只有这一处原地更新，其余资源无漂移 ([main.tf](../cloudflare/terraform/main.tf)) |
| 2026-10-28 | **两台 Mac 的 OMLX 不再对局域网开放，升到 0.7.3rc1**：原先监听 `0.0.0.0` 且推理免 key，同网段谁都能直接调模型；改为只听 Tailscale IP + 回环，消费方不用改。两台跑的都是几周前的旧进程，M2 的 embedding/TTS/STT 因此失败；`just omlx` 现在会重启落后的进程 ([鉴权](reference/omlx-inference-metrics.md)) |
| 2026-10-28 | **两台 Mac 的 node_exporter（:9100）和 macmon（:9090）也只听 Tailscale**：此前全网卡监听，局域网里别的 Prometheus 正在抓 Studio。node_exporter 另留回环；☠️ macmon 地址不在时不退出也不监听，plist 先等 Tailscale IP 出现再启动 ([README](../macbook/ansible/README.md)) |
| 2026-11-06 | **Trivy 告警降噪与自动化**：Critical 告警按 CVE ID 拆开并给厂商 7 天宽限，取代每 4h 重发的聚合告警；汇总/重扫做成 `just helm trivy-critical`/`trivy-rescan`；Renovate 改自托管、只管镜像；agent 分诊只起草不合并 ([决策](decisions/trivy-cve-automation.md)) |
| 2026-11-06 | **Trivy Stale CVE 自动分诊 + agent 修复**：Stale 告警 webhook 到 Multica，只读的「Homelab 排障」出结论与 diff；人审后指派给「个人工程师」实测、开 PR，人合并。webhook 投递失败是静默的 ([runbook §7](runbooks/trivy-cve-alert-triage.md)) |
| 2026-11-06 | **Trivy 第六类静默失败：扫描 Job 被时限杀掉**：grafana 自 10-02 起没有报告是扫描 pod 内存 requests 超出 worker-106 余量、一直 Pending 到时限（requests 降到 128Mi）；xiaogpt / oracle browserless 是扫得慢（Job 20m、Trivy 15m）。加 `TrivyScanJobFailed` ([trivy-cve-ops ⑥](reference/trivy-cve-ops.md)) |
| 2026-11-09 | **Terraform state 迁入 R2**（ROADMAP #2 关闭）：8 个 root 进私有桶 `homelab-tfstate`（不与 home-stack 共用桶），`use_lockfile` 加锁实测可用；凭据经 `scripts/tf-r2.sh` 从 Vault 现取，裸敲 `terraform` 会失败 ([现状](reference/terraform-state.md)) |
| 2026-11-14 | **LiteLLM 静默兜底修复**：Qwen 栈上 claude-cli 的中间 system 消息与 `reasoning_effort=high` 被 DGX 回 400、再被 Ornith 静默接走；`upstream_compat` hook 按 `model_info` 声明改写 ([坑 E](reference/litellm-gateway.md)) |
| 2026-11-15 | **DGX 换栈跟进 (dsv41)**：主力换成 TensorFold 双机 TP=2 的 `DeepSeek-V4.1-Flash-1017`（同 `:8000`、262k、并发 4）；网关别名、jobs-sg（并发 8→4）/ Open Notebook / calibre / magpie 跟改，11 把 key + 1 个账户白名单同步改 ([现状](reference/litellm-gateway.md)) |
| 2026-11-15 | **LiteLLM 兜底换成 Mac Studio**：DGX 裸别名的兜底由 M2 的 `mac/ornith` 换成 `studio/qwen3.8-27b`（262k、模型常驻不换入换出）；换前经网关实测七档 `reasoning_effort` / 对话中间的 system / 工具调用全收。代价：裸别名上的参数级 400 全被兜底吞掉 ([现状](reference/litellm-gateway.md)) |
| 2026-11-15 | **LiteLLM 裸别名三级自动降级**：DGX → Studio → M2，同组 `order` + 健康检查剔除，宕机与恢复不再要人改配置（ROADMAP #22 关闭）。实测主上游整机离线时只靠 `order` 每请求先卡约 406s，加健康检查后 0.3s ([自动降级](reference/litellm-gateway.md)) |
| 2026-11-15 | **三台 Mac 的 Qwen Code / codex 统一走网关**：`just llm-clients` 下发，清掉直连 DGX / M2 / 本机 OMLX 的旧配置和坏掉的 MCP；codex 默认仍是 ChatGPT，Studio 补装 codex ([macbook/ansible](../macbook/ansible/README.md)) |
| 2026-11-15 | **LiteLLM 按 key 分首选**：外发 key 照旧 DGX → Studio → M2；homelab 内部 7 把 key 带 key 级 `aliases`（⚠️ 当时漏写，11-26 才补），同样的名字改道到新组 `homelab/qwen3.8-27b`（Studio → DGX → M2），客户端不改。实测白名单按原名查、响应 `model` 仍是原名 ([按 key 分首选](reference/litellm-gateway.md)) |
| 2026-11-18 | **DGX 后端换回 Qwen，网关对外名字不变**：四条 DGX deployment 改指 `qwen3.8-flash-next-tp2`（kit v5.4，vLLM），加回 upstream_compat 两条声明；DGX 三条告警改成 `tensorfold:*` / `vllm:*` 并集 ([现状](reference/litellm-gateway.md)) |
| 2026-11-20 | **k3s 三节点升 v1.36.6**（oracle → 控制面 → worker，验收全过）：先把 Kyverno 4 条策略从 legacy ClusterPolicy 迁到 CEL ValidatingPolicy、再升 Kyverno v1.20（它不再执行 legacy），顺带修了 runbook 回滚命令的 glob 空操作 ([复盘](records/2026-11-20-k3s-1-36-upgrade.md)) |
| 2026-11-20 | **Cilium 1.20.0 → 1.20.5（两集群）**：chart 默认值静默把 Envoy xDS 从 ads 翻成 split、Envoy 1.37→1.39，已显式钉 `envoy.xdsMode: ads`；先 oracle 后 homelab，26 个真实域名状态码与升级前逐一一致。k3s 1.37 要等 Cilium 1.21 正式版（1.20 线官方只测到 1.36）([复盘](records/2026-11-20-k3s-1-36-upgrade.md)) |
| 2026-11-20 | **Tetragon 用起来**：homelab 运行时检测从「进程日志」变成真检测，上线两条观察版 TracingPolicy（容器逃逸 syscall / 凭据文件，只观察不拦截）+ 命中走 Loki 告警、健康走 Prometheus。实测抓到 `matchBinaries NotIn` 不生效与 Tetragon 指标随 pod 消失两个坑 ([security.md §8.5](reference/security.md)) |
| 2026-11-22 | **kube-apiserver 异常告警补齐**：homelab 此前只有「挂了/过载」类告警（错误预算三组因评估太重被关），apiserver 自身 5xx 与变慢无告警；oracle 的 apiserver 一条指标都没有。新增 oracle otel 抓取 + 4 条告警（5xx 占比、慢请求占比、oracle 不可达、指标缺失守卫），阈值取自 7 天回放，规则用 promtool 合成序列测试并做了变异验证。审计日志仍延后 ([告警](reference/observability-alerting-slo.md)) |
| 2026-11-22 | **oracle 的 apiserver「变慢」告警补上**：oracle otel 增抓 sli 直方图（只留 `le=1`/`+Inf` 两个桶），`KubeAPIServerSlowRequests` 改为两集群通用。离线用真实 `/metrics` 跑 otel 抓到三个坑（整数桶正则、`le` 两集群文本不同、`_sum` 被合成），细节见告警文档 ([告警](reference/observability-alerting-slo.md)) |
| 2026-11-22 | **trivy-operator 每天被杀的根因是存活探针，不是 OOM**：每日 reconcile 脉冲把 CPU 顶在 250m、节流到 100%，chart 写死的 1s 探针连挂 10 次被 kubelet 杀（内核日志零 oom-kill）。CPU limit 改 500m、内存 768Mi ([values](../k8s/helm/values/trivy-operator.yaml)) |
| 2026-11-22 | **告警规则 promtool 单元测试入库**：`scripts/alert-rule-tests/` + `just test-alert-rules`，CI 必跑。CI 首跑就抓到本地测不出的问题（mkdtemp 的 0700 目录 promtool 读不到） ([scripts](../scripts/README.md)) |
| 2026-11-22 | **Tetragon「应用进程起 shell」告警**：只报父进程是应用的 shell，放行按参数精确写，7 天回放零误报；顺带 agent 的 memory request 按 2 天稳态从 256Mi 降到 160Mi ([security §8.5](reference/security.md)) |
| 2026-11-23 | **oracle `panic_on_oops` 守卫**：kubelet 每次启动把它写回 1，重新埋上 oops 硬重启。加 k3s drop-in（启动后盯 5 分钟）+ 5 分钟 timer，期望值只读 sysctl.d；`verify-node` 新增两项 ([记录](records/2026-11-20-k3s-1-36-upgrade.md)) |
| 2026-11-24 | **GitHub Actions 升 Node 24**：checkout v7 / setup-uv v10.3.3（v8 起无浮动大版本 tag）/ setup-terraform v4 / docker 系 v4–v7，setup-uv 关缓存；每次运行的弃用警告清零 |
| 2026-11-24 | **oracle 换 7.0 内核**：7.0.0-1016 带 09-01 AppArmor 崩溃的上游修复（CVE-2026-72462）；panic_on_oops 守卫经真实重启验证（kubelet 就绪后 +2s 写回 1）。Falco 0.44.1 加载 BPF 被 memcg OOM，先修为 0.45.2 + 1Gi ([记录](records/2026-11-24-oracle-kernel-7-falco-to-tetragon.md)) |
| 2026-11-24 | **运行时检测两集群统一 Tetragon，Falco 退役**：策略与公共 values 进共用树 `security/tetragon/`；告警两集群化（promtool 11 组、12 处变异全杀）；移植无文件执行 / 攻击工具两条检测；oracle 独有负载与 11-20 起每晚的夜备误报精确放行 ([ADR](decisions/runtime-detection-tetragon-both-clusters.md)) |
| 2026-11-25 | **文档瘦身**：check-docs 加查锚点与 `just` 配方；AGENTS.md 13970→9966 字节；security / litellm-gateway / jobs-sg 按子题拆出 5 篇，顺手改正与现网不符的 DGX 一节（11-17 起是 vLLM 的 Qwen3.8-Flash-Next）与 jobs-sg 的并发值 ([索引](reference/README.md)) |
| 2026-11-25 | **撤掉 Renovate**：用户确认没在用（从没配过 `RENOVATE_TOKEN`，workflow 每天跳过）。删 workflow 与 `.github/renovate.json5`，文档改为「镜像与 digest 手动更新」 ([决策](decisions/trivy-cve-automation.md)) |
| 2026-11-26 | **补完 LiteLLM 按 key 分首选**：11-15 只上线了改道组，7 把内部 key 的 `aliases` 一直没写，内部流量 10 天都是 DGX 首选。先把 `upstream_compat` 改为按 deployment 改写（aliases 先于 pre_call_hook 套用，组级声明顾此失彼），再写 aliases；线上实测改道到 Studio、发往 DGX 的请求照样改写 ([坑 E](reference/litellm-upstreams.md)) |
| 2026-11-26 | **LiteLLM 放行 Responses / messages 的推理档位**：LiteLLM 按自带模型表查 `supports_reasoning`，自托管模型不在表里，带档位的 `/v1/responses` 与 Claude Code 的 `thinking` 在网关就 400。14 条自托管 deployment 声明它，`upstream_compat` 补上 Responses 格式的 system；线上 4 条实测全 200 ([推理档位经网关](reference/litellm-upstreams.md)) |
| 2026-12-02 | **Vault 人员走 ZITADEL OIDC，ESO 不再用 root token**：`vault/terraform/` 纳管认证、policy 与 audit；人员分 admin / operator 两档，密码登录强制 MFA；两边 ESO 改用 ServiceAccount 认证。audit 证实 oracle 的 ESO 此前拿的是 root ([ADR](decisions/vault-human-access-oidc.md)) |
| 2026-12-02 | **应用库凭据改 Vault 动态凭据**：两边 `apps-pg` 的租户与夜备由 ESO 每 48h 领一个 7 天过期的 PG 用户，Reloader 重启消费方。☠️ 首版登录 token TTL 600s，凭据 10 分钟就随 token 被吊销 ([ADR](decisions/vault-dynamic-db-credentials.md) · [记录](records/2026-12-02-vault-dynamic-creds-revoked-by-token-ttl.md)) |
| 2026-12-02 | **kube-prometheus-stack 同步失败两个月**：Kyverno 拦下 admission webhook 的 hook Job（没写 resources），10-05 起每次同步都失败；补 `admissionWebhooks.patch.resources` |
| 2026-12-02 | **ArgoCD SSO 收紧**：此前 ZITADEL 里任何人登录即管理员。改为独立 ZITADEL 项目 `ArgoCD` + roleCheck（只有授予 `argocd-user` 的人能登录），ArgoCD 默认只读、管理员按 ZITADEL 用户 ID 点名；client 随新项目重建 ([identity.md](reference/identity.md)) |
| 2026-12-04 | **夜备 key 不再能登 106 的 root shell**：106 新建只许 sftp、chroot 在 `/srv/restic`（bind mount 仓库）的 `restic` 用户，四份夜备脚本改用它，root 的 `authorized_keys` 删掉夜备 key。key 泄漏最坏是删仓库，有 sanoid 快照兜底 ([方案](plans/2026-12-04-dynamic-platform-credentials.md)) |
| 2026-12-04 | **夜备 Vault 快照 token 改为 SA 现登录**：CronJob 用 audience `vault` 的 projected token 登 `kubernetes/` 换 15 分钟 token，拍完 revoke-self；KV 里那枚 period 720h、等于永不过期的 orphan token 已吊销 ([方案](plans/2026-12-04-dynamic-platform-credentials.md)) |
| 2026-12-04 | **ArgoCD 纳管 homelab 的 token 改由 Vault 现签**：Kubernetes secrets 引擎给 `argocd-manager` 签 24h 绑定 token，oracle 的 ESO 每 8h 领一枚；旧的不过期 token Secret 已删（实测 401）。只给现成 SA 签，Vault 没有造 cluster-admin 的权限 ([方案](plans/2026-12-04-dynamic-platform-credentials.md)) |
| 2026-12-04 | **Ansible 按机器收拢归属**：106 和 pve 的宿主 OS 只归 `proxmox/ansible`。删掉 `k8s/ansible` 里三份重复 playbook：一份会把 106 的 ARC 从 1GiB 改回 4GB，一份会降级 node_exporter；`install-updates` 不再顺带重启 worker VM ([tech-stack.md](reference/tech-stack.md)) |
| 2026-12-04 | **Tailscale 入网 key 移出 argv**：配方从 Terraform 现取、经环境变量交给 role，节点上走 `tailscale up --auth-key=file:`；此前 key 经节点 argv 进 Loki ([tailscale-network.md](reference/tailscale-network.md)) |
| 2026-12-04 | **删掉 `zitadel/terraform`**：只有一个 SMTP 资源、从未 apply 成功，文档却说它管用户和项目。ZITADEL 配置的唯一入口是 `zitadel/scripts` 的 REST 脚本，配置文件挪到 `zitadel/.env` ([identity.md](reference/identity.md)) |
| 2026-12-04 | **oracle 的 firewalld 恢复运行**：它和 cloud-init 的网络阶段构成开机依赖环，11-24 那次开机被 systemd 删掉，停了 10 天。`setup-k3s` 首启后停用 cloud-init（它每次开机本就报错退出），`verify-node` 加查 firewalld 在不在运行 ([记录](records/2026-12-04-oracle-firewalld-boot-ordering-cycle.md)) |
| 2026-12-05 | **LiteLLM 的 Studio 上游换成 Qwen4-35B-A3B，对外名字不变**：四条 Studio deployment 改指 `Qwen__Qwen4-35B-A3B`，`studio/qwen3.8-27b` 等名字与 key 白名单不动。换前直连实测档位、中途 system、工具调用、识图、Responses 全收，预填充约 3300 tok/s；权重未量化，PLE 走 SSD mmap ([现状](reference/litellm-upstreams.md)) |
| 2026-12-05 | **Studio 的网关名字不再带模型**：指名别名改叫 `studio/main`、内部改道组改叫 `homelab/studio-first`，以后换模型只改 deployment。10 把 key 与 ext-team-1 白名单加新名，7 把内部 key 的 aliases 改指新组；xiaogpt、open-notebook、Mac 客户端、magpie 切到新名，旧名留作兼容 ([ADR](decisions/litellm-llm-gateway.md)) |
| 2026-12-05 | **网关删掉 DeepSeek-V4.1-Flash-1017 两个名字，不留兼容**：DGX 11-17 起跑的就是 Qwen。新增只打 DGX 的 `dgx/main` 给 jobs-sg；calibre、open-notebook、Mac 客户端、magpie、k8sgpt 改用 `studio/main`（aliases 下路由不变）；外发 key 用 `qwen3.8-flash-next-tp2` ([ADR](decisions/litellm-llm-gateway.md)) |
| 2026-12-05 | **纳管家人的 MacBook Air（`mba-m1`，只读）**：新建 `family` 组，只开 `just ping mba-m1` 与只读的 `just os-updates mba-m1`，真装更新在问密码前就拒绝。刻意不进 `macs`（禁睡眠、无人值守重启）和 `base`（mac-sync 会给它免密 SSH 进 Studio / M2）。登录用户名是真人姓名，放 gitignored 的 `host_vars/` |
| 2026-12-05 | **家人的 Air 装上 Qwen Code，用自己的网关 key**：精简的 brew 包（node、python、uv、rg 等，不进 base 层）+ 钉版本的 Qwen Code；新 key `mba-m1` 只放行 `studio/main`，带 aliases（Studio 首选），rpm 60、并发 2，原文在 Vault `secret/homelab/llm-clients`，`just llm-clients mba-m1` 下发 |
| 2026-12-05 | **Qwen Code 四台升到 0.29.4**（npm latest）：M2 / Studio / Air 改 `ai-clis.yaml` 的钉版本（原 0.27.3），M5 是 brew formula（原 0.29.3）。四台经网关实答验收通过。0.29.4 起 ACP 会话默认走 event-bus 内核，multica 派的 Qwen 任务还没实测 |
| 2026-12-05 | **`just ai-clis` 在 M2 / Studio 不再失败**：两台的 `/opt/homebrew/bin/agy` 是不归 brew 管的独立程序（Studio 停在 1.4.12），brew 每次重装 cask 都撞上它。playbook 改为先把它挪进备份目录再装，两台现在是 cask 的 1.5.25（关掉自更新，走 `brew upgrade`）|
| 2026-12-05 | **家人的 Air 也装上 agy**：`ai-clis.yaml` 装 agy 的 play 目标改成 `base:family`，Air 不必进 base 组（那会顺带跑 mac-sync）。登录用那台机主自己的 Google 账号，不经 magpie |
| 2026-12-06 | **家人的 Air 也能经 herdr 派活**（saved machine `air`）：进 `herdr` 组，但没有 agent 主机的凭据，任务以机主身份跑，只有 qwen（它自己的 key）、agy、机主自己的 claude。integration 列表补上 qwen / agy，Studio、M2 一并装上；agy 没跑过时跳过 |
| 2026-12-06 | **Air 的网关 key（`mba-m1`）并发上限 2 → 8**：机主同时开几个 Qwen Code 会话，2 路时大部分请求 429。key 的限额在 LiteLLM 的库里，用 `/key/update` 改，回读确认白名单、aliases、rpm 没变 |
| 2026-12-06 | **Qwen Code 能看图了**：四台原来都没声明 `modalities`，qwen 按名字猜，`studio/main` 等全被当成纯文本，图片换成占位文本。现在 `studio/main`、`dgx/main` 声明 image（经网关实测两个上游都认得出图；M2 的 Ornith 静默丢图，不声明）|
| 2026-12-07 | **M2 不再提供对话模型，网关跟着收掉**：两个降级组去掉第 3 级 M2（回到 DGX ↔ Studio 两级），`mac/ornith`、`mac/ornith-fast`、对话模型原名别名删除不留兼容；Qwen Code / codex 的 `mac` 条目、k8sgpt 的 localai 后端、Open Notebook 的 Ornith 一并去掉，k8sgpt 改用 `studio/main` |
| 2026-12-07 | **multica 派给 Qwen Code 的任务不再报 Missing API key**：M2 与 Studio 两份全权限 daemon 的 LaunchAgent 不读 `~/.zshrc`，一直没有网关 key `LITELLM_VK`。plist 改经 `/bin/sh` 只从 `~/.secrets.sh` 取这一个变量再 exec，key 不进 plist 与 argv；受限 daemon 不变 |
| 2026-12-07 | **Ornith 的使用全部清掉**：Open Notebook 里的 Ornith 模型条目删除（扫 19 张表无外部引用），网关过期的 UI 会话 key 删除，三台 Mac 的 magpie 从网关刷新掉 `mac/ornith*`，M2 上 Qwen Code 过时的 OMLX 记忆删除；文档与注释里的遗留说明一并去掉，ROADMAP 里已有结论的「降级受不受白名单约束」移除 |
| 2026-12-07 | **M2 文生图接进网关**：`m2/flux.2-klein-4b` → M2 上的 mlx-serve（:11234，只听回环，经 tailscale serve 到 tailnet），只给 `LITELLM_VK`。mlx-serve 改由 `just mlx-serve` 管成 LaunchAgent，加 key 与 strict（回环默认免 key，转发进来的全算回环）；key 在 Vault，网关经 ESO 取 |
| 2026-12-07 | **homelab 自建 S3：Garage 单节点**（ns `garage`，只有 ClusterIP，给 exam-website 存试卷资料）。元数据用 SQLite + fsync；夜备先调 `CreateMetadataSnapshot` 再整目录进 restic，月度演练加判据。本地按线上镜像实测了备份→恢复→读回与强杀（[ADR](decisions/self-hosted-s3-garage.md)） |
| 2026-12-07 | **Telegram 告警不再收到「message length exceeds Telegram limits」占位句**：HTML 模式下 AM 把超过 4096 rune 的消息整条替换且不计失败，Trivy Stale 两组（40/121 条）因此每天只收到这句。模板改为 >3 条只列 summary、最多 15 条附总数、共用 description 印一次 |
| 2026-12-07 | **readlist 孤儿行 12 → 0，`ReadlistOrphanRowsHigh` 恢复**：不是 id 漂移，是 calibre-web 之外删书（calibredb 不清 app.db）留下的已读 / 下载记录。11 本书现库都没有同一本的新 id，删行前备份 app.db；告警文案改成真实成因与处置 |
| 2026-12-07 | **exam-website 上 homelab**（`exam.meirong.dev`，`personal-services`）：Garage 的第一个消费方。库是 apps-pg 新租户 `exam`，只走 Vault 动态凭据（属主组 NOLOGIN）；夜备加 `pg_dump exam`；清单从应用仓库的参照复制，镜像钉多架构 index digest；homepage 与 Uptime Kuma 各加一条
| 2026-12-07 | **两集群一批镜像升到已修复的多架构 digest**：podcast 的 nginx 1.30.8、curl 8.23.0、krr v1.31.3、Grafana 13.1.11、k8s-sidecar 2.14.3、opencost-ui 1.121.5、scalar 0.6.36、xiaogpt 11-20 版（34→6）。候选都先用 Trivy 0.72.0 + 集群 ignore 文件本地扫过 |
| 2026-12-07 | **rsshub 的 browserless 换成 v2，浏览器路由恢复**：browserless/chrome 2024-02 停更、116 条 Critical，换官方后继 ghcr.io/browserless/chromium。rsshub 已改用 patchright，原 PUPPETEER_WS_ENDPOINT 走 Playwright 协议连 v1 必失败，改用 PLAYWRIGHT_CDP_ENDPOINT，本地实测连通 |
| 2026-12-07 | **LiteLLM 1.103.1 → 1.108.26（LTS）**：清掉 ca-certificates / certifi / libbrotli 三条 Critical。本地用现网 config 与三个 callback 起新旧两版对比 chat、组内降级、/v1/messages、/v1/responses、codex 形状请求，行为一致 |
| 2026-12-07 | **升 1.108.26 后内部 key 请求 `studio/main` 全部 403，已恢复**：新版按 key 级 aliases 改道后的组名查白名单（1.103.1 按原名查），而 `homelab/studio-first` 原本不进任何白名单。8 把带 aliases 的内部 key 白名单加上这一组，回读 8 行；外发 key 不加。升级回归当时没带内部 key（[现状](reference/litellm-gateway.md)「按 key 分首选」）|
| 2026-12-07 | **Open Notebook 1.14.0 → 1.16.0**：含 1.15.1 安全版（URL 抓取拒绝 link-local / 云元数据地址），Critical 5→3（ffmpeg、cross-spawn、certifi 上游未修）。首启自动跑迁移 26–28；删掉的 POST /api/commands/jobs 本仓库没用 |
| 2026-12-07 | **Uptime Kuma 2.5.0 → 2.5.13-slim**：同 minor 补丁版，release note 只有安全与 bug 修复。Critical 2→1（libbrotli1 清掉，cross-spawn 上游未修）|
| 2026-12-07 | **excalidraw-room 自建镜像换 Node 24 并剪掉误放在 dependencies 的开发工具**：两处 cross-spawn 7.0.3（npm 自带 + cross-env/eslint 带入）一起清掉，本地构建实测服务与 socket.io 握手正常；CI 构建后已钉新 digest，Critical 5→1（剩 proxy-addr，上游 lockfile 锁死） |
| 2026-12-07 | **K3s 身份方案 P0 先做四项**：节点 SSH 授权 key 清点后删掉不再用的；ArgoCD 关本地 `admin`（只走 ZITADEL SSO，break-glass 用 kubectl）；oracle 节点的 admin kubeconfig 收到 600；agent 主机撤掉人员的 Vault 与两集群 admin 凭据，dotfiles 不再下发 `~/.vault-token`（[方案](plans/2026-12-07-k8s-identity-and-access.md)） |
| 2026-12-07 | **ESO 不能再给任意 SA 签 token**：两集群关掉 chart 的全集群 `serviceaccounts/token` create（原本可签 `kube-system` 下等价 cluster-admin 的 SA），被引用的 11 个 SA 各在自己的清单里带 `eso-token-<sa>` Role；check-manifests 加 H6 守对应（[方案](plans/2026-12-07-k8s-identity-and-access.md)） |
| 2026-12-07 | **Grafana、Loki、KSM 不再能读全集群 Secret**：Grafana 两个 sidecar 只看 `monitoring`、RBAC 改 ns 级 Role；oracle Loki 同样改 Role；KSM 去掉 `secrets` 采集器；homelab 上 Loki 迁走后留下的 ClusterRole 删除（[方案](plans/2026-12-07-k8s-identity-and-access.md)） |
| 2026-12-07 | **K8s 人员 OIDC 的 kind 演练通过**：ZITADEL 建 `Kubernetes` 项目与 Native 应用 `kubectl`（脚本加 `APP_TYPE=native`）；结构化认证的 CEL 草案三处错误在演练里改掉，人员与服务用户两条路径正负测试全过，ZITADEL 不可达不影响 apiserver 启动（[方案](plans/2026-12-07-k8s-identity-and-access.md)） |
| 2026-12-07 | **k8s-node 关掉 cloud-init**：VM 的 cloud-init 没钉 nameserver，instance-id 随 pve 的 resolv.conf（Tailscale 会改写）漂移，pve 重启后被当成新实例：SSH 主机密钥全部重生成（经 pve 内网核对指纹，非中间人），还尝试了全量 apt 升级。同 oracle 写 `/etc/cloud/cloud-init.disabled` |
| 2026-12-07 | **apiserver 认证 / 审计 / 静态加密的维护窗口演练通过**（k3s v1.36.6 容器）：抓到 k3s 见到 authentication-config 就不再关匿名访问（`/version` 匿名 200），authn 里显式 `anonymous.enabled: false`；存量 Secret 要用 `rotate-keys` 重加密。两集群 playbook 已备，待窗口 |
| 2026-12-08 | **两集群 apiserver 接 ZITADEL OIDC、开审计日志与 Secret 静态加密**：一个窗口各重启 k3s 一次，`rotate-keys` 后全部 Secret 为 aescbc 密文；匿名 401、App 与 ExternalSecret 全绿、无 pod 重启。线上 kubelogin 登录核对三档权限与 `--as=sudo:admin`。新坑：readyz ok 时 runtime core 可能未就绪，`rotate-keys` 要重试 |
| 2026-12-08 | **apiserver 审计进 Loki，4 条审计告警上线**：两集群 OTel 加 `filelog/apiserver-audit`（事件时间取自身时间戳），Loki 留 30 天；Loki ruler 报 admin 证书在节点外被用、GitOps 之外改 RBAC、人提权读 Secret、管道断流。策略先降噪：homelab 首日 21MB/h（本地只够留 4 小时）→ 0.8MB/h |
| 2026-12-08 | **M5 的 kubectl 可以用 ZITADEL 登录两个集群**：kubelogin（int128）进 `macbook/ansible` ops 层，`just ansible oidc-kubeconfig` / `just oracle oidc-kubeconfig` 写 `k3s-homelab-oidc` / `oracle-k3s-oidc`，issuer 与 client id 只取自 apiserver 的 authn.yaml。admin 证书 context 暂留 |
| 2026-12-08 | **Studio、M2 的 agent 有了自己的只读集群身份**：每台一个 ZITADEL 服务用户（`k8s-viewer`），exec 插件用 client_credentials 换 12h JWT，secret 只经 curl `--variable` 从 0600 文件读、不进 argv；`~/.kube/config` 增量写 `k3s-homelab` / `oracle-k3s`，原有 context 不动 |
| 2026-12-08 | **Studio 受限 agent 换成 ZITADEL 服务用户，不过期的 `multica-agent` SA token 删除**：新身份 `svc-agent-triage` 的角色 `k8s-viewer-homelab` 只在 homelab 绑定，保住它原来「只看 homelab」的边界；Prometheus 查询改为绑给 viewer 组。playbook 校验里 `can-i create pods/exec` 的假绿一并修掉 |
| 2026-12-08 | **pve-1 的 postfix 别名库从来不存在**：`/etc/aliases.db` 缺失，postfix 把本地投递整批判 deferred（一封退信卡了 4.4 天），队列里四封积压已清。新增 `just postfix-aliases` 按需重编译。☠️ 别用 `sendmail root` 验收 —— PVE 的 root 信会经 `proxmox-mail-forward` 转发到外部邮箱 |
| 2026-12-08 | **postfix 的 chroot jail 解析配置会静默漂移**：smtp/pickup/cleanup 是 `chroot=y`，读 jail 里那份副本，它只在实例配置时刷一次。pve-1 那份停在 2 月的 `192.168.50.1`（不提供 DNS），外发解析全失败而 shell 里 `dig` 正常，已手工同步并重启 postfix。既然 **决定不配中继** 就不留守卫 ([决策](decisions/pve-host-mail-no-relay.md)) |
| 2026-12-08 | **按 IaC 重建节点不再悄悄丢掉 apiserver 加固**：两集群 `setup-k3s.yaml` 在首次启动 k3s 之前放好 OIDC 认证、审计与静态加密的文件（与现网共用一份任务），容器从零启动实测首装即加密、审计、匿名 401；新增 `verify-node` 一节比对节点文件与仓库、报「改了没重启」 |
| 2026-12-08 | **k3s 升级回滚点改为 DB 与加密密钥成对**：开了静态加密后只拷 `state.db` 不够。容器演练：备份后跑过 `rotate-keys` 再只还原 DB，k3s 拒绝启动（`encryption-config.json … newer than datastore`）；DB 与 `server/cred/` 两个加密文件一起还原则正常 |
| 2026-12-08 | **default ServiceAccount 不再挂 API token**：原生 MutatingAdmissionPolicy 把两集群每个 ns 的 default SA 设为 false（新 ns 自动生效，已有的由 `converge-default-sa.sh` 收敛），jobs-sg / Alertmanager / tempo 关掉；VAP 对漏网的只告警。用 default SA 的工作负载清点下来都没有 RBAC |
| 2026-12-08 | **存量 default SA 收敛完，常驻负载不再挂 API token**：两集群已有的 default SA 全部设为 false，挂着 token 的常驻负载逐个重建（apps-pg 重启时 LiteLLM 短暂未就绪后自愈）；argocd-redis 是 chart 在 pod 上显式要 token，`values/argocd.yaml` 关掉后 helm 升级。MAP / VAP 用 server-side dry-run 实测，VAP 审计注解进 Loki |
| 2026-12-08 | **exam-website 开写作 AI 预批，有了自己的网关 key**（`key_alias=exam-website`）：Studio 首选、DGX 兜底（带 aliases，白名单只有 `studio/main` 与改道组），并发 1、rpm 60；原文在 Vault，ESO 注入 `LLM_API_KEY`。只给管理员出草稿，老师保存的才算数 ([网关](reference/litellm-gateway.md)) |
| 2026-12-07 | **pve 的 USB 上行网卡晚到或重新枚举后自动挂回 vmbr0**：ifupdown2 只在开机那刻配 bridge-ports，换硅脂那次网卡晚到约 90s，宿主开着却 20 分钟不在网上。新 `just pve-network` 挂单元到网卡的 device 上，顺带把 `/etc/hosts` 的 `.3` 改成 `.4` ([记录](records/2026-12-07-pve-usb-uplink-late-enumeration.md)) |
| 2026-12-08 | **M2 新 TTS Ming-3.0-tts 评估通过，接入为 open-notebook 的默认 / 播客 TTS**：结构口径全过 + 人耳确认；音色映射按基频与中英覆盖率重排（音色名不能按名字猜）。⚠️ 非法音色静默回退 200（CustomVoice 是 500 报错）。CustomVoice 降为备选，评估细节见决策 ([决策](decisions/omlx-speech-model-selection.md)) |
| 2026-12-09 | **M2 文生视频接进网关**：`m2/ltx-2.5-22b-q8` → M2 上的 ltx-serve（:11235），把只有 CLI 的 ltx-2-mlx 包成 OpenAI `/v1/videos`（异步：建任务 → 轮询 → 取 mp4，绕开 Cloudflare 的 100s）。同时只跑一个、开跑前等 mlx-serve 让出内存；只给 `LITELLM_VK` ([现状](reference/litellm-upstreams.md)) |
| 2026-12-09 | **106 上新目录 `/storage/generated`**：放机器生成的媒体，现在躺着视频链路的两条验收片子（LTX-2.5，各 1.7s）。刻意不进 `nfs_exports`、不进 Jellyfin，也不在 restic 面内，只有 106 的 ZFS 快照保护 ([现状](reference/storage.md)) |
| 2026-12-09 | **exam-website 第 5 版：听力音频上线**：先对 `exam` 库跑迁移 0006（`parts.audio_plays`，只加列）再换镜像；M2 上用 Ming-3.0-tts 合成的 18 套听力（90 个 mp3）存进 Garage `exam-assets`，18 份听力卷已发布。桶 1196 个对象 / 429 MB，夜备整目录进 restic 会带上（含音频的那次备份还没看过）。详见应用仓库 `docs/release-log.md` 第 5 版 |
| 2026-12-09 | **exam-website 进了 apps-pg 的入口白名单**：12-07 上线时漏加，audit 期间它每次新建连接都记一次 audit，`CiliumPolicyAuditVerdicts` 一天响很多次，网络策略翻 enforce 就会断库。补上 `app: exam-website`，homelab 的 72h 零判决从同步后重新计时 |
| 2026-12-09 | **`K8sRBACChangedOutsideGitOps` 不再被 GC 误报**：ArgoCD 以 Foreground 删 hook 等 RBAC 对象后，由 `generic-garbage-collector` 摘 finalizer，上线首日因此响了两次。排除它（删除另有发起方的审计事件，它不授予权限）；改后回放近 26 小时，只剩手工升级 ArgoCD 那一批 |
| 2026-12-09 | **凭据地图**：新增 [credentials.md](reference/credentials.md)，写明每把凭据存在哪、谁能拿、怎么拿，含只在 M5 的 provider token 怎么重建；AGENTS.md 写明 agent 的权限边界，break-glass 限人执行；两份凭据方案、ROADMAP、external-dns ADR 与换机指南里过期的描述一并改正 |
| 2026-12-09 | **Qwen-Image-2.1-Turbo 接进网关**（`m2/qwen-image-2.1-turbo`）：M2 上唯一能画中文字的出图模型，1024² 约 120s。M2 的 27G 改分成 mlx-serve 19G + OMLX 8G（它的预检要 ~18.8G，17G 时 InsufficientMemory）；它驻留时出片必失败 ([上游](reference/litellm-upstreams.md)) |
| 2026-12-09 | **网关撤掉 `m2/flux.2-klein-4b`**（用户决定）：出图只留 `m2/qwen-image-2.1-turbo`，唯一放行它的 `LITELLM_VK` 白名单同步去掉。不要字的配图也得等约 120s，只能走 tailnet NodePort ([上游](reference/litellm-upstreams.md)) |
| 2026-12-09 | **SearXNG 上线（homelab，仅集群内）**：`personal-services/searxng.yaml`，无路由无 DNS；settings 内联进 pod 模板（Reloader 忽略 ConfigMap）、secret_key 启动时现生成。wikipedia 等三个引擎要联系方式暂缺席 ([services.md](reference/services.md#searxng--仅集群内无认证)) |
| 2026-12-09 | **LiteLLM 网关接上 SearXNG 搜索**：`search_tools` 加 `searxng-search`，对外 `/v1/search/searxng-search`。按用户决定所有 key 默认可用（没开 deny_by_default），本地用线上同 digest 镜像 + 现网 config + 三个 callback 实测 ([litellm-gateway.md](reference/litellm-gateway.md#搜索searxng-经网关2026-12-09-起)) |
| 2026-12-09 | **SearXNG 换引擎：关 duckduckgo、开 mojeek**：duckduckgo 在家宽出口上一律 CAPTCHA 且不触发暂停，只剩 google cse 出结果、再被拦就静默 0 条。brave（URL 是没有主机名的跳转链接）、bing（0 条）、startpage（CAPTCHA）实测不可用，不开 ([services.md](reference/services.md#searxng--仅集群内无认证)) |
| 2026-12-10 | **Cloudflare 的 zone 列表抽成 `cloudflare/zones.yaml`**：两个 terraform root 共读，隧道每个 zone 一条 `*.<zone>`，`waf.tf` 的 zone 设置与 ruleset 每个 zone 一套。state 经 moved 块搬到 `["meirong.dev"]`，apply 无资源变动 ([新增顶级域名](reference/networking-ingress.md#新增顶级域名cloudflare-zone)) |
| 2026-12-10 | **新检查 V5**：`cloudflare/zones.yaml` 的 zone 列表必须等于两个 external-dns 的 `domainFilters`，漏改哪边都是静默失效（建不出记录，或记录指向没有通配路由、没有 WAF 的 zone）。预防性规则，不是事故反推 ([规则](reference/manifest-safety-checks.md#v5cloudflarezonesyaml-的-zone-列表必须与每个-external-dns-的-domainfilters-相同)) |
| 2026-12-12 | **pve 的 USB 上行网卡卡死 14 分钟**：r8152 持续 `Tx status -71`，不掉线也不重新枚举，人工重启才恢复。`pve-network.yaml` 加看门狗（网关不通且内核报 r8152 错误时 USB 复位，不重启宿主）和告警 `PveUplinkWatchdogReset`（[记录](records/2026-12-12-pve-usb-nic-tx-eproto.md)） |
| 2026-12-13 | **Vault 解封与 rekey 的 key 不再进命令行参数**：postStart 改 `vault write sys/unseal key=@文件`，`just vault-unseal` 经 stdin，两个建 Secret 的配方改 `--from-file` 加 server-side apply；新增 `just vault-rekey`（带校验、失败自动还原）；Tetragon 加第 7 条脱敏 |
| 2026-12-13 | **`TetragonAppSpawnedShell` 放行 vault-0 入口链**：HashiCorp 镜像入口脚本的 shebang 是 dumb-init，每次容器启动报一条（12-07、12-12 两次 pve 重启各一条）。三个条件同时匹配才放行，7 天回放只少这两条 |
| 2026-12-13 | **Tetragon 两条 Loki 规则的正则补上结尾锚点**：Loki 把 `.*X` 形态的管道标签正则当「包含」匹配，`TetragonAppSpawnedShell` 把 sha1sum、grafana 当成 shell，`!~` 排除项也被放大。以 `.*` 开头的整串匹配一律补 `$`，7 天回放只少了这 5 条误报 ([Loki 标签](reference/observability-multicluster.md#loki-标签)) |
| 2026-12-13 | **补记隧道来历与动态凭据的运行时行为**：隧道是控制台建的，cloudflared 只要 tunnel token，换隧道要改四处（[入口](reference/networking-ingress.md#隧道的来历控制台建仓库只管周边)）；凭据按 ExternalSecret 粒度领、刷新同秒对齐、静态 KV 改值不自动重启（[security.md §4](reference/security.md#4-密钥管理-secrets--vault--eso)）；ADR 补否决项 E/F |
| 2026-12-13 | **系统补丁改走剧本**：新增 `just ansible os-patch` / `just oracle-ansible os-patch`，重写 `just proxmox-ansible install-updates`（闸门：无 dkms、ZFS 来自 Proxmox、不换内核系列；106 先 drain 再停 NFS；不再 autoremove；旧版的 pause 非交互时直接跳过）。五台当天补齐并重启 ([runbook](runbooks/os-patching.md)) |
| 2026-12-13 | **OpenMAIC 上线（`learn.meirong.dev`）**：自建镜像（v1.6.1）；模型全经 LiteLLM 专用 key `openmaic`（对话 DGX 首选，TTS/ASR/出图/出片在 M2），PDF 解析直连 Studio 的 MinerU 3.4.5；门禁只有 ACCESS_CODE。课程在 apps-pg、媒体在 Garage、素材在 PVC，都进夜备 ([服务清单](reference/services.md)) |
| 2026-12-13 | **三台 k3s 节点原地升到 Ubuntu 26.04**：新配方 `os-release-upgrade`，升级前冷快照 / 启动卷备份，worker 试水。修了 AppArmor 默认值让容器收不到信号（jellyfin SIGSEGV）、tailscale 源被禁或迁走、oracle 的 fail2ban 拒启与开机白等 120 秒（[runbook](runbooks/os-release-upgrade.md)） |
| 2026-12-13 | **主机清理进剧本**：补丁装完清 apt 下载缓存；`install-updates` 装前删 Proxmox 保留名单外的旧内核（带闸门）；发行版升级的核对列出被换掉的配置。另做一次性清理：残留配置包、未用镜像、宿主 6.14 内核（[os-patching](runbooks/os-patching.md#2-剧本与配方)） |
| 2026-12-13 | **OpenMAIC 首门课暴露的三处问题已修**：镜像递归删 *.md 删掉了提示词模板（大纲失败）；内容生成开着思考单场景 13k–46k token、撞 300s 上限，改为 course.content 关思考；TTS 从 Ming 换成 CustomVoice serena（Ming 句中乱停顿） ([服务清单](reference/services.md)) |
| 2026-12-13 | **oracle 删掉 v2ray 残留**：2023 年整包解压进 `/usr/local/bin` 的 x86-64 发行包（本机 aarch64，从没跑起来过，每次开机报 Exec format error）连同配置与 unit 一起删掉，由 `setup-k3s.yaml` 的 `host-hygiene` 任务管 |
| 2026-12-13 | **重建路径换成 26.04 镜像**：pve 与 106 的 cloud image 换成 26.04；oracle 按 `ubuntu_version` 自动取 Canonical 最新的 aarch64 镜像，不再手抄 OCID。三个机器资源都忽略镜像变化（不忽略时 plan 实测要整台替换 k8s-node）。runbook 改名为 [homelab-rebuild.md](runbooks/homelab-rebuild.md) |
| 2026-12-20 | **Ubuntu 26.04 收尾**：新配方 `os-release-cleanup`（先模拟 purge，与点名不一致就拒绝）清了 worker 的 6.8 内核系与 `libpython3.12*`，并修掉升级后三台 `logrotate.service` 天天失败的问题（升级新装的 `cloud-init-base` 与旧 `cloud-init` 各带一份相同配置，同一份日志被定义两次）。两台 VM 的冷快照与 OCI 启动卷备份已删 ([runbook](runbooks/os-release-upgrade.md)) |
| 2026-12-13 | **oracle 主机收尾**：删掉 2022 年 PiVPN 的残留（脚本、配置、wg-quick 覆盖、`wireguard-tools` 与 `qrencode`）和 08-30 那次升级留下的旧 k3s 二进制；BBR 恢复并进 `setup-k3s.yaml`（2024 年升级时丢了），实测到家里的吞吐不变，瓶颈在路径 |
| 2026-12-13 | **oracle Loki 加单次查询读取上限 1GB**：12-12 多天 Tetragon 整段扫描把 Loki 打到 OOMKill；现在超限的查询在执行前就被拒，告警规则、面板、按天切的分析都在线下（[查 Loki](reference/observability-multicluster.md#常用命令)） |
| 2026-12-14 | **Trivy Stale 告警从每天 13 条降到只剩 brotli 一个 ID**：it-tools（源仓库每周重建被 GitHub 以 60 天无提交停掉）与 squoosh 重建、excalidraw 改自建镜像；5 个上游未修且实测不可达的 CVE 进豁免；CVE-2026-111497 等上游重建 ([分诊](runbooks/trivy-cve-alert-triage.md)) |
| 2026-12-14 | **Jellyfin 10.11.11 → 12.4**：清掉 brotli 与两条 ASP.NET Critical（相应豁免删除）；OIDC 插件换 v2.0.0.0 并校验 sha256，initContainer 删旧版本；改 Recreate 防新旧 pod 同开一个 SQLite；升前 worker 上做了一致性备份并在本地用副本演练迁移 |
| 2026-12-16 | **brotli CVE 的「等上游重建」两处等不到，改为换镜像**：oracle 的 loki-gateway 从停更的 docker.io/nginxinc 换到 ghcr 的 nginx-unprivileged 1.30.9；ArgoCD 镜像钉到 v3.5.13（chart 不动，顺带 3.5.9/3.5.13 两批安全修复）。两者新扫描均无 Critical |
| 2026-12-16 | **bentopdf 不再被爬虫拖到重启**：Meta 的渲染式爬虫每页拉 8.6MB 的 wasm，Cloudflare 默认不缓存 .wasm、每次回源，200m 上限压满后 1s 探针超时，一夜被杀两次。liveness 超时放宽到 5s |
| 2026-12-16 | **.wasm 进 Cloudflare 缓存**：默认可缓存扩展名表里没有 wasm，源站给了 immutable 也次次回源。新增 `cloudflare/terraform/cache.tf`，只把 wasm 设为可缓存、TTL 仍听源站；pdf 的 wasm 第二次请求即 HIT。token 需加 Zone → Cache Rules → Edit |
| 2026-12-16 | **brotli CVE 收尾**：godot-games-web 基础镜像换 ghcr 的 nginx-unprivileged 1.30.9（447f245）；CWA 从 dev-407（07-05，早于 4.0.7 的安全修复）升到 dev-447，brotli / libbrotli1 / certifi 均已修。切换前在 config PVC 留了 sqlite 快照 |
| 2026-12-16 | **每日概览推到 Telegram**：daily-digest CronJob 每天 08:30 往新话题「📊 每日概览」发一条，9 台主机的 24h 负载 + 各子域名疑似真人访客，顶部汇总越线项；只读 Prometheus / Alertmanager，零新采集。`DailyDigestStale` 兜底 |
| 2026-12-16 | **Studio 受限 multica 改走网关 `homelab/studio-first`**：Qwen Code 不再直连本机 OMLX 的 Qwen3.8-27B，模型名只写改道组（Studio → DGX），用专用窄 key `multica-restricted`（白名单只有这一组，rpm 60、并发 4，值在 Vault）。冒烟测试经网关由 Studio 作答 ([消费方](reference/litellm-gateway.md#消费方)) |
| 2026-12-16 | **两台 OMLX 0.8.5 → 0.8.6rc2**：brew 已指向 rc，上游提速集中在投机解码。M2 向量 / TTS / ASR 闭环实测正常；Studio 的 Qwen4（未开 MTP/DFlash）单请求解码前后都是约 139 tok/s。0.8.5 keg 留作回退 ([macbook](../macbook/ansible/README.md)) |
| 2026-12-16 | **Studio 的 Qwen3.8-27B 下线**（用户要求）：最后一个固定消费方受限 multica 当天改走网关，此前 7 天无调用。默认模型改为 Qwen4；权重与 DFlash2 草稿挪到 `~/.omlx/retired-20261216/`（约 19G，未删），可挪回恢复 ([macbook](../macbook/ansible/README.md)) |
| 2026-12-16 | **Studio 的 Qwen4 开 DFlash2**（用户要求）：草稿 `RadixArk/Qwen4-35B-A3B-Dflash2`（4-bit 加载）。单请求解码默认采样代码 139→189、中文 139→152 tok/s，贪婪 228 / 166；开思考与图片经网关正常。multica「Homelab 排障」的说明不再自称 27B ([macbook](../macbook/ansible/README.md)) |
| 2026-12-16 | **Studio 的 Qwen3.8-27B 权重删除**（用户要求）：`~/.omlx/retired-20261216/`（19G）、`model_settings.json` 里的条目与 HF 缓存残留一并删掉，Studio 只剩 Qwen4。README 里 27B 的 DFlash 重建步骤压成通用经验 ([macbook](../macbook/ansible/README.md)) |
| 2026-12-16 | **网关删掉兼容别名 `studio/qwen3.8-27b`**（用户要求，不等两周）：12-07 后无调用。12 把 key 的白名单与 `aliases` 同步拿掉（经 `/key/update`，回读改道判据仍是 10 行）；过期的 `ext-mint` 改不了、`ext-team-1` 账户层没动。外部用户指南同步 ([网关](reference/litellm-gateway.md#别名)) |
| 2026-12-17 | **宿主层安全监控**：五台 Linux 宿主装上补丁状态与 Lynis 采集器（两台 PVE 另有 Trivy 扫包库）和只记关键文件写入的 auditd，审计日志进 Loki 留 90 天；13 条告警含采集器自身的缺失、失败、停更（[ADR](decisions/host-security-monitoring.md) · [现状](reference/host-security-monitoring.md)） |
| 2026-12-17 | **告警单测里的 `0x200` 不再被读成 512**：promtool 的序列记法在 PyYAML 里是十六进制整数，`test-alert-rules.py` 读进再写回时整条序列塌成一个样本，测试照过、测的却不是写的那条。改用只认十进制整数的 loader，现有 43 组用例在正确的序列上仍全部通过 |
| 2026-12-17 | **Telegram 报的 OOM 是 Trivy 扫描**：12-14 jellyfin 换镜像后首扫在 512Mi 被杀（Job 失败即删，`ContainerOOMKilled` 看不到），冷扫实测 629Mi，扫描 limit 改 1Gi；trivy-server 扫大镜像时顶到 88%，limit 改 768Mi。12-17 那次是宿主 Trivy 实验，已不在 k8s 节点上跑（[trivy-cve-ops ⑦](reference/trivy-cve-ops.md)） |
| 2026-12-19 | **DGX 换成 DeepSeek-V4.1-Flash-1214，网关跟进**：三条 DGX deployment 改指新模型，名字一个不改（用户：已有 `dgx/main` 就不改名），key 白名单与客户端都不动。新栈七档档位与中间的 system 都收，`upstream_compat` 声明撤掉 ([上游](reference/litellm-upstreams.md)) |
| 2026-12-19 | **网关删掉 `qwen3.8-flash-next-tp2`，外发首选改叫 `homelab/dgx-first`**（用户决定，不留兼容）：对客户端的名字从此全部不带模型。外发 key 与 openmaic 白名单换新名，内部 key 的 `aliases` 去掉旧名，健康检查组跟着换。外部用户指南同步 ([ADR](decisions/litellm-llm-gateway.md)) |
| 2026-12-19 | **两台 OMLX 0.8.6rc2 → 0.8.7，M2 mlx-serve → 26.12.6**：M2 向量 / TTS→ASR 闭环与 512² 出图实测正常；Studio 的 DFlash2 照常挂上，写代码单请求约 225 tok/s。macmon 要重新放行防火墙（需 sudo），暂不升。M2 出图预检按整机可用内存算，OMLX 装着模型时会 503 ([上游](reference/litellm-upstreams.md)) |
| 2026-12-19 | **`just macbook brew-upgrade`：三台并行升级 Homebrew，无人值守不卡住**：要密码的 cask 当场失败、下载卡住自动重连、每台限时 1 小时；omlx / macmon / mlx-serve 与 omlx 的 python 临时 pin 住（升了会让防火墙放行失效），升完去 codex / agy 隔离标记 ([mac-fleet](reference/mac-fleet.md)) |
| 2026-12-19 | **三台 codex 默认改走网关的 `dgx/main`、推理档位 `max`**（用户要求，此前默认 ChatGPT）：档位实测会原样发到上游（「档位是空操作」的旧结论作废）。另下发模型清单，消掉「Model metadata not found」；Qwen Code 不动 ([mac-fleet](reference/mac-fleet.md)) |
| 2026-12-19 | **homelab 网络策略翻 enforce**（用户拍板）：10 条 CNP 从只记录改为拦截，翻前最近 10 天零 audit 判决。被拒出口 ICMP 立即失败；域名、ExternalSecret、App 同步、手动夜备（vault 快照与各库 dump）全过。oracle 仍 audit ([方案](plans/2026-11-10-cilium-network-policy.md)) |
| 2026-12-19 | **codex 默认改为直连 DGX，不经网关**（用户要求）：经网关的大请求间歇 400 `incomplete request body`，查明是 homelab 到 DGX 走 Tailscale 中继、上传慢，TensorFold 读请求体又有时限。直连少了最慢一跳但不是根治；`-p studio` 照旧经网关 ([上游](reference/litellm-upstreams.md)) |
| 2026-12-19 | **Tailscale ACL 收紧（ROADMAP #25）**：服务器之间从 `*:*` 改为按实测流量逐条放行，运维终端（M5、手机）全通，agent 主机（M2 / Studio）只给两个集群的 6443；策略里带 policy tests，`just validate` 上线前在 Tailscale 侧跑。上线后正反向端口检查、ClusterMesh、cilium-health、远程写、抓取与告警全部正常 ([规则表](reference/tailscale-network.md#tailscale-tags-and-acl)) |
| 2026-12-19 | **pve 拦掉 NAT 后的 VM 访问 106 的 NFS**（ROADMAP #28 第一步）：k8s-node 经 pve NAT 出去也是 `.4`，106 分不出它和 pve；k8s-node 不挂 NFS，在 pve 的 FORWARD 上丢 `10.10.10.0/24 → 106:2049`。同时试过把 `/storage` 导出收到 `.4`，worker 的媒体卷当场 ESTALE，约 90 秒后回滚（[storage.md](reference/storage.md)） |
| 2026-12-20 | **Tailscale 节点全部去 tag**：worker、storage、node0 用 `--force-reauth` 转成用户设备（IP 不变、全程在线），现在看得见共享进来的 DGX。入网 key 不再由 Terraform 托管（OAuth client 签不出无 tag 的 key），role 改为已入网不要 key、未入网交互登录 ([tailscale-network.md](reference/tailscale-network.md)) |
| 2026-12-20 | **vps-1 上主机防火墙与 fail2ban**：ufw 入站默认拒绝，只放 22/tcp、41641/udp 与 `tailscale0`；fail2ban 的 sshd jail 封 1 小时、重复违规加倍，tailnet 地址段永不封。公网侧实测只通 22、手动触发封禁走通 ([security.md](reference/security.md)) |
| 2026-12-20 | **vps-1 纳入补丁与验收的 IaC**：`os-patch`（装 107 个包、内核 15→48、重启后自动验收）、`auto-upgrades`（只装 -security）、`verify`（随时可跑的只读验收）、`host-hygiene`（去掉镜像残留的 eth1 声明）；k3s 三台与两台宿主无待装包 / 仅同系列例行补丁 ([os-patching.md](runbooks/os-patching.md)) |
| 2026-12-20 | **vps-1 接入 Prometheus**：自带 node_exporter 只监听 Tailscale 地址（`just vps-ansible node-exporter`），ACL 加 grant J，独立 job `node-exporter-vps-1`，磁盘告警并入 `MetalNodeFilesystem*` 并补单测；实测无 CPU steal ([observability-multicluster.md](reference/observability-multicluster.md)) |
| 2026-12-20 | **oracle 内存右尺寸（小幅）**：trivy-server / tempo-query / ESO cert-controller 的 request 按 7d 峰值×1.15 下调；ArgoCD controller 的 request 是有意抬高的，勿动；SBOM 关停未做（影响未知，需先实测） |
| 2026-12-20 | **llm.meirong.dev 的公网路由与 DNS 迁到 oracle**：删家里的 HTTPRoute、加 oracle 的；两个 external-dns 都 upsert-only，Cloudflare 上的旧 CNAME/TXT 手工删；`litellm-availability` SLO 随之搬到 oracle 组（[计划 §4](reference/litellm-gateway.md)) |
| 2026-12-20 | **vps-1 作为 edge agent 加入 oracle-k3s**：2GB 小节点，带污点与 `node-class=edge` 标签，3 个容忍一切的 DaemonSet 用 nodeAffinity、trivy 节点扫描用 excludeNodes 排除；ACL 加 grant L/M/N，剧本 `just vps-ansible k3s-agent` ([剧本](../cloud/vps-1/ansible/playbooks/k3s-agent.yaml)) |
| 2026-12-20 | **edge 节点的注册闸与污点隔离**：oracle 加 VAP `node-registration-allowlist`（Deny），三个 DaemonSet 不再「容忍一切」，改靠不可篡改的污点。Cilium 节点间加密评估后不开（[ADR](decisions/cilium-wireguard-not-enabled.md)） |
| 2026-12-20 | **oracle 网络策略翻 enforce（ROADMAP #24，用户拍板）**：14 条策略改为拦截，翻前 72h 的 2 组 audit 判决都已解释；`deploy-cilium` 后 ClusterMesh 断，补 `connect-clustermesh` 恢复。域名、ESO、ArgoCD、夜备、LiteLLM 各上游全过；pod 间被拒是静默丢包（[方案](plans/2026-11-10-cilium-network-policy.md)） |
| 2026-12-20 | **LiteLLM 迁到 oracle（node0）并直升 v1.114.2**：用户允许停机，老实例停用、库原样保留作回退；homelab 的 `litellm` Service / NodePort 31400 由 nginx TCP 转发接到 node0；SpendLogs 不迁、新库留 14 天 ([计划](reference/litellm-gateway.md))
| 2026-12-20 | **LiteLLM 退役 homelab 侧全部残留**：老库（约 2.9GB）、Vault 的 homelab `litellm` 角色（先吊销租约再删）、备份里的 dump、ACL 的两条 31400 授权（tests 改 deny 回归）；同一请求连打 8 次全 200。迁移留下的坑见 [litellm-gateway.md 坑 D](reference/litellm-gateway.md)，方案已删 |
| 2026-12-21 | **各推理引擎用量进每日概览**：日报多一节「🤖 推理」，滚动 24h：DGX（TensorFold / vLLM 两族都查，换栈不会让这节静默消失）的请求、token、缓存命中、首 token / 整请求延迟、并发与 KV 峰值，两台 Mac 的 OMLX 按模型的请求 / token / 解码速度；DGX 有失败请求、OMLX 快照停更、引擎没有指标才进「需要注意」。顺带去掉主机行里那个只对 OMLX 生效、且 vLLM 备选早已失效的「推理 N 次」。LiteLLM 网关与 M2 mlx-serve 没有 Prometheus 指标，不在这一节 |
| 2026-12-20 | **Cloudflare 流量进每日概览**：cf-analytics-exporter 新增全站字节 / 请求 / 缓存命中与各域名字节（两问独立容错，不连累访客数），日报多一节「📡 流量」；12-19 实测 5.1 GB、缓存字节命中 87%（请求仅 26%）。全站字节超前 7 天均值 3× 且多出 5 GB 才进「需要注意」 |
| 2026-12-21 | **Trivy 扫描调度不上（oracle）**：节点按 requests 只剩 ~748Mi，多容器负载扫描 pod（容器/init 各一个 Trivy 容器）3–4 × 256Mi 全 Pending 到 20m DeadlineExceeded，四个负载反复触发 `TrivyScanJobFailed`；requests 降到 128Mi（[trivy-cve-ops ⑥](reference/trivy-cve-ops.md)）。另记 node-collector 的 `excludeNodes` 只在 operator 启动时读，改完要重启才生效 |
| 2026-12-22 | **MacBook Pro M3 Pro / 18G 顶替坏掉的 M2**：inventory 新主机 `mbp-m3-pro`（经 Tailscale IP 连）；软件环境、agent CLI、herdr 远端、node-exporter、macmon 在 M3 上跑通。18G 不进 mlx / ltx；macmon 压测后验收改看 CPU 温度，`ssh-key-only` 适配 macOS 27.3 的 `sshd -T` ([mac-fleet.md](reference/mac-fleet.md)) |
| 2026-12-22 | **清理损坏的 M2**：inventory 13 个组、Prometheus 四个 target 与它专属的丢弃规则、Tailscale ACL（别名、三条授权、tests）、各文档与脚本注释里的 M2 现状陈述都已移除；LiteLLM 的 `m2/*` 路由与 Vault / ESO 项留着待决，ZITADEL `svc-agent-m2` 与 Tailscale 设备要在 IaC 之外手工清 ([mac-fleet.md](reference/mac-fleet.md)) |
| 2026-12-22 | **M3 上的 OMLX 接手 M2 的语音/向量模型**：装 OMLX 并下载网关里接线的四个模型（Embedding-4B、ASR-1.7B、两个 TTS，约 8.5 GiB），上限 10 GiB；embedding 2560 维、TTS→ASR 中英回环一字不差。playbook 补 `brew trust`、替 formula 答 `y`；网关与 ACL 还没切 ([mac-fleet.md](reference/mac-fleet.md)) |
| 2026-12-22 | **OMLX 的模型与设置纳入 IaC，并核对 Studio 实际状态**：新增 `vars/omlx-models.yaml` + `just omlx-models`（只增不删，`--check` 看差异，走 admin API 不重启），Studio 零差异、M3 下载 / 平铺 / 纠偏全跑通；Studio 的 Qwen4 实为 oQ4e 4-bit 包（35GB），文档里的「未量化 111GB」已更正；两台 OMLX 均为最新 0.8.8 ([mac-fleet.md](reference/mac-fleet.md)) |
| 2026-12-22 | **M3 上 mlx-serve 跑 FLUX.2 klein 4B 4-bit**：`mlx_serve` 组接入 M3，内存上限按主机给（6G）；新增 `hf_fetch.py` 声明式下载（`mlx-serve pull` 认不了 mflux 布局）；OMLX 上限 10→6G 以免同驻出图大量换页；中文画字实测是乱码，网关未切 ([mac-fleet.md](reference/mac-fleet.md)) |
| 2026-12-22 | **网关的 OMLX 四个别名切到 M3**：`api_base`、oracle egress、ACL（node0、k8s-node、worker → m3:8000）、Prometheus `omlx-*` 抓取都改指 M3，别名与模型 ID 不变；`m2/*` 文生图 / 视频仍无后端。上线依赖 M3 的防火墙放行、禁睡眠、ACL apply ([litellm-upstreams.md](reference/litellm-upstreams.md)) |
| 2026-12-22 | **网关加 `m3/flux.2-klein-4b`**：M3 的 mlx-serve 经 `tailscale serve`（由 `just mlx-serve` 建）暴露，ACL 放行 node0 → m3:11234；画不了中文字；`LITELLM_VK` 白名单要手动加 ([litellm-upstreams.md](reference/litellm-upstreams.md)) |
| 2026-12-22 | **Studio 重启后 Tailscale 自动连上**：App 自动更新丢了 VPN On Demand，三次重启 App 都起来了、隧道都没连。新增 `just tailscale-autoconnect`，登录时没连就补连（[macbook/ansible](../macbook/ansible/README.md)） |
| 2026-12-23 | **Studio 装 mlx-serve 跑 LTX-2.5 4-bit 文生视频，只在本机用**：`mlx_serve` 组加 `mac-studio`（上限 60G、本机随机 key、不开 tailnet 转发）；评估 MiniMax-H3 后撤下（慢约 2 倍、对话降速更狠、许可证限地区）([mac-fleet.md](reference/mac-fleet.md)) |
| 2026-12-23 | **Studio 的 LTX 开 tailnet 直连（:11234）**：去掉 `mlxs_tailnet_forward: false`，剧本建 `tailscale serve`；仍不进网关；只有 `mbpm5` / `phone` 够得着（`*:*`），ACL tests 新增 studio:11234 的 accept / deny 守着服务器角色；key 仍是 Studio 本机随机值；附 `ltx_client.py` 出 mp4 ([mac-fleet.md](reference/mac-fleet.md)) |
| 2026-12-23 | **清掉 M2 的网关残留，出图别名改叫 `macpro/flux.2-klein-4b`**：删 `m2/*` 两条路由、`ltx-serve` 剧本与 `ltx_serve` 组；OpenMAIC 出图改指 klein、不再配出片。☠️ 新别名要手动加进 `LITELLM_VK` 与 `openmaic` 的白名单 ([litellm-upstreams.md](reference/litellm-upstreams.md)) |
| 2026-12-23 | **M3 可以接手开发**：dotfiles 按 `role=agent` 下发，`~/projects` 从 Studio 一次性复制（逐仓库核对分支、stash 与未提交改动），之后两边只走 git；homelab 集群的只读身份还没建（[mac-fleet.md](reference/mac-fleet.md)） |
| 2026-12-24 | **oracle 观测链入口白名单转 enforce，NodePort 只在 tailnet 地址提供**：`cilium.yaml` 加 `nodePort.addresses`（两台节点的合法调用方都走 Tailscale 地址），观测链与 opencost 结束 audit 灰度 ([方案 §7.6](plans/2026-11-10-cilium-network-policy.md)) |
| 2026-12-27 | **Studio 并排试用 Muse Glimmer 1.5（未进网关）**：Meta 官方 QAD INT4 原码重排的 MLX 4-bit + DFlash2 草稿，实占 19 GB；工具调用、识图、思考档全收，但稠密模型中文解码与预填充约慢 4 倍 ([mac-fleet.md](reference/mac-fleet.md)) |
| 2026-12-27 | **代理池方案收敛并在 `vps-1` → DGX 验证跨账户共享出口**：`vps-1` 部署 `sing-box`（仅听 Tailscale `:18080` + 路由/内核 `uid-owner` 双重私网封禁），ACL 放 `autogroup:shared → vps-1:18080`；DGX 实测仅单口可达、SSRF 回 502、HF 连通（`DERP(lax)` ~25 KB/s）([方案](plans/2026-12-20-multi-country-egress-proxy-pool.md)) |
| 2026-12-27 | **`DGX S1/S2` 部署本机 `sing-box` 白名单分流代理并启用 `vps-1:443` Reality 直连**：`vps-1` 增开公网 `VLESS + Reality`（仍受双重 SSRF 封禁），两台 DGX 本机 `sing-box` 切换直连后晚高峰从 `DERP` 9–18 KB/s 跃升至 `3.1–6.04 MiB/s（50.7 Mbps）`，国内分流保持 `24.2 MB/s` ([用法](reference/egress-proxy.md)) |
| 2026-12-27 | **`oracle-k3s` 上线日本备用出口 `oracle-egress-proxy`，DGX 升级主 US 备 JP 双节点**：OCI 开 `443/tcp` + 原生 `firewalld` policy（零 direct 规则），GitOps 非 `hostNetwork` `bulk` Pod 叠加 Cilium 拒私网 CNP；DGX 用 `selector` 默认走 US、`proxy_switch jp` 热切，7/7 SSRF 全拒 ([ADR](decisions/oracle-egress-proxy-inbound-443.md)) |
| 2026-12-27 | **出口代理加固与告警**：`vps-1` 剧本加 Reality 完整性断言（去掉静默默认值）、自管 BBR、内存封顶、内核守卫实连验收；新增 vps-1 sing-box 非 active / 未纳管与 node0 月出站推算超 4 TB 三条告警；`oracle-jp` 去掉 tcpSocket 探针与日志色码 ([ADR](decisions/oracle-egress-proxy-inbound-443.md)) |
| 2026-12-29 | **`studio/main` 换成 Muse Glimmer 1.5**，也设为 Studio OMLX 的默认模型；Qwen4 留作回退。它关不掉思考，xiaogpt 与 calibre 改带 `reasoning_effort: low`，否则正文为空 ([litellm-upstreams.md](reference/litellm-upstreams.md)) |
| 2026-12-29 | **全仓文档对照代码与线上核了一遍**：改掉过期的地址、集群归属与操作步骤，DNS 恢复、入口切换、homelab / oracle 重建、DGX 换模型几份 runbook 按现状重写；删掉重复表格、易变数字和历史经过（[文档索引](README.md)） |
| 2026-12-29 | **Aiven 外部 PostgreSQL 退役**：没有任何应用用过它，服务已 `terraform destroy`，`aiven/` 目录与各处引用一并删除。应用库只剩集群内的 `apps-pg` / `zitadel-pg`（[storage.md](reference/storage.md)） |
| 2026-12-29 | **删掉书库旧作业 `metadata-enrich`**：它是带 TTL 的裸 Job，被清掉后 ArgoCD 又会重建，等于每周重跑一次，给缺出版日期的书填上文件时间 ([calibre-metadata.md](reference/calibre-metadata.md)) |
| 2026-12-29 | **homelab DNS 配置只剩一份**：装机与 `just fix-dns` 共用 `k8s/ansible/tasks/node-dns.yaml`，`homelab-recover` 改为把 CoreDNS 上游恢复成 `/etc/resolv.conf`，不再指向这个网段到不了的公网解析器 ([排障](runbooks/dns-network-failure-recovery.md)) |
| 2026-12-29 | **采集、备份与 terraform 的小修**：homelab 的 cloudflared 计数器补上 `_total`，与 oracle 同名（[隧道指标](reference/cloudflare-tunnel-observability.md)）；OMLX 内核指标换成现在的名字；oracle 备份补上 `*.db-journal`；Cloudflare 两个 root 的 token 只走环境变量 |
| 2026-12-30 | **node0 开 zram 交换**：两次整机卡死都是没有 swap 时匿名内存挤掉页缓存、在限速的启动盘上颠簸。现在容器以外的进程（k3s 自身、shim、系统服务）可以把冷页压缩进内存，容器仍是 NoSwap，不重启 k3s；剧本 `just oracle apply-zram-swap`，新告警 `OracleNode0SwapLow`，`verify-node` 加查 zram 与 `failSwapOn` ([ADR](decisions/oracle-node0-zram-swap.md)) |
| 2026-12-31 | **node0 的 kine 库锁在内存里**：12-13 以来 k3s 自己的每次重启都是 kine 压缩超过 5 秒、整个进程退出（要删的大行不在页缓存里，只能从网络盘逐页读）。`vmtouch -l` 锁住 state.db、每天重锁，cilium / ESO 升级前先读一遍兜底；剧本 `just oracle apply-kine-db-lock`，`verify-node` 加查 ([ADR](decisions/oracle-node0-kine-db-mlock.md)) |
| 2026-12-31 | **k3s 重启与 kine 慢语句告警**：`K3sServerRestarted`、`KineCompactionSlow`（压缩语句慢于 2 秒）、`KineDatastoreStalled`（任何语句慢于 8 秒），两个集群；node0 另有 `OracleNode0KineDBNotLocked`。阈值按 node0 8 天的 kine 慢语句日志定；oracle 采集器多留 k3s 启动时刻与 CPU、kine 库大小和 1.024 秒以上的桶 |
| 2026-12-31 | **RSSHub（连同 browserless、redis）退役**：日志里只剩健康检查，miniflux 里唯一走它的订阅 04-01 起就没再抓过。三个 Deployment、两条入口规则、Tetragon 与 Trivy 里只为它们留的放行一并删掉，miniflux 留着；oracle 少约 1.4Gi requests。要用时 revert 这次提交 |
| 2026-12-31 | **Nakama 与 Godot 游戏大厅下线**：几乎没有真实访问。两个 Deployment、三个域名的路由、状态页的两个探活、首页的两张卡片和 apps-pg 入口白名单里的 nakama 一并删掉；`nakama` 库、它的 Vault 凭据角色和每晚的 pg_dump 都留着，要用时 revert 这次提交即可原样恢复 |
| 2026-12-31 | **xiaogpt 退役**：12-07 起就是 0 副本。清单只留数据卷（带 `Prune=false`，登录用的 token 文件也在 restic 里），Vault 路径和网关里的 key 没动；要用时 revert 这次提交 |
| 2026-12-31 | **删掉一直查不到数据的告警分支与看板面板**：DGX 卡死告警里的两个 pair 指标分支（12-19 换的引擎不再导出）和看板上对应的两块，请求结果改看失败与拒绝计数；Kyverno 看板换成 ValidatingPolicy 的新指标；`SecretStoreNotReady` 删掉（两个集群都没有 SecretStore） |
| 2026-12-31 | **os-patch 清掉 edge 内核轨道，并加内核系列闸门**：k8s-node 装着 `-edge` 内核元包，无人值守升级把它抬到 7.3，重启就会换内核系列。剧本先模拟清除、核对只删 edge 包再动手；重启前内核系列会变就停（`-e os_patch_allow_series_change=true` 放行）。当晚五台主机按剧本补丁、逐台重启 |
| 2026-12-31 | **网络策略第二批（对外应用的入口白名单）定为不做**：提前做它的理由对照 Cilium 官方威胁模型不成立，灰度与维护代价不小，演练价值第一批已拿到；本地分支 `netpol-wave2` 删掉，WireGuard ADR 的理由 2 一并更正（[方案 §7.6](plans/2026-11-10-cilium-network-policy.md)） |
| 2026-12-31 | **node0 用 atop 记逐进程的资源历史**：两次短时内存挤压都没查出是谁占的，cAdvisor 只有容器、sar 只有整机。atop 每 30 秒记一次全部进程与 cgroup（期间退出的靠进程记账补上），留 7 天；剧本 `just oracle apply-atop`，`verify-node` 加查（[查法](reference/k8s-qos-resource-management.md)） |

### 审计与清理（历史）

| 时间 | 内容 |
|------|------|
| 2026-07-07 | repo↔集群一致性清零：helm pin 对齐、homelab postgres 残留移除、ReferenceGrant v1beta1、gotify-bridge 双 App 争抢去重 |
| 2026-07-12 | 双集群清理审计：孤儿 Job×7 / 0 副本 RS×97 / 未用镜像 ≈19G；**falco inotify 根因修复**（默认 `max_user_instances` 128 导致崩了 23 天）([security.md](reference/security.md)) |
| 2026-07-12 | justfile 卫生：`deploy-prometheus` 双 `--version` 去重、`loki_version` 对齐 ArgoCD、Kopia 退役残留清除 |
| 2026-07-12 | 仓库级第二轮审计：**`sync-ebooks.sh` 真实 bug**（checksum 在孤儿 NFS 快照副本上核对，全程报绿但书从未入库）· PSA 清单漂移补 `kube-bench` · 死链修正 · 6 个 terraform root 的 lock 文件纳入版本控制 |
| 2026-07-12 | **Tailscale 根因修复**：mbpm5 停止广播 `192.168.50.0/24`，pve 保留为唯一 subnet router。`nfs-lan-route` ip-rule 经实测裁定**永久保留** ([tailscale-network.md](reference/tailscale-network.md)) |
| 2026-07-18 | **Vault 孤儿 secret 清理**：交叉核对后销毁 4 个无消费者的 path，剩余 16 个全部有消费者。⚠️ `secret/homelab/zitadel` 是活的，别和已删的 `zitadel-oidc` 搞混 |
| 2026-07-31 | 本地明文 Vault 清单 `vault_values.md` 实际删除。⚠️ 此前 07-18 就声明"已删除"但文件一直在磁盘上。它是 gitignored 的，**删除不产生 diff，所以声明落空没人发现** ([security.md §4](reference/security.md)) |
| 2026-08-03 | **ArgoCD Image Updater 退役**：0 个 CR、空转数月的控制器卸载，旧式注解一并移除。机制文档保留 ([决策](decisions/argocd-image-updater.md)) |
| 2026-08-06 | **oracle VM 清理**：`crictl rmi --prune` 删 32 个死镜像，回收 9GB。积压原因是镜像 GC 为阈值触发（磁盘 85%）而实际才 37%，**从未跑过** ([清理表](runbooks/stateful-service-cross-cluster-migration.md)) |
| 2026-08-06 | **image-updater 残留凭据清除**：退役 3 天后 kustomize 树里仍在**每分钟从 Vault 拉一次 GitHub 凭据**，产出两个无人消费的 Secret |
| 2026-08-06 | **孤儿资源复跑**（控制面迁 oracle 后首次双集群跑）：信号面各 6 条，**真孤儿 0 条**。另汇总 4 条永久孤儿（不入 git 的 bootstrap 依赖），刻意不进 ignore，那份清单就是「从 Git 重建会缺什么」([决策](decisions/orphaned-resources.md)) |
| 2026-08-13 | **月度恢复演练自动化**（原 #6）：`restic-restore-drill` CronJob 每月真恢复 + 8 条判据，配 3 条告警。☠️ 判据敏感度用损坏数据逐条实测，7 种坏法全判出 ([storage.md](reference/storage.md)) |
| 2026-08-13 | **版本配对 CI**：`check-version-pairs.py` 的 V1-V3，六个破坏场景实测全判红 ([规则](reference/manifest-safety-checks.md)) |
| 2026-08-14 | **信息管道（Miniflux→KaraKeep）退役**：两个 Deployment + 路由 + 监控 + 备份白名单全删，Miniflux/RSSHub 保留；释放 oracle ~1Gi requests |
| 2026-09-09 | **文档结构简化**：`plans/` 扁平化 · 4 篇非现状方案进 `archive/` · 5 组双份文档合并 · `observability-otel-logging.md` 并入 `observability-multicluster.md` · R4 改成五个 emoji 标记。173 → 161 篇 ([规则](RULES.md)) |
| 2026-09-19 | **DGX 换栈全线跟进，换的不只是模型名**：主力换成 SGLang `qwen3.8-27b-sglang`，模型名、端点 `:8000`→`:8888`、指标前缀 `vllm:`→`sglang:` 全改。☠️ 前缀过期是双重静默；SGLang 接受任意 model 名，请求成功不能证明名字写对 ([SOP](runbooks/dgx-model-swap-homelab-followup.md) · [网关](reference/litellm-gateway.md) · [决策](decisions/litellm-llm-gateway.md)) |
| 2026-09-19 | **换栈收尾三件事**：① 网关兜底链从 08-01 落地起没生效过（`fallbacks` 放错位置，LiteLLM 只认顶层 `router_settings`）② key 白名单不约束兜底跳转，窄 key 不必为兜底放宽 ③ Open Notebook 删死条目，判据是直查 SurrealDB ([网关坑 A/A2](reference/litellm-gateway.md) · [决策修订](decisions/litellm-llm-gateway.md) · [Open Notebook](reference/open-notebook.md)) |
| 2026-12-02 | **ZITADEL 孤儿 OIDC 应用 `bifrost-admin` 删除**：旧 LLM 网关的 oauth2-proxy 用的，网关 08-08 退役后还留着能用的 client 凭据。删前核实无人引用（仓库、两集群工作负载、Vault 都没有；回调页 404），删后 authorize 返回 `App.NotFound` ([identity.md](reference/identity.md)) |
| 2026-12-02 | **Vault 孤儿路径再清两条**：`homelab/litellm-nvidia`（10-04 删 NVIDIA 路由时 Vault 里的 key 漏删了）与 `homelab/github`（03-08 写入的 PAT，无任何引用，疑为 image-updater 遗留）。全部 KV 路径逐条对过仓库引用，剩下的都有消费方。⚠️ 两把凭据还要在提供方吊销 |
| 2026-12-04 | **pve-1 删掉闲置的 `mr` 账号**：手工建的，不归任何 playbook；带舰队公钥、无 sudo，7 月后没人登录过，但它的 uid 1000 经 NFS（`no_all_squash`）就是 106 上 `/storage/backups` 的属主。106 上的同名账号归 `storage-playbook`，没动 |
| 2026-12-04 | **`secret/homelab/restic` 删掉 5 个无消费方的键**（v4）：`repo_url_*` / `repo_host_*` 四个，外加 `ssh_private_key`，它和在用的 `ssh_private_key_b64` 是同一把 key 的未编码副本。两集群 ESO 重同步后 Secret 哈希不变 |
| 2026-12-04 | **106 的 NFS 不再对 tailnet 开放**：ZFS 上手工设的 `sharenfs=rw` 把 `/storage/restic` 等导出给任意地址，oracle 经 tailnet 就能挂上备份仓库。已关掉并由 playbook 强制，同时删掉 M2 那一行、calibre 从 `*` 收到局域网。oracle 挂载一律 `access denied`，pve 备份与 5 个媒体挂载不受影响 |
| 2026-12-04 | **106 能看到局域网设备的真实地址了**：家里路由器的出站伪装规则没限定出口，经它转发的局域网连接源地址都被改成 `.1`，106 上按 IP 分不清是 pve 还是 Wi-Fi 设备。在路由器上手工插了一条「局域网互访不伪装」的规则，不持久，重启即失效（[storage.md](reference/storage.md)） |
| 2026-12-05 | **M2 / Studio 的 OMLX 升到 0.8.5**：M2 12-02 brew 升了没重启，向量模型加载失败三天（Open Notebook 的 embedding），已恢复；Studio 原来还在跑 0.7.3。`just omlx` 在 M2 上被它的 `~/.netrc` 弄坏，playbook 改为不读 netrc。0.8 起 `reasoning_effort: none/off` 在 Studio 上真能关思考（[litellm-upstreams.md](reference/litellm-upstreams.md)） |
| 2026-12-05 | **M2 的 macmon 抓取断了三天**：进程还跑着 0.11.0，那版 serve 会只接连接不应答（上游 0.12.0 修）。`just macmon` 现在发现进程落后就重启。新版又被应用防火墙挂起：放行按签名认，升级就失效，`just firewall` 改为签名变了就重加，OMLX 的 Python.app 放行也收进仓库 |
