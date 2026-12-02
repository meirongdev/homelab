terraform {
  required_providers {
    vault = {
      source  = "hashicorp/vault"
      version = "~> 5.13.0"
    }
  }

  # state 在 R2 桶 homelab-tfstate，key = 本 root 的仓库相对路径（2026-12-02 建）。
  # 凭据与端点经环境变量给，由 scripts/tf-r2.sh 从 Vault 现取：走 just，别敲裸 terraform。
  # → docs/reference/terraform-state.md
  backend "s3" {
    bucket       = "homelab-tfstate"
    key          = "vault/terraform/terraform.tfstate"
    region       = "auto"
    use_lockfile = true

    # R2 不是真 S3：这几个 AWS 专属的校验步骤必须关。
    skip_credentials_validation = true
    skip_region_validation      = true
    skip_requesting_account_id  = true
    skip_metadata_api_check     = true
    skip_s3_checksum            = true
    use_path_style              = true
  }
}

# 地址取 VAULT_ADDR（justfile 默认 https://vault.meirong.dev），token 取 VAULT_TOKEN 或 ~/.vault-token。
# 人员 OIDC 上线后应是 `vault login -method=oidc role=admin` 拿到的个人 token，不再是 root。
# provider 默认用这枚 token 派生一枚 20 分钟的子 token 干活，audit 里记的是子 token。
provider "vault" {}
