# vault/ — Vault 与动态凭据局部 Agent 上下文

> 适用于修改 `vault/terraform/`、操作 Vault CLI 或给应用接入 `apps-pg` 动态凭据。全局红线见 [../AGENTS.md](../AGENTS.md)。

## 1. 管理边界

- `vault/terraform/` 只管**结构性配置**：认证方式、policy、audit 设备、database/kubernetes secrets 引擎。变更走 `just vault plan` → `just vault apply`（state 在 R2，经 `scripts/tf-r2.sh` 取凭据）。
- `secret/` KV 挂载与密钥**值**刻意不在 Terraform 中（防误操作删光密钥），人员手工 `vault kv put` 写入；root token 与 unseal key 属 break-glass 材料，不进任何 state。

## 2. 人员 CLI 登录与 agent 权限

- 地址：`export VAULT_ADDR=https://vault.meirong.dev`。
- 人员登录跑 `just vault login`（默认 `admin`，或 `operator`）：OIDC 回调走跑 CLI 那台机器的 `localhost:8250`，CLI 只等 2 分钟，**不要放后台执行**；SSH 远端或回调打不开时改用 `just vault login-token`。
- Studio / M2 等 agent 主机**刻意无 Vault 权限**，拿不到 token 时停止并请用户在 M5 执行（[docs/reference/credentials.md](../docs/reference/credentials.md)）。
- ☠️ 任何命令中绝不把 `VAULT_TOKEN` 拼进进程 argv（Tetragon 会送入 Loki）；curl 用 `--variable` + `--expand-header`。

## 3. 应用数据库动态凭据规范（apps-pg）

凡是要接集群内 `apps-pg` 的应用，不往 KV 写静态口令，按以下配对一起落齐（[ADR](../docs/decisions/vault-dynamic-db-credentials.md)）：

1. 在 `vault/terraform/database.tf` 加租户 role、消费方登录 role 与最小权限 policy。
2. ☠️ **登录 token TTL 必须 ≥ 凭据 TTL**（当前凭据 7d / 刷新 48h）：租约挂在签发它的 token 上，token 提前过期会直接吊销所有活凭据（[复盘](../docs/records/2026-12-02-vault-dynamic-creds-revoked-by-token-ttl.md)）。
3. 清单侧配 `VaultDynamicSecret` + 同文件 `eso-token-<sa>` Role（CI H6 强制），生成的 Secret 打 `reloader.stakater.com/watch: "true"` 标签。
4. 切换后必须**跨过第一个过期/刷新边界**再验收一次，切换当下的绿灯只证明“领得到”。
5. 重建 oracle-k3s 后先跑 `just vault oracle-sa-pubkey` 更新 JWT 验签公钥。
