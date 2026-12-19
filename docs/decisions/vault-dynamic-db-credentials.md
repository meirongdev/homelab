# 应用数据库凭据：Vault 动态凭据 + ESO `VaultDynamicSecret`，泄漏处置不再手工轮换

> 日期: 2026-12-02
> 状态: 🚧 已上线（2026-12-02：两边全部租户与夜备已切换并逐个核实；各租户属主组改 NOLOGIN、删 KV 旧口令待一个刷新周期后做，进度见 [plan](../plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md)）
> 关联：[shared-postgres-platform](shared-postgres-platform.md) · [vault-human-access-oidc](vault-human-access-oidc.md) ·
> [storage.md](../reference/storage.md)（备份）

## Context

- 现状：每个租户一个静态 LOGIN 角色，口令存在 Vault KV（`secret/homelab/{litellm-db,multica,nakama,blogstats}`、
  `secret/oracle-k3s/miniflux`），由 ESO 同步成 Secret；夜间备份的 pg_dump 也用同一批口令。
- 某个应用的口令一旦泄漏，处置全靠手工：生成新口令、`ALTER ROLE`、改 Vault KV、等 ESO 同步、重启应用、
  确认备份脚本那份也换了。漏一步，要么没堵住，要么把自己的服务打挂。
- ROADMAP #12 曾写「Vault Dynamic Secrets（规模不需要）」。这次推翻它，理由不是规模，而是泄漏处置和多人访问
  （[vault-human-access-oidc](vault-human-access-oidc.md)）。
- 约束：Vault 单副本，跑在会发热的笔记本上；oracle 的库在另一个集群；两边 ESO 都是 2.6.0，自带 `VaultDynamicSecret` 生成器。

## Options

| 选项 | 结论 |
|---|---|
| A. 维持静态口令，补一份轮换 runbook | 否：步骤还是手工的，「漏一步」的形状不变 |
| B. Vault static role（Vault 定期改同一个用户的口令） | 否：旧口令立即失效而 Secret 还没更新，每次轮换都有一段认证失败的空窗，泄漏处置时也一样 |
| **C. Vault dynamic role + ESO `VaultDynamicSecret` + Reloader**（选中） | 每次签发一个带过期时间的新用户，新旧可以并存，换凭据不中断 |
| D. Vault Secrets Operator（VSO） | 否：它会续租、能触发滚动重启，但要在两个集群上与 ESO 并存第二个密钥 operator |
| E. 只在发布时领（`refreshPolicy: CreatedOnce` / `OnChange`，或 `refreshInterval: 0s`；2026-12-10 补评） | 否：ESO 不看 Deployment，发布不碰 ExternalSecret，「发布时领」只能靠每次发布手改它的注解。凭据 TTL 是硬上限，两次发布间隔超过 TTL 的服务就断库；要避开只能把 TTL 拉到几个月，等于静态口令，还多一个 Vault 运行时依赖 |
| F. 应用直连 Vault（如 Spring Cloud Vault 的 database 后端；2026-12-10 补评，未实测） | 不作为默认：第三方应用改不了。自研服务能续租，加一小段代码还能在连接池里换口令而不重启；代价是 Vault 成了 pod 启动的前置依赖（ESO 下 Secret 已经在，Vault 挂着 pod 照样起）。目前没有这类服务 |

## Decision

### 范围

| 纳入 | 不纳入 |
|---|---|
| homelab `apps-pg`：litellm、multica、nakama、blogstats（写）、blogstats_ro（Grafana 只读） | `zitadel-pg`：Vault 的人员登录依赖 ZITADEL，它的库凭据再依赖 Vault 就成了环 |
| oracle `apps-pg`：miniflux | open-notebook 的 SurrealDB：Vault 没有对应插件 |
| 两边夜间备份的 pg_dump | sqlite 应用：本来就没有凭据 |

### 机制

- Vault `database/` 引擎，每个 PG 实例一个连接。连接用户 `vault`（`CREATEROLE` + `pg_signal_backend`），
  配好后 `rotate-root`，此后只有 Vault 知道它的口令。
- 每个租户一个 dynamic role，以 litellm 为例：

  ```sql
  -- creation_statements
  CREATE ROLE "{{name}}" LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}' IN ROLE litellm;
  ALTER ROLE "{{name}}" SET role = 'litellm';
  -- revocation_statements
  SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = '{{name}}';
  DROP ROLE IF EXISTS "{{name}}";
  ```

- ☠️ **属主组模式**：现有的 `litellm` 等租户角色改成 NOLOGIN 的属主组，临时用户一登录就 `SET ROLE` 成它。
  现有对象本来就归它，不用搬属主。不这样做的后果：迁移新建的表归临时用户所有，下一个临时用户没有权限，
  到期时 `DROP ROLE` 失败；blogstats 的 `ALTER DEFAULT PRIVILEGES FOR ROLE blogstats` 也会静默失效，Grafana 读不到新表。
- ⚠️ PG16 起，CREATEROLE 只能给自己有 ADMIN OPTION 的角色添加成员。所以要先由超管执行
  `GRANT <属主> TO vault WITH ADMIN OPTION`（两边都是 PG17）。
- 吊销时先 `pg_terminate_backend`：只 `DROP ROLE` 的话，已经建立的连接（已经 SET ROLE 成属主）还能继续用。
- 备份：每个实例一个 `backup_reader`（NOLOGIN，`pg_read_all_data` + 各租户库的 CONNECT），备份 job 同样拿临时用户。
- ☠️ **ESO 用来领凭据的登录 token，TTL 必须 ≥ 凭据 TTL**（现为 8 天）：Vault 的租约挂在领它的 token 上，token 过期
  会连带吊销名下全部租约。首版写了 600s，所有凭据领到 10 分钟就被吊销（[事故记录](../records/2026-12-02-vault-dynamic-creds-revoked-by-token-ttl.md)）。
