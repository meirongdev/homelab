# Networking & Ingress — 入口链路与 DNS 自动化

> Last updated: 2026-12-31
> Status: 生效事实
>
> 南北向入口（Cloudflare → Cilium Gateway）与 DNS 自动化（external-dns）。
> **跨集群**网络（Tailscale underlay + ClusterMesh）在 [tailscale-network.md](tailscale-network.md)；
> 隧道能观测到什么见 [cloudflare-tunnel-observability.md](cloudflare-tunnel-observability.md)。

## 外部流量链

```
Internet → Cloudflare DNS → Cloudflare Tunnel(cloudflared) → Cilium Gateway API → Service
```

应用流量零公网入站（cloudflared 主动出站连边缘），但 oracle 节点本身有几条公网入站规则，清单与依据见
[security.md §2](security.md)（WAF/限流也在那里）。

- **cloudflared**：`cloudflare` ns 的 pod，转发到 `cilium-gateway-<gateway-name>.kube-system.svc:80`。
  两侧都钉 `--protocol http2`；⚠️ oracle-k3s 侧必须保留（该节点出向 UDP/QUIC 实测不通）。
- Cilium Gateway API 是集群内唯一 HTTP 入口（不用 K8s `Ingress`）。

## 隧道的来历：控制台建，仓库只管周边

两个集群各一条隧道，都是在 Zero Trust 控制台手工建的远程管理隧道。Terraform 从来没有
`cloudflare_zero_trust_tunnel_cloudflared` 资源，只经 `var.tunnel_id`（gitignored 的 `terraform.tfvars`）引用它。

| 部件 | 在哪 | 谁落地 |
|---|---|---|
| 隧道对象与 tunnel token | Cloudflare 控制台 | 人，一次性 |
| token | Vault `secret/homelab/cloudflare` / `secret/oracle-k3s/cloudflare` 的 `token` 字段 → ESO → Secret `cloudflare-tunnel-token` | 人写 Vault，ESO 同步 |
| 连接器 `cloudflared` | [`k8s/helm/manifests/cloudflare/cloudflare-tunnel.yaml`](../../k8s/helm/manifests/cloudflare/cloudflare-tunnel.yaml)（`cloudflare` App）· [`cloud/oracle/manifests/base/cloudflare-tunnel.yaml`](../../cloud/oracle/manifests/base/cloudflare-tunnel.yaml)（`oracle-k3s` App） | ArgoCD |
| 路由：每个 zone 一条 `*.<zone>` → Gateway，兜底 404 | 两个 root 的 `main.tf` 里的 `cloudflare_zero_trust_tunnel_cloudflared_config` | `just apply` |
| DNS 指向 | Gateway 上的 `external-dns.alpha.kubernetes.io/target` 注解（`<tunnel_id>.cfargotunnel.com`），external-dns 照它建 CNAME | ArgoCD |

- **cloudflared 只要 tunnel token 这一样凭据**。路由由边缘下发，它不调 Cloudflare API（Zone 级 API token
  只给 Terraform 和 external-dns 用）；远程管理隧道也不需要 `cert.pem`、`credentials.json`。token 里有账号 ID、
  隧道 ID 和隧道密钥，拿到它就能以这条隧道的身份接入，所以它只走环境变量 `TUNNEL_TOKEN`，不进 argv。
- ⚠️ cloudflared 只在启动时读一次 token，这个 Secret 也没打 Reloader 标签。换 token 后要手动
  `kubectl --context <ctx> -n cloudflare rollout restart deploy/cloudflared`。Vault 里没有这个值时 ExternalSecret
  同步失败、Secret 不存在，pod 卡在 `CreateContainerConfigError`（`secretKeyRef` 不是 optional）。
