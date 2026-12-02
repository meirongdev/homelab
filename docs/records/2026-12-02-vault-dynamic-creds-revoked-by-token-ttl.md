# 动态数据库凭据领到 10 分钟就被吊销：登录 token 的 TTL 比凭据短

> 日期: 2026-12-02（UTC；首个凭据被吊销 05:39:52Z，全部恢复约 06:05Z）
> 影响: 刚切到 Vault 动态凭据的应用逐个掉线，每个都是「切换后 10 分钟」：nakama 约 25 分钟（05:39:52Z 起）、
>       multica 约 22 分钟（05:43:28Z 起）、LiteLLM 约 13 分钟（05:52:18Z 起，pod readiness 失败，网关无 endpoint）、
>       Grafana 的 blogstats 数据源约 4 分钟（06:00:04Z 起，只影响那几个面板）、miniflux 约 1–2 分钟（06:03:41Z 起）。
>       夜备不受影响：窗口内没有排期的备份（手动验证的那两轮在各自凭据被吊销之前就跑完了）。无数据丢失。
> 根因: Vault 的租约挂在**领它的那个 token** 上，token 过期时连带吊销名下全部租约，不管租约自己还剩多久。
>       ESO 的 VaultDynamicSecret 用 k8s / jwt 登录 role 换 token 去领凭据，而那 8 个登录 role 首版写的是
>       `token_ttl = 600`。于是凭据（TTL 7 天）领到 10 分钟就随 token 过期被吊销：revocation 语句先
>       `pg_terminate_backend` 断开会话，再 `DROP ROLE`，应用重连时用户已不存在。
> 相关: [ADR：应用数据库动态凭据](../decisions/vault-dynamic-db-credentials.md) ·
>       [执行方案](../plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md) · [泄漏处置 runbook](../runbooks/db-credential-leak.md)

## 经过

| 时间（UTC） | 事件 |
|---|---|
| 05:29–05:53 | nakama、multica、LiteLLM、Grafana、miniflux 逐个切到动态凭据，每个都在切换后几分钟内验收通过（会话来自 `v-<role>-…`、readiness / health OK） |
| 05:39:52 起 | 每个凭据在领到 600 秒后被吊销，对应应用依次断库 |
| 约 06:00 | 收尾时做全局巡检：ArgoCD 里 `litellm`、`multica` 显示 Progressing，pod `0/1 Running` 已 20 分钟 |
| 约 06:02 | 查到 Vault 里这几个 role 的租约全部为 0、homelab PG 里 `v-*` 角色为 0；LiteLLM 首条报错正好在领凭据后 10 分钟 |
| 06:03 | 8 个登录 role 的 `token_ttl` / `token_max_ttl` 改为 8 天并 apply |
| 06:04 | 8 个 ExternalSecret 全部 force-sync 重领；Reloader 依次滚动重启消费方 |
| 约 06:05 | 四个 Deployment 全部 rollout 完成，LiteLLM readiness `db: connected`，Grafana 数据源 health OK |

## 为什么逐项验收都没发现

每个应用的验收（会话、属主、日志、readiness）都在切换后几分钟内做完，**全部落在那 10 分钟里**。
blog-stats-rollup 试点的泄漏演练也一样：吊销、force-sync、重跑作业，前后不到 5 分钟。
直连实测（用 root token 领凭据再登录）同样看不出来：root token 不过期，它领的租约不会被连带吊销。
最终是收尾时的全局巡检看到 pod 长时间未就绪才发现。

## 修复

- `vault/terraform/database.tf`：新增 `db_login_token_ttl = 8 天`（凭据 7 天 + 1 天余量），k8s 与 jwt 两组
  登录 role 的 `token_ttl` / `token_max_ttl` 都用它；注释里写明为什么必须比凭据长。
- 线上：apply 后对 8 个 ExternalSecret 打 force-sync 注解重领凭据，Reloader 重启消费方。
- 验收在重领 12 分钟后（06:17:59Z，越过旧的 10 分钟边界）再做一次：8 个 role 的租约都在、各库的会话都来自
  新领的 `v-<role>-…`、四个 Deployment 1/1 且 0 次重启。

## 教训

- **有时效的东西，验收要跨过第一个过期 / 续期边界再判定。**切换当下的「会话来自新用户、health OK」
  只证明领得到、连得上，证明不了能撑到下一次刷新。
- 登录 token 的 TTL 是凭据寿命的**上限**，不是无关参数：给 ESO 这类「领完就不管」的客户端配 role 时，
  token TTL 必须 ≥ 它领的任何租约的 TTL。KV 那种没有租约的读取不受影响，所以 `eso-role` 的 1 小时没问题。
