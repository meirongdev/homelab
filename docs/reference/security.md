# K3s 集群安全架构 (Security Architecture)

> Last updated: 2026-12-28
> Status: 生效事实
> Scope: 双集群（homelab + oracle-k3s）的纵深防御模型，本文是 source of truth。
> 部署/验证/回滚步骤见 [../runbooks/security-hardening.md](../runbooks/security-hardening.md)；

## 速览

- **11 层纵深防御（加第 12 行横切安全可观测）**：WAF → OIDC → Vault+ESO → PSA → Kyverno → Trivy → CIS →
  节点加固 → 网络 → 运行时 → restic。
- **第 9 层（网络）两集群都在拦截**：23 条定向 CNP 与 oracle 拦 IMDS 的 CCNP 都在；homelab 2026-12-19、oracle 2026-12-20 翻 enforce
  （ROADMAP #24 只剩观察期，§8）；集群级默认拒绝刻意延后。
- **硬约束**：homelab 笔记本控制面（内存紧、靠降频控温）fail-open + 控 CPU；GitOps 优先（PSA 标签 / Vault / ESO / argocd 例外）。
- 威胁覆盖矩阵见 § 10，已知缺口与路线图见 § 11。

## 0. 设计原则（硬约束驱动）

- **笔记本控制面约束**：homelab 控制面 `k8s-node` 是 Ryzen 5600H 笔记本（16GB 内存紧、2.8GHz 封顶稳态 ~55°C、重启需 `just homelab-recover`，见 [homelab-host-power-thermal.md](homelab-host-power-thermal.md)）；有了 worker `k8s-worker-106` 也仍以控制面为准。所有安全组件 **fail-open + 控 CPU**：不引入故障时会阻断调度的准入，周期/串行扫描优先于常驻高负载。
- **GitOps 优先**：例外只有两类，清单外 ns 的 PSA 标签用 `just`、Vault/ESO/argocd 用 Helm。
- **单用户威胁模型**：一个可信运维者、无敌对多租户，据此延后集群级网络默认拒绝（横向移动收益边际低、debug 成本高）。

## 1. 纵深防御总览

由外到内，每层独立生效：

| # | 层 | 组件 | 状态 | 配置位置 | 集群 |
|---|----|------|------|----------|------|
| 1 | 边缘 | Cloudflare WAF + Tunnel + 限流 | ✅ 生产 | `cloudflare/terraform/waf.tf` | 双（zone 级） |
| 2 | 身份 | ZITADEL OIDC + GitHub 联邦 | ✅ 生产 | `zitadel/`, 各 app values | oracle-k3s（IdP） |
| 3 | 密钥 | Vault + ESO + 健康告警 | ✅ 生产 | `k8s/helm/values/vault-*`, `eso-alerts.yaml` | 双 |
| 4 | 准入：Pod 基线 | Pod Security Admission | ✅ 生产 | `just harden-psa` / ns 清单 | 双 |
| 5 | 准入：策略即代码 | Kyverno（2 Audit + 2 Enforce，§5）| ✅ 生产 | `values/kyverno.yaml`, `manifests/kyverno-policies/` | homelab（oracle 无引擎，§11） |
| 6 | 供应链/CVE | Trivy Operator（运行中镜像）；镜像与 digest 更新手动（Renovate 2026-11-25 撤销） | ✅ 生产 | 两集群各自的 `values/trivy-operator.yaml` | 双 |
| 7 | CIS 合规 | kube-bench（周巡检，钉 control-plane；worker node 级未覆盖，有意接受） | ✅ 生产 | `manifests/kube-bench/kube-bench.yaml` | homelab |
| 8 | 节点加固 + 宿主监控 | k3s `protect-kernel-defaults` + sysctl；五台宿主的补丁状态 / auditd / Lynis / Trivy rootfs（[host-security-monitoring.md](host-security-monitoring.md)） | ✅ 生效（k3s 两节点都在配置之后重启过，2026-10-28 核；宿主监控 2026-12-17 起） | `k8s/ansible/playbooks/setup-k3s.yaml`、`security/host/` | 双 + 两台 PVE |
| 9 | 网络 | Cilium NetworkPolicy + Hubble 可见性；节点层 Tailscale ACL | 🟡 homelab 定向拦截（2026-12-19）；oracle 仅可见性；ACL 按需端口（2026-12-19） | Cilium（默认拒绝刻意延后）· `tailscale/terraform/main.tf` | 双 |
| 10 | 运行时检测 | Tetragon（两集群统一，2026-11-24 起；Falco 退役） | ✅ 已实现 | `security/tetragon/`（共用策略 + values）、各集群 `values/tetragon.yaml` | 双 |
| 11 | 备份/恢复 | restic（106 ZFS 加密仓库）| 🟡 Phase1（每夜备份 + 恢复演练通过；**离站副本待做**）| `runbooks/backup-recovery.md` | 双 |
| 12 | 安全可观测 | Alertmanager → Telegram（运行时检测经 Loki ruler 进同一个 Alertmanager） | ✅ 生产 | `kube-prometheus-stack.yaml`, 各 `*-alerts.yaml`, `loki-rules.yaml` | 双 |

---

## 2. 边缘安全 (Edge) — Cloudflare