- **换一条新隧道要改四处**：控制台建隧道 → token 写进 Vault（值走 stdin，见 [credentials.md](credentials.md)）→
  对应 root 的 `terraform.tfvars` 改 `tunnel_id` 后 `just apply` → 改 Gateway 注解里的 CNAME 目标
  （[homelab](../../k8s/helm/manifests/gateway/gateway.yaml)、[oracle](../../cloud/oracle/manifests/base/gateway.yaml)）。
  漏了最后一步，external-dns 建出来的 CNAME 仍指着旧隧道。

## Cilium（CNI + Gateway 控制器）

- 双集群 Cilium（eBPF + VXLAN），manual-helm，**不走 ArgoCD**：homelab `cd k8s/helm && just deploy-cilium`
  （values `k8s/cilium/values.yaml` + 同目录 README），oracle `cd cloud/oracle && just deploy-cilium`
  （values `cloud/oracle/values/cilium.yaml`）。版本 pin 在根 `versions.just` 的 `cilium_version`。
  homelab 配方会恢复 live `cilium-ca`；fresh install 会自签 CA，装完要重跑 `just connect-clustermesh …`。
  ⚠️ connect 要等**两侧** deploy 都结束：它会对两边各做一次 helm upgrade，另一侧还在 `--wait` 时报
  `another operation (install/upgrade/rollback) is in progress`。拿不准先看
  `helm --kube-context oracle-k3s -n kube-system status cilium -o json | jq -r .info.status` 是 `deployed`；失败了等锁释放重跑即可。
  connect 会再滚一次 oracle 的 agent，跑完核 `1/1 remote clusters ready` 与 `PolicyAuditMode` 没变。
- ☠️ **Gateway API CRD 与 Cilium 版本是一对**（`versions.just` 的 `gateway_api_version`，CI V3 查兼容表）。
  CRD 不齐时 Gateway API 控制器整个不初始化：旧路由照常 200，新路由静默 503。升 Cilium 必跑
  `just deploy-gateway-api-crds`（两个 justfile 各一份）。验收只认新建的 HTTPRoute 能拿到 `.status`；
  operator 日志里的 `Required GatewayAPI resources are not found` 是故障信号。
  [../records/2026-08-11-gateway-api-crd-stall.md](../records/2026-08-11-gateway-api-crd-stall.md)。
- ⚠️ **`gatewayAPI.enableAppProtocol: true` 是两集群硬前提**：没有它，ZITADEL console 的 v1 gRPC
  过网关 404（Envoy 要尊重 Service `appProtocol` 才给 `zitadel:8080` 用 h2c）。
  [../records/2026-06-07-zitadel-console-grpc-404.md](../records/2026-06-07-zitadel-console-grpc-404.md)。

## Gateway API 布局与 HTTPRoute 约定

