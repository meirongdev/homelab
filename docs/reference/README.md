# Reference

> 当前生效的架构事实 source of truth。所有文档中的命令必须注明执行上下文 (cluster/path)。

## 生效事实

改架构就必须同步这些文档。

### 全景入口

- [tech-stack.md](tech-stack.md) — **技术栈全景**：每个组件解决什么问题、在这套系统里的特殊之处、
  配置与版本钉在哪（真相源地图）、以及故意没装什么。不熟悉这套栈从这里开始，也可当「我该去改哪个文件」查

### 命名与用语

- [terminology.md](terminology.md) — **术语与命名正典唯一真相源**：标识符 vs 散文用语的分界、
  ☠️ 同一个集群在 6 个层各有不同官方名（context `k3s-homelab` 但 Cilium/ArgoCD/指标那层叫
  `homelab`）、`oracle-k3s` 同时是集群名和节点名、"单节点"/"NFS 已退役"的确切范围。
  CI 由 `scripts/check-terminology.py` 强制 T1-T3

### 服务与应用

- [services.md](services.md) — **服务清单唯一真相源**（哪个服务在哪个集群/ns/域名）+ 按服务的运维备忘
- [open-notebook.md](open-notebook.md) — AI 研读知识库：部署形态、模型接线（DGX + Mac OMLX）、配置真相源地图、备份口径
- [litellm-gateway.md](litellm-gateway.md) — LLM 网关运维事实。☠️ **配置真相源分两半**：模型/路由在 git，
  虚拟 key 的模型白名单在 Postgres，改别名不同步改 key 就「配置正确 + 调用全挂」。
  另含自动降级、按 key 分首选、`/v1/models` 为何会自查误判、按 key 查用量与来源 IP、对外发 key
- [litellm-upstreams.md](litellm-upstreams.md) — 网关背后的上游与兼容层：DGX 主力栈（☠️ 对外别名与实际模型刻意不一致）、
  Mac Studio、思维链模型的 `max_tokens` 陷阱、codex / DGX 两个兼容 hook、OpenRouter 免费模型怎么查
- [jobs-sg.md](jobs-sg.md) — SG 岗位周报：独立 ns + 3 个 CronJob、digest 固定、备份两条路径、bootstrap 依赖
- [jobs-sg-enrich.md](jobs-sg-enrich.md) — jobs-sg 的 LLM 富化：经网关的 `dgx/main` 打 DGX、超时与并发、关 reasoning 啃积压、`reasoning_effort` 封顶
- [jobs-sg-classification.md](jobs-sg-classification.md) — jobs-sg 分类与技术栈口径：`reclassify` / `retech` / `report --week` 离线重算的红线、别名表规则、`work_mode` 口径
- [calibre-metadata.md](calibre-metadata.md) — 书库元数据：覆盖率实测、mtime 冒充出版日期（487 本）、回补匹配门与判据、拿不到书评/评分的边界

### 网络

- [networking-ingress.md](networking-ingress.md) — 入口链路（Tunnel → Cilium Gateway）、HTTPRoute 约定、external-dns DNS 自动化、节点地址速查
- [tailscale-network.md](tailscale-network.md) — 双集群互联（Tailscale 只做 node underlay、pod 走 ClusterMesh VXLAN）+ 路由踩坑（fwmark 撞车 1/256 抽签）
- [egress-proxy.md](egress-proxy.md) — DGX 出口代理现状：两个出口（`vps-1` 宿主 sing-box 主用 / `oracle-jp` Pod 备用）、DGX 本机客户端端口与用法、手动主备切换、变更影响、告警与撤权
- [cloudflare-tunnel-observability.md](cloudflare-tunnel-observability.md) — Tunnel + Gateway 流量可观测（能看到什么、看不到什么）
- [public-traffic-analysis.md](public-traffic-analysis.md) — 公网访问分析**唯一真相源**：谁在访问哪个域名、来源分类法（真人/爬虫/自建监控）与可信度、☠️ 自建监控占请求 45%、PromQL 配方、免费版能力边界、按文章（path）的访问量与它的长期表

### 可观测

- [observability-multicluster.md](observability-multicluster.md) — 采集侧唯一真相源：日志/指标/追踪三条跨集群管线 + 应用接日志的 4 种模式 + 排障（含 dgx-spark/macbook 外部主机与 SMART 采集）
- [observability-alerting-slo.md](observability-alerting-slo.md) — 告警路由（Telegram）与覆盖盲区、Dashboards 组织约定、SLI/SLO（Sloth）
- [omlx-inference-metrics.md](omlx-inference-metrics.md) — Mac OMLX 推理指标：**无原生 `/metrics`**，靠
  json-exporter + node_exporter textfile 两条互补链路。☠️ 累计平均 TPS 不是当前速度；两套计数器同名不同义
