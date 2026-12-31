# Cloudflare Zero Trust Terraform（homelab 隧道 + 全部 zone 的 WAF / 缓存 / 集群外 DNS）

本目录管 homelab 那条隧道的路由、[`../zones.yaml`](../zones.yaml) 里每个 zone 的安全设置 / WAF / 限流 / 缓存规则，以及集群外站点的 DNS 记录。
oracle 那条隧道是另一个 root：`cloud/oracle/cloudflare`。

机制与事实不写在这里：

- 入口链路、隧道来历、DNS 归属、新增顶级域名：[networking-ingress.md](../../docs/reference/networking-ingress.md)
- WAF / 限流的规则说明与 Free 档限制：[security.md §2](../../docs/reference/security.md#2-边缘安全-edge--cloudflare)
- API token 存放、重建与权限探测：[credentials.md](../../docs/reference/credentials.md#32-基础设施-provider)
- state（在 R2）、break-glass 与快照：[terraform-state.md](../../docs/reference/terraform-state.md)

## 常用命令

```bash
cd cloudflare/terraform
just init          # 首次：先按 .env.example / terraform.tfvars.example 建 .env（API token）与 terraform.tfvars（账号 ID、tunnel_id）
just plan
just apply
just tf <子命令>    # 其他 terraform 子命令，如 state list / output
```

⚠️ 一律经 `just`：配方从 Vault 取 R2 后端凭据，并把 `.env` 里的 token 作为环境变量 `CLOUDFLARE_API_TOKEN` 交给 provider。
裸跑 `terraform` 会报 `No valid credential sources found`，看着像 token 失效，其实不是。token 只放 `.env`，别写进 `terraform.tfvars`。

## 加域名该改哪里

| 要加的东西 | 改哪里 |
|---|---|
| 跑在集群里的服务的子域名 | **不动本目录**，只写一条 `HTTPRoute`（homelab `k8s/helm/manifests/gateway/`，oracle 跟服务放在一起）。在这里加会和 external-dns 抢记录归属 |
| 新的顶级域名 | `../zones.yaml` 加一行，外加几步仓库外操作，顺序见 [networking-ingress.md](../../docs/reference/networking-ingress.md#新增顶级域名cloudflare-zone) |
| 集群外站点（GitHub Pages / Cloudflare Pages） | `main.tf` 的 `local.external_origin_dns` 加一行，见下一节 |
| 集群里的服务，但 DNS 刻意不让 external-dns 管 | `terraform_managed_dns`（默认空，现在没人用） |

⚠️ `stack.meirong.dev` 与裸域 `meirong.dev` 都**不在**本 state 里，别声明也别当游离记录删
（[归属表](../../docs/reference/networking-ingress.md#不走这条链的-meirongdev-主机名集群外托管)）。

## 加一个 GitHub Pages 站点

1. `local.external_origin_dns` 加一行，`proxied = false`，然后 `just apply`。⚠️ 必须先灰云：GitHub 用 HTTP-01 签证书，橙云加全区
   *Always Use HTTPS* 会把校验重定向到还没有证书的 HTTPS 源。仓库 Settings → Pages 显示证书已签发后才可改 `proxied = true`。
2. 在 GitHub 侧登记域名并**重跑一次部署**：

```bash
gh api -X PUT repos/<owner>/<repo>/pages -f cname=<host>.meirong.dev
gh workflow run pages.yml
gh api -X PUT repos/<owner>/<repo>/pages -F https_enforced=true   # 等证书状态变成 approved 再跑
```

⚠️ 两步都不能省。用自定义 Actions workflow（`actions/deploy-pages`）发布时，仓库里提交的 `CNAME` 文件**被忽略**，不登记域名就是
404 "There isn't a GitHub Pages site here"；登记后旧构建的 `baseurl` 还是 `/<repo>`，不重跑部署，根域下的静态资源会全部 404。

验收看**资源路径**，不只看页面：`curl -s https://<host>.meirong.dev/ | grep -o 'href="/[^"]*"'` 应是 `/assets/...`，不能是 `/<repo>/assets/...`。

## 改 WAF / 限流 / 缓存前必读

规则正文与理由都在 `waf.tf`、`cache.tf` 的行内注释；每个 zone 一套相同的规则，覆盖两条隧道的全部子域名。DNS-only（灰云）的主机名完全绕过边缘，这些规则对它都不生效。

- **额度（Free 档，按 zone 计）**：自定义 WAF 规则 5 条，已用 4 条；限流 1 条，已用完；缓存规则 10 条。超额在 apply 时才报错。
  新的敏感路径并进现有的「敏感文件」规则。
- ☠️ **别用 `cf.threat_score`**：Cloudflare 已停止填充，它[恒为 0][cf-ts]，基于它的规则永远不命中却占着槽位（2026-08-26 因此删掉一条）。
  Free 档没有替代品，`cf.waf.score` 只有 Enterprise 有。空着的槽位别硬塞规则。同样的原因，**Security Level 现在只是 Under Attack 的开关**，
  `medium` = 没开。
- ☠️ **别把 `draw.meirong.dev` 整站纳入限流**：Excalidraw 冷加载要拉几十个 JS / 字体分片，会被正常访问打穿（边缘命中缓存也计数，
  「只统计回源请求」要 Business）。现在只限它的 `/socket.io/`，与登录端点共用一条规则、一个计数器。
- 升到 Pro 后可以加的（Managed Ruleset、OWASP、泄漏凭据检测、更长的限流周期）在 `waf.tf` 末尾注释里有现成写法。

[cf-ts]: https://developers.cloudflare.com/ruleset-engine/rules-language/fields/reference/cf.threat_score/

### API Token Permissions

`cloud/oracle/cloudflare` 用的是同一枚。最小权限：

- **Zone** → `DNS` → **Edit**
- **Zone** → `Zone WAF` → **Edit**
- **Zone** → `Zone Settings` → **Edit**
- **Zone** → `Cache Rules` → **Edit**：`cache.tf` 的 `http_request_cache_settings` 规则集。`Zone WAF` 管不到这个 phase，
  缺它时 apply 报 `403 request is not authorized`
- **Account** → `Cloudflare Tunnel` → **Edit**

## 文件

| 文件 | 内容 |
|---|---|
| `main.tf` | zone 列表（读 `../zones.yaml`）、homelab 隧道的通配路由、集群外站点的 DNS |
| `waf.tf` / `cache.tf` | 每个 zone 一套：安全设置 + WAF + 限流 / 缓存规则 |
| `provider.tf` / `variables.tf` | provider + R2 后端；变量定义，网关地址 `gateway_service` 是这里的默认值 |
| `.env` / `terraform.tfvars` | 真实值（gitignored），各有一份 `.example` 模板 |
