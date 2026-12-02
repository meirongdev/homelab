# vault/terraform

Vault 的**结构性配置**：认证方式、policy、audit 设备、secrets 引擎。KV 里的密钥**值**不在这里，仍由人用
`vault kv put` 写入。为什么这样分、为什么要有这个 root：[ADR](../../docs/decisions/vault-human-access-oidc.md)；
执行进度：[plan](../../docs/plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md)。

## 用法

```bash
just vault plan     # 生成 vault.plan（gitignored，可能含密钥）
just vault apply    # 只执行刚才那份 plan，成功后删掉它
just vault tf state list
```

- state 在 R2（`vault/terraform/terraform.tfstate`），凭据经 `scripts/tf-r2.sh` 从 Vault 现取，见
  [terraform-state.md](../../docs/reference/terraform-state.md)。
- provider 的 token 取 `VAULT_TOKEN` 或 `~/.vault-token`；地址取 `VAULT_ADDR`，justfile 默认 `https://vault.meirong.dev`。
  人员 OIDC 上线后，先 `vault login -method=oidc role=admin`，用自己的 token 跑。

## 管什么、不管什么

| 文件 | 内容 |
|---|---|
| `imports.tf` | 建 root 时导入的既有对象（`kubernetes/` 认证、它的 config、`eso-role`、两份 policy） |
| `kubernetes-auth.tf` | homelab 集群的 ServiceAccount 认证与 `eso-role` |
| `oracle-jwt-auth.tf` + `keys/` | oracle-k3s 的 ServiceAccount 认证（`jwt-oracle/`，用 `keys/` 里的签名公钥离线验签）与 oracle ESO 的 role。重建 oracle 后先 `just vault oracle-sa-pubkey`（`jwks_to_pem.py` 做格式转换） |
| `oidc.tf` | 人员登录：ZITADEL OIDC，`admin` / `operator` 两个 role；client secret 走 ephemeral + write-only，不进 state |
| `policies.tf` + `policies/` | policy；`.hcl` 正文必须与现网逐字节一致（导入的两份尤其如此），说明写在 `policies.tf` |
| `audit.tf` | `stdout/` audit 设备（fail-closed，理由见 ADR） |

刻意**不管**：

- `secret/` KV 挂载：装着全部密钥，进了 Terraform 就多一条「一次误操作删光全部密钥」的路径。
- `agent-registry/` 引擎、`default` / `default-ceiling` policy：Vault 2.0 自带。
- root token 与 unseal key：break-glass 材料，不进任何 state。
