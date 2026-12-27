# Homelab Roadmap

> Last updated: 2026-12-28
> 本文只回答两件事：**还剩什么没做**，和**为什么不做**。做过什么在
> [CHANGELOG.md](CHANGELOG.md)（2026-09-02 拆出）。
> **实施细节不写在这里**（R8 强制开放项表格行 ≤ 300 字符）：每条只写现状/卡点/下一步，展开看链接指向的
> `plans/`、`reference/`、`decisions/`、`records/`。

---

## 开放项

> ⚠️ **oracle-k3s 已单向缩容到 2 OCPU/12GB**（2026-08-05/06，A1 无容量涨不回去），新服务按实测填 requests、非核心挂 `bulk`（[runbook](runbooks/oracle-k3s-shape-downsize.md)）。
> ⚠️ **编号是稳定标识，不是序号**（外链按 `开放项 #N` 引用）：关闭项留空号，绝不重编或复用。

| # | 项目 | 说明 |
|---|---|---|
| 1 | **离站备份** | restic 仓库 → 云（OCI/B2）；当前仅 106 本地副本，火灾/失窃即全损。待人工开云桶后补 rclone 同步（[方案](plans/2026-08-03-offsite-backup.md) · [storage.md](reference/storage.md)） |
| 3 | **DGX ×2 文件系统指标** | `node-exporter-deploy.yml` 已含 `--path.rootfs=/host`，但线上容器未重部署导致缺 `node_filesystem_size_bytes`。动作：在 `nv-dgx-spark` 重跑 `make node-exporter-deploy` |
| 5 | **DGX Spark 入编** | 两台 GB10 已统一 Docker，两引擎指标已进 `dgx-inference`；网络已定不接 ClusterMesh（[决策](decisions/dgx-clustermesh-not-adopted.md)）。剩：dcgm GPU 指标、S2 `fndgx` 进网关与双机 fallback、SLO |
| 9 | **jobs-sg 收尾** | 不阻塞服务：① 周报 Telegram 实测一次推送；② Grafana 面板；③ `closed` 寿命口径观测；④ 回调 `LLM_CONCURRENCY` 与 `LLM_RETRIES`（[jobs-sg-enrich.md](reference/jobs-sg-enrich.md)） |
| 10 | **readlist 公开面准入过滤** | 仍缺 `internal/calibre` 按 tags 筛选：非书文档照样参与打分、上榜即公网曝光。做 catalog SSR/sitemap 前须先补齐 |
| 11 | **readlist 边缘限流** | Cloudflare Free 仅 1 条限流规则（已被 auth + Excalidraw 占用）。**暂不做**：应用层已补缓存/ETag/超时，单副本只读风险可接受（[`waf.tf`](../cloudflare/terraform/waf.tf)） |
| 12 | **低优先 / 可选** | MacBook `TargetDown` 静默规则 · Cloudflare Pro WAF。（Vault 动态凭据已转 #23 实施） |
| 16 | **Proxmox 宿主层收尾** | 2026-09-09 体检遗留 6 件（API token / TFA+防火墙 / 106 sanoid+vzdump 策略 / `pve-baseline.yaml` / `bpg` provider 升级 / 106 governor），均需拍板或动凭据（[方案](plans/2026-09-09-proxmox-host-cleanup.md)） |
| 17 | **k8s-node 挪到 LAN 退役 NAT** | 根治 ip rule 5240 与经 pve 转发复杂度的源头（[tailscale-network.md](reference/tailscale-network.md)）；需动 tls-san / `k8sServiceHost` / `K3S_URL` / oracle 路由，停机变更，先立 ADR |
| 18 | **Aiven 外部库收尾** | 已 import 从未 apply，现已空闲 POWEROFF；需先填 `pg_ip_filter` 再 apply（否则封死访问），并决断 `termination_protection`、CA 校验与备份归属（[aiven/README.md](../aiven/README.md)） |
| 19 | **对标 Mafyuh/iac 余下三项** | manual-helm 四件套只对账 App / `system-upgrade-controller` / PR 渲染 diff，均改变既有边界，待拍板（[方案](plans/2026-09-26-gitops-ci-enhancements.md)） |
| 21 | **Trivy 自动化收尾** | 告警触发 agent 已接通；剩项目 skill `/trivy-triage` 待确认（原 Renovate 两项随 11-25 撤销；[决策](decisions/trivy-cve-automation.md)） |
| 23 | **Vault 去 root 与动态凭据收尾** | 12-02 已上线，两项到期可收尾：① 属主组改 NOLOGIN + 清旧 ExternalSecret/KV 静态口令；② break-glass 演练后吊销 root token 删 `vault-token`（[方案](plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md)） |
| 24 | **Cilium 网络策略观察期** | 两集群已翻 enforce（homelab 12-19、oracle 12-20）。剩：观察 7 天、首次计划内重启核 kube-system 的 `reserved:init`、手动触发 `calibre-metadata-*`；oracle 入口白名单：观测链灰度中、对外应用未推（[方案 §7.6](plans/2026-11-10-cilium-network-policy.md)）；完了回写 security.md、删方案、重评[节点间加密](decisions/cilium-wireguard-not-enabled.md) |
| 26 | **平台凭据动态化** | 阶段 A–C（106 sftp-only / 快照 SA / ArgoCD 24h token）12-04 已切，待跨过期边界复验；剩 D 夜备 SSH 证书、E k3s 引导 token、G 零散项（F 转 #29；[方案](plans/2026-12-04-dynamic-platform-credentials.md)） |
| 28 | **收窄 106 `/storage` NFS 导出** | 目标只给 pve `.4`（同为 `.4` 的 k8s-node 12-19 已在 pve 上拦）。☠️ 直接改会让 worker 已挂的媒体卷全部 ESTALE（12-19 实测）；要先停掉 worker 上 4 个媒体 pod、确认卷全卸载，再改导出、起 pod（[storage.md](reference/storage.md)） |
| 29 | **K3s 身份与权限收尾** | OIDC/审计/静态加密/agent 只读身份 12-08 已上线。剩：main 禁 force push、审计告警调噪声、M5 切 kubelogin 删 admin 证书、agent 改走 GitHub App+PR（[方案](plans/2026-12-07-k8s-identity-and-access.md)） |
| 30 | **音乐入库与离线播放** | 本机 `sync-music.sh`、worker `/storage/music` rw 导出、P0 及集群内 `music-bot`（已钉 digest 并启 `replicas: 1`）均已上线；剩 P3 手机离线缓存飞行模式验收（[方案](plans/2026-12-17-music-ingest-and-offline-playback.md)） |
| 31 | **宿主层安全监控补全** | 等外部条件：① Ubuntu 26.04 宿主 Trivy OS 扫描待上游修内存问题后开 `host_trivy_enabled`；② CIS 工具 USG 待 Ubuntu Pro 与 26.04 基准发布（[ADR](decisions/host-security-monitoring.md)） |
| 32 | **agent-sandbox 试点** | 用 kubernetes-sigs/agent-sandbox 在 homelab 控制面给 codex 开一次性沙箱：免确认跑完、只交出 patch，无集群凭据、出口只到网关与公网；并发 1。先拍板 4 点再做 P1（[方案](plans/2026-12-19-agent-sandbox-pilot.md)） |
| 33 | **多国节点出口代理池** | DGX 双出口（`vps1-us` 主用 + `oracle-jp` 备用，手动切换）已上线（[现状](reference/egress-proxy.md)）。剩：`homelab` 集群 Mihomo 网关、Mac 舰队本机客户端，以及 DGX 侧遗留项（客户端入 IaC、出口主动探测、主备切换）（[方案 §7.1](plans/2026-12-20-multi-country-egress-proxy-pool.md#71-dgx-双出口的遗留项)） |

### 已知问题（不阻塞，无人认领）

- **ClusterMesh 缺自愈**：监测与告警已闭环，2026-12-02 起承载唯一 global Service `apps-pg-vault`（断开 24h 会响 `ExternalSecretNotReadyLong`，距凭据过期还有 ~4 天，故自愈仍不划算）。重建跑 `just helm connect-clustermesh <homelab-ts>:32379 <oracle-ts>:32379`（[tailscale-network.md](reference/tailscale-network.md)）。
- **DGX 换模型提速未自动化**：仍需人工跨多处清单与 Postgres 虚拟 key 同步，四项减负方案（字面值门禁 / 契约回归 / key 卫生 / served name 与指标族消失哨兵）见 [plans/2026-09-03-dgx-model-swap-optimizations.md](plans/2026-09-03-dgx-model-swap-optimizations.md)，换栈 SOP 见 [runbooks/dgx-model-swap-homelab-followup.md](runbooks/dgx-model-swap-homelab-followup.md)。
- **DGX 新主力栈未跑独立质量闸门**：NVFP4 仅过速度与契约闸门、未独立跑 aider-polyglot，且为 uncensored 微调；回滚须四处清单 + 虚拟 key 白名单同步回退（[litellm-gateway.md](reference/litellm-gateway.md) 坑 A）。
- **homelab / M5 到 DGX 没有 Tailscale 直连**：走 DERP 中继、上传慢，DGX 读请求体又有时限，大请求会 400（codex 默认已改直连减轻）。2026-12-27 全网 9 节点实测：唯一与两台 DGX 打通 UDP 直连的是大阪 `node0`（S1 约 1.24–2.75 MB/s、S2 96ms），故迁到 oracle 的 LiteLLM 已走直连；homelab / M5 / 美西 `vps-1` 仍走公共 DERP（[上游](reference/litellm-upstreams.md) · [tailscale-network.md](reference/tailscale-network.md)）。
- **trivy-operator 的报告 TTL 只清 `VulnerabilityReport`**：0 副本 ReplicaSet 上的 ConfigAudit / ExposedSecret 报告永不自动衰减，触发告警后需删旧 rs；成因未查，判据与处置见 [trivy-cve-ops.md](reference/trivy-cve-ops.md)。

---

## 不做 / 已取消

| 项目 | 结论 |
|---|---|
| Cert-Manager (Let's Encrypt + DNS-01) | TLS 在 Cloudflare 边缘终结、集群内 HTTP，无内网直连 TLS 需求 → 纯负担 |
| Vault HA / auto-unseal | 单节点无 HA 意义；sealed 已被 ESO 告警覆盖 + 恢复路径已文档化，transit auto-unseal 要再养一个 Vault |
| Crossplane | 2026-07-07 否决：CF provider 已死 2 年、规模不匹配、控制面鸡生蛋。重评条件见 [ADR](decisions/crossplane-not-adopted.md) |
| Cilium External Workloads（NAS 入网） | 2026-03-19 取消：CRD 与 CLI 已从 Cilium 1.15+ 移除。限制 NFS 访问改用 `CiliumNetworkPolicy` + `fromCIDR` |
| 集群级网络默认拒绝 | **刻意延后**（非取消）：单用户威胁模型下横向移动收益边际低、debug 成本高；双集群走定向 CNP（#24）+ Hubble 可见性（[security.md](reference/security.md)） |
| homelab 多节点 HA / etcd 三节点 | 2026-07-04 否决：硬件不支持、单用户收益为零，走快速重建 + restic。加第二台 worker 时重评 |
| Thanos / Mimir / 指标长期化 | 2026-07-04 否决：`retention` + `retentionSize` 够用。（⚠️ 同批"LGTM 整体不搬"已推翻：Loki/Tempo 于 2026-08-02 迁 oracle） |
| storage-106 并入 homelab 集群 | ⛔ 2026-08-13 已推翻并实施：以 VM `k8s-worker-106` 入编（[ADR](decisions/storage106-as-homelab-worker.md) · [复盘](records/2026-08-13-k3s-worker-join-106.md)） |

### 待重评（触发条件已满足，结论还没重看）

☠️ **否决不是永久的，但没人盯着触发条件就等于永久。**新写否决类结论时把触发条件同时登记到此表（`check-docs.py --health` 会汇报 `⏳` 项）。

| 条目 | 触发条件 | 何时满足 | 现状 |
|---|---|---|---|
| homelab 多节点 HA / etcd 三节点 | 加第二台 worker | 2026-08-13 | ⏳ 未重评（硬件理由仍成立，但"单节点"前提已变） |
| [Crossplane](decisions/crossplane-not-adopted.md) | ADR 文末四条，满足其一 | 未满足 | ✅ 结论有效 |
| [cf-analytics 自写 exporter](decisions/cf-analytics-custom-exporter.md) | zone 升 Pro/Business，或上游支持 Free zone | 未满足 | ✅ 结论有效 |
| [DGX 不接 ClusterMesh](decisions/dgx-clustermesh-not-adopted.md) | ADR 文末条件 | 未满足 | ✅ 结论有效 |
| [Multica 邮件走 Gmail SMTP](decisions/multica-email-delivery.md) | ADR 文末条件 | 未满足 | ✅ 结论有效 |
| [OMLX 四个语音模型不采纳](decisions/omlx-speech-model-selection.md) | ADR 文末条件 | 未满足 | ✅ 结论有效 |
| [自研应用不打 chart](decisions/no-helm-chart-for-in-house-apps.md) | ADR 文末四条，满足任一 | 未满足 | ✅ 结论有效 |
| [ArgoCD project 按集群拆](decisions/argocd-project-per-cluster.md) | 要消费 orphanedResources 告警，或第三个集群入编 | 未满足 | ✅ 结论有效 |
| [跨集群高可用默认不做](decisions/multicloud-service-ha.md) | ADR 文末三条，满足其一 | 未满足 | ✅ 结论有效 |
| [宿主层不上 Wazuh / 宿主 Tetragon](decisions/host-security-monitoring.md) | ADR 文末重评条件 | 未满足 | ✅ 结论有效 |

---

## 做过什么

已完成条目统一归档在 [CHANGELOG.md](CHANGELOG.md)（按年滚动；本文只留「还没做」与「不做」）。
