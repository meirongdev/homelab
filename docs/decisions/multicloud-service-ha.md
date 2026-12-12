# 跨集群（multicloud）高可用：同一服务默认只落一个集群，确需时按要防的故障选做法

> 日期: 2026-12-12
> 状态: ❌ 否决「同一服务默认两个集群都跑」：服务照旧只落一个集群；个别无状态服务确需时按本文选做法（重评条件见文末）
> 关联：[cluster-placement-for-new-services](cluster-placement-for-new-services.md)（落哪个集群）·
> [slo-availability-targets](slo-availability-targets.md)（99% 怎么来的）·
> [reference/networking-ingress.md](../reference/networking-ingress.md)（隧道与 external-dns）·
> [reference/tailscale-network.md](../reference/tailscale-network.md)（ClusterMesh）

## Context

2026-12-12 的问题：为了高可用，同一个服务能不能分散在 homelab 和 oracle-k3s 两个集群上？
（仓库别处叫「双集群 / 跨集群」，这里的 multicloud 指同一件事。）

部署两份不难，难在现有架构的每一层都按「一个服务只属于一个集群」设计。**光部署两份拿不到高可用**：

- **入口只进一个集群**：两条隧道都有 `*.<zone>` 通配路由，但一个主机名在 DNS 上只能 CNAME 到其中一条。
- **DNS 不会自己切**：两个 external-dns 的 `txtOwnerId` 不同、都是 `upsert-only`，共存的前提是两边主机名不重叠
  （`cloud/oracle/values/external-dns.yaml` 文件头）。同一主机名两边都写 HTTPRoute 时，先建记录的实例占住它，
  另一个不改别人名下的记录；占住的那边挂了，记录照旧指向它。（按 TXT registry 的所有权语义推断，未实测。）
- **同一条隧道在两边各跑一个 connector 也不行**：隧道的后端写死成本集群的 gateway Service（两个 terraform root
  的 `gateway_service`，两边名字不同）；而且边缘只看 connector 在不在线，不管后端死活。

不管选哪种做法，下面几条都在：

