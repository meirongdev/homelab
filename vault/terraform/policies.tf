# policy 正文放 policies/<policy 名>.hcl，一个文件一个 policy。
# 例外：每个数据库消费方一份的 db-<name>（只有一条 path）由 database.tf 按清单生成。
# ⚠️ 导入进来的两份（eso-policy、backup）文件内容必须与现网逐字节一致，包括末尾换行：
#    多一行注释也会让 plan 出现一次 in-place 改写。要加说明就写在这里。

# ESO（homelab）：读全部 KV。
resource "vault_policy" "eso" {
  name   = "eso-policy"
  policy = file("${path.module}/policies/eso-policy.hcl")
}

# ESO（oracle-k3s，公网集群）：收窄到它实际读的路径，经 jwt-oracle 登录（oracle-jwt-auth.tf）。
resource "vault_policy" "eso_oracle" {
  name   = "eso-oracle"
  policy = file("${path.module}/policies/eso-oracle.hcl")
}

# restic 夜备拍 raft 快照。token 由 CronJob 的 SA 每晚现登录换取（kubernetes-auth.tf 的 role backup-snapshot）。
resource "vault_policy" "backup" {
  name   = "backup"
  policy = file("${path.module}/policies/backup.hcl")
}

# 人员两档，与 ZITADEL `Vault` 项目的角色一一对应（oidc.tf）。
resource "vault_policy" "vault_admin" {
  name   = "vault-admin"
  policy = file("${path.module}/policies/vault-admin.hcl")
}

resource "vault_policy" "vault_operator" {
  name   = "vault-operator"
  policy = file("${path.module}/policies/vault-operator.hcl")
}
