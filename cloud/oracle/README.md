# Oracle K3s Cluster

> Last updated: 2026-12-29
>
> 本文只讲**这个目录里有什么、怎么跑**。架构事实不在这里：集群角色与对比见
> [docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md)，服务清单见
> [docs/reference/services.md](../../docs/reference/services.md)，网络与防火墙见
> [docs/reference/tailscale-network.md](../../docs/reference/tailscale-network.md)。

Oracle Cloud Free Tier 上的 K3s：承载节点 node0（Ampere A1，arm64；shape 见 ARCHITECTURE）加一台带污点的 edge agent
[`vps-1`](../vps-1/README.md)，CNI 是 Cilium。承载公网服务、ArgoCD 控制面、Loki/Tempo、ZITADEL 与 LiteLLM 网关。

## 目录

```
cloud/oracle/
├── ansible/        # 节点预配：K3s、Tailscale、firewalld（playbooks/ + inventory/）
├── cloudflare/     # 本集群的 Cloudflare Tunnel terraform（与 homelab 那份独立；DNS 记录不在这里，见下）
├── manifests/      # 业务目录各自是独立 App，其余地基与全部 Namespace 归 `oracle-k3s` 根 kustomize 树（对照表见 manifests/README.md）
│   ├── base/               # gateway、cloudflared、ClusterSecretStore、CoreDNS 扩展、PriorityClass、external-dns 的 ns 与密钥
│   ├── argocd/             # 控制面的 ns、ESO 凭据、路由（ArgoCD 本体是 manual-helm，见 k8s/helm/justfile）
│   ├── calibre-metadata/   # 独立 ArgoCD App（需要专门的 ignoreDifferences），不在整树里
│   ├── databases/          # CNPG 共享实例 apps-pg
│   ├── rbac/               # 人员 RBAC 与准入策略（含新节点注册名单）
│   ├── tetragon/ opencost/ reloader/   # 只有 ns（opencost 另有网络策略），工作负载由各自 Helm App 部署
│   ├── monitoring/         # 独立 kustomize App：OTel Collector、exporter、Loki 告警规则、Loki/Tempo 的 NodePort
│   ├── homepage/ rss-system/ uptime-kuma/ zitadel/ litellm/ egress-proxy/
│   ├── personal-services/  # 个人服务（独立目录源 App `oracle-personal-services`，名单见 services.md）
│   └── kustomization.yaml
├── terraform/      # OCI 基础设施（VCN、实例），入口 `just oracle-terraform`
├── values/         # **oracle 集群**全部 helm values：ArgoCD App 的 <app>.yaml + manual-helm 的
│                   # cilium.yaml、external-secrets.yaml。一棵集群一棵树（CI H2 ②）
└── justfile        # 节点 / CNI / bootstrap / 巡检。日常部署不走这里
```

## 部署方式（先读这段再动手）

**日常一律 GitOps**：改 `manifests/` → `git push` → ArgoCD 3 分钟内同步。不要 `kubectl apply`
覆盖已纳管资源，selfHeal 会拉回。两个例外：

- **manual-helm**：Cilium（`just deploy-cilium`）与 ESO（`just install-eso`），改 `values/` 后要手动跑；
  ArgoCD 本体在 `k8s/helm/justfile` 的 `deploy-argocd`。改 values 不等于部署。
- **bootstrap**：全新重建时 ArgoCD 还不存在，`just bootstrap` 会 apply 一次整树把入口链路拉起来，
  之后交给 ArgoCD。完整步骤与不入 git 的前置依赖见
  [docs/runbooks/oracle-k3s-rebuild.md](../../docs/runbooks/oracle-k3s-rebuild.md)。

## 常用命令

```bash
cd cloud/oracle
just verify-node        # 重启 / 改 shape 后：只读核全部不变量（条数动态，别写死）
just check-node-drift   # ansible --check：配置有没有漂移
just cilium-status
just clustermesh-status
just status             # pods / svc / externalsecret / httproute / gateway 一览
just psa-check          # 跑着 Pod 却没 PSA enforce 标签的 ns
just logs <deploy> [ns] # 默认 ns rss-system
```

## 加子域名

在对应的 `manifests/<app>/` 目录写一条 HTTPRoute（归根树的目录如 `base/` 需同步登记 `kustomization.yaml`，已拆出的目录源 App 如 `personal-services/`、`litellm/` 放进即生效），push 即可：
DNS 记录由 external-dns 自动创建，隧道是每个 zone 一条 `*.<zone>` 通配路由（zone 列表在
`cloudflare/zones.yaml`）。**不要改 `cloudflare/` 的 terraform**。机制见 [docs/reference/networking-ingress.md](../../docs/reference/networking-ingress.md)。

## 网络备忘（只放指针）

- firewalld / nftables 与 Tailscale 的共存、跨集群路由：
  [docs/reference/tailscale-network.md](../../docs/reference/tailscale-network.md)
- DNS：OCI 私有域交给 OCI 解析器、上游走 systemd-resolved 的 `DNS=`，
  见 `manifests/base/coredns-custom.yaml` 文件头与
  [docs/records/2026-08-01-oracle-k3s-dns-outage.md](../../docs/records/2026-08-01-oracle-k3s-dns-outage.md)
- cloudflared 钉 `--protocol http2`（本节点出向 UDP/QUIC 实测不通）：`manifests/base/cloudflare-tunnel.yaml`
- ClusterMesh 重建任一集群后要重连：
  `just connect-clustermesh <homelab-ts>:32379 <oracle-ts>:32379`，判据是 `cilium status` 的
  `remote configuration: retrieved=true`
