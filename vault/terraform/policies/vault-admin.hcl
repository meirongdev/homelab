# 人员管理员：ZITADEL 角色 vault-admin，经 OIDC role `admin` 登录，token 8h。
# 权限几乎等于 root，区别在于：每人一枚、会过期、audit 里有名字。root token 只在 break-glass 时临时生成。
path "*" {
  capabilities = ["create", "read", "update", "patch", "delete", "list", "sudo"]
}
