# 应用数据库凭据泄漏：吊销 + 立即换新

> **触发条件**：某个应用连 apps-pg 用的凭据可能外泄了（日志、截图、被打穿的 pod、误贴到别处），
> 或者看到 `pg_stat_activity` 里有不认识来源的 `v-<role>-…` 会话。
> **成功判定**：该 role 下的旧临时用户全部消失；ExternalSecret 重新 Ready，Secret 里是新的 `v-<role>-…`；
> 消费方已重启（Deployment）且 `pg_stat_activity` 里只剩新用户的会话。
> **回滚**：无需回滚：吊销只作废凭据，数据不受影响。若新凭据迟迟领不到，按文末「领不到新凭据」排查。
>
> Last updated: 2026-12-31
> Status: 生效 SOP（2026-12-02 用 blogstats 完整演练过一次：吊销 → force-sync → 新用户 → 作业成功）

应用的库凭据都是 Vault 动态凭据（[ADR](../decisions/vault-dynamic-db-credentials.md)）：泄漏后不需要生成口令、
改 KV、手写 SQL，吊销 + 换新两步，一条配方。

## 步骤

先 `just vault login operator`（或 `admin`），然后在仓库根执行：

```bash
just vault db-revoke <role> <context> <namespace> <externalsecret>
```

它做两件事：`vault lease revoke -prefix database/creds/<role>`（Vault 对每个临时用户执行 revocation 语句：
先 `pg_terminate_backend` 断开会话，再 `DROP ROLE`），然后给 ExternalSecret 打 `force-sync` 注解，ESO 立刻
领一个新用户写进 Secret。Deployment 由 Reloader 滚动重启（Secret 带 `reloader.stakater.com/watch` 标签）；
CronJob 不重启，下一次运行就用新凭据。**从吊销到消费方重启完成之间，应用连不上库**，这是有意的。

| role | context | namespace | ExternalSecret | 消费方 |
|---|---|---|---|---|
| `blogstats` | `k3s-homelab` | `monitoring` | `blogstats-db-rw` | blog-stats-rollup（CronJob） |
| `blogstats-ro` | `k3s-homelab` | `monitoring` | `grafana-datasource-blogstats` | Grafana（datasource sidecar 热加载，不重启） |
| `nakama` | `k3s-homelab` | `personal-services` | `nakama-config` | nakama |
| `multica` | `k3s-homelab` | `personal-services` | `multica-secrets` | multica-backend |
| `exam` | `k3s-homelab` | `personal-services` | `exam-website-env` | exam-website |
| `openmaic` | `k3s-homelab` | `personal-services` | `openmaic-env` | OpenMAIC |
| `backup-homelab` | `k3s-homelab` | `backup` | `backup-pg` | homelab 夜备（CronJob） |
| `miniflux` | `oracle-k3s` | `rss-system` | `miniflux-db-secret` | miniflux |
| `litellm-oracle` | `oracle-k3s` | `litellm` | `litellm-db-secret` | LiteLLM |
| `backup-oracle` | `oracle-k3s` | `backup` | `backup-pg` | oracle 夜备（CronJob） |

`<role>` 只影响它自己：Vault 服务端会给前缀补上结尾的 `/`，吊销 `blogstats` 不会带上 `blogstats-ro`。

## 验收

```bash
# homelab 的库；oracle 的换成 kubectl --context oracle-k3s -n databases exec -i apps-pg-1 -c postgres --
kubectl --context k3s-homelab -n databases exec -i deploy/apps-pg -- \
  psql -U postgres -At -c "SELECT usename, count(*) FROM pg_stat_activity WHERE usename LIKE 'v-%' GROUP BY usename;"
kubectl --context k3s-homelab -n reloader logs deploy/reloader-reloader --since=10m | grep 'Changes detected'
```

## 领不到新凭据

- ExternalSecret 不 Ready：`kubectl --context <ctx> -n <ns> describe externalsecret <名>` 看报错。常见是 Vault 封着 / 不可达，
  或消费方的 ServiceAccount 被改名（Vault 侧 role 绑定的是 `vault-db-<消费方>`，见 `vault/terraform/database.tf`）。
- oracle 的三项还依赖 ClusterMesh：Vault 经 global service `apps-pg-vault` 连 oracle 的库
  （`kubectl --context k3s-homelab -n vault exec vault-0 -- nc -z -w5 apps-pg-vault.databases.svc.cluster.local 5432`）。
- 旧凭据已经吊销、新凭据又领不到时，应用会一直连不上库：先修 Vault / ESO，别去 PG 里手工建用户。
