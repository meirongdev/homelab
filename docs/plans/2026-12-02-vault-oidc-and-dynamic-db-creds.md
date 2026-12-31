# Vault 人员 OIDC 接入与应用数据库动态凭据：执行方案

> 日期: 2026-12-02
> 状态: 🚧 阶段 0–4 都已上线，动态凭据已跨过多轮自然刷新（2026-12-29 复核）；剩 §9.1 清静态口令与 §9.2
> 结论: 两份 ADR 的执行顺序。阶段 0–2 处理人员访问：开 audit、建 `vault/terraform/` → 人员 OIDC（ZITADEL）
>       → 两边 ESO 不再用 root token → 吊销 root。阶段 3–4 处理数据库：先 homelab 后 oracle，
>       接入 Vault database 引擎 + ESO `VaultDynamicSecret` + Reloader。每个阶段都能单独回滚；
>       唯一不可逆的一步是吊销 root，它排在 break-glass 演练之后。
> 进度（2026-12-29 复核）：
>       ✅ 阶段 0–1（12-02）：`vault/terraform/` 已 apply，audit `stdout/` 在写；人员 OIDC 上线，UI 登录验过；
>          ZITADEL 默认登录策略开了 `forceMfa` + `forceMfaLocalOnly`（`configure-login-policy.sh`）。
>       ✅ 阶段 2 第 1–4 步（12-02）：两边 ESO 改用 ServiceAccount 认证，audit 里已是各自的 `display_name`。第 5–7 步见 §9.2。
>       ✅ 阶段 3–4（12-02）：两边 `apps-pg` 的租户、Grafana 数据源与夜备都用动态凭据，`just vault db-revoke` 完整演练过一次。
>          两集群的动态 ExternalSecret 已自然刷新多轮（每 48h），全部 Ready，消费方的 App 都 Healthy。
>          ☠️ 上线当天的事故：登录 role 的 token_ttl 写了 600s，凭据随 token 过期被吊销，各应用切换后 10 分钟掉线；
>          已改为 8 天（[记录](../records/2026-12-02-vault-dynamic-creds-revoked-by-token-ttl.md)）。「已验收」要以跨过过期边界之后的复核为准。
>          ⚠️ 首次给 Secret 打 Reloader 标签的那次更新不会触发重启（`k8s/helm/values/reloader.yaml`），要补一次 force-sync。
>       ✅ 之后的变化：LiteLLM 12-20 迁到 oracle（role `litellm-oracle`），homelab 的 `litellm` 角色与库同日退役；
>          `exam`、`openmaic` 上线时就按本方案接入（属主组 NOLOGIN、没有静态口令），不在 §9.1 的清理范围。
> 关联: [vault-human-access-oidc](../decisions/vault-human-access-oidc.md) ·
>       [vault-dynamic-db-credentials](../decisions/vault-dynamic-db-credentials.md) · ROADMAP #23

约定：`just` 命令都从仓库根执行；`vault` 命令默认已 `export VAULT_ADDR=https://vault.meirong.dev`。

## 1. 现状（2026-12-02 实测）

