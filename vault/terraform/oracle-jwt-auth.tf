# oracle-k3s 的 ServiceAccount 认证。Vault 在 homelab，`kubernetes/` 挂载只认 homelab 的 SA；
# oracle 的 SA token 在这里用 oracle 的签名公钥离线验签，所以 Vault 不需要能连到 oracle 的 API。
# 两边 k3s 的 issuer 是同一个默认值，能区分开靠的是签名。
# ⚠️ 重建 oracle 会换签名密钥：`just vault oracle-sa-pubkey` 重新导出，再 plan / apply。
#    忘了这一步，oracle 的 ESO 会全部登录失败，ClusterSecretStoreNotReady 告警。

locals {
  # 文件里可能不止一把（k3s 轮换期间），逐把拆开：Vault 的每个列表元素只认一个 PEM。
  oracle_sa_pubkeys = regexall(
    "-----BEGIN PUBLIC KEY-----[^-]+-----END PUBLIC KEY-----",
    file("${path.module}/keys/oracle-k3s-sa.pub.pem"),
  )
}

resource "vault_jwt_auth_backend" "oracle" {
  type                   = "jwt"
  path                   = "jwt-oracle"
  description            = "oracle-k3s ServiceAccount tokens, verified offline against the cluster signing key"
  jwt_validation_pubkeys = local.oracle_sa_pubkeys
  bound_issuer           = "https://kubernetes.default.svc.cluster.local"
}

# oracle 的 ESO：cloud/oracle/manifests/base/vault-store.yaml 用 audience `vault` 的 SA token 登录这里。
resource "vault_jwt_auth_backend_role" "oracle_eso" {
  backend         = vault_jwt_auth_backend.oracle.path
  role_name       = "eso"
  role_type       = "jwt"
  user_claim      = "sub"
  bound_subject   = "system:serviceaccount:external-secrets:external-secrets"
  bound_audiences = ["vault"]
  token_policies  = [vault_policy.eso_oracle.name]
  token_ttl       = 3600
  token_max_ttl   = 3600
}