- 隔离：Vault 侧每个消费方一个 role，配一个只能读自己那条 `database/creds/<role>` 的 policy；ESO 用该应用命名空间里
  专用的 ServiceAccount 登录（homelab 走 `kubernetes/`，oracle 走 `jwt` 挂载）。一个应用拿不到别的应用的库凭据。

### ESO 不管租约，所以要有这三条

v2.6.0 的 `generators/v1/vault/vault.go` 里 `Cleanup` 是空函数，生成器也不记录任何状态。也就是说：
**每次刷新都新建一个 PG 用户，从不续租，删掉 ExternalSecret 也不吊销**；旧用户等 TTL 到期后由 Vault 删除。

1. **TTL 7d，ESO `refreshInterval: 48h`**。最坏情况（Vault 恰好在一次刷新之前挂掉）下，能扛 5 天的 Vault 宕机。
   今天 Vault 挂了只是 Secret 不更新；以后挂的时间超过「TTL − 刷新间隔」，所有纳入的库都会认证失败。
   要少重启就**按比例一起拉长** TTL 与刷新间隔（例如 21 天 / 7 天）。约束有两条：登录 token TTL 仍要 ≥ 凭据 TTL；
   `database/` 挂载没调过租期、服务端配置也没写 `max_lease_ttl`，上限是 Vault 默认的 768h。代价是泄漏了**又没被发现**
   的凭据能用更久，发现了的照样靠第 3 条立即吊销。⚠️ 一个提交改完所有 ExternalSecret 的 `refreshInterval`，
   ArgoCD 同步后它们会一起刷新、一起重启（[security.md §4](../reference/security.md#4-密钥管理-secrets--vault--eso)）。
2. **两个集群都装 Stakater Reloader**：口令在环境变量里不会热更新，Secret 换了而应用不重启，旧凭据一到期应用就断。
   触发方式按 **Secret 的标签**（`reloader.stakater.com/watch: "true"`，由 ExternalSecret 的模板打上），
   不按工作负载注解：chart 管的 Deployment 常常没有加注解的口子（multica 0.7.0 就没有）。
   代价是每个用库的 Deployment 每 48h 重启一次。CronJob 每次运行本来就读最新的 Secret，不需要它。
   Grafana 不重启：改由 ESO 渲染一个带 `grafana_datasource: "1"` 标签的数据源 Secret，交给已启用的 datasource sidecar 热加载。
3. **泄漏处置**：`vault lease revoke -prefix database/creds/<role>`（断开连接、删掉该应用全部临时用户）
   → 给 ExternalSecret 打 `force-sync` 注解立刻签发新凭据 → Reloader 重启应用。不生成口令、不改 KV、不手写 SQL。

### oracle 的库是跨集群的

Vault 在 homelab，经 ClusterMesh global service 访问 oracle `apps-pg`：CNPG 加一个带 `service.cilium.io/global` 注解的额外
Service，homelab 侧放一个同名的空 Service；oracle 的 CNP 按 homelab 集群身份放行 Vault。
oracle 上的 `vault` 角色**不能**交给 CNPG managed roles 的 `passwordSecret` 管理，否则 `rotate-root` 改掉的口令会被 CNPG 改回去。

## Consequences

- **Vault 成了数据库访问的运行时依赖**，容忍上限 5 天（见上）。单副本 Vault 宕机超过这个窗口，所有纳入的应用都连不上库。
- **用库的 Deployment 每 48h 重启一次**（LiteLLM、multica、nakama、miniflux）。`multica-backend` 是 chart 默认的
  `Recreate`，每次轮换都有一段停机；其余单副本 `RollingUpdate` 先起新 pod 再停旧的。
- **ClusterMesh 重新承载实际流量**（两边 global service 此前都是 0）：mesh 断开期间 oracle 侧凭据停止轮换，
  最坏断开 5 天（7 天 TTL − 48h 刷新），miniflux 与 oracle 夜备手里的凭据就过期。
- 租户上线流程变了：属主组 + Vault role/policy + 生成器 + CNP + 备份授权，取代「建 LOGIN 角色 + KV 口令」。
  [shared-postgres-platform](shared-postgres-platform.md) 的流程描述要随实施更新。
- ☠️ **两个集群共用同一个 Vault `database` 挂载，role 名是全局唯一的**：`database/roles/<名>` 写同名会**静默覆盖**对方的角色
  （2026-12-20 实测：oracle 新建 `litellm` 把 homelab 同名 role 的 `db_name` 改成了 oracle 的库，只差一次 ESO 刷新就会让 homelab 的 LiteLLM 领到连不上的凭据）。
  与对方重名的租户，oracle 侧的 role 名一律加 `-oracle` 后缀（`backup-oracle`、`litellm-oracle`），jwt role / policy 另有各自前缀，不受影响。
  Terraform 看不出这种撞名（两边各是一个资源，路径相同）：加 oracle 租户前先 `vault list database/roles` 看有没有同名。
- 每个应用同时会有约 TTL ÷ 刷新间隔 ≈ 4 个临时用户，`pg_roles` 里看到一批 `v-` 前缀的角色属于正常。
- 切换完成、属主组改成 NOLOGIN 之前，旧的静态口令一直有效。