动手前的快照，现状以 [identity.md](../reference/identity.md#vault) 与 `vault/terraform/` 为准。

| 项 | 值 |
|---|---|
| Vault | 2.0.2，单副本 raft，`vault-0`（homelab `vault` ns），postStart 自动解封 |
| 认证方式 | `token/`、`kubernetes/`（`eso-role` → `eso-policy`，配好但没人用） |
| policy | `backup`、`eso-policy`、`default`、`default-ceiling`（2.0 自带）、`root` |
| audit | 无 |
| homelab ESO | ClusterSecretStore `vault-backend`（`vault-eso` App），token 认证 |
| oracle ESO | 同名 ClusterSecretStore（`oracle-k3s` App），token 认证，经 Tailscale `http://100.94.186.7:31952` |
| oracle ESO 读取的 homelab 路径 | `argocd-homelab-cluster`、`argocd-oidc`、`external-dns`、`open-notebook`、`restic`、`telegram`、`zitadel` |
| ESO | 两边 2.6.0，带 `VaultDynamicSecret` / `ClusterGenerator` CRD |
| ZITADEL | v4.13.1（chart 9.34.1），在 oracle |
| 库 | homelab `apps-pg`（裸 Deployment，PG17，超管 `postgres`）：litellm / multica / nakama / blogstats（+ blogstats_ro）；oracle `apps-pg`（CNPG，PG17）：miniflux |

## 2. 阶段总览

| 阶段 | 内容 | 线上写操作 | 回滚 | 状态 |
|---|---|---|---|---|
| 0 | `vault/terraform/` 骨架，导入现有配置；开 audit | 新增 audit 设备 | `vault audit disable stdout/` | ✅ |
| 1 | 人员 OIDC | ZITADEL `Vault` 项目 / 角色 / 应用；Vault `oidc/` 挂载与两档 policy | `vault auth disable oidc` | ✅ |
| 2 | ESO 不再用 root → 吊销 root | 两边 ClusterSecretStore（git push）；`jwt-oracle/` 挂载；吊销 root | ClusterSecretStore 改回 token 认证（用 generate-root 新生成的 token） | 🚧 已切换，剩 §9.2 |
| 3 | homelab 动态凭据 | Reloader、`database/` 引擎、逐租户切换 | 该租户切回 KV 口令，属主组恢复 LOGIN | 🚧 已切换，剩 §9.1 |
| 4 | oracle 动态凭据 | global service、miniflux、oracle 备份 | 同上 | 🚧 已切换，剩 §9.1 |

## 3. 阶段 0：audit + Terraform 骨架

- 新 root `vault/terraform/`，state key `vault/terraform/terraform.tfstate`，根 justfile 里 `mod vault`。
  provider 的 token 取 `VAULT_TOKEN` 或 `~/.vault-token`；`plan` 存成 `vault.plan`，`apply` 只执行这一份。
- 导入（`imports.tf`）：`kubernetes/` 认证、它的 config、`eso-role`、`eso-policy`、`backup`。
  两份 policy 的 `.hcl` 已与现网逐字节比对一致。
- 不导入：`secret/` KV 挂载（理由见 ADR）、`agent-registry/`、`default` / `default-ceiling`（Vault 2.0 自带）。
- 新增：`vault_audit.stdout`。

```bash
just vault init
just vault plan      # 期望：5 to import, 1 to add, 0 to change, 0 to destroy
just vault apply
vault audit list     # 期望出现 stdout/
kubectl --context k3s-homelab -n vault logs vault-0 --since=5m | grep -c '"type":"response"'   # > 0
```

验收：再跑一次 `just vault plan` 应为 `No changes`。回滚：`vault audit disable stdout/`，并删掉 `vault/terraform/audit.tf`。

## 4. 阶段 1：人员 OIDC

1. ZITADEL：建项目、角色，并把 `vault-admin` 授予你的账号。脚本最后会打印 org id，下一步要用。

   ```bash
   PROJECT_NAME=Vault ROLES=vault-admin,vault-operator ROLE_ASSERTION=true ROLE_CHECK=true \
   GRANT_USER=zitadel-admin@zitadel.auth.meirong.dev GRANT_ROLES=vault-admin \
     ./zitadel/scripts/configure-project-roles.sh
   ```

   ⚠️ `GRANT_USER` 要写完整的 userName（带 `@zitadel.auth.meirong.dev`），只写 `zitadel-admin` 会报 not found。

2. ZITADEL：建 OIDC 应用，client secret 经 stdin 直接写进 Vault，不打印：

   ```bash
   ZITADEL_PROJECT_NAME=Vault APP_NAME=vault ID_TOKEN_ROLE_ASSERTION=true WRITE_VAULT=1 \
   REDIRECT_URIS=https://vault.meirong.dev/ui/vault/auth/oidc/oidc/callback,http://localhost:8250/oidc/callback \
   VAULT_PATH=secret/homelab/vault-oidc \
     ./zitadel/scripts/configure-oidc-app.sh
   ```

   脚本若报 `localhost` 回调不合规，且实际登录被 ZITADEL 拒绝，就给这个应用打开 dev mode（只放宽回调必须 https 这一条）。

3. Vault：`oidc.tf`（挂载 + `admin` / `operator` 两个 role，`bound_claims` 为
   `/urn:zitadel:iam:org:project:roles/<角色>/<orgId>` = `*`）与 `vault-admin` / `vault-operator` 两份 policy，
   然后 `just vault plan` → `just vault apply`。
4. 验收（需要你本人在浏览器里完成登录）：

   ```bash
   vault login -method=oidc -path=oidc -no-store role=admin   # -no-store：不覆盖 ~/.vault-token；看 policies 含 vault-admin
   ```

   再用一个**没有** `Vault` 项目角色的 ZITADEL 账号登录，应在 ZITADEL 这一步被拒。UI 入口：`https://vault.meirong.dev/ui`
   → Method 选 OIDC → Role 填 `admin`。

回滚：`vault auth disable oidc`（不影响 ESO）。

## 5. 阶段 2：ESO 不再用 root token，之后吊销 root

已备好（2026-12-02，本地）：两个 ClusterSecretStore 的新 `auth`（server dry-run 通过）；`vault/terraform` 的
`oracle-jwt-auth.tf` + `policies/eso-oracle.hcl` + `keys/oracle-k3s-sa.pub.pem`（`just vault oracle-sa-pubkey` 导出，
2048 位 RSA 一把），plan = 3 add / 0 change / 0 destroy。前提已核实：两边 ESO 的 controller 都能
`create serviceaccounts --subresource=token`；Vault 的 SA 有 `system:auth-delegator`（`vault-server-binding`），能做 TokenReview。
oracle ESO 读取的路径以现网全部 ExternalSecret 的 `remoteRef` 为准：`oracle-k3s/*` + §1 那 7 条 homelab 路径，都是普通读取。

1. **Vault 侧先上**：`just vault plan` → `just vault apply`（只新增，没人用之前不影响任何东西）。
2. **push 之前先用真 token 试登录**（token 走 stdin，输出只留 policies）：

   ```bash
   kubectl --context k3s-homelab -n external-secrets create token external-secrets --duration=10m \
     | vault write -format=json auth/kubernetes/login role=eso-role jwt=- | jq -c '.auth.policies'   # ["default","eso-policy"]
   kubectl --context oracle-k3s -n external-secrets create token external-secrets --audience=vault --duration=10m \
     | vault write -format=json auth/jwt-oracle/login role=eso jwt=- | jq -c '.auth.policies'        # ["default","eso-oracle"]
   ```

3. **切换**：提交并 push 两个 ClusterSecretStore（homelab 由 `vault-eso` App 同步，oracle 由 `oracle-k3s` App 同步）。
   验收：两边 `kubectl --context <ctx> get clustersecretstore vault-backend` 为 Ready；给每边各一条 ExternalSecret 打
   `force-sync` 注解后，audit 里它的请求不再是 `display_name: root`。
   回滚：`git revert` 那次提交（旧的 `vault-token` Secret 在第 7 步之前都还在）。
4. **去掉对 root 的依赖**（与第 3 步同一批提交）：`k8s/helm/justfile` 的 `setup-vault-eso` 不再建 token Secret；
   `cloud/oracle/justfile` 删掉 `create-vault-token` 与 `bootstrap` 里对它的调用、删掉 `cloud/oracle/.env.example`；
   [oracle-k3s-rebuild](../runbooks/oracle-k3s-rebuild.md) §5 改成「导出新公钥 → apply」；
   `cloud/oracle/manifests/personal-services/readlist.yaml` 注释里「要用 root token」的写法。
5. **观察 ≥ 7 天 audit**：确认除了有意为之的操作，没有 `"display_name":"root"` 的请求。
6. **break-glass 演练**：`vault operator generate-root -init` → 输入 unseal key → 解码得到 token → 验证 → `vault token revoke -self`。
   步骤已写成 [vault-break-glass](../runbooks/vault-break-glass.md)（2026-12-02），⏳ 待你本人演练一次（要输入 unseal key）。
7. **吊销 root token**，并清理旧配方留下的 `external-secrets/vault-token`（homelab）与本机 `cloud/oracle/.env`：

   ```bash
   vault list -format=json auth/token/accessors | jq -r '.[]' | while read -r a; do
     vault token lookup -format=json -accessor "$a" | jq -r --arg a "$a" 'select(.data.policies | index("root")) | $a'
   done    # 列出 root token 的 accessor，再逐个 vault token revoke -accessor <accessor>
   ```

   吊销后，各处副本里的 `root_token` 随之作废；☠️ unseal key 仍然有效，必须保留。

回滚：ClusterSecretStore 改回 token 认证，token 用 generate-root 新生成的，或签一枚只带 `eso-policy` 的 token。

## 6. 阶段 3：homelab 数据库动态凭据

1. **Reloader**：ArgoCD App `reloader`（chart `stakater/reloader` 2.2.20），requests 按实测回填。
   只 watch 带 `reloader.stakater.com/watch: "true"` 标签的 Secret（`autoReloadAll` + `resourceLabelSelector`），
   引用它的 Deployment / StatefulSet 都会被重启；CronJob / Job 不管。按标签而不按注解，是因为 multica 的 chart 加不了注解。
2. **PG 侧**（容器内本地 socket，超管 `postgres`）。`PW` 是一次性 bootstrap 口令：同一个值交给 Vault 的连接配置，
   apply 之后立刻 rotate-root，它就作废了。☠️ 口令只走 stdin（下面的 heredoc 不加引号，由本机 shell 展开），
   别用 `psql -v pw=…`：argv 会被 Tetragon 送进 Loki（[security.md](../reference/security.md) §8.5）。

   ```bash
   PW="$(openssl rand -hex 24)"
   kubectl --context k3s-homelab -n databases exec -i deploy/apps-pg -- psql -U postgres -v ON_ERROR_STOP=1 <<SQL
   CREATE ROLE vault LOGIN CREATEROLE PASSWORD '${PW}';
   GRANT pg_signal_backend TO vault;
   GRANT litellm, multica, nakama, blogstats, blogstats_ro TO vault WITH ADMIN OPTION;
   CREATE ROLE backup_reader NOLOGIN;
   GRANT pg_read_all_data TO backup_reader;
   GRANT CONNECT ON DATABASE litellm, multica, nakama, blogstats TO backup_reader;
   GRANT backup_reader TO vault WITH ADMIN OPTION;
   SQL
   ```

   同样的 SQL 要并进 `k8s/helm/manifests/databases/apps-pg.yaml` 的 initdb 脚本，保证重建时一致。
3. **CNP**：`k8s/helm/manifests/databases/network-policy.yaml` 的 :5432 放行 `vault` ns 的 Vault pod。
4. **Vault（`vault/terraform`）**：
   - `database/` 挂载，带 `prevent_destroy`：删挂载 = 吊销全部租约 = 全部应用同时断库。
   - 连接 `homelab-apps-pg`，`max_open_connections = 2`；口令用 write-only 参数（provider 5.13 支持 `*_wo`）。
     否则之后任何一次改 `allowed_roles` 的 apply，都会把 rotate-root 之后的口令写回旧值，Vault 从此连不上库。
   - 每个租户一个 dynamic role（语句见 ADR），TTL 7d；`backup-homelab` 角色 `IN ROLE backup_reader`。
   - 每个消费方一个 `kubernetes/` role + 只能读自己那条 `database/creds/<role>` 的 policy。
   - apply 之后：`vault write -f database/rotate-root/homelab-apps-pg`。
5. **试点：blogstats 写端**（`monitoring` ns 的 `blog-stats-rollup` CronJob）。它不需要 Reloader，而且每次运行都
   `CREATE TABLE IF NOT EXISTS`，正好验证属主组。验收：
   - `kubectl --context k3s-homelab -n monitoring create job --from=cronjob/blog-stats-rollup bsr-vault-test` 成功；
   - 表的 owner 仍是 `blogstats`；
   - `pg_roles` 里出现 `v-` 开头、`rolvaliduntil` 约在 7 天后的用户；
   - `vault lease revoke -prefix database/creds/blogstats` 之后，该用户消失、会话被断开；
   - 给 ExternalSecret 打 force-sync 注解后，新用户可用。
6. **依次切换**：nakama → multica → Grafana（datasource sidecar）→ 备份（`backup_reader`）→ LiteLLM。
   LiteLLM 放最后，它的库挂了整个 LLM 网关就挂了。每个租户的步骤：ExternalSecret 改用生成器 + 加 Reloader 注解
   → 观察一个刷新周期 → `ALTER ROLE <属主> NOLOGIN` → 删掉 KV 里的旧口令 → initdb 脚本改成建 NOLOGIN 属主
   → 备份脚本改用 backup 凭据。
7. **泄漏处置配方**：`just vault db-revoke <role> <context> <namespace> <externalsecret>`（吊销前缀 + force-sync），
   对照表与验收见 [db-credential-leak](../runbooks/db-credential-leak.md)。✅ 2026-12-02
8. **告警**：`ExternalSecretNotReady`（15m，warning）已经覆盖「刷新失败」；新增 `ExternalSecretNotReadyLong`：
   持续 24h 即 critical，此时距凭据过期至少还有 3 天（不按名字筛，7 天回放无噪音，附 promtool 单测）。✅ 2026-12-02

## 7. 阶段 4：oracle 数据库动态凭据

1. Reloader（oracle），同 §6.1。
2. **global service**：CNPG 的 `spec.managed.services.additional` 加一个 `apps-pg-vault`（rw，注解 `service.cilium.io/global: "true"`）；
   homelab 的 `databases` ns 放一个同名、无 selector 的 Service（同注解，外加 `service.cilium.io/shared: "false"`）。
3. **oracle CNP**：`cloud/oracle/manifests/databases/network-policy.yaml` 的 `apps-pg-ingress` 放行 homelab 集群的 Vault
   （`io.cilium.k8s.policy.cluster` 取 homelab 的 cluster name）。
4. **PG 侧**：在 `apps-pg-1` 里执行与 §6.2 相同的 SQL，属主换成 `miniflux`。
   ⚠️ `vault` 角色不能放进 CNPG 的 `spec.managed.roles` 并配 `passwordSecret`，否则会被改回去。
5. **Vault**：连接 `oracle-apps-pg`、role `miniflux` 与 `backup-oracle`；消费方的 role 挂在 `jwt-oracle/` 下。
6. **miniflux**（`rss-system`）切换 + Reloader。⚠️ 把 `miniflux` 改 NOLOGIN 之前，先确认 CNPG 是否仍会按
   `apps-pg-miniflux-app` 这个 Secret 去调和它的口令。
7. **oracle 备份**：miniflux 那段改用 backup 凭据，zitadel 那段不变。

## 8. 完成后回写（删掉本 plan 之前）

- ✅ 已回写（2026-12-02）：reference 的 `identity.md`（Vault OIDC 与 MFA）、`security.md`（第 3、4 层）、`storage.md`
  （备份凭据）、`observability-alerting-slo.md`（`ExternalSecretNotReadyLong`）；`shared-postgres-platform.md` 的加租户流程；
  runbooks `vault-break-glass.md`、`db-credential-leak.md`、`oracle-k3s-rebuild.md`（homelab 重建不涉及 vault-token，
  `setup-vault-eso` 已不建它）；CHANGELOG 记了已上线的部分。Reloader 是平台组件，不进 `services.md`（那里只列服务）。
- 剩下：§9 做完后两份 ADR 的状态改为 ✅、ROADMAP #23 关闭，然后删掉本 plan 并改掉指向它的链接。

## 9. 按时间排队的收尾清单

### 9.1 2026-12-04 之后：清掉静态口令

前提已满足：已跨过多轮自然刷新（不靠 force-sync），全部 Ready（2026-12-29 复核）。下面这些一次提交做完；
删任何清单文件前先 `grep '^kind:' <file>`。

homelab：

1. PG（`kubectl --context k3s-homelab -n databases exec -i deploy/apps-pg -- psql -U postgres`）：
   `ALTER ROLE multica NOLOGIN PASSWORD NULL;`，`nakama`、`blogstats`、`blogstats_ro` 各一句。
   动态用户登录后 `SET ROLE` 到属主组，不需要属主有 LOGIN。
2. initdb（`k8s/helm/manifests/databases/apps-pg.yaml` 的 `10-tenants.sh`）改建 NOLOGIN 属主；Deployment 去掉
   `MULTICA_PASSWORD` `NAKAMA_PASSWORD` `BLOGSTATS_PASSWORD` `BLOGSTATS_RO_PASSWORD` 四个 env（`LITELLM_PASSWORD` 2026-12-31 已先删）；
   `databases/externalsecret.yaml` 只留 `postgres_password`，`databases/blogstats-externalsecret.yaml` 整个删。
3. 删没人读的 ExternalSecret 与键（各处已用 ⏳ 注释标出）：`monitoring/blogstats-db`（`blog-stats-rollup.yaml`）；
   `backup/blogstats-pg`（`backup/overlays/homelab/blogstats-external-secret.yaml`，连同 kustomization 里那一行和
   `cronjob-patch.yaml` 的 `creds-blogstats` 卷）；`backup/restic-backup` 的 `MULTICA_DB_PASSWORD`
   `NAKAMA_DB_PASSWORD`；`multica-secrets` 的 `POSTGRES_PASSWORD`（先确认 backend 不读），以及
   `multica-secret.yaml` 文件头里写 KV 的示例。
4. Vault KV（operator 即可）：`secret/homelab/blogstats` 与 `secret/homelab/litellm-db` 先 `vault kv get` 确认没有别的键，
   再 `vault kv metadata delete <path>` 整条删；单个键用「读出 → 删键 → 写回」，值只走管道：

   ```bash
   vault kv get -format=json secret/homelab/multica | jq '.data.data | del(.postgres_password, .database_url)' \
     | vault kv put secret/homelab/multica -
   vault kv get -format=json secret/homelab/nakama | jq '.data.data | del(.db_password)' \
     | vault kv put secret/homelab/nakama -
   ```

   旧版本里还留着这些口令，但 PG 侧已经 NOLOGIN + PASSWORD NULL，留着也登不上。
5. 文档：[multica-install](../runbooks/multica-install.md) 第 1 步去掉 `postgres_password`；
   [blog-pageview-rollup-store](../decisions/blog-pageview-rollup-store.md) 的激活步骤注明现行流程见 shared-postgres-platform。

oracle：

6. miniflux：`ALTER ROLE miniflux NOLOGIN PASSWORD NULL;`（`kubectl --context oracle-k3s -n databases exec -i apps-pg-1 -- psql`）。
   ⚠️ 先确认 CNPG 会不会按 `apps-pg-miniflux-app` 把口令或 LOGIN 改回去（Cluster 的 `bootstrap.initdb.secret` 引用它）：
   改完等一轮 ESO 刷新（1h）再查 `pg_roles`。这个 Secret 与 KV 里的 `db_password` 还被 Cluster 的 `externalClusters`
   引用，删之前先在一次性的测试 Cluster 上验证（同 `apps-pg-cluster.yaml` 注释），否则保留：NOLOGIN 之后它没用了。
7. 夜备：`backup/overlays/oracle/external-secret.yaml` 去掉 `PG_PASSWORD`。

两边：

8. Reloader 的 requests 按 rssBytes 回填，两份 values 一起改（现在都填 32Mi，首测在 10Mi 上下）。
9. 清完之后跨过下一个 48h 刷新边界再验一次：消费方就绪、会话来自新用户、当晚夜备成功。

### 9.2 2026-12-09 之后：吊销 root

1. 查 audit（Loki 里 `vault-0` 的日志）：观察期内除了有意的操作，没有 `"display_name":"root"` 的请求。
2. break-glass 演练（[vault-break-glass](../runbooks/vault-break-glass.md)），要输入 unseal key，由你本人做。
3. 吊销，命令见 §5 第 7 步。
4. 删 homelab 的 `external-secrets/vault-token` 与本机 `cloud/oracle/.env`。本机 `~/.vault-token` 之后靠
   `just vault login` 拿（8h），`just vault plan` / `apply` 要 admin。

### 9.3 待定

- 凭据节奏要不要放宽到 TTL 30d / 刷新 20d（登录 token 31d）：消费方从每 48h 重启一次变成每 20 天一次，
  代价是凭据泄漏而没人处置时，它能用的时间从最多 7 天变成最多 30 天。