- [dead-mans-switch.md](dead-mans-switch.md) — 唯一判定方不与被监控方共命运的告警：目的、6 跳链路、覆盖矩阵与三处失明盲区、演练程序
- [k8s-qos-resource-management.md](k8s-qos-resource-management.md) — 资源配额与 QoS 约定
- [cronjob-fleet.md](cronjob-fleet.md) — CronJob 舰队不变量、ResourceQuota 口径（`pods` vs `count/pods`）、Job 告警覆盖矩阵
- [cost-and-rightsizing.md](cost-and-rightsizing.md) — OpenCost 成本归因 + KRR 右尺寸（定价模型、指标语义、运维操作）

### 硬件与功耗

- [homelab-host-power-thermal.md](homelab-host-power-thermal.md) — homelab 宿主功耗/散热事实 + 降温度抓手（AGENTS/security 硬约束唯一真相源）
- [mac-fleet.md](mac-fleet.md) — Apple Silicon Mac 舰队（M3 / Studio / M5 / Air）的分组边界、OMLX/DFlash2 模型配置与实测、`herdr` 派活、开发环境边界、无头系统更新与防火墙 CDHash 机制

### 安全与身份

- [security.md](security.md) — 纵深防御 11 层逐层状态 + 威胁覆盖矩阵。⚠️ 第 9 层网络**只到可见性**：全局 audit 下全部网络策略
  （22 条定向 CNP、IMDS 的 CCNP、readlist Job 的零出口）都只记录不拦截
- [admission-control.md](admission-control.md) — 准入：PSA 等级矩阵与两条下发路径、Kyverno 4 条 CEL 策略（fail-open 的真实语义、Audit→Deny 的分母、关着的豁免通道）、LimitRange / ResourceQuota 覆盖表
- [tetragon-runtime-detection.md](tetragon-runtime-detection.md) — 运行时检测（两集群 Tetragon）：只观察不拦截、Loki ruler 四条检测告警与精确放行、换内核闸门、两个方向的验证方法、☠️ argv 里的密钥会进 Loki
- [host-security-monitoring.md](host-security-monitoring.md) — 宿主层（两台 PVE + 三台 k8s 节点）：补丁状态 / auditd / Lynis / Trivy rootfs 的指标与 13 条告警、采集器自身失效的四条兜底、auditd 规则文件必须排在发行版 audit.rules 之后
- [trivy-cve-ops.md](trivy-cve-ops.md) — Trivy Operator 配置真相 + 告警语义 + **七类静默失败**（TTL 卡吞吐 / ignoreFile 不触发重扫 / arm64-only 扫不了 / Docker Hub 限流不自愈 / 0 副本 ReplicaSet 报告不衰减 / 扫描 Job 被时限杀掉 / 新镜像首扫 OOM）+ 覆盖率体检
- [identity.md](identity.md) — ZITADEL 部署形态（HelmChart CR + CNPG）、各应用原生 OIDC 接入、Vault 与 kubectl 的人员登录、agent 只读身份、MFA、GitHub 联邦 IdP
- [credentials.md](credentials.md) — **凭据地图唯一真相源**：每把凭据存在哪、怎么拿、哪类执行端能拿（M5 人员 / agent 主机 / CI）；
  agent 的规矩（拿不到就停、不找替代凭据、☠️ break-glass 只能由人发起）；provider token 只在 M5、丢了怎么重建

### 存储与备份

- [storage.md](storage.md) — 全 `local-path` 布局、NFS 退役事实与故障签名、PVC 清单与迁移程序、restic 备份设计

### 基础设施即代码（Terraform）

- [terraform-state.md](terraform-state.md) — 全部 root 的 state 在 R2 桶 `homelab-tfstate`（S3 backend + `use_lockfile`），凭据经 `scripts/tf-r2.sh` 从 Vault 现取。☠️ 裸敲 `terraform` 会因缺凭据失败；Vault 不在时的 break-glass、改动前快照与恢复

### GitOps

- [argocd-app-patterns.md](argocd-app-patterns.md) — 控制面部署形态、Application 清单（按 project 分组）与备注、pattern 对比、新增 Application 的 4 个坑
- [manifest-safety-checks.md](manifest-safety-checks.md) — CI 强制的清单规则 H1-H6 / V1-V5 / E1 + 渲染检查 + 「静态查不出、只能靠人」的那几类

### 仓库工程与 agent 工具链

- [agent-tooling.md](agent-tooling.md) — agent 上下文分层（根 `AGENTS.md` + 三个软链 + 子树局部 `AGENTS.md`）、`.agents/skills/` 统一单向软链与壳预算、☠️ opsx 已整套移除及别加回来的理由

---

> **本目录只放常青事实。** 带日期的诊断/建议（架构优化、技术债盘点、资源右尺寸建议）
> 属于快照，一律放 [`plans/`](../plans/README.md)。2026-07-31 已把 4 篇迁出。
