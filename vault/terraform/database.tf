# 应用数据库的动态凭据（ESO 的 VaultDynamicSecret 生成器来领）。决策与机制：
# docs/decisions/vault-dynamic-db-credentials.md；执行顺序：docs/plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md。
#
# 每次领取都会新建一个带 VALID UNTIL 的 PG 用户，它属于该租户的「属主组」，登录即 SET ROLE 成属主，
# 所以建出来的对象仍归属主，换用户不影响权限，到期 DROP ROLE 也不会被属主依赖卡住。
# ESO 不续租也不吊销（每次刷新领新的），旧用户等 TTL 到期由 Vault 删除。

# 删掉这个挂载 = 吊销全部租约 = 所有用动态凭据的应用同时断库。
resource "vault_mount" "database" {
  path        = "database"
  type        = "database"
  description = "Dynamic PostgreSQL credentials for apps-pg"

  lifecycle {
    prevent_destroy = true
  }
}

# `vault` 角色的一次性 bootstrap 口令。只在首次建连接时用：apply 之后立刻
# `vault write -f database/rotate-root/homelab-apps-pg`，此后只有 Vault 知道真口令。
# ephemeral + write-only：不进 state，也不进 vault.plan。没设时为 null，只要不动下面的
# password_wo_version，后续 apply 就不会碰口令（重建库时才需要：设新口令 + 版本号加 1）。
variable "homelab_pg_vault_bootstrap_password" {
  description = "One-shot bootstrap password of the `vault` role in homelab apps-pg (rotated away right after)."
  type        = string
  default     = null
  sensitive   = true
  ephemeral   = true
}

locals {
  db_cred_ttl = 7 * 24 * 3600 # ESO 每 48h 换一次，最坏情况能扛 5 天的 Vault 宕机
  # ESO 拿来领凭据的登录 token 的寿命。☠️ 必须比 db_cred_ttl 长：租约挂在领它的 token 上，
  # token 过期时 Vault 会连带吊销它名下的全部租约（不管租约自己还剩多久）。多给 1 天余量。
  db_login_token_ttl = 8 * 24 * 3600

  # homelab apps-pg：Vault role → PG 里的属主组。属主组都要先 GRANT <属主> TO vault
  # WITH ADMIN TRUE, INHERIT FALSE, SET FALSE（apps-pg.yaml 的 initdb 里有同样的 SQL）。
  homelab_pg_roles = {
    "blogstats"      = "blogstats"
    "blogstats-ro"   = "blogstats_ro"
    "multica"        = "multica"
    "nakama"         = "nakama"
    "exam"           = "exam"          # exam-website（2026-12-07），从一开始就只有动态凭据，属主组 NOLOGIN
    "openmaic"       = "openmaic"      # OpenMAIC（2026-12-13），同 exam：只有动态凭据，属主组 NOLOGIN
    "backup-homelab" = "backup_reader" # NOLOGIN，pg_read_all_data + 各租户库 CONNECT
  }

  # 谁能领哪个 role。key 同时是 k8s 认证 role 名（db-<key>）与 policy 名（db-<key>）；
  # ServiceAccount 一律叫 vault-db-<key>，建在消费方自己的 namespace 里。
  homelab_db_consumers = {
    "blogstats-rollup" = { namespace = "monitoring", db_role = "blogstats" }
    "grafana"          = { namespace = "monitoring", db_role = "blogstats-ro" }
    "multica"          = { namespace = "personal-services", db_role = "multica" }
    "nakama"           = { namespace = "personal-services", db_role = "nakama" }
    "exam"             = { namespace = "personal-services", db_role = "exam" }
    "openmaic"         = { namespace = "personal-services", db_role = "openmaic" }
    "backup"           = { namespace = "backup", db_role = "backup-homelab" }
  }
}