- **应用流量零暴露**：外部流量只经 Tunnel 进来（cloudflared 出站连边缘），DNS 全是 proxied 的 `CNAME → <tunnel_id>.cfargotunnel.com`，无 A 记录指向节点公网 IP。链路见 [networking-ingress.md](networking-ingress.md)。
- ⚠️ **「零暴露」只指应用流量**。homelab 在 NAT 后无公网 IP；oracle 的 OCI Security List 现存 4 条入站：`22/tcp`（tailnet 全挂时唯一入口，密钥认证）· `443/tcp`（2026-12-27 经 [ADR](../decisions/oracle-egress-proxy-inbound-443.md) 专供 `egress-proxy/sing-box` VLESS+Reality，非 `hostNetwork`，无公网域名指向）· `41641/udp`（Tailscale 穿透，缺了全走 DERP）· `ICMP 3/4`（PMTU）。6443 不开公网（`tailscale0` 属 firewalld `trusted` zone，tailnet 访问不受影响）。依据在 `cloud/oracle/terraform/main.tf` 注释。
- **WAF**（zone 级，`cloudflare/zones.yaml` 里每个 zone 一套相同规则，覆盖两条隧道全部子域；`cd cloudflare/terraform && just apply`）：自定义规则 4 条（WordPress/PHP 扫描 · 敏感文件 · 漏扫 UA · 非标方法），Free 额度 5、**剩 1 槽**。新敏感路径并进「敏感文件」，term 一律套 `lower()`（`contains` 区分大小写）；刻意不拦的见行内注释。限流 1 条（Free 上限，共用计数器）：认证端点（`/login`,`/oauth2`,`/api/login`,`/signin`,`/v1/auth`）+ `draw.meirong.dev` 的 `/socket.io/`（Excalidraw 公开协作中继），30 req/10s/IP+colo → 封 10s。Managed Ruleset / OWASP CRS / 泄漏凭据检测要 Pro。
- ☠️ **Free 档没有信誉/评分类防护**：`cf.threat_score` [恒为 0](https://developers.cloudflare.com/ruleset-engine/rules-language/fields/reference/cf.threat_score/)（基于它的规则已删），`cf.waf.score` 仅 Enterprise（Business 只有 `cf.waf.score.class`）。现存防护全是确定性规则 + Browser Integrity Check：评估 WAF 效果别算信誉类，空槽位别硬塞规则，Security Level 只剩 Under Attack 开关的作用（`medium` = 常态）。可疑访问判读见 [suspicious-traffic-investigation.md](../runbooks/suspicious-traffic-investigation.md)。
- **Zone settings**：SSL Full、TLS 1.2+、Always HTTPS、Security Level Medium、Browser Integrity Check、Email Obfuscation、Hotlink Protection、Opportunistic Encryption。**API Token**：Zone DNS / WAF / Settings Edit + Cloudflare Tunnel Edit。

## 3. 身份与访问 (Identity) — ZITADEL OIDC

- **单一 IdP** `auth.meirong.dev`（oracle-k3s），无共享入口层 SSO：每个服务要么公开、要么原生 ZITADEL OIDC（Grafana / Miniflux / ArgoCD / Vault，client 由 `zitadel/scripts/*.sh` 幂等下发，creds 经 Vault→ESO，本地账号保留为后备；Vault 的后备是 token 登录）、要么自带认证。
- **刻意公开无认证**：`pdf.meirong.dev`(BentoPDF，纯客户端 WASM，文件不出浏览器)、`draw.meirong.dev`(Excalidraw)。
- **GitHub 联邦锁定注册**：`isCreationAllowed/isAutoCreation=false` + `autoLinking=EMAIL`，GitHub 身份只能按已验证邮箱链接到既有用户。
- **MFA**（2026-12-02 起）：密码登录强制第二因子（`forceMfaLocalOnly`），GitHub 登录靠 GitHub 自己的 2FA（[identity.md](identity.md)）。
- **Kubernetes API**（2026-12-08 起）：两集群 apiserver 用结构化认证（`k8s/ansible/files/apiserver/authn.yaml`）接 ZITADEL，
  用户名 `oidc:<sub>`、组 `zitadel:<角色>`，匿名访问显式关闭；RBAC 分 viewer / operator / 经 `--as=sudo:admin` 提权三档，
  清单在 `k8s/helm/manifests/rbac/` 与 `cloud/oracle/manifests/rbac/`，另有三条 Warn 级 VAP 看守 RBAC 写法。人员客户端的切换见 ROADMAP #29。
- 部署形态与各 app 接入的唯一真相源是 [identity.md](identity.md)。

## 4. 密钥管理 (Secrets) — Vault + ESO

- **Vault 是所有 app 密钥的唯一真相源**，ESO 同步到 K8s Secret。路径约定：homelab `secret/homelab/<svc>`，oracle `secret/oracle-k3s/<svc>`。
- **静默陈旧防护**：`externalsecret`/`(cluster)secretstore` `Ready=False` 经 Telegram 告警（`manifests/monitoring/alerts/eso-alerts.yaml`），防 Vault 封印/token 过期后 app 静默用旧值。
- ⚠️ **Secret 后到时，用 env 读它的 pod 要重启**：`secretKeyRef` 写了 `optional: true` 的 env 在 Secret 不存在时**整个缺失**（不是空串），
  Secret 后来同步出来也不会刷新（只有挂载的卷会）。于是 ExternalSecret 绿、数据在、pod Running，消费方手里却没有凭据。
  Reloader 也帮不上：它把 Secret 第一次出现当作新增，不触发重启（`k8s/helm/values/reloader.yaml`）。写了新 Vault 路径后
  手动 `rollout restart` 这类消费方，验收看容器里变量的长度，不看 ExternalSecret 状态。
- 本地 `.env` 仅用于 bootstrap token（gitignore）。
- **ServiceAccount token 默认不挂**（2026-12-08，两集群，CIS 5.1.5 / 5.1.6）：原生 MutatingAdmissionPolicy
  `default-sa-no-token-automount` 把每个 ns 的 default SA 设为 `automountServiceAccountToken: false`（新建 ns 自动生效；
  策略之前就有的已用 `scripts/converge-default-sa.sh` 收敛；改 SA 不影响在跑的 pod，重建后才去掉 token），没有 RBAC 的专用 SA
  在各自来源里关掉（jobs-sg、Alertmanager、tempo）。chart 在 pod 上显式写了 `true` 的，收敛 SA 也去不掉，要在 values 里关：
  argocd-redis 用 argocd ns 的 default SA，chart 默认 `redis.automountServiceAccountToken: true`，已在
  `k8s/helm/values/argocd.yaml` 关掉（manual-helm，改了要 `just helm deploy-argocd`）。
  兜底的 VAP `default-sa-token-not-mounted` 对「用 default SA 却挂了 token」的 pod 只告警（Warn + Audit），在审计日志里查：
  `{service_name="kube-apiserver-audit"} |= "default-sa-token-not-mounted"`。要 token 的工作负载用专用 SA，或在 pod / SA 上显式写 `true`。
  已知例外（有 token、无 RBAC，刻意不动）：ESO webhook（controller-runtime 启动要 in-cluster 配置）、cilium-envoy 与
  Kyverno 迁移 Job（手工 helm 的平台组件）、zitadel-login（chart 没有这个开关，改 values 要动全站 IdP）。
- **Vault 的结构性配置在 `vault/terraform/`**（认证方式、policy、audit；KV 的值不在里面）。人员走 ZITADEL OIDC 两档 policy（[identity.md](identity.md)）；
  root token 的退场进度见 [plan](../plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md)。
- **应用数据库凭据是 Vault 动态凭据**（2026-12-02 起，两边 `apps-pg` 的全部租户与夜备；`zitadel-pg` 刻意除外）：ESO `VaultDynamicSecret` 每 48h 领一个 7 天过期的新 PG 用户，Reloader 按 Secret 标签重启消费方。泄漏处置 `just vault db-revoke`（[runbook](../runbooks/db-credential-leak.md)）。
  运行时行为（2026-12-10 对着两个集群核过）：
  - **一个 ExternalSecret 一个 PG 用户**，不按 pod，也不按发布：同一个 Secret 的所有副本共用一个用户；
    一个服务有几个用生成器的 ExternalSecret 就有几个用户（blogstats 的读、写各一个）。
  - **只在 ExternalSecret 刷新时领新的**：首次创建、`refreshInterval` 到期、spec 或注解变化（force-sync 就是改注解）。
    滚动发布、pod 重启、扩缩容都不领。因果是「换了凭据 → Reloader 重启」，不是「发布一次 → 领一次」。
    为什么不改成发布时才领，见 [ADR](../decisions/vault-dynamic-db-credentials.md) 的选项 E。
  - ⚠️ **刷新时刻没有抖动**：下次刷新 = 上次刷新 + `refreshInterval`。同一时间切换、或被同一个提交改过的
    ExternalSecret 从此同秒刷新，消费方同秒重启：12-02 同批切换的那几个，在两个集群上每 48h 同一秒起新 ReplicaSet。
    错开的办法是分不同时间各打一次 force-sync；之后一个提交批量改这些 ExternalSecret，它们又会重新对齐。
  - **漏重启不会马上坏**：Secret 换了而 pod 没重启，旧用户要到 TTL 才被 Vault 断开会话、`DROP ROLE`，
    也就是漏掉那次刷新之后约 5 天（TTL − 刷新间隔）才断库。动态凭据的 Secret 必须带 Reloader 标签。
  - **Reloader 只改 pod 模板注解**（`reloadStrategy: annotations`），不直接删 pod，替换节奏由 Deployment 的
    `strategy` 决定。`Recreate` 每次轮换都先停后起（`multica-backend` 用的是 chart 默认的 `Recreate`）；默认的 25%
    从 4 个副本起每批会先停 1 个，要严格逐个换就写 `maxUnavailable: 0`；PDB 只管驱逐，管不了滚动发布。
    新旧 pod 并存期间各用各的凭据，两份都有效。
  - ⚠️ **吊销会让所有副本同时断库**：它们共用一个用户，`vault lease revoke` 或领凭据的 token 过期都会一次断开全部会话。
    liveness 探针别查数据库，否则 kubelet 会把所有副本一起重启。
  - 只在启动时读环境变量的 JVM 服务（Spring Boot）也走这条路，但要 `RollingUpdate` 加 actuator 的 readiness，
    并按滚动期间同时跑两个 JVM 的内存峰值留 requests。自研服务想不重启就换凭据的另一条路见 ADR 的选项 F。
- **静态 KV 的 Secret 改了值不会自动重启消费方**：Reloader 只看带 `reloader.stakater.com/watch: "true"` 标签的 Secret，
  这个标签目前只打在动态凭据的 Secret 上。改了 Vault KV，ESO 在刷新间隔内更新 Secret，用 env 读它的 pod 却一直用旧值，
  要手动 `kubectl --context <ctx> -n <ns> rollout restart deploy/<name>`（cloudflared、external-dns、litellm 的各个上游 key 都是这样）。
  要补就在 ExternalSecret 的 `target.template.metadata.labels` 加上这个标签：Reloader 只在内容真变时触发，
  每小时一次的刷新不会变成每小时一次重启。⚠️ 打上标签的那一次不会触发（`k8s/helm/values/reloader.yaml` 文件头）。
  ☠️ 别给 `apps-pg-*`、`zitadel-masterkey` 加：前者会让一次 KV 改动重启共享数据库，后者换了值本来就解不开存量数据。
- **audit**（2026-12-02 起）：`stdout/` 设备 → otel filelog → Loki，密钥值是 HMAC。⚠️ 这是「fail-open」约束的有意例外：
  Vault 的 audit 是 fail-closed，所有设备都写不进时拒绝一切请求（理由见 [ADR](../decisions/vault-human-access-oidc.md)）。
- **Terraform state 是 Vault 之外另一处成规模的明文密钥**（两台 VM 的 cloud-init 用户密码、Aiven 服务的连接信息与密码；Cloudflare/Oracle 那三个 root 没有）：
  放在 R2 私有桶 `homelab-tfstate`，token 只授权这一个桶，☠️ 不与公开仓库 home-stack 的 CI 共用桶；
  执行机本地另有改动前快照 `.tfstate-snapshots/`（0600、gitignored）→ [terraform-state.md](terraform-state.md)。
- ☠️ 密钥别进命令行：argv 会被 Tetragon 送进 Loki（§8.5）。
- **不留常驻明文 Vault 清单**：`vault_values.md` 一类 dump 按需生成、用完即删，`.gitignore` 的 `**/vault_values.md` 作护栏。陈旧 dump 比没有更糟（死路径与漏掉的活路径并存）。

## 5. 准入管控 (Admission)

- **PSA 是地板**（双集群）：内置、零开销、Kyverno 宕了也生效；只在 Pod 创建/更新时评估，**不杀已运行 Pod**。
  仓库清单建的 ns 由 ArgoCD 打标签（H5 兜底），chart / k3s 自建的 ns 由 `just harden-psa` 打、`just psa-check` 兜底。
- **Kyverno 只在 homelab**：4 条 CEL ValidatingPolicy，`disallow-latest-tag`、`require-requests-limits` 为 Deny，
  `restrict-image-registries`、`require-probes` 为 Audit；全部 fail-open，Deny 的实际语义是「controller 存活期间强制」。
  🚧 oracle 没有策略引擎（§11）。
- **资源护栏**：LimitRange 按 ns 逐个铺（不是全集群），ResourceQuota 只限对象数量。

等级矩阵、下发路径、Kyverno 的 Audit→Deny 方法论与豁免通道、护栏覆盖表 → [admission-control.md](admission-control.md)。

## 6. 供应链与漏洞扫描 (Supply chain / CVE) — Trivy Operator

- **扫描面**：运行中镜像的 CVE（`HIGH,CRITICAL` + `ignoreUnfixed`）+ 配置审计 + RBAC 评估 + 镜像内暴露密钥（最高信号），结果落为 CR；告警 `trivy-alerts.yaml` → Telegram，看板在 Grafana `Security` 文件夹。homelab 扫描串行（`scanJobsConcurrentLimit:1`，控并发防抢占；oracle 2），CIS 交给 kube-bench。
- ☠️ **失败几乎全静默**：告警只数现存报告，缺报告按 0 计，「漏扫」与「已清零」外观一致。**判据永远是报告数 vs 工作负载数**，不是告警绿不绿。
- 配置、各类静默失败的机制、强制重扫与覆盖率体检见 [trivy-cve-ops.md](trivy-cve-ops.md)（唯一真相源）。

## 7. CIS 合规与节点加固

- **kube-bench**：每周日 05:00 UTC CronJob，k3s 基准（`k3s-cis-*`，通用基准会满屏假 FAIL），结果 stdout→Loki（`{k8s_namespace_name="kube-bench"}`，标签是 OTel 风格，写 `namespace=` 查不到）。专用 ns 标 privileged（hostPID + host 挂载）。⚠️ k3s 基准第 1 节（控制面组件）的自动检查靠
  `journalctl -m -u k3s` 找 `Running kube-apiserver` 那一行读参数，而 CronJob 没挂宿主的 journal：这一批（1.2.1 anonymous-auth、
  1.2.17 secure-port 等）读不到参数一律 FAIL，不反映 apiserver 的真实配置。apiserver 的认证、审计、静态加密以
  `just ansible verify-node` / `just oracle verify-node` 为准。
  - ⚠️ 必须钉 control-plane（`nodeSelector: node-role.kubernetes.io/control-plane`）：控制面检查项只在控制面节点上有意义，排到 `k8s-worker-106` 会「看起来通过」而实际没审控制面。
  - 残余缺口（有意接受）：worker 的 node 级检查项（kubelet 文件权限等）无覆盖。要补就改 DaemonSet 式逐节点审计，或给 worker 加一个 `--targets node` 的第二 CronJob。
- **主机 SSH 与防火墙**：全舰队 sshd 只认 key。三台 Ubuntu 节点（k8s-node / worker / oracle）cloud-init 出厂即如此；两台 PVE 宿主（pve-1 / storage-106）由 `proxmox/ansible` 的 `just sshd-harden` 落 drop-in `00-homelab-hardening.conf`，盖掉 PVE 安装器写死的 `PermitRootLogin yes`（2026-11-06 起，此前宿主可被局域网爆破 root 密码）；公网 VPS vps-1 由 `cloud/vps-1/ansible` 的 `just sshd-harden` 落同款 drop-in。8006 网页的 root 密码走 pveproxy+PAM，不受影响，是 SSH 进不去时的后门。⚠️ 主机防火墙开着的是 oracle（firewalld + fail2ban，公网实测只通 22）和 vps-1（ufw 入站默认拒绝，只放 22、Tailscale 直连与 `tailscale0`，加 fail2ban 的 sshd jail，`cloud/vps-1/ansible` 的 `just firewall`）；homelab 四台全关（pve-firewall disabled、k8s 节点的 ufw 被 `setup-k3s.yaml` 故意关），靠「NAT 后无公网入站」挡，局域网与 tailnet 内全端口可达。
- **宿主层监控**（2026-12-17 起，五台 Linux 宿主）：补丁状态（安全更新待装期限 auto 2 天 / PVE 14 天、维护窗口 35 天、待重启 30 天）、auditd 只记关键文件写入并进 Loki 留 90 天、Lynis 周跑、两台 PVE 每天 Trivy 扫包库，采集器自身的缺失 / 失败 / 停更也告警。取舍见 [ADR](../decisions/host-security-monitoring.md)，指标、告警与部署入口见 [host-security-monitoring.md](host-security-monitoring.md)。
- **节点加固**（`setup-k3s.yaml`）：先落盘 `/etc/sysctl.d/31-k8s-protect-kernel.conf`，再在 config.yaml 开 `protect-kernel-defaults:true`。**现网需维护窗口 `systemctl restart k3s` 才生效**。
- **API 审计日志与 Secret 静态加密**（2026-12-08 起，两集群）：apiserver 参数以 drop-in 放在节点 `/etc/rancher/k3s/config.yaml.d/`，
  源文件在 `k8s/ansible/files/apiserver/`，两集群的 `setup-k3s.yaml` 在首次启动 k3s 之前就放好（重建出的节点从第一次启动起就加密、审计），
  现网改动用 `apiserver-identity.yaml` 下发；巡检是两边的 `verify-node`（匿名 401、文件与仓库一致、改了没重启、加密状态、审计在写）。审计策略对 Secret / ConfigMap 只记元数据，RBAC、准入、exec 类写操作记请求体，
  节点 `/var/log/kubernetes/audit/` 按大小轮转，经两集群 OTel 的 `filelog/apiserver-audit` 进 Loki（`{service_name="kube-apiserver-audit"}`，
  留 30 天），告警见 §9。⚠️ 审计策略只在 apiserver 启动时读，改了要重启 k3s。没做成告警的两类用现成查询看：
  `sudo` 提权 `{service_name="kube-apiserver-audit"} |= "impersonatedUser" | json imp="impersonatedUser.username", user="user.username" | imp="sudo:admin"`；
  进容器 `{service_name="kube-apiserver-audit"} |= "\"subresource\":\"exec\""`。静态加密是 k3s `secrets-encryption`（aescbc）；
  ☠️ 跑过 `rotate-keys` 之后不能再删 `51-secrets-encryption.yaml`，否则 apiserver 读不出任何 Secret。
- **edge 节点（vps-1）的信任边界**（2026-12-20）：公网机器入群后，按「它的 root 会被拿走」设防。
  - **注册闸**：k3s 的 agent token 在节点上，持有者能用**任意节点名**注册一台不带污点的节点（本地同版本 k3s 复现：6 个无容忍的 pod 一半落了上去）。
    NodeRestriction 只管已有凭据的节点改自己（禁改污点、禁碰 `node-restriction.kubernetes.io/` 标签、只能建同名 Node），管不到新名字；
    节点也删不掉自己的 Node。闸是 oracle 的 VAP `node-registration-allowlist`（Deny + Audit，只拦 kubelet 身份的注册）：只放行 `oracle-k3s` / `vps-1`，
    且 `vps-1` 必须带 `meirong.dev/edge` 污点。⚠️ **新增或改名节点要先改这份名单**。
  - **隔离靠污点、不靠标签**：节点能改自己的非保留标签（`--dry-run=server` 实测放行），改不了污点。所以我们自己的 node-exporter / node-mem-profile /
    otel-collector 不再写「容忍一切」，改成只容忍控制面污点；nodeAffinity 留作第二道。**新增 DaemonSet 禁写无 key 的 `operator: Exists`**。
  - **剩余暴露面（有意接受）**：Cilium agent 的 ServiceAccount 令牌（可创建 CiliumIdentity、改 CiliumEndpoint；`cilium-secrets` 命名空间现为空，没有可读的 Gateway 私钥）；
    按 Node authorizer 的设计，kubelet 凭据只读得到绑到本节点的 pod 的 Secret（现在上去的只有 cilium / cilium-envoy / tetragon）；
    对 oracle pod 网络的 IP 层可达：靠各 ns 的入口白名单收窄，已写好并按 [方案 §7.6](../plans/2026-11-10-cilium-network-policy.md) 先灰度再转 enforce；基础设施 ns 不在范围内（方案 §3.2）。
    持 root 的攻击者能否经 VXLAN 伪造按身份写的白名单里的身份，未实测，这是 [ADR](../decisions/cilium-wireguard-not-enabled.md) 重评 WireGuard strict 的理由。
  - **节点间加密不开**：链路本来就在 Tailscale 里，且要两集群同开，见 [ADR](../decisions/cilium-wireguard-not-enabled.md)。
  - **出口代理与跨账户共享边界**（2026-12-27）：
    - `vps-1` 运行 `sing-box`（无特权 `sing-box` 用户，仅赋 `CAP_NET_BIND_SERVICE`），提供两路入站——Tailnet 内 `tailscale0:18080`（`mixed` 账密认证，ACL 经 `autogroup:shared` 仅放 `:18080`）与公网 `:443`（`VLESS + Reality`，无有效 UUID/密钥握手回退真实 TLS 目标，`ufw` 放行 `443/tcp`）。两路入站共用路由层解析后 `ip_is_private` 阻断 + 内核 `SINGBOX_EGRESS_GUARD`（`OUTPUT -m owner --uid-owner sing-box` 放行 `REPLY`、拒 `ORIGINAL` 私网/Tailscale CGNAT/IMDS 与全 IPv6）双重防 DNS Rebinding SSRF；剧本每次运行末尾都以 `sing-box` 身份实连一次 IMDS，必须立即被拒才算通过；凭据留本地 `.private/vps-1-egress-proxy.yaml`。`vps-1` 在 tailnet 里是无 tag 的用户设备，共享进来的节点对它的可见范围由 tag 机制决定（[tailscale-network.md](tailscale-network.md#️-tagged-devices-cannot-reach-shared-nodes)）；待办：评估 `vps-1` 改为 tagged 设备，新增的纯出口 VPS 默认 tagged 入网。
    - `oracle-k3s`（`node0`）通过 GitOps 运行 `egress-proxy/sing-box`（非 `hostNetwork`，容器监听 `8443` 经 Cilium `hostPort: 443` 仅绑 `10.0.0.26`，`priorityClassName: bulk`，`VLESS + Reality`，凭据在 Vault `secret/oracle-k3s/egress-proxy` → ESO）：应用层解析阻断叠加 Cilium `egress-proxy-lockdown`（`enableDefaultDeny.egress: true`，只放公网 IPv4 TCP）与 `deny-oci-imds`，跨区转发走原生 nftables `firewalld` policy `egress-proxy-fwd`（仅 `public → trusted` `10.52.0.0/16:8443/tcp`，零 direct 规则）、不把 `node0` 共享给外部 Tailscale 账号（[ADR](../decisions/oracle-egress-proxy-inbound-443.md)）。

## 8. 网络安全 (Network) — Cilium + Hubble

- **数据面**：双集群 Cilium（eBPF + VXLAN），具备 `CiliumNetworkPolicy` L3/L4/L7 能力；ClusterMesh 经 Tailscale 互联。
- **当前态：默认放行 + Hubble 可见性**（relay 开，`hubble observe` 回答「谁在跟谁通信」，是日后默认拒绝的前置）。默认拒绝刻意延后（§11）；argocd chart 自带 4 条 NetworkPolicy 提供部分隔离。
- **节点层：Tailscale ACL 按需端口**（2026-12-19）：服务器之间从 `*:*` 收到逐条 grant，运维终端全通，agent 主机只给两个集群的 6443。
  CNP 管被策略选中的 pod；ACL 管节点本身、hostNetwork 进程与没进护栏的 ns，两层互补。ACL 只认节点，同一节点上的 pod 共享该节点的授权。
  规则表与加端口的流程见 [tailscale-network.md](tailscale-network.md#tailscale-tags-and-acl)。
- **定向收口的 CNP**（2026-11-10 上线）：homelab 10 条、oracle 13 条（私网出口护栏、Vault / Postgres 等入口白名单、抓取类与 `egress-proxy` 默认拒绝出口白名单）。
  **两集群都在拦截**（`policy-audit-mode: false`；homelab 2026-12-19、oracle 2026-12-20）：被拒到私网 / IMDS 的出口回 ICMP 不可达、立即失败；
  ⚠️ **pod 到 pod 的默认拒绝是静默丢包**（oracle 实测 `rss-system → loki-gateway` 是 `EGRESS DENIED`、`policy-verdict:none`，客户端超时而不是立即报错）。
  丢包进 `CiliumPolicyDrops` 告警与 Loki，`just helm netpol-verdicts` 看明细，止血用 `just helm netpol-brake <context>`（秒级切回只记录，agent 重启后失效）。
  oracle 翻 enforce 时，readlist 的零出口 NetworkPolicy、IMDS 那条 CCNP、argocd chart 的 4 条 NetworkPolicy 也一并从「只记录」变成拦截（此前 audit 是按 endpoint 生效的，
  2026-12-02 实测所有带策略的 endpoint 都是 `Disabled (Audit)`），audit 窗口实际持续了 5 周以上。翻之前核过的判决：opencost / zitadel-login 探 IMDS（该拦；opencost 启动时探一次云厂商，拿不到照常回落默认）、homelab 节点本机 → `apps-pg-1:80`（pod 不监听 80，无依赖）。IMDS 仍有第①层（关 IMDSv1）挡 SSRF。⚠️ audit 下「连得上」不能证明规则写对，要看判决。翻转的过程与验收见 [方案](../plans/2026-11-10-cilium-network-policy.md) §7.4。
- **自建网络管控之一：readlist Job 零出口**（oracle）：`readlist-snapshot-no-egress` / `readlist-score-no-egress`，标准 `networking.k8s.io/v1` NetworkPolicy（Cilium 照常执行，不需要 CNP；⚠️ oracle 2026-12-20 翻 enforce 之前的全局 audit 期间，它和 argocd chart 的 4 条一样只记录不拦截，现已拦截），`egress: []` 即全拒（含 DNS）。按数据敏感度切分：能读 calibre 书库与 `app.db`（含密码 hash/OIDC 凭据）的 snapshot/score 零出口，能出网的 ingest 挂不到 calibre 卷。可复用到其它碰敏感卷的 Job，但**只覆盖这两个短命 Job**，不代表有 ns 级或集群级默认拒绝。
- **自建网络管控之二：oracle 的 IMDS**（2026-11-10）。pod 的出口经节点 SNAT，IMDS 分不出请求来自 pod 还是节点；此前任何 pod 发一个不带头的 GET，就能取到实例主体的证书和私钥。现在有两层：①实例关了 IMDSv1（`cloud/oracle/terraform/main.tf` 的 `instance_options`），v2 必须带 `Authorization: Bearer Oracle` 头，SSRF 带不上；②CCNP `deny-oci-imds` 拦所有 pod 到 `169.254.169.254:80`，防 pod 被拿下 RCE 后自己加头。hostNetwork 进程（oracle-cloud-agent）不受影响。☠️ 只拦 80：同一地址的 `:53` 是 VCN DNS，CoreDNS 的 `oraclevcn.com` 块只转发给它，误拦会重演 2026-08-13 的 musl SERVFAIL 故障。2026-11-10 在控制台核对过，没有 dynamic group 匹配这台实例，实例主体凭据当前没有任何权限；以后要用实例主体授权，先确认这两层都还在。

## 8.5 运行时检测 (Runtime detection) — 两集群统一 Tetragon

2026-11-24 起两集群统一 Tetragon（Falco 退役，[ADR](../decisions/runtime-detection-tetragon-both-clusters.md)）：
两条 TracingPolicy（容器逃逸类 syscall、敏感文件访问）**只观察、不拦截**；健康告警走 Prometheus，检测告警走
Loki ruler（策略命中 / 应用起 shell / 无文件执行 / 攻击工具命令行）。☠️ 进程事件带完整 argv，**命令行里的密钥会进 Loki**。
部署、告警与放行、换内核闸门、已知坑、验证方法 → [tetragon-runtime-detection.md](tetragon-runtime-detection.md)。

## 9. 安全可观测与告警

- **告警链路**（Alertmanager → Telegram、`Watchdog` 死人开关）的唯一真相源是 [observability-alerting-slo.md](observability-alerting-slo.md)；⚠️ 死人开关有已证实的失明盲区（[dead-mans-switch.md](dead-mans-switch.md)）。运行时检测（两集群 Tetragon）经 Loki ruler 进同一个 Alertmanager（§8.5）；Falcosidekick 那条绕过 Alertmanager 的直推通路随 Falco 于 2026-11-24 退役，Alertmanager 本身的失效靠死人开关兜。Gotify 与旧 bridge 已退役（[决策](../decisions/alerting-telegram-migration.md)）。
- **新增 `PrometheusRule`/`ServiceMonitor` 必须带 `release:kube-prometheus-stack`**，否则 operator selector 忽略。
- **安全相关规则**：`eso-alerts.yaml`、`trivy-alerts.yaml`、`tetragon-alerts.yaml`、`host-security-alerts.yaml`（Prometheus）+ `loki-rules.yaml` 的 tetragon-runtime 组、`host-audit` 组与 `k8s-audit` 组（Loki ruler；后者 4 条：审计管道断流 / admin 证书在节点外被用 /
  GitOps 之外改 RBAC / 人提权读 Secret），多集群靠 `cluster` 标签区分。
- **看板**：Grafana `Security` 文件夹 3 张：Trivy 漏洞概览（Prometheus）、Kyverno 准入策略（Prometheus，各 controller ServiceMonitor）、运行时与审计事件（两集群 Tetragon + kube-bench，Loki）。网络流用 Hubble CLI。
- **别处的可见性**：Kyverno 存量违规看 `kubectl get polr -A`（counter 指标只适合看趋势）；PSA violation 在 `kubectl get events`。

## 10. 威胁模型与覆盖矩阵

| 威胁 / 攻击面 | 缓解控制 | 覆盖 |
|--------------|----------|------|
| 外部漏洞利用 / 扫描 | WAF + 应用流量零暴露 + 限流；oracle 节点公网入站只剩 4 条（§2） | ✅ |
| 凭据窃取 / 未授权访问 | ZITADEL OIDC（锁定注册）+ 各 app 认证 | ✅ |
| 密钥泄漏（静态） | Vault + ESO；Trivy exposed-secret 扫镜像；gitleaks 扫公开仓库（本地 `just check`/pre-push + CI `secret-scan.yml` 扫全历史） | ✅ |
| 密钥静默陈旧 | ESO 健康告警 → Telegram | ✅ |
| 不安全 Pod（特权/逃逸） | PSA baseline（双集群） | ✅ |
| 镜像用 :latest | Kyverno disallow-latest-tag（digest-aware） | ✅ Enforce |
| 配置劣化（无 limits/probes/不可信仓库） | Kyverno Audit + LimitRange 护栏 | 🟡 Audit + 护栏 |
| 镜像已知 CVE | Trivy（HIGH/CRITICAL）→ Telegram + 看板 | ✅ |
| 节点/控制面配置不合规 | kube-bench 周巡检 + protect-kernel-defaults | ✅ |
| 宿主补丁滞后 / OS 包已知 CVE | 补丁状态告警（按宿主的补丁方式分期限）+ Trivy rootfs（PVE）+ Lynis 加固指数趋势 | ✅ |
| 宿主关键文件被改（账号、sudo、sshd、SSH 密钥） | auditd → Loki ruler（按宿主、文件类、进程、登录用户报） | 🟡 观察期 |
| 集群内越权 / 绕过 GitOps | apiserver 审计 → Loki ruler（admin 证书离开节点、GitOps 之外改 RBAC、人提权读 Secret） | 🟡 观察期 |
| 容器内运行时入侵 | Tetragon（两集群：2 条观察版 TracingPolicy + Loki ruler 的应用起 shell / 无文件执行 / 攻击工具命令行 → Telegram） | ✅ 观察版，调优持续 |
| 东西向横向移动 | 网络默认拒绝 | ❌ 延后（仅 Hubble 可见性） |
| 数据丢失 | restic 双集群 CronJob（Vault raft / pg_dump / sqlite）→ 106 ZFS + 恢复演练通过 | 🟡 本地单副本，无离站 |

## 11. 已知缺口与路线图

1. **运行时检测调优**（观察版已部署，§8.5）：① Tetragon 还没做的：异常外联、ServiceAccount token 读取（都要先有「谁该读 / 该连谁」的基线，否则满屏误报）；`kubectl exec` 起的 shell 有意不报；观察一段时间后再评估是否提严，**拦截型策略要先写 ADR**；② 有意未移植的 Falco 规则（访问 K8s API、packet socket、release_agent、链接覆盖敏感文件、非标端口 SSH，理由见 [ADR](../decisions/runtime-detection-tetragon-both-clusters.md)）；③ oracle 的「应用起 shell」基线只有上线后数小时。
2. **网络默认拒绝（门控灰度）**：Hubble 基线流量 → 每端点 `PolicyAuditMode` 只记不拦 → 单个无状态叶子 ns（personal-services/homepage）试点 CiliumNetworkPolicy（放行 DNS/Envoy/必要 egress）→ soak → 逐 ns 评估，**建议只对对外暴露 ns 做**。
3. **审计告警在观察期**：`k8s-audit` 组的放行清单（会自己写 RBAC 的组件、admin 证书的合法来源）是 2026-12-08 上线首日按实测定的；
   M5 的 kubeconfig 改用 OIDC 之前，admin 证书那条对 M5 本机是盲的（ROADMAP #29）。
4. **Kyverno Audit→Enforce**（[admission-control.md](admission-control.md) §2）：`require-requests-limits` 已于 2026-11-18 提升，剩 `require-probes`（先按 ns 豁免批处理）与 `restrict-image-registries`（长期保持 Audit——它抓的是镜像串写法，不是来源）。提下一条之前有两个前置：① 打开并实测 PolicyException 通道（现在是关的）；② 顺手把 `disallow-latest-tag` 改成原生 ValidatingAdmissionPolicy，填上 oracle 零引擎的空子——`--generateValidatingAdmissionPolicy=true` 已开，per-rule 开关是 `rules[].validate.cel.generate: true`，两集群都 v1.35（VAP 自 1.30 GA，homelab 已有 Cilium 的一条在跑）。⚠️ Kyverno 生成的 VAP 是否真生效**尚未实测**，先拿一个 ns 试一条并 `kubectl get vap` 核对。
5. **离站备份**：restic 仓库只有 106 本地 ZFS 单副本，未同步到云端（OCI always-free / B2）。见 [backup-recovery.md](../runbooks/backup-recovery.md)、[ROADMAP.md](../ROADMAP.md)。
6. **oracle 节点 firewalld 规则收口**（开放项）：`public` zone 里还有早期 CNI 与 microk8s 试验留下的规则，逐条确认归属后再删。☠️ 两个坑：`enp0s3` 也在 `public` zone，误删可能切断节点到 API 的路径；有 direct 配置时 `firewall-cmd --reload` 会冲掉 Cilium iptables（[records/2026-10-01](../records/2026-10-01-oracle-firewalld-flushes-cilium-iptables.md)；现为 0 条，verify-node 断言）。`just oracle verify-node` 会查 firewalld 在不在运行（[records/2026-12-04](../records/2026-12-04-oracle-firewalld-boot-ordering-cycle.md)）。Security List 的入站规则只按 §2 那四条维护，新增前先过 ADR。
7. **Nakama 管理控制台用应用自带口令**（2026-08-25 决定接受）：`nakama-console.meirong.dev` 不在 ZITADEL 后面。口令是 32 字节随机值（Vault `secret/homelab/nakama` → `console_password`），带不安全默认值的 key 全已换掉。收紧方式是在 HTTPRoute（`k8s/helm/manifests/gateway/route-nakama-console.yaml`）前加 oauth2-proxy 或 Cloudflare Access，改口令不改变这一点。
8. **泄露处置的顺序**：先吊销或轮换，再改写历史。改写历史只是卫生，不算处置：重写前的对象在 GitHub 上仍可能被访问。流程与实例见 [records/2026-10-26](../records/2026-10-26-litellm-keys-in-public-repo.md)。
9. **ArgoCD 在 oracle-k3s 上统管两个集群**（有意接受）：经 ESO 从 Vault 拿 homelab 的 `argocd-manager` 凭据（cluster-admin）。AppProject 按集群拆分（[决策](../decisions/argocd-project-per-cluster.md)）只收窄「误投」，不收窄凭据；真收窄要给 homelab 侧 SA 降权到实际需要的资源类型，另评。现有措施：ArgoCD 在 ZITADEL OIDC 之后；token 自 2026-12-04 起是 Vault 每 24h 现签的绑定 token（此前是不过期的旧式 SA token），怀疑泄露时重建 SA（[runbook](../runbooks/argocd-control-plane-on-oracle.md#bootstrap-依赖不进-gitops重建时要手工应用)）。
10. **Timeslot 管理面用 Basic Auth**：`slot.meirong.dev/admin/` 无 OIDC（[app-native-oidc-sso](../decisions/app-native-oidc-sso.md) 的已知代价），口令是 Vault `secret/oracle-k3s/timeslot` 的 32 位随机值，经 ESO 下发（原为公开 chart 默认值，2026-09-03 已修，helm 遗留的 `timeslot-secrets` 已删）。☠️ 别用 `--set x=$(vault kv get …)` 给 helm 喂密钥：路径不存在时 shell 给空串，helm 照样成功、chart 用默认值兜底，零报错；这类配置只能读一次线上值来确认生效。
11. **收窄 106 `/storage` 的 NFS 导出**（ROADMAP #28）：现行规则、路由器改源地址的坑与收窄步骤见 [storage.md](storage.md) 的 NFS 导出条目；2026-12-19 pve 已拦 NAT 后的 VM 访问 106 的 NFS。restic 仓库与 vzdump 是独立数据集，不在这个导出里；`mrstorage` 有 sanoid 递归的每小时快照，106 上 `zfs_admin_snapshot=0`，NFS 客户端删不掉快照，误删误改的文件在保留期内都能找回。

## 12. 运维入口

| 需求 | 入口 |
|------|------|
| 部署/验证/回滚 | [../runbooks/security-hardening.md](../runbooks/security-hardening.md) |
| 身份/OIDC 接入 | [identity.md](identity.md) |
| 备份恢复 | [../runbooks/backup-recovery.md](../runbooks/backup-recovery.md) |
| 重启后恢复 | `cd k8s/helm && just homelab-recover` |

### 常用核查命令（在 `k8s/helm` 下执行，context: `k3s-homelab`）
```bash
just psa-status                                            # PSA 标签现状（仅 homelab）
just psa-check                                             # PSA 漂移哨兵：有 Pod 却无标签 → 非零退出
cd ../../cloud/oracle && just psa-status && just psa-check # oracle 侧同两条（各自的 ctx 与列表）
kubectl get validatingpolicies.policies.kyverno.io         # Kyverno 策略（CEL）
kubectl get polr -A                                        # Kyverno Audit 违规
kubectl get vulnerabilityreports,exposedsecretreports -A   # Trivy 发现
kubectl create job --from=cronjob/kube-bench kb-once -n kube-bench   # 手动跑 CIS
hubble observe --namespace <ns>                            # 网络流可见性
```
