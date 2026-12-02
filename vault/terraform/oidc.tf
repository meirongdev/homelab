# 人员登录：ZITADEL（auth.meirong.dev）的 OIDC。client 由 zitadel/scripts/configure-oidc-app.sh 建，
# creds 在 secret/homelab/vault-oidc；ZITADEL 侧的项目与授权由 configure-project-roles.sh 下发。
# 决策：docs/decisions/vault-human-access-oidc.md
#
# 授权按 ZITADEL `Vault` 项目的角色，每档一个 Vault role。bound_claims 用 JSON pointer 指到角色键：
# ZITADEL 的角色 claim 形如 {"vault-admin": {"<orgId>": "<org 域名>"}}，是嵌套对象，不能当 groups_claim 用
# （Vault 要求字符串数组）。指到 <orgId> 那一层拿到的是字符串，用 glob `*` 匹配即「有这个角色」。

locals {
  zitadel_org_id = "363176129403617312" # org `ZITADEL`（zitadel.auth.meirong.dev），configure-project-roles.sh 末尾会打印
  # client id 不是密钥，直接写死；与 secret/homelab/vault-oidc 的 oauth_client_id 是同一个值。
  oidc_client_id = "402130383350595662"

  # UI 只能走公网域名；Tailscale NodePort 上的 UI 不在白名单里，只能用 token 登录。
  oidc_redirect_uris = [
    "https://vault.meirong.dev/ui/vault/auth/oidc/oidc/callback",
    "http://localhost:8250/oidc/callback", # CLI 登录（just vault login）的回调，指跑 CLI 那台机器自己
  ]

  oidc_roles = {
    admin    = { zitadel_role = "vault-admin", policy = vault_policy.vault_admin.name }
    operator = { zitadel_role = "vault-operator", policy = vault_policy.vault_operator.name }
  }
}

# ephemeral + write-only：client secret 只在 apply 时从 Vault 读出来下发，不进 R2 上的 state，也不进 vault.plan。
# 轮换 client secret：在 ZITADEL 重新生成 → 写回 secret/homelab/vault-oidc → 把下面的 _wo_version 加 1 再 apply。
ephemeral "vault_kv_secret_v2" "oidc_client" {
  mount = "secret"
  name  = "homelab/vault-oidc"
}

resource "vault_jwt_auth_backend" "oidc" {
  type                          = "oidc"
  path                          = "oidc"
  description                   = "Human login via ZITADEL (auth.meirong.dev)"
  oidc_discovery_url            = "https://auth.meirong.dev"
  oidc_client_id                = local.oidc_client_id
  oidc_client_secret_wo         = ephemeral.vault_kv_secret_v2.oidc_client.data["oauth_client_secret"]
  oidc_client_secret_wo_version = 1
  # 不带 role 登录时用权限最小的那档。
  default_role = "operator"

  # tune 必须写全：只写 listing_visibility 的话，其余字段在配置里是空值、在 Vault 里是默认值，plan 永远有 diff。
  tune {
    listing_visibility           = "unauth" # 登录页的方法下拉里列出 OIDC
    default_lease_ttl            = "768h"
    max_lease_ttl                = "768h"
    token_type                   = "default-service"
    allowed_response_headers     = []
    audit_non_hmac_request_keys  = []
    audit_non_hmac_response_keys = []
    passthrough_request_headers  = []
  }
}

resource "vault_jwt_auth_backend_role" "human" {
  for_each = local.oidc_roles

  backend               = vault_jwt_auth_backend.oidc.path
  role_name             = each.key
  role_type             = "oidc"
  user_claim            = "sub" # ZITADEL 用户 ID：GitHub 登录与密码登录是同一个
  oidc_scopes           = ["openid", "profile", "email"]
  allowed_redirect_uris = local.oidc_redirect_uris

  bound_claims_type = "glob"
  bound_claims = {
    "/urn:zitadel:iam:org:project:roles/${each.value.zitadel_role}/${local.zitadel_org_id}" = "*"
  }

  # 写进 entity alias 的元数据：audit 日志里直接看得到是谁。
  claim_mappings = {
    preferred_username = "username"
    email              = "email"
  }

  token_policies = [each.value.policy]
  token_ttl      = 8 * 3600
  token_max_ttl  = 8 * 3600
}
