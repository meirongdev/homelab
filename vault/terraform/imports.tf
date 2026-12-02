# 2026-12-02 建这个 root 时 Vault 里已经存在、当初手工配置的对象：一次性导入，plan 应为 0 change。
# import 块保留不删。对象已在 state 里时它是空操作；state 丢了需要重建时，它让 plan 直接认领现网
# 对象，而不是再建一份（再建会因为已存在而失败）。从 raft 快照恢复的 Vault 里这些对象都在，同样适用。
# ⚠️ 唯一的例外是从零 init 的全新 Vault（没有快照可恢复）：对象不存在，import 会报错。那时先删掉本文件再 apply。
#
# 刻意不导入：
#   - `secret/` KV 挂载：装着全部密钥，进了 Terraform 就多一条「一次误操作删掉全部密钥」的路径。
#   - `agent-registry/` 引擎与 `default` / `default-ceiling` policy：Vault 2.0 自带，不是我们配的。

import {
  to = vault_auth_backend.kubernetes
  id = "kubernetes"
}

import {
  to = vault_kubernetes_auth_backend_config.kubernetes
  id = "auth/kubernetes/config"
}

import {
  to = vault_kubernetes_auth_backend_role.eso
  id = "auth/kubernetes/role/eso-role"
}

import {
  to = vault_policy.eso
  id = "eso-policy"
}

import {
  to = vault_policy.backup
  id = "backup"
}
