# k8s/ — homelab 集群局部 Agent 上下文

> 适用于修改 `k8s/`、`argocd/` 及 homelab 应用层清单/values。全局红线见 [../AGENTS.md](../AGENTS.md)。

## 1. 目录与命令陷阱

- 一棵集群一棵 values 树：本目录 `k8s/helm/values/` 只放 homelab 的 values（oracle 的在 `cloud/oracle/values/`），CI 的 H2 校验路径与 `destination` 同集群。
- `k8s/helm/manifests/` 是**一目录 ↔ 一 ArgoCD App**（归属地图见 [helm/manifests/README.md](helm/manifests/README.md)），不要在根部放散文件。
- 带坑命令（`just --list` 看全部；从仓库根跑加 `just helm` / `just ansible`）：

| 命令 | 陷阱 |
|---|---|
| `just helm deploy-argocd-apps` | ☠️ `destination` 未重写时会把 homelab 全套装到 oracle；仅首次建集群用 |
| `just helm deploy-argocd` | ⚠️ 控制面装在 `oracle-k3s`；不含 Application 注册 |
| `just helm deploy-gateway-api-crds` | ⚠️ 升 Cilium 必跑；验收判据是新建 HTTPRoute 拿到 `.status` |
| `just helm deploy-cilium` | ☠️ 跑完必须 `just helm connect-clustermesh <homelab-ts>:32379 <oracle-ts>:32379` |

## 2. 清单安全（CI 强制，跑 `just check` 验收）

- ☠️ **删文件前先 `grep '^kind:' <file>`**：内嵌 `Namespace` 被 prune 会级联删光同 ns 数据。
- `check-manifests.py` 强制 **H1** Namespace/CRD 独占文件 · **H2** App 与 destination 同集群 · **H3** ReferenceGrant 用 `v1beta1`（同 ns 不需写）· **H4** PVC 进备份白名单 · **H5** Namespace 显式 PSA · **H6** ESO SA 同文件配 `eso-token-<sa>` Role。
- `check-embedded-scripts.py` 强制 **E1**：改 ConfigMap 内嵌 `.py` 后，在 `k8s/helm/` 跑 `just gen-embedded-scripts`。
- 静态查不出的坑见 [manifest-safety-checks.md](../docs/reference/manifest-safety-checks.md)，必要时跑 `just check-render`。

## 3. 新增服务与节点约束

- 完整流程走 [docs/runbooks/add-service.md](../docs/runbooks/add-service.md)（落点判据：[cluster-placement-for-new-services.md](../docs/decisions/cluster-placement-for-new-services.md)）；requests 按实测填（看 `free -m` / `rssBytes`），非核心挂 `priorityClassName: bulk`。
- 可写 PVC 一律 `local-path`；media ns 静态 NFS PV 中 5 个只读、仅 `media-music-rw` 对 worker 开放可写（[ADR](../docs/decisions/multimedia-repository-nfs-readonly.md)）；`storage-106` 宕机 = 少一个 worker 节点 + 媒体服务无数据。
- `k8s-worker-106` 与控制面 `k8s-node` 不在同一网段且多一条 ip rule，改它先读 `k8s/ansible/playbooks/setup-k3s-worker.yaml` 文件头；只有 node0 通告自己的 `/32`，`k8s-node`/worker 不通告任何路由。
- 节点重启/重建后必跑 `just ansible verify-node`（含 apiserver 认证/审计/静态加密）。
