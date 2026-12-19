# K3s 身份与权限：从共享 admin 证书到身份化、短时、可审计的访问

> 日期: 2026-12-07
> 状态: 🚧 P0 ①–④ 完成（⑤ 是 GitHub 设置，待你操作）· P1 ② ③ 完成、① 审计进 Loki + 4 条告警（12-08，观察一周调噪声）· P2 ①② 完成、③ apiserver 侧两集群已接、M5 已加 OIDC context（12-08，跑满一周）· P3 ①②③ 完成（12-08 三个 agent 身份上线、multica-agent 旧式 token 删除、default SA 不再挂 token）· 其余未实施（展开 [平台凭据动态化](2026-12-04-dynamic-platform-credentials.md) 的阶段 F，并接手其阶段 G 里 multica-agent 只读 token 那一行；入网 token 仍归那份 plan 的阶段 E）
> 结论: 两个集群里，人用的是一张多处共用、**不可吊销**的 `system:masters` 证书；没有任何人类 RBAC 身份，
> 没有 apiserver 审计，Secret 没有静态加密，而推 main 就能经 GitOps 改两个集群。实测明细只记在本地（§1），不入库。
> 目标形态：**人**走 ZITADEL OIDC（apiserver 原生结构化认证 + kubelogin，日常 operator 权限，管理员动作显式 `--as` 提权并留痕）；
> **agent** 用 ZITADEL 服务用户，只读；**集群内**默认不挂 SA token；**Git** 成为唯一的写入通道并加保护；
> **审计日志**接 Loki 告警；`system:admin` 只留作离线 break-glass。全部是 k8s / k3s 原生能力，不新增常驻组件。
> 分 P0–P4 五段，P0 当天能做完，P2（人员 OIDC）先在 kind 演练。
> 关联: [identity.md](../reference/identity.md) · [security.md](../reference/security.md) ·
> [Vault 人员访问 ADR](../decisions/vault-human-access-oidc.md)（同一套 ZITADEL 接法的先例） ·
> [Tailscale ACL](../reference/tailscale-network.md#tailscale-tags-and-acl) · [admission-control.md](../reference/admission-control.md)

---

## 1. 现状（2026-12-07 实测）

两个集群都是 k3s `v1.36.6+k3s1`。实测明细（哪台机器上有哪些凭据、具体的提权链、风险排序）记在本地文件
`.private/2026-12-07-k8s-iam-findings.md`，**不入库**：仓库是公开的，这些细节在修好之前只会给攻击者指路。
这里只列下文设计要回应的几类问题：

- **认证**：人员访问只有 k3s 生成的 `system:masters` 客户端证书。它绕过 RBAC、不能单独吊销（只能换 CA），
  而且同一张证书在多台机器上共用，审计里分不出是谁、从哪台机器、是人还是 agent。没有配 OIDC 或 webhook 认证。
- **授权**：没有任何人类 User / Group 的 RBAC 绑定；几个平台组件的 RBAC 比实际需要的宽，从没人系统地审过。
- **间接通道**：能改集群的不只是 apiserver，还有推 main（ArgoCD 自动同步到两个集群）、ArgoCD 本身、Vault 的管理策略
  （能经 Kubernetes secrets 引擎签出 homelab 的 cluster-admin token）、节点 SSH。这几条通道上都有长期有效的高权限凭据，P0 先收。
- **准入**：只有 PSA，Kyverno 只在 homelab，没有任何一条策略管 RBAC、SA token 或提权。
- **审计与数据保护**：apiserver 审计日志没开；Secret 没有静态加密。
- **网络**：6443 只在 tailnet 内可达，但 Tailscale ACL 当时还没收紧（2026-12-19 已收紧，见 §3.8），
  所以安全实际上全压在凭据这一层。

---

## 2. 目标与约束

**DevSecOps 原则**（下面每一节都对应其中一条）：

1. **一人（一个 agent）一身份**：审计里每一行都能归属到具体的人或 agent，不再有共享身份。
2. **短时凭据**：人员凭据跟着 IdP 会话走（小时级、可在 ZITADEL 集中停用）；agent 用 ZITADEL 默认的 12h（§7 #7 已定）；不落永不过期的 token。
   例外只有离线的 break-glass。
3. **最小权限、默认不写**：日常身份不能读 Secret、不能改 RBAC；集群级写操作走 Git；管理员动作必须**显式提权**，提权本身留痕。
4. **一切即代码**：认证配置、RBAC、准入策略、ACL 都在 Git 里、走 PR，CI 守门。
5. **纵深**：网络（ACL）→ 认证（OIDC）→ 授权（RBAC）→ 准入（VAP / Kyverno / PSA）→ 运行时（Tetragon）→ 审计。
6. **持续验证**：审计日志进告警，权限每周自动复核，带时效的改动跨过第一个过期边界再验。

**本仓库的硬约束**：

- homelab 控制面是会发热的 5600H 笔记本：**不新增常驻重组件**，优先用 apiserver / k3s 自带能力；安全组件 fail-open + 控 CPU。
- 单人运维 + 多个 agent：角色要少、规则要能记住；agent 的定位是「读 + 提 PR」，不是「直接改集群」。
- ZITADEL 跑在 oracle 上：任何依赖 ZITADEL 的登录，都要有不依赖它的 break-glass。

---

## 3. 目标架构

```
人（M5）──浏览器 PKCE──▶ ZITADEL（MFA，GitHub 联邦）──id_token──▶ kubelogin ──▶ apiserver
人（headless agent 主机上亲自操作时）──device code──┘                              │ AuthenticationConfiguration
                                                                                    │  username = oidc:<sub>
agent（Studio / M2 / multica）──client_credentials──▶ ZITADEL 服务用户 ──JWT──────▶  │  groups   = zitadel:<项目角色>
                                                                                    ▼
集群内 pod ──projected SA token（默认不挂，按需开）──────────────────────────────▶ RBAC（全部在 Git）
GitOps：git push ─▶ PR + 检查 ─▶ main ─▶ ArgoCD（OIDC 登录、readonly 默认）─▶ controller SA
break-glass：SSH 节点 + `sudo k3s kubectl`；离线保存的 system:admin 证书（用即告警）
审计：apiserver audit log（batch 模式）─▶ otel filelog ─▶ Loki ─▶ ruler ─▶ Alertmanager ─▶ Telegram
```

### 3.1 人员认证：ZITADEL OIDC，apiserver 原生结构化认证

- **ZITADEL**：新建 `Kubernetes` 项目，角色 `k8s-viewer` / `k8s-operator` / `k8s-admin`，开 Assert Roles on Authentication 和
  Check authorization on Authentication（没被授予角色的人在 ZITADEL 这一步就被拒）。应用类型 **Native（PKCE，无 client secret）**，
  redirect `http://localhost:8000`、`http://localhost:18000`（kubelogin 默认端口），同时开 Device Authorization（headless 主机用）。
  client 由 `zitadel/scripts/configure-oidc-app.sh` 下发，项目与授权由 `configure-project-roles.sh` 下发，同 Vault 的做法。
  ✅ 2026-12-07 已建：项目 `Kubernetes`（id `402911700346470478`），Native 应用 `kubectl`（client id `402911716620435534`，
  公开客户端，脚本加了 `APP_TYPE=native`），本人账号授予 `k8s-admin`。
- **apiserver**：k3s 配置加 `kube-apiserver-arg: authentication-config=/etc/rancher/k3s/authn.yaml`，文件由 Ansible 下发。草案：

  ```yaml
  # /etc/rancher/k3s/authn.yaml —— 2026-12-07 在 kind（v1.36.4）里逐条验证过的版本
  apiVersion: apiserver.config.k8s.io/v1
  kind: AuthenticationConfiguration
  jwt:
    - issuer:
        url: https://auth.meirong.dev
        # oracle 可改走集群内 Service 拉 discovery，避免绕 Cloudflare；homelab 用公网地址
        # discoveryURL: http://zitadel.zitadel.svc:8080/.well-known/openid-configuration
        audiences: ["402911716620435534", "402911700346470478"]   # kubectl 应用、Kubernetes 项目（服务用户的 aud 只有后者）
        audienceMatchPolicy: MatchAny
      claimMappings:
        username:
          expression: '"oidc:" + claims.sub'
        # ZITADEL 的角色 claim 是嵌套对象 {角色: {orgId: 域名}}。Vault 吃不了这种形状（见 Vault ADR 选项 a），
        # 这里用 CEL 的 map 宏直接取键，不需要 ZITADEL Action。kind 演练踩出的三处（最初的草案三处全错）：
        #   ① 用带项目 id 的键：服务用户的 token 里**没有**通用的 urn:zitadel:iam:org:project:roles，人员 ID token 两个都有；
        #   ② 判断键在不在只能用 optional 语法 claims[?"…"]：has() 不收下标写法（apiserver 启动即拒），
        #      `"…" in claims` 运行时 no such overload，对顶层 claims 做 map/exists 迭代出来的是**值**不是键；
        #   ③ 取出的值类型是 any，不能直接当 comprehension 的范围，要先 dyn()。
        # 表达式写错时 apiserver **启动即失败**（不是静默失效）；运行时出错则该 token 认证失败（fail-closed）。
        groups:
          expression: >-
            claims[?"urn:zitadel:iam:org:project:402911700346470478:roles"].hasValue()
              ? dyn(claims["urn:zitadel:iam:org:project:402911700346470478:roles"]).map(r, "zitadel:" + r) : []
        extra:
          - key: meirong.dev/username
            valueExpression: 'has(claims.preferred_username) ? claims.preferred_username : ""'
      userValidationRules:
        - expression: "!user.username.startsWith('system:') && !user.username.startsWith('sudo:')"
          message: OIDC 身份不能冒充保留前缀
  ```

- **客户端**：M5 装 kubelogin（`kubectl oidc-login`），kubeconfig 的 user 是 `exec` 插件；token 过期自动刷新，磁盘上只有它自己的缓存。
  kubeconfig 不含任何密钥，可以由 `macbook/ansible` 下发。
- **为什么不是别的**（[先评估现成方案](../decisions/vault-human-access-oidc.md#options) 的同类取舍）：

  | 选项 | 结论 |
  |---|---|
  | 继续共用 `system:masters` | 否：见 §1 |
  | 给每人签客户端证书（CSR API） | 否：证书一旦签出就不能提前吊销，MFA、离职都管不到 |
  | Pinniped（Supervisor + Concierge） | 否：每个集群多两个常驻组件；它解决的「托管 k8s 改不了 apiserver 参数」在 k3s 上不存在 |
  | Teleport / Rancher | 否：要常驻 proxy / auth 服务，CPU 和内存都不是这台笔记本付得起的；单人场景收益小 |
  | Tailscale operator 的 API server 代理 | 备选：身份来自 tailnet 用户，但 tailnet 只有一个人类用户，好几台设备共用它，分不出人；还要在每个集群跑 operator |
  | **ZITADEL OIDC + 结构化认证**（选中） | 唯一 IdP 已在、MFA 和 GitHub 联邦现成；apiserver 原生，不加组件；CEL 解决嵌套角色 claim |

### 3.2 授权模型：三个角色 + 显式提权，全部在 Git

| ZITADEL 角色 → k8s 组 | 绑定 | 能做 | 不能做 |
|---|---|---|---|
| `zitadel:k8s-viewer` | 集群级 `homelab:viewer` | `view` + 节点 / PV / StorageClass / metrics 只读 + 各 CRD 只读（Trivy 报告、ArgoCD Application、Kyverno / PolicyReport、CNPG） | 读 Secret、exec、任何写 |
| `zitadel:k8s-operator` | viewer + **按 ns 的 RoleBinding**（只在应用 ns：personal-services、media、rss-system 等，清单进 Git） | 删 pod、`rollout restart`、从 CronJob 起 Job、logs、port-forward、exec | 平台 ns（kube-system、argocd、vault、external-secrets、kyverno、trivy-system、cnpg-system、backup、zitadel、monitoring）里的任何写；读 Secret；改 RBAC |
| `zitadel:k8s-admin` | **不直接绑 cluster-admin**，只绑 `k8s-sudo`：对 `users` 资源 `impersonate`，`resourceNames: ["sudo:admin"]` | `kubectl --as=sudo:admin …` 时才是 cluster-admin | 不带 `--as` 时与 operator 一样 |

- `cluster-admin` 只绑给 User `sudo:admin`。这个用户名没有任何凭据能直接认证出来（OIDC 的 `userValidationRules` 禁了 `sudo:` 前缀），
  只能经 impersonation 到达。审计日志里同时记下「真实身份 `oidc:<sub>`」和「`impersonatedUser: sudo:admin`」——**提权是显式的、留痕的**。
  日常可以给自己配个别名 `ksudo='kubectl --as=sudo:admin'`。
- operator 的写权限只在应用 ns：`patch deployment` 能改 pod 模板、`create job` 能挂同 ns 的任意 SA，放在平台 ns 就等于提权。
  集群级、平台 ns 的改动一律走 Git（ArgoCD 3 分钟内同步），或 `ksudo`。
- RBAC 清单放 `k8s/helm/manifests/rbac/` 与 `cloud/oracle/manifests/rbac/`，由现有 ArgoCD App 同步。

### 3.3 agent 与自动化的身份

**原则**：agent 是「读 + 提 PR」的角色，**任何 agent 都不持有集群写权限**，更不持有 admin。要改集群就改 Git、开 PR、人合并。

| 主体 | 身份 | 权限 | 凭据 |
|---|---|---|---|
| Studio 受限 `multica`（Homelab 排障） | ZITADEL 服务用户 `svc-agent-triage` | viewer | client_credentials 的 secret 存在 `multica` 用户自己的 Keychain；kubectl `exec` 插件每次换 1h 的 JWT |
| Studio / M2 全权限 profile（Claude Code 等） | `svc-agent-studio`、`svc-agent-m2` | viewer | 同上，各机器各一个，可单独停用 |
| 人亲自在 agent 主机上操作 | 人自己的 OIDC（kubelogin device code） | 人的权限 | 无长期凭据 |
| ArgoCD（oracle → homelab） | `argocd-manager` | cluster-admin（GitOps 需要） | 不变：Vault 每 24h 签 |
| CI（GitHub Actions） | 无 | 无 | 不变：拉模式 GitOps，CI 不碰集群 |
| 集群内 pod | 各自 SA | 各自 RBAC | projected token；**默认不挂**（§3.4） |

- ZITADEL 服务用户的 Access Token Type 设为 JWT、请求项目 audience 与角色 scope，apiserver 用 §3.1 同一个 `jwt` 认证器验它：
  **人和 agent 一个 IdP、一处停用**。agent 的 secret 也是长期的，但它只换得到只读的 1h token，且能在 ZITADEL 里单独停用，
  比现在「三台机器共用一张吊销不了的 root 证书」差了好几个量级。
- ✅ 2026-12-07 kind 已验证（P3 ①）：服务用户 `accessTokenType: JWT` + client_credentials，scope 带
  `urn:zitadel:iam:org:project:id:<项目 id>:aud` 与 `urn:zitadel:iam:org:projects:roles`，拿到的 JWT aud 为项目 id、
  带 `urn:zitadel:iam:org:project:<项目 id>:roles`，apiserver 映射成 `zitadel:k8s-viewer`；viewer 的 7 项负面测试全过。
  ⚠️ token 有效期是 **12h**（ZITADEL 实例默认），不是上面写的 1h，见 §7。原备选仍记在这里：
  **备选**：Vault Kubernetes secrets 引擎签 1h 的 SA token（homelab 已在用这套机制，见 12-04 阶段 C；oracle 需要新挂一个引擎，
  Vault 要持有一个能对 oracle 调 TokenRequest 的凭据，这是它排第二的原因）。
- agent 主机上**不留**人员的任何高权限凭据：admin kubeconfig、Vault token、本人的 GitHub 登录态（P0 ③、P3 ④）。
  agent 会话也不该继承人员的 Vault token：`vault-admin` 能经 Kubernetes secrets 引擎签出 `argocd-manager`（§7 #5）。

### 3.4 准入：把身份规则写成策略

不装新东西：k8s 原生的 **ValidatingAdmissionPolicy（VAP）** 在 v1.36 已是 GA，CEL 写、apiserver 内执行、两个集群都能用
（oracle 没有 Kyverno 也没关系）。先 `Warn` + `Audit` 一周再改 `Deny`。

| 策略 | 内容 |
|---|---|
| `deny-new-cluster-admin` | 新建 / 修改指向 `cluster-admin` 或含 `*` 通配规则的 (Cluster)RoleBinding，主体不在白名单（`sudo:admin`、`argocd-manager`、k3s 自带）就拒 |
| `deny-legacy-sa-token` | 拒绝新建 `type: kubernetes.io/service-account-token` 的 Secret |
| `oidc-subject-form` | RBAC 主体是 User 时必须是 `oidc:` 或 `sudo:` 前缀，Group 必须是 `zitadel:` 前缀或 `system:` 内置组（防手滑绑到裸用户名） |
| SA token 默认不挂 | ~~homelab 用 Kyverno `MutatingPolicy` 给未声明的 pod 补 false~~。2026-12-08 改为：原生 MutatingAdmissionPolicy（v1.36 GA）把每个 ns 的 **default SA** 设为 false + 一次性收敛已有的，无 RBAC 的专用 SA 在来源里关，VAP 对「default SA 的 pod 挂了 token」只告警。理由：改 pod 会让每个 Helm chart 的 pod 与渲染结果不一致、还要列全要 token 的 operator 白名单；default SA 是控制器自建的、本来不在 Git 里，改它没有这两个问题，新建 ns 与重建的集群也自动覆盖，不用 H 规则。清点（只读，明细在 `.private/`）：用 default SA 的工作负载全都没有 RBAC |

### 3.5 GitOps：Git 是唯一的写入通道，所以要保护它

- **main ruleset**（GitHub 设置，由你操作）：禁止 force push 与删除（P0，不影响直推）；P3 再加「必须经 PR + `just check` 同款 CI 通过」，
  **bypass 只给仓库管理员（你）**。
- **agent 用自己的 GitHub 身份**：建一个 GitHub App（contents / pull-requests 写），agent 用它领 1h 的 installation token 推分支、开 PR。
  它不在 bypass 名单里，推不了 main：「agent 不推 main」由平台保证，不靠 agent 自觉。
- ArgoCD：确认 OIDC admin 能登录后关本地 `admin`（`admin.enabled: false`）；应急改用 `kubectl` 改 `argocd-rbac-cm`。
  ✅ 2026-12-07 已关（SSO 登录近一周正常、日志里没有本地 admin 登录），临时开回的命令写在 `k8s/helm/values/argocd.yaml` 的注释里。
- CI 侧补 `check-manifests.py` 的两条（静态拦截，比 VAP 早一步）：
  **H7** 绑定 `cluster-admin` / `system:masters` 或含 `*` 规则的 RBAC 必须在白名单文件里且带理由；
  **H8** 清单里不得出现旧式 SA token Secret。（H6 已被 P1 ③ 的 ESO 授权对应检查占用。）

### 3.6 审计与检测

- **开 apiserver 审计日志**（两集群，`kube-apiserver-arg` 加 `audit-policy-file` / `audit-log-path` / `audit-log-maxsize=20` /
  `audit-log-maxbackup=3` / `audit-log-maxage=7`，单节点上限约 80MB）。
  - ☠️ `--audit-log-mode` 必须设 `batch`：log 后端默认是 `blocking`，磁盘写不进时 apiserver 会卡住请求，违反 fail-open 约束。
  - 策略草案：`None` 掉噪声（节点、kube-system 控制器、events、leases、健康检查、ArgoCD controller 的 get/list/watch）；
    Secret / ConfigMap / TokenReview 只记 `Metadata`（永不记正文）；RBAC 变更、`pods/exec|attach|portforward`、impersonation、
    `serviceaccounts/token` 记 `Request`。
  - 经现有 otel filelog → Loki（与 Vault audit 同一条路）。
- **Loki ruler 告警**（经现有 Alertmanager → Telegram）：

  | 告警 | 条件 | 级别 |
  |---|---|---|
  | `K8sBreakGlassUsed` | `user.username == system:admin` 且来源不是节点本机 | critical |
  | `K8sSudoUsed` | 出现 `impersonatedUser: sudo:admin` | info，进每日汇总，不即时推 |
  | `K8sRBACChangedOutsideGitOps` | RBAC 对象写操作的主体不是 ArgoCD controller | warning |
  | `K8sSecretReadByHuman` | `oidc:` 身份 get / list Secret | warning |
  | `K8sExecIntoPod` | `pods/exec` 创建 | info，进每日汇总 |

  ✅ **2026-12-08 落地**（`cloud/oracle/manifests/monitoring/loki-rules.yaml` 的 `k8s-audit` 组）：
  - 实际是 4 条：`K8sBreakGlassUsed` / `K8sRBACChangedOutsideGitOps` / `K8sSecretReadByHuman`，外加 `K8sAuditLogMissing`
    （管道断了另三条会静默不响）。两条 info 没做成告警：info 在 Alertmanager 落 null，仓库里也没有每日汇总，
    改成 `security.md` §7 里的两条现成查询。
  - 四条都在本地 Loki 3.6.8（与线上同版本）里用真实审计行加改造样本测过：3 个正例各出 1 条序列、8 个应排除的样本
    （M5 / 节点本机的 admin、403、helm release Secret、dry-run、ArgoCD / CNPG 写 RBAC）全部不出，流缺失时按集群报。
  - ⚠️ 过渡期 `K8sBreakGlassUsed` 排除了 M5 的 Tailscale IP（它还在用 admin 证书），P2 ④ 时必须删掉这个排除。
  - 策略加了 4a–4c 三类降噪（SA 的委托鉴权、Kyverno 回写 webhook 配置、ArgoCD 回写 Application、SA 写 status）：
    首日 homelab 21MB/h，按 4×20MB 轮转本地只够留 4 小时；用新策略重放首日事件降到 0.8MB/h（oracle 2.0 → 0.3）。
  - 顺带发现：homelab 的 kyverno-cleanup-controller 每秒约 3 次 SelfSubjectAccessReview，Kyverno admission controller
    每分钟约 6 次更新自己的 webhook 配置。审计里已不记，但对笔记本控制面是持续的 apiserver / etcd 负载，另查。
  - 线上验收（12-08 推送后）：两集群的流都进了 Loki，Loki 里的时间就是事件的 `requestReceivedTimestamp`；ruler 加载 4 条、
    health ok、未触发（ArgoCD 同步本次推送时写的 ClusterRole 在白名单内）。重启后头 10 分钟实测 1.5–1.7MB/h，
    但混着部署同步、loki-0 重启和人工查询，不是稳态。**12-09 复核**：
    `sum by (cluster) (bytes_over_time({service_name="kube-apiserver-audit"}[24h]))`，homelab 持续超过 3MB/h
    （本地轮转不够留 1 天）就加 `audit-log-maxbackup` 或继续降噪。
  - ✅ **12-09 复核**：近 12 小时两集群都远低于 3MB/h，本地轮转够留好几天，不加 `audit-log-maxbackup`。
    同日第一次调白名单：`K8sRBACChangedOutsideGitOps` 排除 `generic-garbage-collector`（ArgoCD 以 Foreground 删 hook
    的 RBAC 对象后由它摘 finalizer，首日因此响了两次；理由写在 `loki-rules.yaml`）。改后的表达式回放近 26 小时，只剩手工
    `helm upgrade` ArgoCD 那一批，按设计该响。

- **每周权限复核**：实测时用的 RBAC 分析脚本落成 `scripts/rbac-review.py`，CronJob 每周一跑（复用 KRR 那套 Telegram 附件发送），
  输出「高危权限主体清单」与上周的 diff；新增一行就是要看的东西。Trivy 的 RBAC 评估作为第二信号。

### 3.7 数据保护与凭据卫生

- **Secret 静态加密**：两集群开 k3s `secrets-encryption`（`k3s secrets-encrypt enable` → 重启 → `reencrypt`），维护窗口做。
  k3s 数据库不在备份面内，加密钥丢失不影响恢复路径（集群从 Git + Vault 重建）。
- oracle `write-kubeconfig-mode` 改回 `600`（先查清当初为什么设 644，有没有非 root 进程读它）。
- **收窄读 Secret 的组件**：
  - Grafana：dashboard sidecar 只看 ConfigMap、只看 `monitoring` ns；datasource sidecar 只看 `monitoring`，chart 随之改用 ns 级 Role。
    ✅ 2026-12-07 已上线（`grafana.rbac.namespaced`、dashboards `searchNamespace: monitoring` + `resource: configmap`），实测 44 个面板 ConfigMap、1 个数据源 ConfigMap + 1 个数据源 Secret 全在 `monitoring`；上线后 44 个面板文件、2 个数据源均加载，`auth can-i`：全集群 / `databases` / `backup` 的 Secret 均 no。残余：Role 仍含 `monitoring` 的 Secret 读权限（chart 模板写死，datasource sidecar 也确实要读那个带动态凭据的 Secret），Grafana 失陷仍能读到 `monitoring` 里的 Alertmanager 通知凭据等。进一步收：把数据源 Secret 挪到专用 ns，或改成 env 注入 + reloader 重启 Grafana。
  - ESO：`serviceaccounts/token` 的 `create` 加 `resourceNames`，只留 `VaultDynamicSecret` 实际引用的那几个 SA
    （chart 不支持就关掉 chart 自带的这条规则，自己补一个按 ns 的 Role）。
    ✅ 2026-12-07 两集群已 helm upgrade：chart 有开关 `rbac.serviceAccountTokenCreate`，两边 values 已关；被引用的 11 个 SA（homelab 8、oracle 4，`backup/vault-db-backup` 两边各一）各在自己的清单里带 `eso-token-<sa>` Role，check-manifests H6 守对应。顺序：Role 先经 GitOps 同步，再 helm upgrade ESO。
    验收：`auth can-i` 12 个放行、`kube-system/argocd-manager` 等被拒；两边各强制刷新一个 KV 与 `backup-pg` 动态凭据均 Ready，51 个 ExternalSecret 全 Ready。第一个自然刷新边界是 oracle `argocd/homelab-cluster`（8h，12-07 21:40 前后）。
  - loki sidecar、reloader、kube-state-metrics：按各自 chart 能力收到实际 ns；做不到的记入白名单并写理由。
    ✅ 2026-12-07 已上线：oracle Loki `rbac.namespaced: true` + 规则 sidecar 只看 ConfigMap（唯一的规则 ConfigMap 在 `monitoring`）；homelab 上 Loki 迁走后遗留的 `loki-clusterrole` / `-binding`（绑的 SA 已不存在，但谁建了同名 SA 谁就能读全集群 Secret）已删；KSM 去掉 `secrets` 采集器（全仓库无人用 `kube_secret_*`）。上线后 Loki 5 条告警规则在、KSM 不再产出 `kube_secret_*`，两者 Secret 均不可读。
    白名单（读 Secret 是本职，保留并写明）：reloader（监听 Secret 变更触发滚动）、trivy-operator（读 imagePullSecrets 拉镜像扫描）、Prometheus operator（生成 Alertmanager / Prometheus 配置 Secret）、ESO（写 Secret）、cilium-operator（Gateway TLS 等）、oracle 的 cnpg-operator（数据库凭据）与 argocd-server（集群凭据、仓库凭据）。P4 的每周复核以此为基线。
- `helm-zitadel` 的 cluster-admin：k3s helm-controller 的固有行为，只在 HelmChart 安装 / 升级 Job 运行时使用，记为已接受风险。

### 3.8 网络

✅ 2026-12-19 Tailscale ACL 已收紧（[规则表](../reference/tailscale-network.md#tailscale-tags-and-acl)）：k8s-node 的 6443 只对运维终端（M5、手机）、
两台 agent 主机和 oracle 开放，node0 的 6443 只对运维终端与 agent 主机；agent 主机只有 6443。不是本人日常用的成员设备
（家人的 Air）不在任何 grant 里。Cilium 那边，pod → apiserver 用 `toEntities: kube-apiserver` 收口，等 #24 翻 enforce 一起做。

### 3.9 break-glass

- **第一条路**：SSH 到节点（vgio key）+ `sudo k3s kubectl`。它本来就在，不依赖 ZITADEL、不依赖 tailnet 之外的任何东西。
- **第二条路**：`system:admin` 证书只保留一份离线副本（age 加密，放密码管理器），**不在任何一台 Mac 的 `~/.kube/config` 里**。
- 用了就触发 `K8sBreakGlassUsed`；每季度演练一次「ZITADEL 不可用时登入两个集群」。
- ⚠️ 删掉多余的副本**不等于吊销**：证书在自然到期前一直有效，要立刻作废只能整体替换 client CA（§7 #3）。

---

## 4. 实施阶段

| 段 | 内容 | 前提 | 代价 |
|---|---|---|---|
| **P0** 当天 | ① ✅ 清点两个集群节点的 SSH 授权 key，只留在用的（12-07；三个节点现在都只剩 vgio）<br>② ✅ oracle `k3s.yaml` 改 600（Ansible + 节点上 chmod，12-07）<br>③ ✅ 撤出 agent 主机上两个集群的 admin context 与 Vault 凭据，连同 dotfiles 里下发它们的那一份（12-07）；撤下的 token 按 [Vault 去 root plan](2026-12-02-vault-oidc-and-dynamic-db-creds.md) 吊销<br>④ ✅ ArgoCD 关本地 `admin`（12-07）<br>⑤ main ruleset：禁 force push / 删除 | 无 | 约 1 小时，不重启任何东西 |
| **P1** 审计与收窄 | ① 两集群开审计日志 + 4 条告警，观察一周调噪声（12-08 审计日志开、首日降噪、进 Loki 留 30 天、Loki ruler 4 条告警上线，§3.6；观察到 12-15）<br>② ✅ Secret 静态加密（12-08，两集群 `rotate-keys` 后全部为 `aescbc` 密文）<br>③ ✅ ESO / Grafana / loki / KSM 的 Secret 权限收窄（12-07） | 维护窗口（重启 k3s） | 每节点约 80MB 磁盘；k3s 重启两次 |
| **P2** 人员 OIDC | ① ✅ kind 演练（12-07，v1.36.4）：ZITADEL 项目 + Native 应用 + 结构化认证 + kubelogin；CEL 取角色键（草案三处错误已改，§3.1）、人员 operator / `--as=sudo:admin` 正负测试、refresh token 续期不弹浏览器、ZITADEL 不可达时 apiserver 照常启动且恢复后自愈（§6）<br>② ✅ RBAC 清单（viewer / operator / sudo）+ VAP 进 Git，先 Warn（12-07 上线：homelab `k8s/helm/manifests/rbac/` + `rbac` App，oracle `cloud/oracle/manifests/rbac/`；impersonation 模拟三角色 15 项 × 两集群全对，VAP 对违规 dry-run 出 Warning、合规的不出）<br>③ apiserver 侧 ✅ 两集群 12-08 同一窗口接上（kind 与 k3s 演练已覆盖，没再分先后）；线上 kubelogin 登录、三档权限边界、`--as=sudo:admin`、审计里的 `oidc:<sub>` 与 `impersonatedUser` 都已核对。客户端 ✅ 12-08：kubelogin 进 `macbook/ansible` ops 层，`just ansible|oracle oidc-kubeconfig` 给 M5 写 `k3s-homelab-oidc` / `oracle-k3s-oidc`（admin 条目不动）。日常改用它们跑满一周（到 12-15），要 cluster-admin 用 `--as=sudo:admin`<br>④ M5 的 kubeconfig 去掉 admin 条目，break-glass 离线保存并演练 | P1 的审计已在（才能验证归属） | 每集群重启一次 k3s |
| **P3** agent 与 Git | ① ✅ kind 验证 ZITADEL 服务用户 JWT 被 apiserver 接受（12-07，§3.3；token 12h 见 §7 #7）<br>② ✅ 三个 agent 身份上线，删 `multica-agent` 旧式 token（接手 12-04 阶段 G 那一行）。12-08：ZITADEL 机器用户 `svc-agent-studio` / `svc-agent-m2`（`k8s-viewer`）与 `svc-agent-triage`（新角色 `k8s-viewer-homelab`，只在 homelab 绑定，保住受限 agent 原来「只看 homelab」的边界）已建，secret 在 Vault；Studio、M2 登录用户经 `just k8s-agent-access` 已切换并实测（`changed=0` 幂等，原有 context 不动）。Studio 受限用户经 `just multica-studio` 切到 triage（结尾 28 项校验全过：homelab 能看、能查 Prometheus，oracle 无权限，看不到 Secret、不能 exec），随后删掉 `multica-agent-rbac.yaml`（SA + 不过期的 token Secret + RBAC，ArgoCD prune）；审计策略第 8 条加的 `zitadel:k8s-viewer-homelab` 要等下次重启 k3s 才生效<br>③ ✅ SA token 默认不挂（12-08）：策略与收敛脚本进 Git（default SA 的 MutatingAdmissionPolicy + 告警 VAP，k3s 容器实测；jobs-sg / Alertmanager / tempo 关掉）。上线后两集群已有的 default SA 全部收敛，挂着 token 的常驻负载逐个重建（homelab apps-pg 重启时 LiteLLM 短暂未就绪，靠自己的重连恢复）；argocd-redis 是 chart 在 pod 上显式要 token，values 关掉后 helm 升级。复核：MAP / VAP 在两集群用 server-side dry-run 实测生效，VAP 的审计注解能在 Loki 查到，收敛后没有真实违规；清点只剩已登记的例外和收敛前跑完的 Job pod；kube-bench 不挂 token 照常跑完<br>④ GitHub App 给 agent，agent 主机登出本人的 `gh`，并确认 agent 主机上不留任何人员凭据（核对清单在本地）；main ruleset 要求 PR + CI，bypass 只留你 | P2 | agent 改用 PR 工作流 |
| **P4** 持续验证 | ① CI 检查 H7 / H8<br>② 每周权限复核 CronJob<br>③ 执行 Tailscale ACL 收紧（#25）<br>④ 可选：轮换 client CA，让旧 admin 证书立即作废 | P2、P3 | ④ 需要单独的维护窗口与演练 |

### 4.1 维护窗口：apiserver 的认证、审计、静态加密（P1 ①②、P2 ③ 的 apiserver 部分）

✅ **2026-12-08 两集群按下面的步骤执行完**（先 oracle、后 homelab，各重启 k3s 一次）。验收全过：匿名 401、审计日志在写、
Secret 全部为 `aescbc` 密文且经 API 照常读出、ArgoCD 全部 App Synced/Healthy、ExternalSecret 全部 Ready、窗口后没有 pod 重启、
Reloader 没有触发重载。线上比演练多踩到一处：`/readyz` 回 ok 时 k3s 的 runtime core 不一定就绪，oracle 上第一次
`rotate-keys` 报 `runtime core not ready`，隔几秒重跑即成功（第 4 步已写进去）。

三项都是 apiserver 启动参数，合在一次重启里做，每集群一次。文件在 `k8s/ansible/files/apiserver/`，
下发用两集群各自的 `playbooks/apiserver-identity.yaml`。2026-12-07 已在 k3s v1.36.6 容器里按下面的顺序完整演练：

- ☠️ **必须显式关匿名访问**：k3s 一见到 `authentication-config` 就不再替 apiserver 设 `--anonymous-auth=false`
  （启动日志 `Not setting kube-apiserver 'anonymous-auth' flag`），而 apiserver 默认开着。演练里 `/version` `/livez` `/readyz`
  匿名变 200、`/api` 从 401 变 403。`authn.yaml` 里的 `anonymous: {enabled: false}` 就是为此加的，改回全部 401。
- 静态加密：`secrets-encryption: true` 重启后只有**新写入**的 Secret 加密；`k3s secrets-encrypt reencrypt` 在 `start`
  阶段会报 `incorrect stage`，要用 `rotate-keys`（一步换 key 并重加密全部 Secret，在线、不用再重启）。
  演练里 6 个 Secret 全部变成 `k8s:enc:aescbc:v1:` 前缀、经 API 照常读出，再重启后仍正常。
- 审计：Secret 读写只有元数据、整份日志搜不到明文；RBAC 写记请求体。加进 `system:k3s-supervisor` 后，重启后 45s 内的事件 315 → 17。

每个集群（先 oracle、后 homelab）：

1. 事前（不影响运行）：`ansible-playbook playbooks/apiserver-identity.yaml`，只放 `authn.yaml`、`audit-policy.yaml`、审计目录。
2. `ansible-playbook playbooks/apiserver-identity.yaml -e activate=true`，放两个 drop-in：
   `50-identity-audit.yaml`（认证 + 审计参数）和 `51-secrets-encryption.yaml`。☠️ 放完之后任何一次 k3s 重启都会让它们生效，所以紧接着做第 3 步。
3. 节点上 `sudo systemctl restart k3s`，等 `kubectl --context <ctx> get --raw /readyz` 回 ok（演练里约 15s）。
4. 验收，逐项：
   - 匿名：`curl -sk -o /dev/null -w '%{http_code}' https://<TS IP>:6443/version` 必须是 **401**；
   - `sudo k3s secrets-encrypt status` 为 Enabled → `sudo k3s secrets-encrypt rotate-keys` → 状态 `reencrypt_finished`；
     报 `runtime core not ready` 就隔几秒重跑（`/readyz` ok 不代表它好了）；
   - 业务不受影响：ArgoCD 全部 App Synced/Healthy、ExternalSecret 全部 Ready（加密对 API 读写透明）；
   - 审计：`sudo tail -n1 /var/log/kubernetes/audit/audit.log` 是 JSON、在增长；
   - OIDC：M5 用 kubelogin 的 context 做一次 `kubectl auth whoami`，应为 `oidc:<sub>` + `zitadel:k8s-admin`。
5. 回滚（只限认证与审计）：删 `config.yaml.d/50-identity-audit.yaml`，`systemctl restart k3s`。
   ☠️ **不要**在跑过 `rotate-keys` 之后删 `51-secrets-encryption.yaml`，否则 apiserver 读不出任何 Secret（见该文件头）。

✅ **2026-12-08 固化进装机路径**：hardening 任务抽成 `k8s/ansible/tasks/apiserver-hardening.yaml`，两集群的 `setup-k3s.yaml`
在首次启动 k3s 之前就引用它（k3s v1.36.6 容器里从零启动实测：6s 就绪、加密 stage=start 不用 rotate-keys、审计在写、匿名 401），
`apiserver-identity.yaml` 也改为引用同一份。巡检 `scripts/verify-apiserver-hardening.sh` 接进两边的 `verify-node`
（文件哈希比仓库、改了没重启的提示、加密、审计新鲜度、匿名 401；反例实测会报错）。升级 runbook 的回滚点改为 DB 与
`server/cred/` 成对，容器里演练了「rotate-keys 后只还原 DB → k3s 拒绝启动；DB + 密钥一起还原 → 正常」。

窗口之后（GitOps，不用重启）：✅ 审计日志经 otel filelog 进 Loki 与告警（12-08，§3.6；降噪改了审计策略，又各重启一次 k3s）、观察一周调噪声；M5 的 kubeconfig 加 OIDC context
（P2 ③ 的客户端部分），跑满一周再去掉 admin 条目（P2 ④）。

线上发现的小尾巴：审计事件里 `user.extra` 没有 `meirong.dev/username`。ZITADEL 默认不把 profile 类 claim 放进 ID token
（实测 kubelogin 拿到的 ID token 只有 `sub` 等标准字段，没有 `preferred_username`），表达式按设计返回空串、该键被省略。
身份归属不受影响（用户名是 `oidc:<sub>`），要补就在 `configure-oidc-app.sh` 的 native 模式加 `idTokenUserinfoAssertion: true` 重跑。

## 5. 验收

逐段验，前一段绿不代表后一段：

- **负面测试**（比正面测试重要）：viewer `get secret` / `exec` 被拒；operator 在平台 ns 写被拒、改 RBAC 被拒；
  不带 `--as` 的 admin 角色等同 operator；agent token 写任何东西被拒；OIDC token 伪造 `system:` / `sudo:` 用户名被 `userValidationRules` 拒。
- **归属**：审计日志里每个人类操作都是 `oidc:<sub>`，`--as` 的操作同时带 `impersonatedUser`；P2 之后不应再出现非节点来源的 `system:admin`。
- ☠️ **跨过期边界**：kubelogin 的 id_token 过期后能静默刷新；agent 的 1h token 过期后 exec 插件自动续；
  ArgoCD 的 24h token 维持现状。最后一次检查必须落在第一个过期点之后。
- **break-glass 演练**：模拟 ZITADEL 不可达（kind 里改 issuer 地址即可），两条 break-glass 路径都能进。

## 6. 风险与取舍

- **ZITADEL 不可达时的实测行为**（2026-12-07 kind）：已运行的 apiserver 缓存着签名公钥，OIDC 照常可用；
  这时重启 apiserver，它照样 4s 起来、`/readyz` 正常，break-glass 的证书可用，OIDC token 被拒；
  ZITADEL 恢复后**不用重启**，认证器每 10s 重试初始化，几秒内恢复。所以 ZITADEL 挂掉不会拖垮 apiserver，只影响 OIDC 登录。

- **ZITADEL 成为两个集群人员登录的依赖**，而它跑在 oracle 上：oracle 挂了，homelab 的 OIDC 登录也挂（已签出的 token 在过期前仍可用）。
  靠 §3.9 的 SSH 路径兜底，这与 Vault 的取舍一致。
- **apiserver 重启**：P1、P2 各需在维护窗口重启 k3s；homelab 控制面是笔记本，按 [homelab-host-power-thermal](../reference/homelab-host-power-thermal.md) 的节奏做。
- **审计日志的磁盘**：上限约 80MB/节点，`batch` 模式写不进时丢日志而不是卡 apiserver——这是有意的 fail-open。
- **operator 能 exec 进应用 pod**：等于能读该 pod 挂载的 Secret。为日常排障保留，用审计 + 每日汇总兜底。
- **agent 的服务用户 secret 是长期的**：靠「只读 + 1h token + ZITADEL 集中停用」把影响面压小；未来可换成 JWT profile 私钥放 Secure Enclave。

## 7. 待拍板

1. ✅ 2026-12-07 定：日常默认身份是 **operator**（§3.2），管理员动作走 `--as=sudo:admin`。
2. ✅ 2026-12-08 按推荐定：agent 身份用 ZITADEL 服务用户（一个 IdP、一处停用；kind 已验证）。主机上不用 kubelogin（它的
   client-credentials 只能把 secret 放进 argv），用 exec 插件 `macbook/ansible/files/kube-zitadel-token`。
   ⚠️ 改角色 / 停用要等已签出的 token 过期（12h）才生效，实测改角色后旧 token 仍带旧组。
7. ✅ 2026-12-07 定：ZITADEL token 有效期**保持实例默认 12h**，不为 k8s 单独改实例级设置（会波及 ArgoCD、Grafana、Vault 等）。agent 凭据的影响面靠「只读 + ZITADEL 集中停用」压，不靠时长。
3. 是否轮换 client CA，让散出去的 `system:admin` 证书立刻作废（否则要等它们自然到期）。
   ⚠️ 据 [k3s 文档](https://docs.k3s.io/cli/certificate)：默认的「交叉签名」轮换**不作废**旧证书（新 CA 包里保留旧根，
   为的就是平滑过渡）；Kubernetes 也不支持吊销列表，要作废只能**整体替换 CA**（`rotate-ca --force`，不交叉签名）。
   那意味着两边所有节点换新 token 并重启、所有 pod 重启以信任新根，ArgoCD 的 `caData`、Vault 的 Kubernetes
   认证与 secrets 引擎里存的 CA 都要同步更新。值不值，取决于证书是否可能已外泄（例如 agent 曾把 kubeconfig
   读进会话、发给了模型提供方）。`k3s certificate rotate --service admin` 只换新证书、旧的照样有效，解决不了这个问题。
4. 是否给 agent 建 GitHub App，并把 main 改成「必须 PR、只有你能 bypass」。
5. agent 会话是否还能使用人员的 Vault token（§3.3）。agent 主机上已经撤掉（P0 ③）；剩下的是在 M5 上跑的 agent 会话，它们继承人的 8h token。
6. ✅ 2026-12-07：P0 ① 清点出的 key 都已确认归属，不再用的已删。

## 8. 完成后回写（删本 plan 之前）

- `decisions/`：新增 k8s 人员与 agent 访问的 ADR（结构同 [vault-human-access-oidc](../decisions/vault-human-access-oidc.md)），含 §3.1 的选项表。
- `reference/identity.md`：加「Kubernetes 访问」一节（ZITADEL 项目、角色、kubelogin、agent 服务用户）。
- `reference/security.md`：第 9 条与审计、静态加密、准入策略的现状。
- `runbooks/`：break-glass 与演练步骤；client CA 轮换（若做）。
- 12-04 plan 阶段 F 与 G 里 multica-agent 那一行改指新 ADR。
- 本地 `.private/2026-12-07-k8s-iam-findings.md`：修好的条目以「已处理」的形式写进公开文档后，随本 plan 一起删。
