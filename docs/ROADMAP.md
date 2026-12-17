# Homelab Roadmap

> Last updated: 2026-12-17
> 本文只回答两件事：**还剩什么没做**，和**为什么不做**。做过什么在
> [CHANGELOG.md](CHANGELOG.md)（2026-09-02 拆出，原因见那里）。
> **实施细节不写在这里**：每条压到一句话，展开看链接指向的 `reference/`（事实）、
> `decisions/`（取舍）、`records/`（复盘）、`plans/`（未做完的方案）。

---

## 开放项

> ⚠️ **oracle-k3s 已单向缩容到 2 OCPU/12GB**（2026-08-05/06，A1 长期无容量、涨不回去）。
> 新服务别再按"容量宽裕"规划：requests 按实测填，非核心挂 `bulk`。
> 过程/验证/回滚见 [runbooks/oracle-k3s-shape-downsize.md](runbooks/oracle-k3s-shape-downsize.md)。

> ⚠️ **编号是稳定标识，不是序号**。`reference/`、`decisions/`、runbook 都按 `开放项 #N`
> 引用它们，所以关闭一条时不重新编号，也不把号让给新条目，留下的空档表示这号已经关掉了。
> 曾经因为挪过号，四处文档引用的开放项编号全指错了地方（2026-08-13 修）。

