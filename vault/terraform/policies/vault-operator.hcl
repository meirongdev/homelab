# 日常维护密钥值的人：ZITADEL 角色 vault-operator，经 OIDC role `operator` 登录，token 8h。
# 改认证方式 / policy / 引擎不在这里：那些走 vault/terraform 的 PR，由 admin apply。

path "secret/data/homelab/*" {
  capabilities = ["create", "read", "update", "patch", "delete"]
}
path "secret/data/oracle-k3s/*" {
  capabilities = ["create", "read", "update", "patch", "delete"]
}
path "secret/metadata/homelab/*" {
  capabilities = ["read", "list", "delete"]
}
path "secret/metadata/oracle-k3s/*" {
  capabilities = ["read", "list", "delete"]
}
path "secret/subkeys/homelab/*" {
  capabilities = ["read"]
}
path "secret/subkeys/oracle-k3s/*" {
  capabilities = ["read"]
}
path "secret/delete/homelab/*" {
  capabilities = ["update"]
}
path "secret/delete/oracle-k3s/*" {
  capabilities = ["update"]
}
path "secret/undelete/homelab/*" {
  capabilities = ["update"]
}
path "secret/undelete/oracle-k3s/*" {
  capabilities = ["update"]
}

# UI 从 KV 根目录开始浏览
path "secret/metadata/" {
  capabilities = ["list"]
}

# 泄漏应急：吊销某个应用的数据库动态凭据（vault lease revoke -prefix database/creds/<role>）
path "sys/leases/revoke-prefix/database/creds/*" {
  capabilities = ["update", "sudo"]
}
