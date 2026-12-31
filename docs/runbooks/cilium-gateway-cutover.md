# Cilium Gateway Cutover Runbook

> **触发条件**：重新部署或整体验证入口链路 `Cloudflare Tunnel → Cilium Gateway API → Services` 时：
> 集群重建后、Cilium / Gateway / HTTPRoute 大改后、隧道换配置后。
> **成功判定**：第 4 步（集群内）与第 5 步（公网）全部通过，ClusterMesh 双向 `retrieved=true`。
> **回滚**：见文末「回滚」（Git / Cloudflare 路由 / Cilium 三层）。
> **范围**：homelab + oracle-k3s。日常健康观测见 [cloudflare-tunnel-observability.md](../reference/cloudflare-tunnel-observability.md)，
> 链路事实见 [networking-ingress.md](../reference/networking-ingress.md)。
> Last updated: 2026-12-31

## 先记住四件事

1. **Gateway、HTTPRoute、cloudflared 都是 GitOps**：homelab 在 `k8s/helm/manifests/{gateway,cloudflare}/`，oracle 在 `cloud/oracle/manifests/`；
   改完 `git push`，ArgoCD 自动同步。Application 对象本身由 `root` App 托管，改它也是 `git push`。`cd cloud/oracle && just deploy-manifests`
   只在重建 oracle、ArgoCD 还没起来时用。
2. **Cilium 是 manual-helm**：改 values 后要手动 `just deploy-cilium`，提交 ≠ 部署。
3. ☠️ **升 Cilium 要成对跑 `just deploy-gateway-api-crds`**：缺 CRD 时旧路由照常 200、新路由静默 503。
4. ☠️ **任一侧 `deploy-cilium` 之后都要重连 ClusterMesh**：它带 `--reset-values`，会冲掉跨集群 CA 信任，mesh 静默断开，homelab 应用随即连不上
   oracle 上的 LiteLLM。

## 0. 部署前

```bash
git status                                       # 确认要部署的 revision，记下上一个已知正常的提交
for c in k3s-homelab oracle-k3s; do
  kubectl --context $c get nodes
  kubectl --context $c get gateway,httproute -A
  kubectl --context $c -n cloudflare get pods
done
# 每个对外域名的状态码存成基线：Gateway 的 canary 只证明路由状态，不证明转发
for h in argocd grafana vault book home rss status auth llm; do
  printf '%s %s\n' "$h" "$(curl -s -o /dev/null -w '%{http_code}' https://$h.meirong.dev/)"
done | tee /tmp/ingress-baseline.txt
```

Vault / ESO 已就绪：`cloudflare-tunnel-token` 与各应用的 Secret 都要先在。

## 1. 部署 Cilium

升版本前先读 [k8s/cilium/README.md](../../k8s/cilium/README.md) 的「Before you bump」。一个集群做完并验过，再做另一个：

```bash
cd k8s/helm && just deploy-gateway-api-crds && just deploy-cilium && just cilium-status       # homelab
cd cloud/oracle && just deploy-gateway-api-crds && just deploy-cilium && just cilium-status   # oracle-k3s
```

每做完一侧就在 `k8s/helm` 下重连一次。ClusterMesh 的 apiserver 与 NodePort 32379 已写进两份 values，不需要 `cilium clustermesh enable`：

```bash
cd k8s/helm && just connect-clustermesh 100.94.186.7:32379 100.107.166.37:32379
for c in k3s-homelab oracle-k3s; do
  kubectl --context $c -n kube-system exec ds/cilium -c cilium-agent -- cilium-dbg status --all-clusters | grep -A3 'remote clusters'
done                                             # 两侧都要 1/1 ready 且 retrieved=true
```

## 2. Gateway 与隧道清单