resource "vault_database_secret_backend_connection" "homelab_apps_pg" {
  backend           = vault_mount.database.path
  name              = "homelab-apps-pg"
  plugin_name       = "postgresql-database-plugin"
  allowed_roles     = keys(local.homelab_pg_roles)
  verify_connection = true

  postgresql {
    connection_url      = "postgresql://{{username}}:{{password}}@apps-pg.databases.svc.cluster.local:5432/postgres?sslmode=disable"
    username            = "vault"
    password_wo         = var.homelab_pg_vault_bootstrap_password
    password_wo_version = 1
    # 口令先在 Vault 侧算成 SCRAM 再发给 PG：CREATE ROLE 语句里不出现明文。
    password_authentication = "scram-sha-256"
    max_open_connections    = 2
    # 例：v-blogstats-Ab3dE9xQ-1764662400。pg_stat_activity 里一眼看出是哪个 role 领的。
    username_template = "{{ printf \"v-%s-%s-%s\" (.RoleName | truncate 20) (random 8) (unix_time) | truncate 63 }}"
  }
}

resource "vault_database_secret_backend_role" "homelab" {
  for_each = local.homelab_pg_roles

  backend     = vault_mount.database.path
  name        = each.key
  db_name     = vault_database_secret_backend_connection.homelab_apps_pg.name
  default_ttl = local.db_cred_ttl
  max_ttl     = local.db_cred_ttl

  creation_statements = [
    "CREATE ROLE \"{{name}}\" WITH LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}' IN ROLE \"${each.value}\";",
    "ALTER ROLE \"{{name}}\" SET role = '${each.value}';",
  ]
  # 先断开会话：只 DROP ROLE 的话，已建立的连接（已 SET ROLE 成属主）还能继续用。
  revocation_statements = [
    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = '{{name}}';",
    "DROP ROLE IF EXISTS \"{{name}}\";",
  ]
}

# 每个消费方：自己 namespace 里的 SA → 只能读自己那一条 database/creds/<role>。
resource "vault_policy" "db" {
  for_each = local.homelab_db_consumers

  name   = "db-${each.key}"
  policy = <<-EOT
    path "database/creds/${each.value.db_role}" {
      capabilities = ["read"]
    }
  EOT
}

resource "vault_kubernetes_auth_backend_role" "db" {
  for_each = local.homelab_db_consumers

  backend                          = vault_auth_backend.kubernetes.path
  role_name                        = "db-${each.key}"
  bound_service_account_names      = ["vault-db-${each.key}"]
  bound_service_account_namespaces = [each.value.namespace]
  token_policies                   = [vault_policy.db[each.key].name]
  # ☠️ 必须 ≥ 凭据 TTL：Vault 的租约挂在「领它的那个 token」上，token 过期 = 名下租约全部吊销。
  #    2026-12-02 首版写的 600s，结果每个凭据领到 10 分钟就被吊销、会话被断，所有消费方一起掉线。
  token_ttl     = local.db_login_token_ttl
  token_max_ttl = local.db_login_token_ttl
}

# ── oracle-k3s 的 apps-pg（CNPG）────────────────────────────────────────────
# 跨集群：连的是 ClusterMesh global service apps-pg-vault（homelab 侧那一半在
# k8s/helm/manifests/databases/apps-pg-vault-remote-service.yaml）。消费方用 oracle 的 SA 经
# jwt-oracle 挂载登录（oracle-jwt-auth.tf）。PG 侧的 vault / backup_reader 是 2026-12-02 手工建的，
# ⚠️ 别把 vault 放进 CNPG 的 spec.managed.roles 并配 passwordSecret，否则 rotate-root 改的口令会被改回去。

variable "oracle_pg_vault_bootstrap_password" {
  description = "One-shot bootstrap password of the `vault` role in oracle apps-pg (rotated away right after)."
  type        = string
  default     = null
  sensitive   = true
  ephemeral   = true
}