- **故障多是整机级的**：homelab 的 cloudflared 钉在 k8s-node，入口流量经那台的 Envoy 进来，绝大多数服务也在那台；
  oracle 只有一台。发热、断电、升级重启一来，入口和服务一起没
  （[SLO D1](slo-availability-targets.md#d1--目标值维持-99判据是单节点--无-ha--手工维护窗口)）。
- **ArgoCD 在 oracle**：oracle 挂了就没法靠 GitOps 往 homelab 部署任何东西
  （[argocd-control-plane-on-oracle](../runbooks/argocd-control-plane-on-oracle.md)）。
- **数据只有一份**：`local-path` 是单盘，SQLite 不能多写也不能上 NFS；两边的 `apps-pg` 都是单实例。
- **资源翻倍**：两份部署就是两份 requests。两边都不宽裕，oracle 尤甚，判据是现场 `kubectl describe node`。
- **发布故障两边一起出**：同一份 Git、同一个镜像，ArgoCD 几乎同时同步到两边，一个坏镜像会把两边一起打挂。
  双集群挡的是基础设施故障，挡不住发布故障。

## Options

| 做法 | 防得住 | 代价 / 坑 |
|---|---|---|
| A. 两边都部署，别的不动 | 什么都防不住 | DNS 钉在先建记录的一边，见上 |
| B. Cloudflare Load Balancing：每条隧道一个 pool（endpoint 是 `<隧道 UUID>.cfargotunnel.com`，Host 头写应用主机名）+ health monitor | 整个集群挂掉，自动切 | 付费附加项。两条隧道已有通配路由，隧道配置不用改，但 LB 资源要进 `cloudflare/terraform`，是「加子域名别动那个模块」的又一个例外；这个主机名改由 LB 管，两边的 external-dns 都不能再为它建记录。monitor 必须打到应用本身：官方示例那条 `http_status:200` 健康检查路由只证明隧道在线 |
| C. ClusterMesh global service：两边同名、同 ns、同端口的 Service，注解 `service.cilium.io/global: "true"` + `service.cilium.io/affinity: local`（本地有健康 backend 就不走对端） | 本地 pod 全挂（OOM、被驱逐）时经 mesh 转到对端 | 挡不住整机故障，入口跟着一起没。ClusterMesh 自己会卡死且不自愈，任一侧 `deploy-cilium` 后不重新 connect 就断（[tailscale-network.md](../reference/tailscale-network.md)），等于给高可用路径加了一个会静默失效的环节。经 Cilium Gateway 进来的流量认不认 affinity、会不会转给对端 backend，没查到官方说明，未实测 |
| D. 热备 + 手工切 DNS：另一边预先部署好，出事时把记录切到另一条隧道 | 整个集群挂掉，手动切，分钟级 | 必须事先部署（ArgoCD 在 oracle）。原集群恢复后，它的 external-dns 仍是记录的 owner，会把手改的记录改回去，可能早于服务就绪（推断，未实测）。公网探针只打得到 DNS 指向的那一边，热备坏了要切过去才知道 |

## Decision

1. **默认不做**：新服务照 [cluster-placement](cluster-placement-for-new-services.md) 只落一个集群。99% 的目标本来就是按
   「单节点、无 HA、手工维护窗口」推出来的，预算容得下维护和整机重启。
2. **个别无状态服务确需时，先 D 后 B**：D 不花钱，分钟级手工切换对 99% 够用；要自动切换才上 B。A 不算一种做法。
3. **C 只用于东西向**：一个集群里的消费方要访问另一个集群的服务时才用，先例是 `apps-pg-vault`
   （homelab 的 Vault → oracle 的 `apps-pg`）。不拿它当对外的高可用方案。
4. **有状态服务不做跨集群双活**：最多做到要手工提升的灾备（如 CNPG replica cluster），不是双活；
   而且应用数据只有集群内 `apps-pg` 一个家，往外挪要先立 ADR（CLAUDE.md）。

## Consequences

- 两个集群眼下最有用的互备方式不受影响：监控放在对面（oracle 的 Uptime Kuma 探 homelab、dead-man's switch），
  不跟被监控的一方一起挂（[dead-mans-switch.md](../reference/dead-mans-switch.md)）。
- 真给某个服务做 B 或 D 时，上线前要补的：
  - 镜像要有 `linux/arm64`，钉多架构 index digest。
  - 写两个 Application（[manifest-safety-checks.md](../reference/manifest-safety-checks.md) 的 H2：path 和 destination
    必须同集群），清单两棵树各一份，或共用 base、各加一个 overlay。
  - 升级分两次提交：先改一边，验完再改另一边，别让同一个坏镜像同时打到两边。
  - 热备那边要有自己的存活探测。
  - SLO / 告警查询要覆盖两个集群：oracle 侧指标名和标签不同，照抄 homelab 的写法得到空集
    （[迁移 runbook](../runbooks/stateful-service-cross-cluster-migration.md) §3）。
  - 切换与切回的步骤写成 runbook，两个方向都实测一遍；上面标「推断」的两处在这时验证。
  - 只有 B 要的：Cloudflare API token 加 Load Balancing 权限；让 external-dns 放手这个主机名。
- 「同一主机名两边都写 HTTPRoute」这个坑同时记在 [networking-ingress.md](../reference/networking-ingress.md) 的 DNS 一节。

## 重评触发条件

出现任一条回来重看：① 任一集群做到 gateway 层 HA（多节点承载入口、滚动升级不掉流量），也就是 SLO D1 的推翻条件；
② 出现有真实外部用户、接受不了分钟级手工切换的无状态服务；③ Cloudflare Load Balancing 在当前套餐下不再收费。
