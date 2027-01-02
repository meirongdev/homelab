# Decisions

> 关键技术决策记录（轻量 ADR）：当时的场景、可选项、为什么这么选。

| 决策 | 结论 |
|------|------|
| [cilium-as-cni](cilium-as-cni.md) | CNI 选 Cilium（eBPF + VXLAN），从 Flannel 迁入；当时四条保守选择后来推翻了三条 |
| [gateway-controller-evaluation](gateway-controller-evaluation.md) | Traefik vs Cilium Gateway → 选 Cilium Gateway API 作唯一入口 |
| [app-native-oidc-sso](app-native-oidc-sso.md) | SSO 走应用原生 OIDC，否决共享入口层认证（per-app oauth2-proxy 兜底但当前零实例）|
| [restic-serverless-backup](restic-serverless-backup.md) | 备份选 restic 无 server 直推 106，取代 Kopia（其复杂度全来自 server 模式）|
| [external-dns-adoption](external-dns-adoption.md) | 子域名 DNS 从 Terraform 手管 → HTTPRoute 声明式（`upsert-only` 共存安全） |
| [crossplane-not-adopted](crossplane-not-adopted.md) | ❌ 不引入 Crossplane：最大云面 provider 已死 2 年、控制面管"集群赖以存在"会把 DR 搞复杂 |
| [manual-helm-to-argocd-adoption](manual-helm-to-argocd-adoption.md) | 采纳渲染等价性验证法 + `skipCrds` 解耦 CRD；跨集群同 chart 用 `helm.releaseName` 而非 `fullnameOverride` |
| [manifests-directory-per-app](manifests-directory-per-app.md) | 一个 App 一个目录（目录即清单），废除 `directory.include` glob |
| [no-helm-chart-for-in-house-apps](no-helm-chart-for-in-house-apps.md) | 自研应用一律 kustomize/目录源**不打 chart**；Helm 只用于消费上游 chart |
| [otel-2026-alignment](otel-2026-alignment.md) | homelab collector 首次落地（homelab 这份 2027-01-02 退役） + oracle 现代化（container operator、持久队列、0.120→0.156） |
| [log-pipeline-otel-gateway-fluent-bit](log-pipeline-otel-gateway-fluent-bit.md) | 日志改走 oracle 上的 OTel 网关，节点采集换成 Fluent Bit（演练生产主流形态）；否决 Fluent Operator 与老 chart；Loki / Tempo 只收网关写入 |
| [alerting-telegram-migration](alerting-telegram-migration.md) | gotify-bridge 并发崩溃 → 改 Alertmanager 原生 Telegram，Gotify 整体退役 |
| [opencost-krr-data-sources](opencost-krr-data-sources.md) | 同一 cAdvisor 缺口：OpenCost 走 collector 旁路、KRR 补窄口径采集；否决 krr-enforcer |
| [orphaned-resources](orphaned-resources.md) | 否决 kor（信噪比 0.6%、误判 secret），改用 ArgoCD 原生 `orphanedResources` + `warn: false` |
| [argocd-image-updater](argocd-image-updater.md) | ❌ 已退役（2026-08-03）：装了几个月没有任何 `ImageUpdater` CR，从没更新过镜像；CRD 模型与约束留作参考 |
| [storage106-as-homelab-worker](storage106-as-homelab-worker.md) | 106 VM 以 `k8s-worker-106` 入编 homelab；实测入伙税远低于估算，含三条与控制面不同的约束 |
| [cluster-placement-for-new-services](cluster-placement-for-new-services.md) | 计算密集/大流量走 homelab、轻量无状态默认 oracle-k3s；含必写 CPU limit 与 thermal 代价 |
| [multica-email-delivery](multica-email-delivery.md) | Multica 验证码改走 Gmail SMTP（动机是**停止把验证码写进 Loki**）；否决 Cloudflare（Workers Free 档 Outbound 不可用，实测卡在域名 onboard）与 Resend（接线成本不成比例） |
| [dgx-clustermesh-not-adopted](dgx-clustermesh-not-adopted.md) | ❌ DGX 双机**不接 ClusterMesh**（共享节点不带 subnet route，VXLAN 节点 IP 不可达）；改 homelab Service + 手写 Endpoints |
| [shared-postgres-platform](shared-postgres-platform.md) | 每集群一个共享实例：oracle 手搓 `rss-postgres` → CNPG `apps-pg`（**不**并入 `zitadel-pg`）；homelab 2026-08-25 合并 `litellm-pg`+`multica-postgres`，但**刻意不装 CNPG**；备份都改逐库 `pg_dump` |
| [slo-availability-targets](slo-availability-targets.md) | 99% 推导 + 两维判据；☠️ 实测揭穿分母（vault/argocd 真实流量≈0）；预算只做信号不做闸门 |
| [cf-analytics-custom-exporter](cf-analytics-custom-exporter.md) | 按域名访问 IP 数自写 exporter：官方/lablabs 实测在 Free zone 全废（`httpRequests1mGroups` 403），且**都只有 zone 级 uniques** |
| [cronjob-and-job-hygiene](cronjob-and-job-hygiene.md) | CronJob 只强制两个 deadline（`activeDeadlineSeconds` 断卡死 + `startingDeadlineSeconds` 防 100-missed 永久停摆）；配额改用 `pods` 而非 `count/pods`；**否决**强制 TTL（与 history limit 重复）与 Kyverno `require-job-ttl`（Enforce 会炸 5 个 Helm hook、Audit 无告警消费） |
| [trivy-cve-automation](trivy-cve-automation.md) | Trivy Critical 告警按 CVE ID 拆开 + 7 天宽限；LLM 只起草分诊、豁免不自动合并；当时的 Renovate 自托管 2026-11-25 撤销（没在用） |
| [runtime-detection-tetragon-both-clusters](runtime-detection-tetragon-both-clusters.md) | 运行时检测两集群统一 Tetragon、退役 Falco：两份内核兼容风险 + 覆盖随落点变化；Falco 25 条 stable 规则逐条去向，代价是规则自己维护 |
| [host-security-monitoring](host-security-monitoring.md) | 宿主层安全监控用补丁状态 + auditd（只记写入）+ Lynis + Trivy rootfs（只在 PVE、只扫包库），复用 Prometheus / Loki；否决 Wazuh（装不下、第二套告警链）与宿主 Tetragon |
| [litellm-llm-gateway](litellm-llm-gateway.md) | 旧 LLM 网关 → **LiteLLM**：配置进 git + 自带认证 + Postgres；DGX 与 Mac Studio 两个自托管来源，按 key 定首选、互为兜底 |
| [studio-image-generation](studio-image-generation.md) | ❌ 已退役（同日）：Studio 文生图（mflux + 自写 OpenAI 转接层）。生成时把同机对话从 111 压到 18–26 tok/s，内存按分辨率泄漏。现在文生图在不跑对话的 M3 上（mlx-serve）|
| [multimedia-repository-nfs-readonly](multimedia-repository-nfs-readonly.md) | ⚠️ 媒体 serving 引入静态 NFS PV，不装 provisioner、SQLite 不上 NFS；2026-12-17 修订仅对 worker 的 `/storage/music` 开放 `rw` 给下载器 |
| [prometheus-series-reduction](prometheus-series-reduction.md) | 砍 series 而非继续抬 limit：k3s 单进程让 kubelet 重复暴露 apiserver/etcd（占该 job 80%）→ 按 job 分别 drop，234k→110k（−53%）；三层证据（规则/看板/抓取层）+ chart 默认值必须原样保留再追加 |
| [omlx-speech-model-selection](omlx-speech-model-selection.md) | ❌ Mac 新增的 4 个语音模型全部不采纳，STT/TTS 接线不动：两个新 TTS **结构上**驱动不了（只能传 `voice`，它们要 `instruct`/参考音频），两个新 ASR 在生产口径（10 分钟 mp3 切段）各有一种 HTTP 200 的静默失败：截断在 45s / 长音频重复崩塌 |
| [argocd-project-per-cluster](argocd-project-per-cluster.md) | 每集群一个 AppProject（homelab / oracle-k3s，各只一条 destination），root / projects 元 App 挂 `default`；写错 destination 改由 ArgoCD 服务端拒绝，H2 加查 project ↔ destination；AppProject 从此由 `projects` App 托管 |
| [home-stack-repo-boundary](home-stack-repo-boundary.md) | `stack.meirong.dev` 上线后两个仓库同写一个 zone：**按资源类型切**（否决「homelab 全管」与「home-stack 全管」）；home-stack 只拥有 Worker + 那一条 DNS 记录，homelab 独占隧道/WAF/zone 设置；☠️ 那条记录别声明第二份、别当游离记录清理 |
| [cilium-wireguard-not-enabled](cilium-wireguard-not-enabled.md) | ❌ 暂不开 Cilium 节点间加密：链路已在 Tailscale 里，且 ClusterMesh 要求两集群同开；重评条件（oracle 翻 enforce 并过完观察期）12-27 已满足，待两集群同时重评 |
| [vault-human-access-oidc](vault-human-access-oidc.md) | 🚧 Vault 人员访问走 ZITADEL OIDC，两档 policy 按项目角色经 JSON pointer 匹配（否决 `groups_claim`：要写 Action）；结构性配置进 `vault/terraform`；audit 写 stdout（fail-open 的有意例外）；机器身份迁走后吊销全部 root |
| [vault-dynamic-db-credentials](vault-dynamic-db-credentials.md) | 🚧 应用库凭据改 Vault 动态凭据 + ESO `VaultDynamicSecret`（12-02 上线，待收尾 NOLOGIN）：属主组 + `SET role`；TTL 7d / 刷新 48h + Reloader；否决 static role 与 VSO |
| [blog-pageview-rollup-store](blog-pageview-rollup-store.md) | 博客按文章的访问量：扩现有 cf-analytics-exporter 加 `clientRequestPath`（html+200 过滤后 962 行/天，实测可用），长期留存落 `apps-pg` 第四个租户而不是抬 retention；**否决**自托管 Umami（多养一个栈）；☠️「浏览器请求」是真人近似不是真人数 |
| [self-hosted-s3-garage](self-hosted-s3-garage.md) | ✅ 自建 S3 选 Garage 单节点（homelab，只有 ClusterIP）：元数据用 SQLite 不用 LMDB（单节点无从重建）、夜备先触发一致快照再进 restic；否决 MinIO（社区版停发）、SeaweedFS（组件多）、RustFS（alpha）、R2（版权件交第三方） |
| [pve-host-mail-no-relay](pve-host-mail-no-relay.md) | ❌ 宿主邮件不配中继：三道坎里前两道（`aliases.db` 缺失、jail 里陈旧 `resolv.conf`）已手工修好，第三道「住宅 IP 被 Google 拒收直投」本地无解；只留 `just postfix-aliases` 一条守卫，宿主通知走 Alertmanager → Telegram，Multica 的应用级发信不受影响 |
| [multicloud-service-ha](multicloud-service-ha.md) | ❌ 同一服务默认不在两个集群都跑：光部署两份拿不到 HA（一个主机名只进一条隧道，external-dns 先建者占记录）；确需时无状态服务先热备 + 手工切，要自动切再上 Cloudflare LB；global service 只用于东西向；有状态不做双活 |
| [os-release-upgrade-in-place](os-release-upgrade-in-place.md) | Ubuntu 换发行版走原地升级 + 升级前冷快照 / 启动卷备份，不重建节点；取代 2026-10 方案的「禁止原地」|
| [oracle-egress-proxy-inbound-443](oracle-egress-proxy-inbound-443.md) | ✅ OCI Security List 开放 `443/tcp` 专供 GitOps `sing-box`（非 `hostNetwork` + `hostPort: 443` + 默认拒私网 CNP + `bulk`），作 DGX 日本出口容灾节点 |
| [oracle-node0-zram-swap](oracle-node0-zram-swap.md) | ✅ node0 开 zram 交换（zstd、封顶 4GiB、swappiness 100），只给容器以外的进程用，kubelet 仍是 NoSwap；否决启动卷上的 swap（同盘 IO 干扰 + 限速网络盘），zswap 和容器 LimitedSwap 暂不做；刻意偏离上游「控制面不开 swap」 |
| [oracle-node0-kine-db-mlock](oracle-node0-kine-db-mlock.md) | ✅ node0 用 `vmtouch -l` 把 kine 的 state.db 锁在内存里、每天重锁：kine 压缩超 5 秒会让整个 k3s 退出，大行不在页缓存时就从网络盘逐页读；否决只定时读一遍和给 k3s.service 设 MemoryMin，调参与升级都改不了，内嵌 etcd 另议 |

## 写新 ADR

- **命名**：描述性 kebab-case `<topic>.md`（如 `external-dns-adoption.md`），日期写在文首、不靠文件名排序。
- **必含**：标题 / 日期 / 状态 / 上下文 Context / 决策 Decision / 后果 Consequences。
- **被同主题新决策取代时删旧文件**：取代者先吸收仍有用的结论（对照表、推导），再删；
  **否决 / 退役的决策保留**：它们回答「为什么不做 / 为什么撤掉」，防止被重新提议。