| # | 项目 | 说明 |
|---|------|------|
| 1 | **离站备份** | restic 仓库 → 云（OCI always-free / B2）。当前只有 106 本地副本，**火灾/失窃即全损**。恢复演练已自动化，但只证明「106 上那份能恢复」。需人工先开云桶；rclone 同步段刻意等开桶时一并做。（[方案](plans/2026-08-03-offsite-backup.md) · [演练](reference/storage.md)） |
| 3 | **DGX ×2 文件系统指标（待重部署）** | `node-exporter-deploy.yml` 已含 `--path.rootfs=/host`，但 **live 跑的仍是修复前的旧容器**（2026-08-03 实测 `up==1` 却无 `node_filesystem_size_bytes`）。动作 = 在 `nv-dgx-spark` 对两台重跑 `make node-exporter-deploy`。macbook 缺 `node_memory_MemAvailable_bytes` 是 darwin 固有限制，不可修。 |
| 5 | **DGX Spark 入编** | 推理服务 IaC + GPU 指标（dcgm）+ 双机 fallback + SLO。2026-09-20 上游把两台 GB10 的 k3s 彻底移除（docker 成唯一运行时）；当前两引擎指标均已接入 `dgx-inference` job（S1 SGLang `:8888` `sglang:*` / S2 vLLM `:18300` `vllm:*`，2026-09-21 双引擎化）。⚠️ 网络对接已有结论：**不接 ClusterMesh**，走 Tailscale + 手写 Endpoints（[决策](decisions/dgx-clustermesh-not-adopted.md)）。剩余开放：dcgm GPU 指标、双机 fallback（S2 `fndgx` 栈尚未入 LiteLLM 网关，无别名 / 白名单）、SLO。 |
| 9 | **jobs-sg 收尾** | 均不阻塞服务：① 周报 Telegram 已接好，只差端到端实测一次推送；② Grafana 面板未做（`jobs_sg_*` 已在采，可用 Explore）；③ `closed` 寿命口径 A/B 待观察 2–3 周再定；④ 两个旋钮待实测：`LLM_CONCURRENCY` 11-15 为 TensorFold 降到 4，11-17 DGX 换回 vLLM 后没调回（回调多少合适未测），以及封顶后若仍有残留超时则 `LLM_RETRIES` 0→1（那时一次重试只值约 20s）。（[jobs-sg-enrich.md](reference/jobs-sg-enrich.md)） |
| 10 | **readlist 公开面缺准入过滤** | 公开面已多轮收窄（v0.3.0 catalog 收敛、v0.4.0 公开榜三份、v0.5.0 修两个「静默为 0」缺陷）。**仍未做修法①**：`internal/calibre` 读 tags 但不据此筛选，非书文档照样参与打分，碰巧上榜则 title+author 上公网，判据只有人眼。⚠️ 做 catalog SSR/sitemap 前应先补①，否则偶发泄漏会被搜索引擎收录固化。 |
| 11 | **readlist 边缘限流（Cloudflare Free 限制）** | Free 只允许 1 条 rate limiting 规则，已被 auth 端点 + Excalidraw collab relay 占用且共享计数器（见 [`waf.tf`](../cloudflare/terraform/waf.tf) 注释），"分档"做不到。**当前选择：先不做**，v0.2.0 已在应用侧堵掉自伤路径（published_run 缓存、ETag/304、不碰库的 `/livez`、读写超时），站点只读且单副本 500m 上限，剩余风险可接受。 |
| 12 | **低优先 / 可选** | MacBook `TargetDown` 静默规则 · Cloudflare Pro WAF。（原先这里的「Vault Dynamic Secrets（规模不需要）」2026-12-02 改判，理由不是规模而是泄漏处置，见 #23。） |
| 16 | **Proxmox 宿主层收尾**（2026-09-09 体检留下的） | 六件互不阻塞、都要人拍板或动凭据：① pve 的 terraform root 从 root 密码换专属 API token（三步写在 `proxmox/terraform/provider.tf` 注释里，涉及新建凭据刻意没自动化）；② 两台 `root@pam` 都没开 TFA、PVE 防火墙为空而 Web UI 在 LAN 上，先 TOTP 再考虑 datacenter 级只放行 LAN 与 tailnet；③ **sanoid 配置不在 IaC**（106 上的手工文件）+ VM 100 的 vzdump 目标落在 `mrstorage` 根数据集、被递归快照钉着 9 份归档而 keep-last 写的是 3（[storage.md](reference/storage.md)）：要么单独建数据集并从 sanoid 排除，要么明确接受「快照也在保护备份本身」，是策略决定不是 bug；④ pve 宿主的网桥、`10.10.10.1/24` 第二地址、MASQUERADE、apt 源、token 全是手工配置，重建靠记忆，该有一份 `pve-baseline.yaml`（顺带删掉 `/etc/network/interfaces` 注释里的 Wi-Fi 明文密码）；⑤ bpg provider 0.85.1 → 0.112.x，单独升、别混进配置改动，升完拿「既有盘的 discard/ssd/iothread 改动能否送达 PVE」做回归（0.85.1 送不出去，2026-09-09 实测，见 `proxmox/terraform/main.tf`）；⑥ 106 的 CPU governor 是 `performance`（`power-optimize.yaml` 的 CPU 调优那个 play 只给 pve-1；拆分前它在 106 上卡在关 AMD Turbo 那一步，从没跑完），J4105 空闲封装才 3.8W，收益小，顺手改 `schedutil` 即可 |
| 17 | **k8s-node 挪到 LAN，退役 pve 的 NAT 子网** | 控制面躲在 pve 的 `10.10.10.0/24` NAT 后面而 worker 直挂 LAN，是 ip rule 5240、经 pve 转发的静态路由、pve→k8s-node 单向 TCP 不通等一整类复杂度的根源（[tailscale-network.md](reference/tailscale-network.md)）。要动 tls-san、Cilium 的 `k8sServiceHost`、worker 的 `K3S_URL`、oracle 借道 pve 的 10.10.10.0/24 路由通告，是停机变更，先立 ADR 再做 |
| 18 | **Aiven 库的收尾（root 已 init+import，从未 apply）** | 2026-09-17 review 后重排，剩下的都是"用之前"的判断题：① `termination_protection` 云上仍是 **false**（服务现在可被删），config 要 true，未 apply；② 证书链是自签的 `Project CA`，默认校验直接失败，接之前要么 `ca_model = "letsencrypt"`（free 计划能不能用未测，且要 apply）要么带 `sslrootcert`；③ 数据**不在任何备份面内**（H4 只查清单 PVC），要存东西先在 storage.md 登记归属；④ 服务已自行进入 **POWEROFF**（free 计划的空闲关机），Terraform 开不回来，要用就得先去 Console 开机。☠️ **首次 apply 会把库关严**：`pg_ip_filter` 默认 `[]`，而 root 现在驱动的是真正生效的 `ip_filter` 字段，所以那条 plan 是 `- "0.0.0.0/0"` / `- "::/0"`——先把调用方出口地址填进 `terraform.tfvars` 再 apply，且 apply 后回读 API 验收（从前那份配置写的是 `ip_filter_string`，与云上对不上，plan 恒不报这条差异，2026-09-17 已修）。当前待 apply：0 add / 1 change / 0 destroy（`termination_protection`、`service_log`、`ip_filter` 清空、`public_access.pg=true`，外加一个只在本地的 `timeouts` 块） ([README](../aiven/README.md)) |
| 19 | **对标 Mafyuh/iac 余下的三件（2026-09-26 评估，需拍板）** | 同批已落地 ArgoCD 告警 / gitleaks（见 CHANGELOG 同日条）。剩下的都改变既有边界：① **manual-helm 四件套建「只对账不同步」的 ArgoCD App**（无 `automated`）：「提交≠部署」从靠记忆变成 UI 上的 OutOfSync，部署变成点一次 Sync；`ArgoCDAppOutOfSync` 已按 autosync 过滤，不会因此误报。先按 [采纳方法](decisions/manual-helm-to-argocd-adoption.md) 做渲染等价性核对（justfile 里的 `--set` 要搬进 values），顺序 ESO → ArgoCD 自管 → Vault → Cilium 最后（oracle 的 Cilium 同步出错会切断 ArgoCD 自己的网络）；② **k3s 升级交 system-upgrade-controller**（Plan CR：版本改一处，执行交给控制器），先试 oracle 与 worker，控制面单节点仍有 API 停机；③ **PR 贴渲染 diff**（`render-manifests.py --out` 跑 base/head 两遍再 diff，同 Mafyuh 的 flux-diff）：当前直接推 main、几乎没有 PR，等改走 PR 流程再做，否则没有读者。 |
| 20 | **Ubuntu 26.04 收尾** | 三台节点 2026-12-13 已原地升到 26.04（[runbook](runbooks/os-release-upgrade.md)）。剩一件：跑稳几天后（12-16 起）删回滚点（106 与 pve 上的 VM 快照 `pre-2604-20261213`、oracle 的启动卷备份），连带清上一代的包（worker 的 6.8 内核与 `libpython3.12*`，oracle 上和在跑内核绑定的先留着；runbook §5）。 |
| 21 | **Trivy 自动化收尾**（2026-11-06，[决策](decisions/trivy-cve-automation.md)） | 项目 skill `/trivy-triage`（runbook §7 的入口壳）待用户确认后加。告警自动触发 agent 已于 2026-11-06 接上；原计划的 Renovate 两项（配 token、改 `tag@sha256` 写法）随 Renovate 于 2026-11-25 撤销 |
| 23 | **Vault 去 root 与动态凭据的收尾**（2026-12-02 上线，见 CHANGELOG 同日条） | 剩下的都要等时间：① 12-04 后（跨过第一个 48h 刷新）清掉静态口令：属主组改 NOLOGIN、initdb 改建 NOLOGIN 属主、删没人读的 ExternalSecret 与 KV 旧口令；② 12-09 后（audit 观察满 7 天）：break-glass 演练 → 吊销唯一的 root token → 删 `external-secrets/vault-token`；③ 待定：凭据节奏是否放宽到 TTL 30d / 刷新 20d。逐项清单见 [方案](plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md) §9（[人员访问](decisions/vault-human-access-oidc.md) · [动态凭据](decisions/vault-dynamic-db-credentials.md)） |
| 24 | **Cilium 网络策略翻 enforce**（2026-11-10 起 audit） | 两集群 22 条 CNP 已上线，仍是全局 audit（只记录不拦截），已过最早翻 enforce 日（homelab 11-18、oracle 11-19）。2026-12-02 核对：近 7 天的 audit 判决都有解释。⚠️ audit 期间 readlist 的零出口与 argocd 的 4 条 NetworkPolicy 也只记录，方案按「约 8 天」接受了这个代价，实际已 3 周。翻之前按方案 §7.4 逐项核，先 homelab 后 oracle；不变的结论是**不做集群级默认拒绝**（[方案](plans/2026-11-10-cilium-network-policy.md)） |
| 25 | **Tailscale ACL 收紧**（2026-11-11 设计，未实施） | 现行 ACL 是服务器节点 `*:*`。改成 7 条 grant + policy tests，`k8s-node` 不能打 tag 所以按 IP 点名；与 #24 互补，管节点本身和没进护栏的 ns（[方案](plans/2026-11-11-tailscale-acl-tightening.md)）。12-09 复查后建议提前做（理由只记在本地） |
| 26 | **平台凭据动态化**（2026-12-04 起） | apps-pg 之外还有几把高权限、永不过期的平台凭据：夜备 SSH key 实际能登 106 的 root shell、夜备的 periodic Vault token、oracle 上 ArgoCD 持有的 homelab cluster-admin token。A 106 收口为 sftp-only 的 `restic` 用户、B 快照 token 改 SA 登录、C ArgoCD token 改 Vault 每 24h 签发，12-04 已切换，待 12-05 跨过期边界复验；之后是 D 夜备 SSH 证书、E k3s 引导 token、G 零散项；F 人员 kubectl OIDC 已转入 #29，12-08 上线（[方案](plans/2026-12-04-dynamic-platform-credentials.md)） |
| 28 | **收窄 106 的 `/storage` NFS 导出**（2026-12-04 发现） | `/storage` 对 `192.168.50.0/24` 读写导出且 `no_root_squash`，局域网任何一台机器的 root 都能改写或删除 pve 的 vzdump 备份和媒体（restic 仓库是独立数据集，碰不到；sanoid 快照兜底，见 [security.md](reference/security.md) 第 11 条）。唯一消费方是 pve 的 `backups`。路由器会把经它转发的局域网连接源地址改成 `.1`，12-04 手工补的规则重启即失效，所以导出不能只认 pve 的 `.4`。候选：客户端收到 `.4` + `.1`，不用重挂；规则在时只有 pve 能挂，路由器重启后退回到「经路由器的设备都能挂」，worker VM（`.107`）始终挡在外面。根治要让 pve 和 106 接同一台交换机，不经路由器 |
| 29 | **K3s 身份与权限**（2026-12-07 设计） | 设计时人员访问只有一张多处共用、不可吊销的 `system:masters` 证书，无人类 RBAC 身份、无 apiserver 审计、Secret 未静态加密。目标：人走 ZITADEL OIDC + 显式 `--as` 提权，agent 用 ZITADEL 服务用户只读，审计进 Loki 告警，VAP 守护 RBAC。已做：P0 前四项、平台组件的 Secret 权限收窄、人员 RBAC 与 VAP（Warn）、两集群 apiserver 接 OIDC + 审计日志 + Secret 静态加密、agent 各自的只读身份、default SA 不再挂 token（12-08）。剩：main 禁 force push、审计告警观察一周调噪声、M5 改用 kubelogin 后去掉 admin 证书、agent 改走 GitHub App + PR 并确认 agent 主机上不留人员凭据（[方案](plans/2026-12-07-k8s-identity-and-access.md)） |
| 30 | **音乐入库与离线播放**（2026-12-17 设计，🚧 部分实施） | 本机 P1（`scripts/sync-music.sh` + `music-ingest` 技能）、`106:/storage/music` 仅 `.107` 可写导出、P0（Navidrome 扫描/转码）与集群内 Telegram `music-bot`（`images/music-bot/` + `media/music-bot.yaml`，默认 `replicas: 0`）已完成并本地验证；剩写 Vault、push 构建镜像设 Public 后开 `replicas: 1` 及 P3 手机飞行模式验收（[方案](plans/2026-12-17-music-ingest-and-offline-playback.md)） |
| 31 | **宿主层安全监控补全**（2026-12-17） | 两件都在等外部条件：① 三台 Ubuntu 26.04 宿主的 OS 包 CVE 扫描，等 Trivy 修好该版本上的内存问题后打开 `host_trivy_enabled`，先在一台上单独量；② CIS 基线工具 USG，需要 Ubuntu Pro 订阅并确认 26.04 的基准已发布，之前由 Lynis 覆盖（[ADR](decisions/host-security-monitoring.md)） |

