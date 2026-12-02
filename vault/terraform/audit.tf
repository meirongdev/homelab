# audit 设备：写容器 stdout → homelab otel filelog → Loki。
# ⚠️ Vault 的 audit 是 fail-closed：所有 audit 设备都写不进时，Vault 拒绝一切请求。stdout 是最不可能
#    写失败的目标。这是对「安全组件 fail-open」约束的有意例外，理由见
#    docs/decisions/vault-human-access-oidc.md：不开 audit，多人访问就无从归属。
# 条目里的密钥值默认是 HMAC（log_raw / hmac_accessor 都取默认），不是明文。
resource "vault_audit" "stdout" {
  type        = "file"
  path        = "stdout"
  description = "audit log to container stdout, collected into Loki"
  options = {
    file_path = "stdout"
  }
}
