# oracle-k3s 的 ESO：读自己的前缀，外加它实际读取的那几条 homelab 路径
# （2026-12-02 从现网全部 ExternalSecret 的 remoteRef 取全集；都是普通读取，没有 find / version / metadata）。
# oracle 侧新增一条读 homelab/* 的 ExternalSecret，就要在这里加一条，否则同步报 403。

path "secret/data/oracle-k3s/*" {
  capabilities = ["read"]
}
path "secret/metadata/oracle-k3s/*" {
  capabilities = ["read", "list"]
}

path "secret/data/homelab/argocd-homelab-cluster" {
  capabilities = ["read"]
}
path "secret/data/homelab/argocd-oidc" {
  capabilities = ["read"]
}
path "secret/data/homelab/external-dns" {
  capabilities = ["read"]
}
path "secret/data/homelab/open-notebook" {
  capabilities = ["read"]
}
# LiteLLM（2026-12-20 迁入 oracle）：master key 必须与老实例一致，所以读原路径而不是复制一份。
path "secret/data/homelab/litellm" {
  capabilities = ["read"]
}
path "secret/data/homelab/litellm-openrouter" {
  capabilities = ["read"]
}
path "secret/data/homelab/mlx-serve" {
  capabilities = ["read"]
}
path "secret/data/homelab/ltx-serve" {
  capabilities = ["read"]
}
path "secret/data/homelab/restic" {
  capabilities = ["read"]
}
path "secret/data/homelab/telegram" {
  capabilities = ["read"]
}
path "secret/data/homelab/zitadel" {
  capabilities = ["read"]
}