### 已知问题（不阻塞，无人认领）

- **ClusterMesh 缺自愈**（监测缺口已闭环）。2026-08-05 曾静默断开（可证窗口约 2 天，早先「约一个月」是误判），
  根因是 apiserver up-but-stuck 且不自愈，配置从未丢过；重建靠
  `just connect-clustermesh <homelab-ts>:32379 <oracle-ts>:32379`。告警兜底与 oracle 侧 peer
  固化均已补齐，仍未做的是自愈。2026-12-02 起它不再是纯待命：唯一的 global Service `apps-pg-vault`
  让 homelab 的 Vault 到 oracle 的 `apps-pg` 签发 / 吊销动态凭据。断开只会让 oracle 侧凭据停止轮换，
  刷新失败 24 小时 `ExternalSecretNotReadyLong` 会响，那时离凭据过期还有约 4 天，所以自愈探针仍不划算；
  要退役 mesh，得先把这条链路改走 NodePort。机制与判据见 [reference/tailscale-network.md](reference/tailscale-network.md)。

- **DGX 再换模型时值得先做掉的优化**（这次的成本：16 处 git 字面值人肉搜替 + 8 把虚拟 key
  + 3 条阈值 + 7 项现场采集，全靠记忆串联）。四件事：① CI 字面值门禁（漏改一处从静默 404
  变 CI 红灯）；② 契约回归脚本（判据只认 `usage`，识破"200 但空操作"）—— ☠️ 范围已缩小：
  jobs-sg 那条链路上游 2026-09-03 自带了实测用例
  （`LLM_LIVE_URL=… LLM_LIVE_MODEL=… go test ./internal/llm -run Live -v`），本仓库的脚本
  只需覆盖 calibre 的提示词与网关别名；③ 虚拟 key 卫生
  —— 16 把 key 只有 1 把有 alias；4 把的白名单里还挂着已死的 `mac/qwen3.6-35b`
  （2026-09-19 已清掉）。☠️ **本条早先写的「那几条 fallback 现在就是断的」是错的**：
  实测证明 key 白名单**不约束**路由内部的兜底跳转，窄 key 照样拿得到兜底
  （[坑 A](reference/litellm-gateway.md)）。当时兜底确实是断的，但成因完全无关 ——
  是 `fallbacks` 声明在了 `litellm_params` 而不是 `router_settings`（同日已修，[records](records/2026-09-19-litellm-fallbacks-never-active.md)）；④ served name 漂移哨兵 ——
  ☠️ 形态已从"json-exporter 抓 `/v1/models`"改成**一条 PromQL**（引擎指标自带 `model_name`
  且已被 `dgx-inference` job 抓取；SGLang 上 2026-09-19 复验仍成立）。☠️ 但 09-19 暴露了
  它的盲区：**只认名字漂移，认不出端点/前缀漂移**（那次 `vllm:*` 整族消失，哨兵表达式
  反而恒空 = 不报），要配一条"指标族整个消失"的伴生规则。展开方案与否决项 →
  [plans/2026-09-03-dgx-model-swap-optimizations.md](plans/2026-09-03-dgx-model-swap-optimizations.md)；
  SOP 与七项采集清单见
  [runbooks/dgx-model-swap-homelab-followup.md](runbooks/dgx-model-swap-homelab-followup.md)。

