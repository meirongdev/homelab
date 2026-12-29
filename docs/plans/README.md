# Plans

> **这里只放还没做完的方案。** 要知道**今天**是什么样：读 [reference/](../reference/README.md)。
> 要知道**还剩什么没做**：读 [../ROADMAP.md](../ROADMAP.md)。

2026-11-09 起 plans **做完即删**：稳定结论回写 `reference/`（事实）或 `decisions/`（取舍）后删除
plan 文件，不再归档。旧方案在 git 历史里：
`git log --diff-filter=D --name-only --oneline -- docs/plans/` 找到提交，再 `git show <commit>^:<path>`。

## 当前方案

| 日期 | 方案 | 状态 |
|------|------|------|
| 2026-12-29 | [日志管线改走 OTel 网关，节点采集再逐台换成 Fluent Bit](2026-12-29-otel-gateway-and-fluent-bit-migration.md) | 🚧 第 1 步（部署网关与采集链自监控）12-29 已上线；Loki 单次推送上限的修复与第 2 步（oracle 采集器改发网关）待推送；之后切 homelab、PVE 宿主，再换 Fluent Bit、加脱敏与审计归档 |
| 2026-12-29 | [可观测性架构重评：从需求出发、按一手资料逐项定](2026-12-29-observability-architecture-review.md) | 📐 待拍板（告警核心留 homelab；不换 Prometheus / Loki、不加网关；改进：自监控、SLO 对齐、oracle 改 Prometheus agent、采集器减量、审计锁定归档、Tempo 下线；7 个拍板点） |
| 2026-12-20 | [多国节点出口代理池：客户端可切换与链路感知选路](2026-12-20-multi-country-egress-proxy-pool.md) | 🚧 DGX 双出口（`vps1-us` / `oracle-jp`）已上线，现状在 `reference/egress-proxy.md`；待做集群单端口 Mihomo 网关、Mac 舰队本机客户端与 DGX 侧遗留项 |
| 2026-12-19 | [agent-sandbox 试点：在 homelab 给 coding agent 开一次性沙箱](2026-12-19-agent-sandbox-pilot.md) | 📐 设计（场景 A：免确认跑完只交出 patch；前置 homelab enforce 已完成；4 个拍板点；ROADMAP #32） |
| 2026-12-17 | [音乐入库与离线播放：本机整理 → 推到 106 → Navidrome → 离线客户端](2026-12-17-music-ingest-and-offline-playback.md) | 🚧 本机 P1、`106` worker `rw` export、P0 与集群内 Telegram `music-bot` 代码/清单已备妥（单测+渲染绿）；待写 Vault、push 建镜像开 `replicas: 1` 及手机验收（ROADMAP #30） |
| 2026-12-07 | [K3s 身份与权限：OIDC 人员访问、agent 只读身份、审计与准入](2026-12-07-k8s-identity-and-access.md) | 🚧 P0 ①–④、P1 ②③、P2 ①②及 ③ 的 apiserver 侧完成，P3 的 kind 演练通过（ROADMAP #29） |
| 2026-12-04 | [平台凭据动态化：夜备 SSH / Vault token、ArgoCD 纳管 token 及其余长期凭据](2026-12-04-dynamic-platform-credentials.md) | 🚧 阶段 A–C 12-04 已切换（106 收口、快照 token、ArgoCD token），12-05 跨过期边界复验；D–G 待做；ROADMAP #26 |
| 2026-12-02 | [Vault 人员 OIDC 接入与应用数据库动态凭据](2026-12-02-vault-oidc-and-dynamic-db-creds.md) | 🚧 阶段 0–1 ✅（audit 已开、人员 OIDC 已验收）；ESO 已改 SA 认证（12-09 后吊销 root）；两边动态凭据已上线，12-04 后收尾 NOLOGIN；ROADMAP #23 |
| 2026-11-10 | [Cilium 网络策略：双集群定向收口](2026-11-10-cilium-network-policy.md) | 🚧 两集群均已翻 enforce（homelab 12-19、oracle 12-20）并验收，剩 7 天观察期（ROADMAP #24） |
| 2026-09-26 | [对标 Mafyuh/iac 的 GitOps 与 CI 增强评估](2026-09-26-gitops-ci-enhancements.md) | 📐 待拍板（manual-helm 只对账 App / system-upgrade-controller / PR 渲染 diff；ROADMAP #19） |
| 2026-09-09 | [Proxmox 宿主层收尾（体检遗留六项）](2026-09-09-proxmox-host-cleanup.md) | 📐 待拍板（API token / TFA / sanoid+vzdump / pve-baseline / bpg provider / governor；ROADMAP #16） |
| 2026-09-03 | [DGX 换模型提速：事故式切换 → 改一个值 + 跑两条命令](2026-09-03-dgx-model-swap-optimizations.md) | 📐 设计（未实施；[换栈 SOP §8](../runbooks/dgx-model-swap-homelab-followup.md) 的展开） |
| 2026-08-03 | [离站备份（restic copy → 云）](2026-08-03-offsite-backup.md) | 📐 设计（等开云桶；ROADMAP #1） |

## 写新 plan

1. 路径：`docs/plans/YYYY-MM-DD-<topic>.md`（**不分子目录**）
2. 文首必须有 `日期` + `状态` + `结论`；状态取 [R4 枚举](../RULES.md#r4-状态标记)
3. **做完后把稳定结论回写 `reference/` / `decisions/`，把还有用的踩坑挪进 `records/` 或 runbook，
   再删掉这份 plan**，并从本页索引移除；指向它的链接一并改指常青文档
4. 方案被放弃时同样删除；「为什么不做」值得留的，写进 ROADMAP「不做 / 已取消」表或一份否决 ADR
5. 更新本页索引

完整规则见 [文档组织规则](../RULES.md)。
