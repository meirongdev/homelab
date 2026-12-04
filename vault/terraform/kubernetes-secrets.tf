# Kubernetes secrets 引擎：按需给 homelab 的 ServiceAccount 签有时效的绑定 token（plan 2026-12-04 阶段 C）。
# 唯一的用途是 oracle 上 ArgoCD 纳管 homelab 的凭据：此前是 kube-system/argocd-manager 的旧式不过期
# token Secret，存在 KV 里、物化在公网集群上，oracle 失陷就等于 homelab cluster-admin 永久外泄。
#
# Vault 跑在 homelab 里，用自己 pod 的 SA token 调 TokenRequest（disable_local_ca_jwt 保持默认 false），
# 地址与 kubernetes-auth.tf 一致。Vault 的 SA 在 homelab 上只有一条权限：给 argocd-manager 这一个 SA 建 token，
# 那个 Role 是 bootstrap 资源，见 argocd/bootstrap/homelab-argocd-manager.yaml。
#
# 模式选「给现成 SA 签 token」（service_account_name），不选「每个租约新建 SA + 绑定」：后者要给 Vault
# 建 SA、建 ClusterRoleBinding、bind cluster-admin 的权限，Vault 被拿下就能造任意多个 cluster-admin 身份。
# 代价：`vault lease revoke` 吊销不了已签出的 token，泄漏处置改为删掉 SA 再重建（命令见 bootstrap 文件头）。
resource "vault_kubernetes_secret_backend" "homelab" {
  path            = "kubernetes-homelab"
  description     = "Short-lived ServiceAccount tokens for the homelab cluster (ArgoCD on oracle-k3s)"
  kubernetes_host = "https://10.43.0.1:443"
}

locals {
  # 24h，ESO 每 8h 领一次：能扛 16h 的 Vault 宕机。超了只是 ArgoCD 停止同步 homelab
  # （ArgoCDClusterUnreachable 会响），已经在跑的负载不受影响，所以比数据库凭据的 7 天短得多。
  argocd_homelab_token_ttl = 24 * 3600
}

resource "vault_kubernetes_secret_backend_role" "argocd_manager" {
  backend                       = vault_kubernetes_secret_backend.homelab.path
  name                          = "argocd-manager"
  allowed_kubernetes_namespaces = ["kube-system"]
  service_account_name          = "argocd-manager"
  token_default_ttl             = local.argocd_homelab_token_ttl
  token_max_ttl                 = local.argocd_homelab_token_ttl
}

resource "vault_policy" "argocd_homelab_cluster" {
  name   = "argocd-homelab-cluster"
  policy = <<-EOT
    path "${vault_kubernetes_secret_backend.homelab.path}/creds/${vault_kubernetes_secret_backend_role.argocd_manager.name}" {
      capabilities = ["update"]
    }
  EOT
}

# oracle 的 argocd/vault-argocd-homelab SA 经 jwt-oracle 登录（oracle-jwt-auth.tf）。
# token_ttl 多给 1h：「现成 SA」模式下吊销租约是空操作，本不受 2026-12-02 那个坑（登录 token 过期连带吊销
# 名下租约）影响，仍按「≥ 凭据 TTL」配，免得以后换成新建 SA 的模式时踩中。
resource "vault_jwt_auth_backend_role" "argocd_homelab_cluster" {
  backend         = vault_jwt_auth_backend.oracle.path
  role_name       = "argocd-homelab-cluster"
  role_type       = "jwt"
  user_claim      = "sub"
  bound_subject   = "system:serviceaccount:argocd:vault-argocd-homelab"
  bound_audiences = ["vault"]
  token_policies  = [vault_policy.argocd_homelab_cluster.name]
  token_ttl       = local.argocd_homelab_token_ttl + 3600
  token_max_ttl   = local.argocd_homelab_token_ttl + 3600
}