locals {
  oracle_pg_roles = {
    "miniflux" = "miniflux"
    # ☠️ 这里的 key 是 **Vault database 挂载里的角色名（database/roles/<key>）**，homelab 与 oracle 共用同一个挂载：
    #    与 homelab 侧同名会静默覆盖对方的角色（2026-12-20 实测：oracle 的 `litellm` 把 homelab 同名角色的 db_name 改成了 oracle 的库）。
    #    homelab 自己的 `litellm` 角色已于 2026-12-20 退役；`-oracle` 后缀照旧保留，改名要连带改 oracle 侧的 VaultDynamicSecret 与策略。
    #    所以与 homelab 重名的租户必须加 -oracle 后缀（同 backup-oracle / backup-homelab）；值才是 PG 里的属主组名。
    "litellm-oracle" = "litellm"       # 2026-12-20 从 homelab 迁入；属主组由 databases/litellm-tenant.yaml 声明
    "backup-oracle"  = "backup_reader" # NOLOGIN，pg_read_all_data + miniflux / litellm 库 CONNECT
  }

  # key = jwt-oracle 下的 role 名（db-<key>）；policy 名加 oracle 前缀，避免与 homelab 的同名消费方撞名。
  oracle_db_consumers = {
    "miniflux" = { namespace = "rss-system", db_role = "miniflux" }
    "litellm"  = { namespace = "litellm", db_role = "litellm-oracle" }
    "backup"   = { namespace = "backup", db_role = "backup-oracle" }
  }
}

resource "vault_database_secret_backend_connection" "oracle_apps_pg" {
  backend           = vault_mount.database.path
  name              = "oracle-apps-pg"
  plugin_name       = "postgresql-database-plugin"
  allowed_roles     = keys(local.oracle_pg_roles)
  verify_connection = true

  postgresql {
    connection_url          = "postgresql://{{username}}:{{password}}@apps-pg-vault.databases.svc.cluster.local:5432/postgres?sslmode=disable"
    username                = "vault"
    password_wo             = var.oracle_pg_vault_bootstrap_password
    password_wo_version     = 1
    password_authentication = "scram-sha-256"
    max_open_connections    = 2
    username_template       = "{{ printf \"v-%s-%s-%s\" (.RoleName | truncate 20) (random 8) (unix_time) | truncate 63 }}"
  }
}

resource "vault_database_secret_backend_role" "oracle" {
  for_each = local.oracle_pg_roles

  backend     = vault_mount.database.path
  name        = each.key
  db_name     = vault_database_secret_backend_connection.oracle_apps_pg.name
  default_ttl = local.db_cred_ttl
  max_ttl     = local.db_cred_ttl

  creation_statements = [
    "CREATE ROLE \"{{name}}\" WITH LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}' IN ROLE \"${each.value}\";",
    "ALTER ROLE \"{{name}}\" SET role = '${each.value}';",
  ]
  revocation_statements = [
    "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE usename = '{{name}}';",
    "DROP ROLE IF EXISTS \"{{name}}\";",
  ]
}

resource "vault_policy" "db_oracle" {
  for_each = local.oracle_db_consumers

  name   = "db-oracle-${each.key}"
  policy = <<-EOT
    path "database/creds/${each.value.db_role}" {
      capabilities = ["read"]
    }
  EOT
}

resource "vault_jwt_auth_backend_role" "db_oracle" {
  for_each = local.oracle_db_consumers

  backend         = vault_jwt_auth_backend.oracle.path
  role_name       = "db-${each.key}"
  role_type       = "jwt"
  user_claim      = "sub"
  bound_subject   = "system:serviceaccount:${each.value.namespace}:vault-db-${each.key}"
  bound_audiences = ["vault"]
  token_policies  = [vault_policy.db_oracle[each.key].name]
  # ☠️ 同上：必须 ≥ 凭据 TTL，否则 token 一过期，它领的凭据就被吊销。
  token_ttl     = local.db_login_token_ttl
  token_max_ttl = local.db_login_token_ttl
}
