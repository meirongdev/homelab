# Runbooks

> 可直接执行的运维操作手册（SOP）。**只收针对本 homelab 基础设施、可照抄执行的流程。**
> Last updated: 2026-12-31

| Runbook | 什么时候用 |
|---------|-----------|
| [backup-recovery.md](backup-recovery.md) | 备份运维与恢复（数据分级、restore SOP、检查清单） |
| [garage-s3.md](garage-s3.md) | Garage（S3）首次引导 layout、开桶开 key 与冒烟测试、核对夜备覆盖、从卷内快照或 restic 恢复（☠️ 无版本控制，误删只能靠 restic） |
| [db-credential-leak.md](db-credential-leak.md) | 应用数据库凭据可能泄漏：`just vault db-revoke` 吊销该 role 的全部临时用户并立即换新（role 对照表在内） |
| [vault-break-glass.md](vault-break-glass.md) | 人员 OIDC 登录用不了却需要 Vault 管理权限：用 unseal key 临时生成 root token，用完即吊销 |
| [open-notebook-ingest.md](open-notebook-ingest.md) | 把 Calibre 书库的某批书灌进 Open Notebook（按需摄取，非全量同步） |
| [multica-install.md](multica-install.md) | 安装/重建 Multica（AI 编码 agent 协作台）：Vault 先行、AppProject 手工 apply、首次引导两阶段、daemon 走 PAT |
| [readlist-bootstrap.md](readlist-bootstrap.md) | readlist 空库引导（首次上线 / `readlist-data` 丢失后）：snapshot→score→核对→ingest→score |
| [dns-network-failure-recovery.md](dns-network-failure-recovery.md) | 断网/路由器重启后服务不自愈、隧道 530、kubectl 不通 |
| [security-hardening.md](security-hardening.md) | 安全组件部署 / 验证 / 回滚 |
| [cilium-gateway-cutover.md](cilium-gateway-cutover.md) | 重新部署或整体验证入口链路（Tunnel → Gateway → Service） |
| [homelab-rebuild.md](homelab-rebuild.md) | 节点重建；Cilium 数据面变更后节点不稳定 |
| [os-patching.md](os-patching.md) | 六台 Linux 的例行补丁：四条 `check`/`apply` 配方的顺序（VM 只装 → 宿主重启带起 VM → oracle → vps-1）、停机面、回旧内核 |
| [os-release-upgrade.md](os-release-upgrade.md) | 三台 k3s 节点换 Ubuntu 发行版（原地 `do-release-upgrade` + 升级前快照）：顺序 worker → oracle → `k8s-node`、停机面、回滚，26.04 那次撞上的坑 |
| [proxmox-host-upgrade.md](proxmox-host-upgrade.md) | 升 `pve` / `storage-106` 宿主的内核与 PVE 本体；含软件源前提（没配源不报错、版本静默冻住）、☠️ 没有 Proxmox 源时会装上 `zfs-dkms` 的陷阱、停机面与 GRUB 回滚 |
| [vm-host-migration.md](vm-host-migration.md) | 把 `k8s-node` / `k8s-worker-106` VM 迁到其他宿主：PVE `vzdump` 平移 / 重建恢复 / 新增 worker 三条路线、`10.10.10.0/24` 与 TS 无 tag 约束、NFS 路由器坑及 Terraform state 对齐 |
| [k3s-cluster-upgrade.md](k3s-cluster-upgrade.md) | 升两个集群的 k3s/Kubernetes 版本；含不可跳 minor / 控制面先于 worker / 不可降级三条硬约束、升级前的兼容性闸门（当前停在 1.36，等 Cilium 1.21）、SQLite 后端下的回滚点与四处 pin 的收尾 |
| [oracle-k3s-rebuild.md](oracle-k3s-rebuild.md) | oracle-k3s 节点不可恢复时重建（OCI 终止/OS 损坏）；含数据盘点、ArgoCD 控制面重装、ClusterMesh 重连 |
| [argocd-control-plane-on-oracle.md](argocd-control-plane-on-oracle.md) | 重装/升级 ArgoCD、集群凭据过期、回滚控制面、`argocd.meirong.dev` 跨集群搬家 |
| [oracle-manifests-split-to-apps.md](oracle-manifests-split-to-apps.md) | 把 oracle 单体 kustomize 树继续拆成一目录一 App（2026-09-08 已拆出 5 组，续拆沿用）：☠️ `namespace.yaml` 一律不动；先把旧 App `prune` 改 `false` 原地交接，拆完改回 `true` |
| [stateful-service-cross-cluster-migration.md](stateful-service-cross-cluster-migration.md) | 把带 PVC 的服务在 homelab ↔ oracle 之间搬家（两遍 rsync、域名两步切换、退役与残余清扫） |
| [oracle-k3s-shape-downsize.md](oracle-k3s-shape-downsize.md) | 改 A1 shape（`ocpus`/`memory_gb`）；含 requests 右尺寸前置、hugepages 回收、system-reserved、停机面与验证 |
| [krr-report-triage.md](krr-report-triage.md) | 周一收到 KRR 报告后怎么读怎么处理：五类分诊、地板值与空结果两类误读、改哪里怎么下发、改完怎么验证生效 |
| [dgx-model-swap-homelab-followup.md](dgx-model-swap-homelab-followup.md) | DGX 换了主力模型或回滚旧模型：先分流「换栈 vs 引擎挂了」，采事实 → 改网关三条 `model:`（换引擎另改监控两处）→ 重估三条监控量 → 按五条硬判据验收；只有改了别名才要同步 Postgres 里的虚拟 key 白名单 |
| [add-service.md](add-service.md) | 往任一集群部署新服务：定落点 → 清单 → HTTPRoute（=改 DNS）→ GitOps 注册 → homepage/Uptime Kuma → 验收；含 ☠️ PVC 备份归属、新 ns 的 PSA、ReferenceGrant 版本、路由竞态四类静默失效。skill `add-service` 的真相源 |
| [suspicious-traffic-investigation.md](suspicious-traffic-investigation.md) | cf-analytics 面板出现认不出来的流量：按 UA/IP 下钻到 path 与状态码、判读四条经验、加白名单还是加 WAF 规则 |
| [trivy-cve-alert-triage.md](trivy-cve-alert-triage.md) | 收到 `TrivyCriticalCVEStale`（某 CVE 挂满 7 天）：`just helm trivy-critical` 汇总 → 四步分诊（真升 vs 豁免）→ `just helm trivy-rescan` 重扫验收；§7 是交给 agent 时的边界 |
| [host-security-alert-triage.md](host-security-alert-triage.md) | 收到宿主层安全告警（补丁超期 / CVE / 加固倒退 / 采集器失效 / 审计心跳断或关键文件被写，共 13 条）：先定位宿主、先查采集器，逐条怎么查、怎么修、怎么确认，什么时候静音；§7 是交给 agent 时的边界 |

> 故障复盘见 [records/](../records/README.md)；非基础设施的工具流程见 [guides/](../guides/README.md)。

## Runbook Standard

1. **触发条件 + 成功判定**写在文首
2. **命令可执行**：完整命令、执行目录、`--context`
3. **可回滚**：变更类必须给回滚路径；恢复类（本身即回滚）注明豁免
4. **事后复盘**：把时间线与根因写进 [`records/`](../records/README.md)