日常：改清单 → `git push` → 等同步（急的话 `cd k8s/helm && just argocd-sync`，再看 `just argocd-status`）。重建 oracle 时先
`cd cloud/oracle && just deploy-manifests`，顺序见 [oracle-k3s-rebuild.md](oracle-k3s-rebuild.md)。

## 3. Cloudflare 隧道配置

两条隧道各有一条 zone 级通配路由，指向本集群的网关 Service。目标地址是 `variables.tf` 里 `gateway_service` 的默认值，不在 tfvars 里：

| 集群 | 目录 | `gateway_service` |
|---|---|---|
| homelab | `cloudflare/terraform` | `http://cilium-gateway-homelab-gateway.kube-system.svc:80` |
| oracle-k3s | `cloud/oracle/cloudflare` | `http://cilium-gateway-oracle-gateway.kube-system.svc:80` |

没改这两处就不用动。改了则在对应目录 `just plan`，看清差异再 `just apply`。

## 4. 集群内验证

```bash
for c in k3s-homelab oracle-k3s; do
  kubectl --context $c -n kube-system get svc | grep cilium-gateway
  # 每条 HTTPRoute 都要有 .status，且 Accepted / ResolvedRefs 都是 True；没有 .status = 控制器没在工作（多半是 CRD 版本）
  kubectl --context $c get httproute -A -o json | jq -r '.items[]
    | [.metadata.namespace, .metadata.name, ([.status.parents[]?.conditions[]? | "\(.type)=\(.status)"] | join(","))] | @tsv'
done
```

⚠️ `oracle-gateway` 的 Service 是没有地址的 LoadBalancer，所以它自己的 `Programmed` 恒为 `False`（`AddressNotAssigned`），不是故障；
看 `Accepted` 与各条 HTTPRoute 的状态。

绕过隧道，从集群内直接打网关：

```bash
kubectl --context k3s-homelab run test-curl --image=curlimages/curl --rm -it --restart=Never -- \
  curl -sS -D - -o /dev/null -H 'Host: grafana.meirong.dev' http://cilium-gateway-homelab-gateway.kube-system.svc/
kubectl --context oracle-k3s run test-curl --image=curlimages/curl --rm -it --restart=Never -- \
  curl -sS -D - -o /dev/null -H 'Host: home.meirong.dev' http://cilium-gateway-oracle-gateway.kube-system.svc/
```

## 5. 公网验证

```bash
for h in argocd grafana vault book home rss status auth llm; do
  printf '%s %s\n' "$h" "$(curl -s -o /dev/null -w '%{http_code}' https://$h.meirong.dev/)"
done | diff /tmp/ingress-baseline.txt - && echo same
kubectl --context k3s-homelab -n cloudflare logs deploy/cloudflared --tail=100
kubectl --context oracle-k3s -n cloudflare logs deploy/cloudflared --tail=100
```

要到达应用或应用自己的登录页（302 / 307 都正常）。集群内通、公网 530：隧道没连上，看 cloudflared 日志；集群内就 503：回到第 4 步查 CRD。
升级后等几分钟再测一遍，然后才轮到下一个集群。

## 回滚

1. **清单**：`git revert <提交> && git push`，ArgoCD 会同步回去。⚠️ 别对着 homelab context `kubectl apply -f argocd/applications/`：
   homelab 上没有 ArgoCD。急需立即生效时用 `cd k8s/helm && just argocd-sync`。
2. **Cloudflare 路由**：把 `gateway_service` 改回去，在第 3 步对应目录 `just plan && just apply`。
3. **Cilium**：把 `versions.just` 的 `cilium_version` / `gateway_api_version` 与对应 values 一起改回，重跑第 1 步，包括重连 ClusterMesh。
4. 按第 4、5 步复验。

做完后若链路事实有变化，同步更新 [networking-ingress.md](../reference/networking-ingress.md)、
[cloudflare-tunnel-observability.md](../reference/cloudflare-tunnel-observability.md) 与 [tailscale-network.md](../reference/tailscale-network.md)。
