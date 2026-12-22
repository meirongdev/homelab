# Identity — ZITADEL / OIDC 接入

> Last updated: 2026-12-22
> Status: 生效事实
>
> 身份面的部署形态与各应用接入细节。安全视角的摘要在 [security.md §3](security.md)；
> 入口层共享 SSO 为何被移除见 [decisions/app-native-oidc-sso.md](../decisions/app-native-oidc-sso.md)。

## 当前模型

- **单一 IdP**：ZITADEL `auth.meirong.dev`（oracle-k3s）。**没有共享入口层 SSO**（省掉每个请求的第二跳认证），
  `HTTPRoute` 保持 controller-neutral，认证放应用层。每个服务三选一：公开、原生 ZITADEL OIDC、
  自带认证（如 LiteLLM `/ui`、Timeslot admin Basic Auth）。不会说 OIDC 的应用才用
  [per-app oauth2-proxy](#无法直连-oidc-的应用per-app-oauth2-proxy)（当前无实例）。
- **刻意公开**：BentoPDF（`pdf`，纯客户端）与 Excalidraw（`draw`，画布只存浏览器 localStorage，
  套 SSO 保护不了任何东西，只添登录摩擦）。

## ZITADEL 部署形态（oracle-k3s）

- ZITADEL + Login V2（`zitadel-login` pod），清单在 `cloud/oracle/manifests/zitadel/`（ArgoCD
  `oracle-zitadel` App），chart 版本看 `zitadel.yaml` 里 HelmChart 的 `version`。masterkey 与 DB 密码
  仍在 `secret/homelab/zitadel`（从 homelab 迁来时沿用，没改成 `oracle-k3s/` 路径）。
- ⚠️ **Cilium `gatewayAPI.enableAppProtocol: true` 是硬前提**（`cloud/oracle/values/cilium.yaml`，
  即 cilium-config 的 `enable-gateway-api-app-protocol`）：没有它 console 的 v1 gRPC（auth.v1/admin.v1）
  过网关 404 → [../records/2026-06-07-zitadel-console-grpc-404.md](../records/2026-06-07-zitadel-console-grpc-404.md)。
- **部署机制是 k3s `HelmChart` CR，不是 ArgoCD Helm App**：改 `valuesContent` → git push →
  ArgoCD 同步 CR → k3s helm-controller 跑 `helm upgrade`。ArgoCD 只追踪 `HelmChart` CR 本身，
  所以手动 scale 其子 Deployment 不会被 selfHeal 拉回。
- **不入 git 的 bootstrap 依赖**：`zitadel` ns 里的 `login-client` Secret（Login V2 PAT）。
  setup job 在已恢复的 DB 上不会重建它，重建集群时要从备份拷入
  （`cloud/oracle/manifests/kustomization.yaml` 的 ZITADEL 注释 + [oracle-k3s-rebuild runbook](../runbooks/oracle-k3s-rebuild.md)）。

### DB: CloudNativePG

- CNPG `Cluster` CR `zitadel-pg`（单实例，Service `zitadel-pg-rw`，`zitadel` ns；PG 镜像钉在
  `zitadel-pg-cluster.yaml` 的 `imageName`）。operator 来自 ArgoCD `cnpg-operator` App（chart
  `cloudnative-pg`，版本看其 `targetRevision`），**必须与 Cluster CR 同集群**。
- 凭据复用 `secret/homelab/zitadel` 的 `db-password`（app 用户与 superuser 同密码，单租户 DB，刻意）。
  迁 CNPG 前最后一份 dump 在仓库外 `~/backups/zitadel-migration/`。
- ⚠️ **CNPG pod 是 `readOnlyRootFilesystem: true`**，`/tmp` 不可写（`touch /tmp/x` → Read-only file system）。
  临时文件放 `/controller`（可写 emptyDir）或 pgdata 下。
- ⚠️ **备份容器的 `pg_dump` 版本必须 ≥ 服务端**：client 16 拒绝 dump PG 17。所以
  `backup/base/cronjob.yaml` 钉 `alpine:3.22`（带 `postgresql17-client`）。

## 原生 ZITADEL OIDC 应用

**Grafana**（`grafana`）/ **Miniflux**（`rss`）/ **ArgoCD**（`argocd`）直连 OIDC；Jellyfin 走插件，见[下节](#jellyfin)。共同点：

- 各自的机密 WEB client 由 `zitadel/scripts/configure-oidc-app.sh` 幂等下发（为何不用 Terraform 见末节）。
- creds 放 Vault 应用自己的 path（`secret/homelab/{grafana,argocd-oidc}`、`secret/oracle-k3s/miniflux`，
  keys `oauth_client_id`/`oauth_client_secret`）→ ESO → 应用的 K8s Secret。
- **各应用本地账号密码登录保留为后备**（无锁死风险）。
- Redirect URIs：Grafana `…/login/generic_oauth`、Miniflux `…/oauth2/oidc/callback`、
  ArgoCD `…/auth/callback`（+ CLI 用的 `http://localhost:8085/auth/callback`）。

各应用要点：

- **部署路径不同**：Grafana → 改 `k8s/helm/values/kube-prometheus-stack.yaml` → git push（`kube-prometheus-stack` App）；
  ArgoCD 本体是 manual-helm → 写完 Vault 后 `cd k8s/helm && just deploy-argocd`；Miniflux（`oracle-rss` App）
  与 `argocd-oidc` ExternalSecret（`cloud/oracle/manifests/argocd/`，`oracle-k3s` App）随 git push 由 ArgoCD 调和。
- **Grafana**：`role_attribute_path: "'Admin'"`，任何 ZITADEL 认证过的身份都是 Admin（单用户 + 注册锁死的 IdP 下安全）。
  ⚠️ 往 ZITADEL 加人之前先看这里：Grafana / Miniflux / Jellyfin 所在的 `Homelab` 项目没开 roleCheck，新用户能直接登录它们，
  Grafana 还是 Admin。ArgoCD 与 Vault 已各自用独立项目 + roleCheck 挡住。
- **Miniflux**：`OAUTH2_USER_CREATION=1` 首次 SSO 登录自动建号；要保住 admin 权限，先用本地 admin 登录、
  在 Settings 里链接 OIDC 身份。
- **ArgoCD**：dex 保持禁用，用原生 `configs.cm.oidc.config`，`clientID/clientSecret: $argocd-oidc:oidc.client*`
  从带 `app.kubernetes.io/part-of=argocd` label 的 ESO secret 解析（与 chart 管的 `argocd-secret` 分开）。
  授权分两层（2026-12-02 起）：① ZITADEL 项目 `ArgoCD`（只装这一个应用）开了 roleCheck，没被授予 `argocd-user`
  的用户在 ZITADEL 就被拒；② 登录后 `rbac.policy.default: role:readonly`，管理员在 `policy.csv` 里按 ZITADEL 用户 ID
  （OIDC `sub`）点名。不按 groups 映射：ZITADEL 的角色 claim 是嵌套对象，ArgoCD 只认字符串数组。
  加管理员：`ArgoCD` 项目授予 `argocd-user` → `k8s/helm/values/argocd.yaml` 加一行 `g, <用户 ID>, role:admin` →
  `just deploy-argocd`（RBAC 热加载，不重启 pod）。只授角色不加行 = 只读。
  - ⚠️ 改 `oidc.config` 只热更 ConfigMap，必须 `rollout restart` `argocd-server`，否则首次 SSO 登录 500
    `Initializing OIDC provider (issuer: )`。
  - `just deploy-argocd` 报 SSA 字段冲突（如被 `kubectl-patch` 占着）时加 `--force-conflicts` 重跑，见 `k8s/helm/justfile` 注释。

## Jellyfin

**Jellyfin**（`media`，homelab）用原生 OIDC 插件，不是 oauth2-proxy 反代：

- **为什么是插件**：非浏览器客户端（iOS/Android/Kodi/Infuse、直连流媒体 URL）走 API token 不走 cookie，
  反代层的 oauth2-proxy 会把它们全挡掉；插件在认证层接 ZITADEL，API token / Quick Connect 不受影响。
  Navidrome 同理但无官方 OIDC，只用本地账号。
- **插件**：`aussierk/jellyfin-plugin-oidc`（安全加固 fork），由 `k8s/helm/manifests/media/jellyfin.yaml`
  的幂等 initContainer 下载到 `/config/plugins/`（dll 在则跳过），因为 Jellyfin 插件不能随 git 声明式安装。
  版本与匹配的 `targetAbi` 钉在那里，升 Jellyfin 前先核对。
- **ZITADEL client**：`jellyfin`（plain WEB OIDC + BASIC client auth，`configure-oidc-app.sh` 注册，Homelab 项目）。
  creds → Vault `secret/homelab/jellyfin-oidc`（keys `oauth_client_id`/`oauth_client_secret`）。
- **Redirect URI**：`https://media.meirong.dev/sso/OIDC/Callback/zitadel`（插件回调固定后缀，providerId = `zitadel`）。
- ⚠️ **未完成的手动环节**（GUI，无文件接口可预设）：Dashboard → Plugins → Provider 填
  authority/client/scopes/claims → Test Connection（端点 pinning）→ Role Mapping
  （单用户可映射 ZITADEL 角色 → admin）→ 登录按钮 BrandingSnippet。
  **保留至少一个本地密码 Jellyfin admin 作为 SSO 故障恢复路径。**

## Vault

人员登录走 ZITADEL OIDC（2026-12-02 起），取舍见 [decisions/vault-human-access-oidc.md](../decisions/vault-human-access-oidc.md)。
Vault 侧配置全在 `vault/terraform/`（`oidc.tf`、`policies/`），入口 `just vault plan` / `just vault apply`。

- **ZITADEL 侧**：独立项目 `Vault`，开 Assert Roles on Authentication 与 Check authorization on Authentication
  （在项目里没有角色的用户在 ZITADEL 这一步就被拒）；角色 `vault-admin` / `vault-operator`，授权由
  `zitadel/scripts/configure-project-roles.sh` 幂等下发。应用 `vault` 开 User roles inside ID Token，
  creds 在 `secret/homelab/vault-oidc`。
- **Vault 侧**：`oidc/` 挂载，role `admin` → policy `vault-admin`、`operator` → `vault-operator`，token 8h，
  `user_claim = sub`。授权靠 `bound_claims` 的 JSON pointer `/urn:zitadel:iam:org:project:roles/<角色>/<orgId>`：
  ZITADEL 的角色 claim 是嵌套对象，不能当 `groups_claim` 用。
- **怎么登录**：UI 走 `https://vault.meirong.dev/ui` → Method 选 OIDC → Role 填 `admin` 或 `operator`；
  CLI 用 `just vault login`（默认 `admin`，可写 `operator`）。☠️ 回调是**跑 CLI 那台机器**的 `http://localhost:8250`，
  这是 Vault CLI 的设计，不是 ZITADEL 配错：浏览器在另一台机器上（ssh 到 Studio 等 agent 主机跑）就打不开回调页。配方在 ssh 会话里
  会提示先开 `ssh -N -L 8250:localhost:8250 <那台机器>`；CLI 只等 2 分钟，来不及就在 UI 登录后 Copy token，
  跑 `just vault login-token` 粘贴。
  Tailscale NodePort 上的 UI 不在回调白名单里，只能用 token 登录。
- **加人 / 撤人**：在 ZITADEL 的 `Vault` 项目里授予或收回角色。已签出的 token 最长还能用 8h。
- 2026-12-02 实测：GitHub 登录落到 `zitadel-admin@zitadel.auth.meirong.dev`，拿到 `default` + `vault-admin`，
  audit 里的 `display_name` 是 `oidc-<ZITADEL 用户 ID>`，元数据带 username。
- 机器身份已经不用 root：两边 ESO 走 ServiceAccount 认证（homelab `kubernetes/`、oracle `jwt-oracle/`），
  夜备的 raft 快照用一枚只带 `backup` policy 的 orphan token。root token 只剩一枚（2026-12-02 核实），
  audit 观察期满后吊销，进度见 [plan](../plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md)。

## Kubernetes API（kubectl）

人员访问两个集群的 apiserver 走 ZITADEL OIDC（2026-12-08 起；admin 证书退场的进度见 ROADMAP #29）。
apiserver 用原生结构化认证，配置在 `k8s/ansible/files/apiserver/authn.yaml`（两集群同一份）；RBAC 在
`k8s/helm/manifests/rbac/` 与 `cloud/oracle/manifests/rbac/`（GitOps）。

- **ZITADEL 侧**：项目 `Kubernetes`，角色 `k8s-viewer` / `k8s-operator` / `k8s-admin`；Native 应用 `kubectl`
  （公开客户端：授权码 + PKCE、refresh token、device code），由 `zitadel/scripts/configure-oidc-app.sh` 的 `APP_TYPE=native` 下发。
- **apiserver 侧**：用户名 `oidc:<sub>`，组 `zitadel:<角色>`。角色取项目专属的 claim
  `urn:zitadel:iam:org:project:<项目 id>:roles`：服务用户的 token 里没有通用的那个。`oidc:` 身份不许用 `system:` / `sudo:` 前缀。
- **三档权限**：viewer 全集群只读（`view` 不含 Secret，另加节点、存储、RBAC、CRD 的只读）；operator 另在应用 ns
  删 pod、exec / port-forward、改 Deployment 类、扩缩、建删 Job；admin 再加一项：可以扮演 `sudo:admin`，
  它是唯一绑 `cluster-admin` 的身份。
- **怎么登录**：`just ansible oidc-kubeconfig` 与 `just oracle oidc-kubeconfig` 写 context `k3s-homelab-oidc` /
  `oracle-k3s-oidc`（共用用户 `zitadel-oidc`，登录一次两边都能用），首次 `kubectl --context <ctx> auth whoami` 开浏览器。
  客户端是 int128 的 kubelogin（`macbook/ansible` ops 层）。☠️ 回调是跑 kubectl 那台机器的 `localhost:8000`，
  ssh 到别的机器上用要改 `--grant-type=device-code`，同 Vault CLI 的回调问题。
- **要 cluster-admin**：`kubectl --context <ctx> --as=sudo:admin …`。审计里记为 `impersonatedUser: sudo:admin`，
  提权读 Secret 会触发 `K8sSecretReadByHuman`（[security.md §9](security.md#9-安全可观测与告警)）。
- **token**：ZITADEL 实例默认 12h，kubelogin 用 refresh token 续期、不再弹浏览器。**撤人**：在 `Kubernetes`
  项目里收回角色或停用用户；apiserver 只验签名和过期时间，已签出的 token 最长还能用 12h。
- ID token 不带 `preferred_username`（应用没开 User Info inside ID Token），审计里只有 sub，对人要回 ZITADEL 查。
- ⚠️ 过渡期：admin 证书的 context（`k3s-homelab` / `oracle-k3s`）还在（只在 M5 上），仓库里的配方和文档也还写它们。
- **agent 的身份**（2026-12-08）：每个执行端一个 ZITADEL 机器用户（Access Token Type = JWT），client_credentials 换 12h 的 JWT，
  apiserver 用同一个认证器验它，**人和 agent 一个 IdP、一处停用**。agent 只读，要改集群就改 Git、开 PR。
  agent 主机上的 context 名沿用 `k3s-homelab` / `oracle-k3s`（playbook 故意覆盖成只读身份），同一条命令在 M5 和 agent 主机上权限不同。
  ⚠️ 只读身份只管 apiserver 这一条路；推 main、节点 SSH 这类间接通道，靠的是 agent 主机上不放对应凭据。
  agent 拿不到权限时怎么办见 [凭据地图](credentials.md#2-agent-的规矩所有执行端)。

  | 执行端 | 服务用户 | 角色 | 范围 |
  |---|---|---|---|
  | Studio 登录用户（全权限 profile） | `svc-agent-studio`（M2 的 `svc-agent-m2` 随机器下线退役，待在 ZITADEL 清理） | `k8s-viewer` | 两个集群只读，看不到 Secret |
  | Studio 受限用户 `multica`（接 Telegram / 告警 webhook） | `svc-agent-triage` | `k8s-viewer-homelab` | 只在 homelab 绑定，oracle 上没有任何权限 |

  建 / 对齐 / 换 secret：`AGENT=<名> [ROLE=…] [ROTATE=1] ./zitadel/scripts/configure-k8s-agent.sh`（secret 只进 Vault
  `secret/homelab/k8s-agent/<名>`）；下发到主机：`macbook/ansible` 的 `just k8s-agent-access` 与 `just multica-studio`。
  主机上是 exec 插件 `kube-zitadel-token`，没用 kubelogin：它的 client-credentials 只能把 secret 放进 argv。
  ☠️ 改角色、停用账号都要等已签出的 token 过期（最长 12h）才生效：apiserver 只验签名和过期时间，插件也会用缓存的 token
  用到过期前 5 分钟（2026-12-08 实测改角色后旧 token 仍带旧组）。要立刻生效只能删主机上的 `token.json` 并在 ZITADEL 停用。
  项目角色由 `PROJECT_NAME=Kubernetes ROLES=k8s-viewer,k8s-operator,k8s-admin,k8s-viewer-homelab ROLE_ASSERTION=true
  ROLE_CHECK=true ./zitadel/scripts/configure-project-roles.sh` 下发（两个开关必须带上，脚本默认会把它们改成 false）。

## 无法直连 OIDC 的应用：per-app oauth2-proxy

当前无实例。形态：HTTPRoute → 该应用专属的 `oauth2-proxy`（作为 ZITADEL OIDC client，同样由
`configure-oidc-app.sh` 注册、creds 进 Vault）→ 应用。仓库里没有现成模板，上一份配置脚本随旧 LLM 网关
退役删在 `2380d6a`，可从 git 取回参考。

## MFA

2026-12-02 起 instance 默认登录策略 `forceMfa` + `forceMfaLocalOnly`：**用户名/密码登录必须有第二因子**
（OTP 或 U2F，首次登录时引导注册，不能跳过）；经 GitHub 这类外部 IdP 登录的不要求，靠 GitHub 自己的 2FA。
由 `zitadel/scripts/configure-login-policy.sh` 幂等下发（只改这两个字段，其余原样回写）。
起因是 Vault 的人员登录改走 ZITADEL 后，`vault-admin` 几乎等于 root，而 Vault 在公网。

## GitHub 社交登录（联邦 IdP）

- GitHub 是 ZITADEL **instance 级外部 IdP**，所有 ZITADEL-OIDC 应用自动有 "Sign in with GitHub"，
  ZITADEL 仍是唯一 IdP。由 `zitadel/scripts/configure-github-idp.sh` 下发。
- **锁死注册**：`isCreationAllowed/isAutoCreation=false`、`autoLinking=AUTO_LINKING_OPTION_EMAIL`：
  陌生 GitHub 账号无法自助注册，GitHub 身份只能按已验证邮箱链接到既有 ZITADEL 用户。
  当前链接：`zitadel-admin` ↔ GitHub `meirongdev`（extUserId `137514603`）。
- **Gotchas**：
  1. 本实例跑 Login V2，IdP 回调是 `https://auth.meirong.dev/idps/callback`，**不是** v1 的
     `/ui/login/login/externalidp/callback`；GitHub OAuth App 的 Authorization callback URL 必须精确一致。
  2. ZITADEL 只读 GitHub 的**公开**邮箱：首次邮箱自动链接时 GitHub 邮箱必须设为公开；
     链接成功后按 GitHub user ID 匹配，邮箱可改回私密。

## 配置脚本为何走 REST 而非 Terraform

`zitadel/scripts/*.sh`（`configure-project-roles.sh` / `configure-oidc-app.sh` / `configure-github-idp.sh` /
`configure-login-policy.sh` / `configure-smtp.sh` / `bootstrap-service-user.sh`）统一用 REST API 幂等下发，
是 ZITADEL 实例配置的唯一代码化入口：**Terraform/gRPC 的写操作过 Cloudflare edge 会坏**（丢 trailers；
直连又过不了实例域名检查），而这些脚本从任何机器经公网 `auth.meirong.dev` 都能跑。
配置（服务用户 PAT、SMTP、GitHub IdP 凭据）读 `zitadel/.env`，模板见 `zitadel/.env.example`。
曾经的 `zitadel/terraform/` 只有一个 SMTP 资源、从未 apply 成功，2026-12-04 删除。
