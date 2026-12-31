# k8s/helm/ — homelab 应用部署

> 本目录管 **homelab 集群**的应用层：Helm values、原生清单、以及部署配方。
> 集群装机在 [`../ansible/`](../ansible/)，CNI values 在 [`../cilium/`](../cilium/)，
> oracle-k3s 的对应物在 [`cloud/oracle/`](../../cloud/oracle/README.md)。
>
> 架构事实不在这里：服务清单看 [reference/services.md](../../docs/reference/services.md)，
> GitOps 形态看 [reference/argocd-app-patterns.md](../../docs/reference/argocd-app-patterns.md)，
> 存储与备份看 [reference/storage.md](../../docs/reference/storage.md)。

## 目录

```
k8s/helm/
├── values/     # **homelab 集群**的 Helm values，一应用一份 <app>.yaml；oracle 的在 ../../cloud/oracle/values/
├── manifests/  # 原生清单，**一个子目录 ↔ 一个 ArgoCD Application**（所有权地图见 manifests/README.md）
└── justfile    # 部署配方；共享版本变量从仓库根的 versions.just import
```

⚠️ **一棵集群一棵 values 树**：本目录只放 homelab 的 values，oracle 的一律在
`cloud/oracle/values/`，Application 只能引用自己那棵——CI 的
[H2 ②](../../docs/reference/manifest-safety-checks.md) 查 `$values` 路径 ↔ destination。

> 例外：ArgoCD 本体的 `values/argocd.yaml` + `values/argocd-oracle.yaml` 装在 oracle，但它是
> manual-helm、由本目录 justfile 的 `--values` 直接给出，不经 Application，所以 H2 查不到它。

## 部署方式

**日常一律 GitOps**：改 `values/` 或 `manifests/` → `git push` → ArgoCD 3 分钟内同步。
已纳管资源**不要** `kubectl apply` 覆盖，selfHeal 会拉回。

⚠️ **manual-helm 的例外**（改 values 必须手动 `helm upgrade`，**提交 ≠ 部署**）：
Cilium（`just deploy-cilium`）· Vault（`just deploy-vault`）· ESO（`just deploy-eso`）·
ArgoCD 本体（`just deploy-argocd`，装到 oracle-k3s）。
判断某个东西归谁管：看对象的 `argocd.argoproj.io/tracking-id` 注解，非空即 ArgoCD 管。别用
`get secret -l owner=helm`：从 manual-helm 采纳进 ArgoCD 的 release（如 kube-prometheus-stack）刻意留着
Helm 存档，会被误判成 manual-helm。命令见 [argocd-app-patterns.md](../../docs/reference/argocd-app-patterns.md)。

## 常用命令

完整清单 `just --list`（或在仓库根 `just helm --list`）。带坑的那几条：

| 命令 | 坑 |
|------|-----|
| `just deploy-argocd-apps` | ☠️ destination 未重写时会把 homelab 全套装到 oracle（AppProject 也会拦，见 [ADR](../../docs/decisions/argocd-project-per-cluster.md)）|
| `just deploy-gateway-api-crds` | ⚠️ 升 Cilium 必跑；验收判据是**新建路由能拿到 `.status`**，不是 curl 旧域名 |
| `just deploy-cilium` | ⚠️ `--reset-values` 会冲掉 ClusterMesh 的跨集群 CA 信任，跑完要重连 |
| `just vault-unseal` | 自动解封没生效时的兜底：Vault 一直 sealed，ESO 会全线停摆 |
| `just homelab-recover` | 节点重启 / 重建后的恢复编排（解封、ESO、CoreDNS 上游） |

## Vault / ESO

Vault（KV v2）存凭据，ESO 同步成 K8s Secret。给应用加密钥 = 在应用自己的 manifest 目录
（或共享的 `manifests/vault-eso/`）写一个 `ExternalSecret`，`secretStoreRef` 指
`vault-backend` ClusterSecretStore。写法照抄目录里现有的任意一份。

- 根 token 与 unseal key 在 `k8s/helm/vault-keys.json`（**gitignored，绝不提交**）。
- Vault pod 重启后先是 **sealed**，由 postStart 钩子用 `vault-auto-unseal` Secret 自动解封；判据是 `vault status` 的
  `Sealed false`，不是 pod Running。没解开再跑 `just vault-unseal`。☠️ 重建集群时这个 Secret 不在，`vault-0` 会停在
  `ContainerCreating`，先从 `vault-keys.json` 建出来（[homelab-rebuild.md](../../docs/runbooks/homelab-rebuild.md) Phase 5）。
- 备份与恢复见 [runbooks/backup-recovery.md](../../docs/runbooks/backup-recovery.md)。
- 密钥路径约定见 [reference/security.md](../../docs/reference/security.md)，凭据清单与轮换见 [reference/credentials.md](../../docs/reference/credentials.md)。

## 存储

可写 PVC 一律 `local-path`（k3s 内置，节点本地盘）；
例外是 `media` ns 的静态 NFS PV（106 的 ZFS：5 个只读 + 仅对 `k8s-worker-106` 开放可写的 `media-music-rw`）。
⚠️ 新增 PVC 必须进备份白名单，CI 的 H4 查这个。详见
[reference/storage.md](../../docs/reference/storage.md) 与
[decisions/multimedia-repository-nfs-readonly.md](../../docs/decisions/multimedia-repository-nfs-readonly.md)。