- **DGX 新主力栈的质量闸门没跑**。2026-09-02 与 2026-09-19 两次换栈都只过了速度与契约
  闸门（严格 JSON、关思考、封顶键均已实测）：NVFP4 是无校准 RTN 量化，公开分数由量化方
  自报，本仓库未独立验证（aider-polyglot 在 nv-dgx-spark 侧待跑）。⚠️ 09-19 这一栈还是
  **uncensored 微调**，对齐行为与上游原版不同，别假设一致。
  跑挂就 `make qwen38fn-rollback` 回 V4-Flash —— ☠️ 那要把网关别名 + jobs-sg +
  Open Notebook + oracle calibre **四处一起回退**，外加虚拟 key 白名单，见
  [litellm-gateway.md](reference/litellm-gateway.md) 坑 A。

- **trivy-operator 的报告 TTL 删除器只对 `VulnerabilityReport` 生效，成因未查**。
  0 副本 ReplicaSet 上的三类报告都永不重扫，但只有漏洞报告会被 TTL 删掉（实测 oracle：VR 最老一份
  恰好压在 24h 边界；CA 带 `report-ttl: 24h0m0s` 注解却过期 43 天照挂，111 份里含最老
  `2026-08-02T23:29`；ES **连注解都没有**，79 份空注解）。后果是 `TrivyConfigAuditCritical` /
  `TrivyExposedSecretFound` 一旦被这类冻结快照点燃就**不会自愈**，只能删 rs（08-31 为此烧了
  25 小时 42 条 Telegram）。同一条 reconcile 路径时好时坏也解释不了：2026-09-13 那晚 rsshub 旧 rs
  三类报告全被清走、calibre-web 旧 rs 一份没清走，operator 日志零报错。要么 upstream 有 bug，
  要么依赖某个没找到的条件。
  判据与处置见 [reference/trivy-cve-ops.md](reference/trivy-cve-ops.md)；
  若确认 upstream bug，改走「普遍写 `revisionHistoryLimit` + 加僵尸报告巡检指标」绕过。

