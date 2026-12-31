# Vault 人员访问：ZITADEL OIDC + 两档 policy，root token 只留作 break-glass

> 日期: 2026-12-02
> 状态: 🚧 已上线（2026-12-02 人员走 OIDC、两边 ESO 走 ServiceAccount；剩 break-glass 演练后吊销 root，见 [plan](../plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md) §9.2）
> 关联：[identity.md](../reference/identity.md) · [security.md](../reference/security.md) ·
> [vault-dynamic-db-credentials](vault-dynamic-db-credentials.md)（同一批决定的另一半）

## Context

2026-12-02 实测：

- 本机 `~/.vault-token` 是 root token（`auth/token/root`，TTL 0，永不过期）。
- homelab ESO 的 ClusterSecretStore 用 token 认证，token 由 `setup-vault-eso` 配方取自 `vault-keys.json` 的 `root_token`。
  oracle ESO 用 bootstrap 时手填的 `VAULT_TOKEN`（放在公网集群的 `rss-system/vault-token`；切换时 audit 证实也是 root）。
- 认证方式只有 `token/` 与 `kubernetes/`。后者早已配好 `eso-role`，但没有任何 SecretStore 在用。
- **没有 audit 设备**：谁读写了什么，事后无从查起。
- `vault.meirong.dev` 经 Cloudflare Tunnel 公网可达（WAF 的限速规则覆盖登录端点）。

需求：让别人也能配置 Vault，同时不再共用 root token。

## Options

**认证源**

| 选项 | 结论 |
|---|---|
| A. 继续共用 root token | 否：无归属、不过期，泄漏一次就是全部 |
| B. Vault `userpass`，每人一个账号 | 否：又一套口令，MFA 和离职要在 ZITADEL 之外再管一遍 |
| C. Vault `github` 认证方式 | 否：登录靠粘贴 PAT 而不是跳转；必须配一个 GitHub organization，按 org/team 映射 |
| D. Vault `oidc` 直连 GitHub | 不可行：GitHub 的用户登录是 OAuth2，没有 OIDC discovery，也不签 id_token |
| **E. Vault `oidc` → ZITADEL**（选中） | 唯一 IdP 已经在；GitHub 联邦登录、关闭自助注册、MFA 都是现成的；GitHub 登录与密码登录落到同一个 `sub` |

**ZITADEL 的角色怎么变成 Vault 权限**

| 选项 | 结论 |
|---|---|
| a. `groups_claim` + Vault external group | 否：Vault 要求该 claim 是字符串数组，ZITADEL 的 `urn:zitadel:iam:org:project:roles` 是嵌套对象（角色 → {orgId: 域名}）。拍平要写 ZITADEL Action：V1 已停止开发，V2 需要自己跑一个 HTTP 服务 |
| **b. 每档一个 Vault OIDC role，`bound_claims` 用 JSON pointer 指向角色键**（选中） | 不需要任何 Action；代价是同时有两档角色的人，登录时要自己选 role |
| c. 在 Vault 里按 `sub` 列白名单 | 否：增减人员要在 ZITADEL 和 Vault 两处改 |

## Decision

1. **认证**：Vault 开 `oidc/` 挂载，issuer `https://auth.meirong.dev`。
   - ZITADEL 单独建一个 `Vault` 项目，角色 `vault-admin` / `vault-operator`。项目开 Assert Roles on Authentication，
     并开 Check authorization on Authentication（没被授予角色的人在 ZITADEL 这一步就被拒）。
   - 应用开 User roles inside ID Token。client 由 `zitadel/scripts/configure-oidc-app.sh` 下发，
     creds 存在 Vault `secret/homelab/vault-oidc`。项目与授权由 `configure-project-roles.sh` 幂等下发。
2. **授权**：两个 OIDC role，各对应一个 policy。`user_claim = sub`；`claim_mappings` 把 `preferred_username` / `email`
   写进 alias 元数据，audit 日志里直接看得到是谁。

   | Vault role | policy | 能做什么 | token TTL |
   |---|---|---|---|
   | `admin` | `vault-admin` | 全部（含 sudo）；执行 `vault/terraform` 的 apply | 8h |
   | `operator` | `vault-operator` | 读写 `secret/homelab/*`、`secret/oracle-k3s/*`；泄漏应急时吊销 `database/creds/*` 的租约 | 8h |

3. **结构性配置进 git**：认证方式、policy、audit、secrets 引擎由 `vault/terraform/` 管（state 在 R2，入口 `just vault …`），
   改动走 PR，由 admin apply。密钥的**值**仍由人写，不进 git。`secret/` KV 挂载**刻意不进** Terraform：
   它装着全部密钥，进了 Terraform 就多一条「一次误操作删光」的路径。
4. **audit**：`file` 设备写 stdout，经 homelab 的 otel filelog 进 Loki。
   ⚠️ 这是对「安全组件 fail-open」约束的**有意例外**：Vault 的 audit 是 fail-closed，所有 audit 设备都写不进时，
   Vault 拒绝一切请求。选 stdout，是因为它最不可能写失败；不开 audit，多人访问就无从归属，换掉 root 也就失去了意义。
   条目里的密钥值默认是 HMAC，不是明文。
5. **机器身份**：homelab ESO 改用 `kubernetes/` 认证的 `eso-role`。oracle ESO 用新建的 `jwt` 挂载：
   以 oracle 的 ServiceAccount 签名公钥离线验签，Vault 不需要能连到 oracle 的 API；policy 收窄到 oracle 实际读取的路径。
6. **root token**：机器身份全部迁走、audit 观察确认没人再用 root 之后，按 accessor 吊销全部 root token。
   break-glass 用 `vault operator generate-root`（需要 unseal key），用完立即吊销。

## Consequences

- **Vault 登录依赖 ZITADEL，而 ZITADEL 在 oracle 上**。ZITADEL 或 oracle 挂了，就只能走 break-glass；
  所以吊销 root 之前，必须完整演练一次 generate-root。
- **权限分级的上限是 homelab 的 cluster-admin**。unseal key 存在 homelab 的 K8s Secret 里（`vault/vault-auto-unseal`、
  `vault/vault-backup-keys`），能读它们的人就能生成 root token，包括持有 homelab cluster-admin 的 oracle ArgoCD
  （[security.md](../reference/security.md) 已知风险第 8 条）。只该有 operator 权限的人，不能拿 homelab 的 admin kubeconfig。
- 本机 `~/.vault-token` 从「永不过期」变成 8h：`scripts/tf-r2.sh`、`macbook/ansible` 的配方和 agent 会话，
  都要先 `vault login -method=oidc`。
- `vault/terraform` 的 state 里会有 OIDC client secret，与其他 root 的 state 同级处理（[terraform-state.md](../reference/terraform-state.md)）。
- UI 的 OIDC 登录只能走 `https://vault.meirong.dev`（回调地址白名单）；Tailscale NodePort 上的 UI 只能用 token 登录。
- Loki 多一点日志量：ESO 每次刷新会留下一条请求、一条响应。