- **homelab**：`k8s/helm/manifests/gateway/`（ArgoCD `gateway` App），`gateway.yaml` = GatewayClass +
  Gateway；**新子域名 = 新建一个 `route-<service>.yaml`**（`jobs-sg`、`media` 的路由写在服务清单里，
  是存量例外）。parentRef `homelab-gateway`/`kube-system`/**80**（不是 8000）。
- **oracle-k3s**：新服务的 HTTPRoute 与服务写在同一个目录，多数就在同一个文件
  （`cloud/oracle/manifests/personal-services/<service>.yaml`，或单独的 `route-<service>.yaml`）；`home` / `rss` / `status` / `auth`
  的路由在 `base/gateway.yaml`。parentRef `oracle-gateway`/`kube-system`/80。
- ☠️ **HTTPRoute 与后端 Service 同 ns 时不需要 ReferenceGrant**。Gateway 接管别的 ns 的路由靠
  listener 上的 `allowedRoutes: {namespaces: {from: All}}`（两个 Gateway 都这么写）；ReferenceGrant
  只管**跨 ns 的 `backendRefs`**。判据（2026-09-06 实测）：`jobs-sg` / `litellm` / `media` / `zitadel`
  有线上路由却没有任何 grant，照常 200/302。仓库现存 grant 全是同 ns 的空操作，别当成新服务的必做
  步骤；真要收紧，改的是 `allowedRoutes`。
- **真跨 ns 引用时**，目标 ns 里必须有 ReferenceGrant，apiVersion 写 `v1beta1`：写 `v1` 会让整个 App
  `ComparisonError`（CI H3 拦截）。
- **模板纪律**：`parentRefs` 写全 `group`/`kind`，`backendRefs` 写全 `group`/`kind`/`weight`，
  否则 Gateway controller 补默认值，ArgoCD 永久 OutOfSync。
- **单个路径开小灶用 `Exact`，☠️ 不能用 `PathPrefix`**：规范规定 Exact 优先于任何 Prefix、与 rule
  顺序无关（原文在 HTTPRoute CRD 的 `rules.matches` description 里）；用 `PathPrefix: /` 给单个路径挂
  filter 会把全站吃进去。filter 是否支持查
  `kubectl --context <ctx> get gatewayclass <class> -o yaml` 的 `status.supportedFeatures`。
- ☠️ **被网关 filter 就地应答的路径，不能拿来当存活探针**：`RequestRedirect` 之类由 Envoy 直接返回，
  请求到不了 pod，后端死透也全绿。目前唯一的就地应答是 `multica.meirong.dev` 的 `/` 302 →
  `/homelab/issues`（[`route-multica.yaml`](../../k8s/helm/manifests/gateway/route-multica.yaml)），
  所以 Uptime Kuma 探 `/api/config`。`URLRewrite`（oracle 的 `scalar.yaml`）照常转到后端，不在此列。

## DNS 自动化（external-dns）

**新增子域名只需要写一个 HTTPRoute**：记录由 external-dns 建，隧道里每个 zone 一条 `*.<zone>` 通配路由
（目前只有 `meirong.dev`）负责转发，`cloudflare/terraform` 不需要任何改动。采纳理由与迁移过程见
[../decisions/external-dns-adoption.md](../decisions/external-dns-adoption.md)。新增的是顶级域名时见下一节。

- **实例**：两个 ArgoCD App，homelab `external-dns` + oracle `external-dns-oracle`（多源 + `$values`，
  chart 版本见 `argocd/applications/external-dns*.yaml`；homelab 实例同时管 `manifests/external-dns/`
  的 ExternalSecret）。⚠️ oracle 侧必须带 `helm.releaseName: external-dns`（见
  [argocd-app-patterns.md](argocd-app-patterns.md)）。
- **配置**（`k8s/helm/values/external-dns.yaml` / `cloud/oracle/values/external-dns.yaml`）：
  `sources: [gateway-httproute]`、`provider: cloudflare`、`domainFilters: [meirong.dev]`、
  `policy: upsert-only` + `registry: txt`（owner id `homelab-externaldns` / `oracle-externaldns`，必须不同）。
  Gateway 上的 `external-dns.alpha.kubernetes.io/target` 注解指向各自 tunnel CNAME。这个注解不能省：
  Gateway 的状态里只有节点私网地址（homelab）或没有地址（oracle），external-dns 推不出隧道域名。
- ⚠️ **`upsert-only` 意味着删 HTTPRoute 不删 DNS 记录**，退役服务要手工清 CNAME + ownership TXT。
- ⚠️ **同一主机名只在一个集群写 HTTPRoute**：两个实例共存的前提是主机名不重叠。重叠时先建记录的实例占住它，
  另一个不改别人名下的记录，DNS 也就不会随故障切到另一边（按 TXT registry 语义推断，未实测）。
  跨集群高可用怎么做见 [multicloud-service-ha](../decisions/multicloud-service-ha.md)。
- **Cloudflare token**：两集群共用同一把 Zone 级 API Token（Vault `secret/homelab/external-dns` → ESO）。
  ⚠️ `cloudflare/terraform/` 的有效 token 在 gitignored 的 `.env`，由 justfile（`set dotenv-load`）以
  环境变量交给 provider，必须 `cd cloudflare/terraform && just plan`/`just apply`；裸跑 `terraform plan` 会因缺
  R2 后端凭据失败，看着像 token 失效，其实不是（见 [terraform-state.md](terraform-state.md)）。

## 新增顶级域名（Cloudflare zone）

zone 列表只有一处：[`cloudflare/zones.yaml`](../../cloudflare/zones.yaml)，两个 terraform root 共读。
每个 zone 在两条隧道上各得一条 `*.<zone>` 通配路由，并在 `cloudflare/terraform/waf.tf` 得到一整套
zone 设置、WAF 自定义规则与限流（缓存规则在 `cache.tf`）。四处配置要一起改，顺序如下：

1. **控制台接入**：把域名加进隧道所在的**同一个** Cloudflare 账号（注册商处改 NS），等 zone 变 Active。
   橙云 CNAME 指向别的账号的隧道会被 Cloudflare 拒绝（1014）。
2. **token 范围**：把新 zone 加进 Zone 级 API token 的资源范围。只改范围不换 token 值，external-dns 和
   两个 root 共用的是同一枚（[credentials.md](credentials.md)）。
3. **改仓库**：`cloudflare/zones.yaml` 末尾追加（顺序即 ingress 顺序，插中间会让隧道配置无谓重写）；
   两个 external-dns 的 `domainFilters` 同步加上（`k8s/helm/values/external-dns.yaml`、
   `cloud/oracle/values/external-dns.yaml`，push 后 ArgoCD 同步）。两边对不上时 `just check` 和 CI 的
   **V5**（[manifest-safety-checks.md](manifest-safety-checks.md#v5cloudflarezonesyaml-的-zone-列表必须与每个-external-dns-的-domainfilters-相同)）会拦。
4. **apply**：先 `cd cloudflare/terraform && just plan`。token 看不到的 zone 会在读 zone 那步报
   `failed to find exactly one result`，什么都不写（2026-12-10 实测）。正常的 plan 是新 zone 的 8 个 zone
   设置 + 3 个 ruleset（WAF、限流、缓存规则）新增、隧道配置 1 处修改；`just apply` 后再对 `cloud/oracle/cloudflare` 做同样的
   plan / apply（那个 root 不读 zone，查不出第 2 步漏做）。

验收：新 zone 下建一条 HTTPRoute 并拿到 `.status` → external-dns 日志里有建记录 → `curl` 通 →
`curl -A sqlmap https://<host>/` 得 403（证明 WAF 规则在新 zone 生效，不只是 meirong.dev 上有）。

- ⚠️ `*.<zone>` 不匹配裸域。裸域要从集群出，得在两份 `main.tf` 的 ingress 里单独加一条 hostname 规则。
- ⚠️ Universal SSL 只覆盖裸域和一级子域；`a.b.<zone>` 浏览器会报证书错，要 Advanced Certificate Manager。
- WAF 规则每个 zone 一模一样。规则里写死的 meirong.dev 主机（规则 2 的 `security.txt` 例外、限流里的
  `draw.meirong.dev`）在别的 zone 上永不命中，属预期；Free 档配额（5 条自定义、1 条限流）按 zone 计。

## 不走这条链的 meirong.dev 主机名（集群外托管）

> 跨仓库那条（`stack.meirong.dev` 由 home-stack 自己的 terraform 拥有）的取舍与完整
> 归属表见 [decisions/home-stack-repo-boundary.md](../decisions/home-stack-repo-boundary.md)。

⚠️ **"写 HTTPRoute 即建 DNS" 只覆盖跑在集群里的服务**。集群外站点没有 HTTPRoute：external-dns
只读 `gateway-httproute`，通配隧道路由只对 CNAME 到隧道的主机名生效。这类记录**通常**要在
`cloudflare/terraform/main.tf` 的 `local.external_origin_dns` 显式声明（"加子域名别动那个模块"的例外，
步骤见 [cloudflare/terraform/README.md](../../cloudflare/terraform/README.md)）。Workers 自定义域名是
例外的例外：它自己建记录，不能写进那个 map。

| 主机名 | 托管 | 记录归属 | 代理 |
|--------|------|----------|------|
| `meirong.dev`（apex，博客） | Cloudflare Pages `meirongdevblog.pages.dev` | Cloudflare Pages 自建，不在 terraform state 里 | 橙云 |
| `playgrounds.meirong.dev` | GitHub Pages `meirongdev.github.io`（repo `meirongdev/playgrounds`） | `local.external_origin_dns` | DNS-only |
| `stack.meirong.dev` | Cloudflare Workers（repo `meirongdev/home-stack`，Rust→wasm SSR + 静态资源层） | home-stack 仓库的 terraform（`cloudflare_workers_custom_domain`），不在本仓库 state 里 | 橙云 |

- ⚠️ **GitHub Pages 必须 DNS-only（灰云）**：GitHub 用 HTTP-01 签自定义域证书，橙云 + 全区
  *Always Use HTTPS* 会把校验重定向到还没证书的 HTTPS 源，成死循环。Settings → Pages 显示证书已签发后
  才可按需改回 `proxied = true`。
- ⚠️ **DNS-only 的主机名完全绕过边缘**：WAF / 限流 / 缓存（[security.md §2](security.md)）对它都不生效。
- ⚠️ **DNS 通了 ≠ 站点通了**：Pages 用自定义 Actions workflow（`actions/deploy-pages`）发布时仓库里的
  `CNAME` 文件被忽略，要在仓库 Pages 设置登记域名，再重跑一次部署（旧构建的 `baseurl` 是 `/<repo>`，
  挂到根域会让静态资源全 404）。命令与验收（看资源路径，不只看页面）见上面那份 README。
- ☠️ **`stack.meirong.dev`：别在本仓库声明，也别删它**。`cloudflare_workers_custom_domain` 自己建记录，
  且不能建在已有 CNAME 的主机名上，两边各写一份必然打架。它不在本仓库 state、也没有 ownership TXT，
  看着像游离记录，删掉就是把站点摘掉；自动化不会动它（external-dns `upsert-only`、terraform 不 prune
  state 外的记录），风险只在人。记录是 `AAAA → 100::`（IPv6 丢弃地址段），Workers 的占位，不是配错。
  它走橙云，zone 级 WAF/限流对它全部生效。

## 节点地址速查

| 主机 | LAN | Tailscale |
|------|-----|-----------|
| homelab 控制面节点 `k8s-node` | `10.10.10.10` | `100.94.186.7` |
| homelab worker `k8s-worker-106`（VM on 106） | `192.168.50.107` | `100.74.162.97` |
| Proxmox host (`pve`，跑 k8s-node VM 的 5600H 笔记本) | `192.168.50.4` | `100.118.193.51` |
| oracle-k3s 主节点 `node0`（集群里叫 `oracle-k3s`） | `10.0.0.26`（VCN） | `100.107.166.37` |
| oracle-k3s edge agent `vps-1` | —（节点 IP 就是 Tailscale 地址） | `100.127.205.116` |
| storage-106（worker 的宿主 + 备份/媒体源） | `192.168.50.106` | `100.110.27.111` |

⚠️ **worker 与控制面不在同一网段**（LAN `192.168.50.0/24` vs pve 内的 `10.10.10.0/24`），它另有一条
ip rule；命名正典见 [terminology.md](terminology.md)。

Pod CIDR：homelab `10.42.0.0/16`、oracle `10.52.0.0/16`。⚠️ Tailscale **不**路由 Pod CIDR，只做节点级
underlay；跨集群 pod 流量走 ClusterMesh VXLAN，谁通告哪一段见 [tailscale-network.md](tailscale-network.md)。