---

## 不做 / 已取消

| 项目 | 结论 |
|------|------|
| Cert-Manager (Let's Encrypt + DNS-01) | TLS 在 Cloudflare 边缘终结、集群内 HTTP，无内网直连 TLS 需求 → 纯负担 |
| Vault HA / auto-unseal | 单节点无 HA 意义；sealed 已被 ESO 告警覆盖 + 恢复路径已文档化，transit auto-unseal 要再养一个 Vault |
| Crossplane | 2026-07-07 否决：CF provider 已死 2 年、问题规模不匹配（单人静态云面）、控制面鸡生蛋、单节点内存开销。重评条件见 [ADR](decisions/crossplane-not-adopted.md) |
| Cilium External Workloads（NAS 入网） | 2026-03-19 取消：CRD 与 CLI 已从 Cilium 1.15+ 移除。若要限制 NFS 访问改用 `CiliumNetworkPolicy` + `fromCIDR` |
| 集群级网络默认拒绝 | **刻意延后**（非取消）：单用户威胁模型下横向移动收益边际低、debug 成本高。Hubble 已开做可见性，作为日后单 ns 灰度的前置。见 [security.md](reference/security.md) |
| homelab 多节点 HA / etcd 三节点 | 2026-07-04 否决：硬件不支持、单用户收益为零。正确形态是单节点 + 快速重建（`just homelab-recover` + restic）。加第二台 worker 时重评 |
| Thanos / Mimir / 指标对象存储长期化 | 2026-07-04 否决：双写复杂、搬迁窗口长，`retention` + `retentionSize` 够用。⚠️ 同批"LGTM 整体不搬"那半条**已被推翻**：Loki/Tempo 于 2026-08-02 迁 oracle，Prometheus/Grafana/Alertmanager 仍在 homelab |
| storage-106 并入 homelab 集群 | ⛔ 2026-08-13 已推翻并实施：106 上的 VM 以 `k8s-worker-106` 入编（**入编的是 VM 不是宿主**，原「计算压上 NFS 后端」的理由已不适用）。代价是 106 与 prod 的解耦被主动放弃（[ADR](decisions/storage106-as-homelab-worker.md) · [复盘](records/2026-08-13-k3s-worker-join-106.md)） |

### 待重评（触发条件已满足，结论还没重看）

☠️ **否决不是永久的，但没人盯着触发条件就等于永久。**2026-09-02 首次汇总时发现：
「加第二台 worker 时重评」这条触发条件早在 **2026-08-13 就满足了**（`k8s-worker-106` 入编），
而多节点 HA 那条结论从那天起再没被看过一眼，ADR 与复盘里也都没提。
新写否决类结论时把触发条件同时登记到这张表，否则它只活在正文里没人读。

| 条目 | 触发条件 | 何时满足 | 现状 |
|------|---------|---------|------|
| homelab 多节点 HA / etcd 三节点 | 加第二台 worker | 2026-08-13 | ⏳ 未重评。硬件那条理由仍然成立（worker 只有 2c/4G），但"单节点"这个前提本身已经不对了 |
| [Crossplane](decisions/crossplane-not-adopted.md) | ADR 文末四条，满足其一 | 未满足 | ✅ 结论有效 |
| [cf-analytics 自写 exporter](decisions/cf-analytics-custom-exporter.md) | zone 升 Pro/Business，或上游 exporter 支持 Free zone | 未满足 | ✅ 结论有效 |
| [DGX 不接 ClusterMesh](decisions/dgx-clustermesh-not-adopted.md) | ADR 文末条件 | 未满足 | ✅ 结论有效 |
| [Multica 邮件走 Gmail SMTP](decisions/multica-email-delivery.md) | ADR 文末条件 | 未满足 | ✅ 结论有效 |
| [OMLX 四个语音模型不采纳](decisions/omlx-speech-model-selection.md) | ADR 文末条件 | 未满足 | ✅ 结论有效 |
| [自研应用不打 chart](decisions/no-helm-chart-for-in-house-apps.md) | ADR 文末四条，满足任一 | 未满足 | ✅ 结论有效 |
| [ArgoCD project 按集群拆](decisions/argocd-project-per-cluster.md) | 要消费 orphanedResources 告警，或第三个集群入编 | 未满足 | ✅ 结论有效 |
| [跨集群高可用默认不做](decisions/multicloud-service-ha.md) | ADR 文末三条，满足其一 | 未满足 | ✅ 结论有效 |
| [宿主层不上 Wazuh / 宿主 Tetragon](decisions/host-security-monitoring.md) | ADR 文末重评条件 | 未满足 | ✅ 结论有效 |

---

## 做过什么

已完成的条目（Phase 1-5 + 审计与清理）2026-09-02 拆到 [CHANGELOG.md](CHANGELOG.md)。
本文只留「还没做」与「不做」两类，这样开放项不会被历史淹没。
