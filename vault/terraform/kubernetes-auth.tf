# homelab 集群的 ServiceAccount 认证。Vault 自己就跑在 homelab，用本 pod 的 SA token 和 CA 做
# TokenReview（disable_local_ca_jwt 保持默认 false），所以这里不配 reviewer JWT，也不配 CA。
# 它只认 homelab 的 SA：oracle 的 SA 由单独的 jwt 挂载认（plan 阶段 2）。
resource "vault_auth_backend" "kubernetes" {
  type = "kubernetes"
  path = "kubernetes"
}

resource "vault_kubernetes_auth_backend_config" "kubernetes" {
  backend         = vault_auth_backend.kubernetes.path
  kubernetes_host = "https://10.43.0.1:443"
  # 已弃用的字段，但现网值是 true；不写的话 plan 会想把它改回默认值。
  disable_iss_validation = true
}

# homelab 的 ESO。2026-12-02 时还没有任何 SecretStore 用它：ClusterSecretStore 仍在用 root token。
# plan 阶段 2 把 k8s/helm/manifests/vault-eso/vault-eso-config.yaml 切到这个 role。
resource "vault_kubernetes_auth_backend_role" "eso" {
  backend                          = vault_auth_backend.kubernetes.path
  role_name                        = "eso-role"
  bound_service_account_names      = ["external-secrets"]
  bound_service_account_namespaces = ["external-secrets"]
  token_policies                   = [vault_policy.eso.name]
  token_ttl                        = 3600
}

# homelab 夜备拍 raft 快照（plan 2026-12-04 阶段 B）：CronJob 用自己的 SA 每晚现登录，token 15 分钟。
# 取代 secret/homelab/restic 里那枚 period 720h、每晚 renew-self 的 orphan token（永不过期，吊销 root 也带不走它）。
# audience `vault`：Pod 挂的 projected token 只对 Vault 有效，拿去打 apiserver 不认。
# 不领租约，所以没有「登录 token TTL ≥ 凭据 TTL」那条约束；快照是脚本第 1 步，15 分钟足够。
resource "vault_kubernetes_auth_backend_role" "backup_snapshot" {
  backend                          = vault_auth_backend.kubernetes.path
  role_name                        = "backup-snapshot"
  bound_service_account_names      = ["restic-backup"]
  bound_service_account_namespaces = ["backup"]
  audience                         = "vault"
  token_policies                   = [vault_policy.backup.name]
  token_ttl                        = 900
  token_max_ttl                    = 900
}
