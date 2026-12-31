# k8s/helm/manifests/ — homelab 集群原生清单

> 布局规则：**一个子目录 ↔ 一个 ArgoCD Application（目录源或 kustomize）**。
> 把 yaml 放进目录源子目录即自动纳入同步（`monitoring/` 含子目录，App 带 `recurse: true`）；
> **不要在本目录根部放散文件**——没有任何 App 会认领它。
> 新增一组资源 = 建目录 + 在 `argocd/applications/` 加一个指向它的 Application（`root` App 自动接管）。
> 决策背景见 [manifests-directory-per-app.md](../../../docs/decisions/manifests-directory-per-app.md)。

## 所有权地图

| 目录 | ArgoCD App | 目标 ns | 内容 |
|---|---|---|---|
| `cloudflare/` | `cloudflare` | `cloudflare` | Cloudflare Tunnel（cloudflared） |
| `databases/` | `databases` | `databases` | homelab 共享 Postgres `apps-pg`（裸 Deployment，非 CNPG） |
| `external-dns/` | `external-dns` | `external-dns` | Cloudflare token 的 ExternalSecret（与 chart 多源组合） |
| `fluent-bit/` | `fluent-bit` | `monitoring` | Fluent Bit 的网络策略（与 chart 多源组合；chart 不带策略） |
| `garage/` | `garage` | `garage` | Garage S3 单实例 + PVC + Vault 口令 ExternalSecret（[runbook](../../../docs/runbooks/garage-s3.md)） |
| `gateway/` | `gateway` | `kube-system` | `gateway.yaml` + 每条对外路由一个 `route-<service>.yaml`（新子域名 = 新建 HTTPRoute） |
| `jobs-sg/` | `jobs-sg` | `jobs-sg` | SG 岗位周报应用与 3 个 CronJob（⚠️ kustomize 钉 digest） |
| `kube-bench/` | `kube-bench` | `kube-bench` | CIS 周巡检 CronJob |
| `kyverno-policies/` | `kyverno-policies` | `kyverno` | Kyverno ValidatingPolicy（CEL） |
| `litellm/` | `litellm` | `litellm` | 只剩 Namespace 与指向 oracle 网关的 ClusterMesh 全局影子 Service；网关本体在 `cloud/oracle/manifests/litellm/`（[litellm-gateway.md](../../../docs/reference/litellm-gateway.md)） |
| `media/` | `media` | `media` | Jellyfin / Navidrome / Podcast / `music-bot` 与 106 静态 NFS PV（⚠️ kustomize） |
| `monitoring/` | `monitoring-dashboards` | `monitoring` | `dashboards/`、`alerts/`、`slos.yaml`、`krr.yaml`、`monitoring-external.yaml` 等 |
| `namespace-guardrails/` | `namespace-guardrails` | 跨 ns | 轻量应用 ns 的 LimitRange 护栏 |
| `personal-services/` | `personal-services` | `personal-services` | Open Notebook、Nakama、Godot Web、exam-website、OpenMAIC、SearXNG、xiaogpt 等（完整名单见 [services.md](../../../docs/reference/services.md)） |
| `rbac/` | `rbac` | 跨 ns | 人员/agent RBAC 与 VAP 准入护栏 |
| `reloader/` | `reloader` | `reloader` | Reloader namespace（chart 本体由 `reloader` App 部署） |
| `vault-eso/` | `vault-eso` | `external-secrets` | ClusterSecretStore 与共享 ExternalSecret |

## 备注

- App 定义在 `argocd/applications/<app>.yaml`；`monitoring/` 对应历史 App 名 `monitoring-dashboards`。
- homelab Helm 应用的 values 在 `../values/<app>.yaml`；oracle 应用的在 `../../../cloud/oracle/values/<app>.yaml`（CI H2 强制一棵集群一棵树）。
- oracle-k3s 集群的清单在 [cloud/oracle/manifests/](../../../cloud/oracle/manifests/README.md)（业务目录各自是独立 App，地基目录与全部 Namespace 走根 `kustomization.yaml`，归属见那边的表）。
