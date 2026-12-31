# Services — 服务清单

> Last updated: 2026-12-31
> Status: 生效事实
>
> **这张表是服务清单的唯一真相源**：`docs/README.md`、`docs/ARCHITECTURE.md` 与各 runbook
> 只链接到这里，不要再复制副本（复制过，三份各自漂移了）。
> 核对方式: `kubectl --context <ctx> get httproute -A`。
>
> 表格只回答「有什么、在哪」，一行一眼看完；带 ⚠️/☠️ 的服务另有
> [运维备忘](#运维备忘按服务) 段落展开。

| Service | Cluster | Namespace | URL | 备注 |
|---------|---------|-----------|-----|------|
| Homepage | oracle-k3s | `homepage` | `home.meirong.dev` | ⚠️ 配置不热加载，见备忘 |
| IT-Tools | oracle-k3s | `personal-services` | `tool.meirong.dev` | |
| BentoPDF | oracle-k3s | `personal-services` | `pdf.meirong.dev` | **无认证，人人可用**。纯客户端 WASM，服务端只是 nginx 静态站、无 PVC |
| Squoosh | oracle-k3s | `personal-services` | `squoosh.meirong.dev` | |
| Excalidraw | oracle-k3s | `personal-services` | `draw.meirong.dev` | 无认证 |
| Trends | oracle-k3s | `personal-services` | `trends.meirong.dev` | |
| readlist (技术书评分/书单) | oracle-k3s | `personal-services` | `readlist.meirong.dev` | 3 个夜间 CronJob，snapshot 读 calibre 两库（[bootstrap](../runbooks/readlist-bootstrap.md)） |
| Scalar (API 文档) | oracle-k3s | `personal-services` | `apidocs.meirong.dev` | 无状态。文档由各服务自己伺服，HTTPRoute 把 `/specs/<app>.yaml` 同源转发过去；上游默认的遥测 / 外部代理 / 字体 CDN / AI agent 已全关，见清单文件头 |
| Timeslot | oracle-k3s | `personal-services` | `slot.meirong.dev` | 整组资源在 `cloud/oracle/manifests/personal-services/timeslot.yaml`，GitOps 托管；管理口令在 Vault `oracle-k3s/timeslot`，经 ESO 下发 |
| Uptime Kuma | oracle-k3s | `personal-services` | `status.meirong.dev` | ⚠️ monitor 声明式管理，见备忘 |
| Miniflux | oracle-k3s | `rss-system` | `rss.meirong.dev` | |
| RSSHub (+browserless/redis) | oracle-k3s | `rss-system` | Internal only | |
| Calibre-Web | oracle-k3s | `personal-services` | `book.meirong.dev` | |
| Open Notebook (AI 研读) | homelab | `personal-services` | `notebook.meirong.dev` | 模型全部经 LiteLLM 网关（[open-notebook.md](open-notebook.md)） |
| Multica (AI 编码 agent 协作台) | homelab | `personal-services` | `multica.meirong.dev` | ☠️ **服务是两半的**，执行任务的 daemon 在 Mac Studio 上；另有 `/` 重定向坑，见备忘 |
| LiteLLM (LLM 网关) | oracle-k3s | `litellm` | `llm.meirong.dev` | inference API + 自带认证 admin UI `/ui`；对话模型在 DGX 与 Mac Studio 上，互为兜底。运维事实与坑见 [litellm-gateway.md](litellm-gateway.md) |
| sing-box (JP 出口代理) | oracle-k3s | `egress-proxy` | 非 HTTP（`<ORACLE_PUBLIC_IP>:443` VLESS+Reality） | DGX 的备用日本出口 `oracle-jp`（主用 `vps1-us` 跑在 `vps-1` 宿主上、不在集群内，主备手动切换）；非 `hostNetwork`，`hostPort: 443` 仅绑 `10.0.0.26`，`bulk` 优先级 + 默认拒绝私网出口 CNP（[现状](egress-proxy.md) · [ADR](../decisions/oracle-egress-proxy-inbound-443.md)） |
| Nakama (游戏后端) | homelab | `personal-services` | `nakama.meirong.dev` + `nakama-console.meirong.dev` | 控制台用 Nakama 自带口令（不在 ZITADEL 后），见备忘 |
| 家庭游戏大厅 (Godot Web) | homelab | `personal-services` | `game.meirong.dev` | ☠️ 这个域名下**还挂着 Nakama 的 API**，路由少两条游戏就打不开，见备忘 |
| exam-website (KET 练习题) | homelab | `personal-services` | `exam.meirong.dev` | 应用自带登录（单管理员 + 学生账号）。题库在 apps-pg 的 `exam` 库（Vault 动态凭据），试卷图片和听力音频在 Garage `exam-assets`（音频在站外合成好再存进去，站点没有上传入口），都在夜备里。☠️ 版权素材：别给 `/api/assets/*` 加 Cloudflare 缓存规则。改了 schema 要先在库上跑迁移再升镜像（Pod 不建表），步骤在应用仓库 `meirongdev/exam-website` 的 `deploy/README.md` |
| OpenMAIC (多智能体互动课堂) | homelab | `personal-services` | `learn.meirong.dev` | 门禁只有 `ACCESS_CODE`（没接 SSO），单用户模式：过了访问码的人共用一个课程库。课程在 apps-pg 的 `openmaic` 库（Vault 动态凭据），生成的媒体在 Garage `openmaic-assets`，上传素材原件在 PVC `openmaic-data`，都在夜备里。全部模型经 LiteLLM（专用 key `openmaic`），PDF 解析直连 Mac Studio 上的 MinerU 3.4.5（☠️ 不能升 4.x，接口不兼容）。镜像自建（`images/openmaic/`），钉控制面 |
| jobs-sg (SG 岗位周报) | homelab | `jobs-sg` | `jobs.meirong.dev` | 独立 ns + 3 个 CronJob（[jobs-sg.md](jobs-sg.md)） |
| Jellyfin (视频) | homelab | `media` | `media.meirong.dev` | 媒体读 106 只读 NFS，config 走 local-path。SSO 插件已能跳转 ZITADEL，登录页还没有 SSO 按钮（[identity.md](identity.md#jellyfin)） |
| Navidrome (音乐) | homelab | `media` | `music.meirong.dev` | 媒体读 106 只读 NFS，DB 走 local-path |
| Podcast (自录 RSS 发布) | homelab | `media` | `podcast.meirong.dev` | nginx 伺服 106 只读 NFS 的 mp3 + rss.xml |
| music-bot (Telegram 选歌下载) | homelab | `media` | Internal only | 钉 `k8s-worker-106`（唯一 `/storage/music` 写通道 `media-music-rw` + local-path `music-bot-data-local`）；Telegram 长轮询 + LiteLLM ASR/解析 + `yt-dlp` M4A + `beets` + Navidrome 扫库（见 [music-ingest.md](../guides/music-ingest.md)） |
| SearXNG (元搜索引擎) | homelab | `personal-services` | Internal only | `searxng.personal-services.svc:8080`，**无认证所以不上公网**，无 PVC。☠️ wikipedia / wikidata / openstreetmap 三个引擎暂缺，见备忘 |
| xiaogpt (小爱音箱接 LLM) | homelab | `personal-services` | Internal only | ⏸️ 2026-12-07 起有意停用（`replicas: 0`，小米登录被风控，恢复条件见清单注释）。钉 `k8s-worker-106`；无 Web 界面，走小米云 + 集群内 LiteLLM。☠️ 登录身份看 token 文件不看账号配置，见备忘 |
| Grafana | homelab | `monitoring` | `grafana.meirong.dev` | |
| HashiCorp Vault | homelab | `vault` | `vault.meirong.dev` | |
| ArgoCD | oracle-k3s | `argocd` | `argocd.meirong.dev` | GitOps 控制面，经 Tailscale 纳管 homelab |
| ZITADEL (SSO) | oracle-k3s | `zitadel` | `auth.meirong.dev` | |
| PostgreSQL (`apps-pg`, CNPG 共享应用库) | oracle-k3s | `databases` | Internal only | 租户是 miniflux 与 litellm。加库见 [决策](../decisions/shared-postgres-platform.md) |
| PostgreSQL (`zitadel-pg`, CNPG) | oracle-k3s | `zitadel` | Internal only | 身份面**刻意独立**，不并入 `apps-pg` |
| PostgreSQL (`apps-pg`, 共享应用库) | homelab | `databases` | Internal only | ☠️ 与 oracle 那个**同名同角色但形态不同**，见备忘 |
| Garage (S3 对象存储) | homelab | `garage` | Internal only | `garage.garage.svc:3900`，单实例、钉控制面 `k8s-node`、无版本控制，restic 是唯一安全网；自带管理 UI 但不对外（不接 OIDC，只经 port-forward + 临时 token）；开桶 / 恢复 / 开 UI 见 [runbook](../runbooks/garage-s3.md) |

## 集群外托管的 meirong.dev 站点

> `stack.meirong.dev` 与本仓库的分工（谁拥有 DNS / WAF / 凭据 / 监控）见
> [decisions/home-stack-repo-boundary.md](../decisions/home-stack-repo-boundary.md)。

⚠️ 这三个不在上表里，也查不到 HTTPRoute（`kubectl get httproute` 核对不到不等于没上线），
但它们占着 `meirong.dev` 的主机名、且在 Homepage 上有磁贴。机制与注意事项（GitHub Pages 必须
DNS-only、绕过 WAF、DNS 通了≠站点通了）见
[networking-ingress.md](networking-ingress.md#不走这条链的-meirongdev-主机名集群外托管)。

可用性监控是 oracle uptime-kuma provisioner 的 `MONITORS` 里各一条 HTTP 探测，自动进 `status.meirong.dev`
状态页。⚠️ **它们不是集群存活信号**：三条全绿只说明外部托管与 DNS 还在，
dead-man's switch 仍只认 Grafana/Vault/Open Notebook 那组。

| 站点 | 托管 | URL |
|------|------|-----|
| Blog | Cloudflare Pages (`meirongdevblog.pages.dev`) | `meirong.dev`（apex） |
| Playgrounds（各语言官方在线 Playground 导航） | GitHub Pages，repo `meirongdev/playgrounds` | `playgrounds.meirong.dev`（DNS 记录在 `cloudflare/terraform` 的 `local.external_origin_dns`） |
| Home Stack（homelab 自托管技术选型目录） | Cloudflare Workers（Rust→wasm SSR + 静态资源层），repo `meirongdev/home-stack` | `stack.meirong.dev`（DNS 记录由 Workers 自定义域名自建，声明在 home-stack 仓库的 terraform，**不在本仓库 state 里**） |

## 运维备忘（按服务）

### Homepage — 配置不热加载

配置 ConfigMap 用 `subPath` 挂载，**不会热加载**。`git push` 让 ArgoCD 同步 ConfigMap 后，
必须 `kubectl --context oracle-k3s rollout restart deployment/homepage -n homepage` 才生效。
不要 `kubectl delete configmap`（会和 ArgoCD 冲突）。ConfigMap 已是新版但 UI 还显示旧磁贴时，
**先别改清单**，① 与 ② 不一致是 subPath 的正常表现，以 `rollout restart` 收尾：

```bash
# ① 确认 ConfigMap 内容已更新
kubectl --context oracle-k3s get cm homepage-config -n homepage -o jsonpath='{.data.services.yaml}'
# ② 再看运行中 Pod 的挂载
kubectl --context oracle-k3s exec -n homepage deploy/homepage -- grep -ri <关键词> /app/config/
```

### Uptime Kuma — monitor 声明式管理

全部 monitor 定义在 `cloud/oracle/manifests/uptime-kuma/provisioner.yaml` 的
`uptime-kuma-provisioner` ConfigMap 的 `MONITORS` 列表（oracle 本地服务用集群内 Service URL，
homelab 服务用公网 URL）。`git push` → ArgoCD PostSync hook 自动重跑 provisioner Job。
幂等 + **声明式 prune**：从列表摘掉一条就是退役它，不会留永久红的孤儿。Admin 凭据 Vault
`secret/oracle-k3s/uptime-kuma`（keys: `admin_username`/`admin_password`）→ ESO `uptime-kuma-admin`（`personal-services` ns）。

⚠️ 已经 DOWN 的监控不会再告警（只在翻转时发一次）：homepage 加 Host 白名单后，Kuma 那条按 Service URL 探测的监控
红了 20 天没人知道。巡检看每条监控的当前状态，别只看页面上的红色数。升级镜像引入 Host / Origin 白名单
（`ALLOWED_HOSTS` 一类）时，kubelet 探针和 Kuma 监控都要带白名单里的 Host 头（探针写 `httpGet.httpHeaders`，
监控用 `headers`），别把白名单放宽成 `*`；push 前用 `curl -H "Host: <podIP>:<port>"` 试一次。

⚠️ `add_monitor()` 之后 `get_monitors()` 看不见刚建的监控，所以 provisioner 要等所有声明的监控都出现在
服务端返回里才存状态页的 `publicGroupList`，否则状态页**落后一次运行**而日志与 hook 全绿。等不到只响亮
警告、不失败：它是 PostSync hook，失败会连累整个 App 的 sync。

### Multica — 服务是两半的

☠️ **这里只有 service 端，执行任务的 daemon 在 k8s 外**：Studio 上有一份以登录用户跑的（集群只读、没有 Vault，见 [credentials.md](credentials.md)），
Studio 上另有一份以专用用户 `multica` 跑的（只读 kubeconfig，接 Telegram/告警）。daemon 离线时页面照常
200、Uptime Kuma 全绿、任务静默堆积。安装/重建见 [runbooks/multica-install.md](../runbooks/multica-install.md)。
部署用官方 OCI Helm chart（本仓库唯一的 OCI chart 源）。

☠️ `/` 由网关 302 到 `/homelab/issues`：上游在 `/` 服务的是 SaaS 营销页，
chart / feature_flags / 前端 middleware 三处都没有关掉它的开关，只能在 HTTPRoute 层截。
该 302 由 Envoy 就地应答**不经过 pod**，故 Uptime Kuma 探的是 `/api/config`。

### Nakama — 游戏后端与管理台

客户端 API 走 7350（HTTP+WebSocket），内嵌管理控制台走 7351，7349 的 gRPC API 没暴露。
**无 PVC**，状态全在共享 Postgres `apps-pg` 的 `nakama` 租户。
⚠️ `nakama.meirong.dev` 用浏览器打开是**空白页**（`GET /` 返回 200 + `content-length: 0`），
它是 API 不是网页；给人看的入口是 `game.meirong.dev`。

控制台用 Nakama 自带的口令、没接 ZITADEL（2026-08-25 决定接受），口令是 Vault 里的 32 字节随机值；
要收紧就在那条 HTTPRoute 前加 oauth2-proxy。见 [security.md §11](security.md) 第 7 条。

**游戏逻辑（服务端 Lua）来自另一个仓库** `meirongdev/godot-games`，由 initContainer 从 OCI
镜像拷进 `/nakama/data/modules`，发版 = 换 tag。`runtime.lua_{min,max}_count` 按上游契约设成 1/4，
**两个必须成对**：`min` 默认 16 且校验 `min<=max`，只调 max 直接启动失败。

### 家庭游戏大厅 (Godot Web) — 域名下还挂着 Nakama 的 API

静态 Godot 4 Web 导出 + `nginx-unprivileged:8080`（`/healthz` 探活），**无状态无 PVC**，
游戏状态全在 Nakama。镜像与游戏源码在 `meirongdev/godot-games`
（[部署契约](https://github.com/meirongdev/godot-games/blob/main/docs/deployment-contract.md)），
本仓库只拥有域名/限额/落点。

☠️ Web 客户端从页面自身来源推导服务器地址（镜像里零环境事实），所以 `game.meirong.dev` 的
HTTPRoute 有三条规则：`/v2/*` 与 `/ws` 打到 `nakama:7350`，其余给静态站。
**少了那两条游戏就是打不开**，而上游 e2e 工具直连 `nakama.meirong.dev:443`、结构上绕过它们，
e2e 全绿也证明不了网页能玩，唯一判据是用浏览器真开一次（含"看得见中文"）。上游的自动化替身
可以直接打线上（在 `meirongdev/godot-games` 仓库根跑）：

```bash
NAKAMA_HOST=game.meirong.dev NAKAMA_PORT=443 NAKAMA_TLS=1 \
  python3 tools/web_smoke.py https://game.meirong.dev
```

- ☠️ **那三个环境变量不是可选的**：脚本先用 `e2e_match` 建"别人的房"供浏览器点，它的 `NAKAMA_HOST`
  默认 `127.0.0.1:7350`，漏了房就建到本机 compose 上，报「房间列表里没有『别人的房…』这一行」，看着像线上坏了。
- ⚠️ **必须无头或让标签页可见**：Chrome 对隐藏标签不跑 `requestAnimationFrame`，Godot 主循环挂在
  rAF 上，标签一隐藏引擎就不转，任何等待都超时，看着像服务端卡住。
- ⚠️ server key 是**公开常量** `family-lobby-2026`（跟着 web 制品发布），刻意放在 git 里而不是
  Vault：它必须与上游 `NakamaConfig.SERVER_KEY` 一致，放 Vault 会让这个一致性看不见。

### homelab 的 `apps-pg` — 与 oracle 同名但形态不同

租户清单以 [`apps-pg.yaml`](../../k8s/helm/manifests/databases/apps-pg.yaml) 的 initdb 脚本为准（litellm 的库在 oracle 那个 `apps-pg` 里）。

☠️ **与 oracle 那个同名同角色但形态不同**：这边是**裸 Deployment**，加租户 = 改 initdb 脚本
+ 手工建库 + 备份脚本加一行，不是 `Database` CR。homelab 刻意不装 CNPG（operator 自身
实测开销比省下的 postmaster 还贵），理由见
[decisions/shared-postgres-platform.md](../decisions/shared-postgres-platform.md) 决策四。

### SearXNG — 仅集群内，无认证

清单与每处写法的理由在 [`searxng.yaml`](../../k8s/helm/manifests/personal-services/searxng.yaml) 文件头。

- **怎么用**：集群内 `http://searxng.personal-services.svc:8080/search?q=<词>&format=json`（`html` 与 `json` 已开，
  其余格式回 403）；自己看用
  `kubectl --context k3s-homelab -n personal-services port-forward svc/searxng 8080:8080`。
- ☠️ **不上公网**：SearXNG 没有任何认证，裸挂 = 家宽出口变成开放搜索代理，上游引擎会给这个 IP 上验证码或封禁，
  而它同时是整个 homelab 的出口。要开，在路由前加 oauth2-proxy（[identity.md](identity.md#无法直连-oidc-的应用per-app-oauth2-proxy)），
  不是打开 limiter。因此没有 homepage 磁贴，也没有 Uptime Kuma 监控（oracle 上的 Kuma 探不到 homelab 的集群内地址）。
- ⚠️ **经 LiteLLM 网关间接可达**：`POST /v1/search/searxng-search`，所有虚拟 key（含外发 key）默认都能调，
  用法、权限与限制见 [litellm-gateway.md](litellm-gateway.md#搜索searxng-经网关2026-12-09-起)。
- ☠️ **改 settings 的方式**：settings 内联在 Deployment 的 `SEARXNG_SETTINGS` 环境变量里，不是 ConfigMap
  （Reloader 配了 `ignoreConfigMaps`，改 ConfigMap 不会重启 pod）。改它即改 pod 模板，自动滚动。
- ⚠️ **出结果的通用网页引擎只有两个**：google cse 和 mojeek（mojeek 是 2026-12-09 加的冗余）。上游默认的 duckduckgo
  在家宽出口上一律 CAPTCHA，已禁用；brave、bing、startpage 实测不可用，刻意不开，理由见清单里 settings 的注释。
  两个都被拦时搜索**静默返回 0 条、不报错**，网关那边也看不出来：结果突然变少先查这里。
- ⚠️ **wikipedia / wikidata / openstreetmap 不会注册**：新版要求实例声明 `general.contact_url`，它会随请求发给
  Wikimedia / OSM，是运维者的联系方式，没填。其余 70 多个引擎照常。要启用见清单头注释。
- `secret_key` 每次启动现生成、不入 Git 也不入 Vault：限流与图片代理都关着，没有东西依赖它跨重启不变。
  以后若开 limiter / image_proxy，要改成 ESO 下发的固定值。

### xiaogpt — 登录身份看 token 文件，不看账号配置

清单与换 token 步骤在 [`xiaogpt.yaml`](../../k8s/helm/manifests/personal-services/xiaogpt.yaml) 文件头。

☠️ **miservice 只要 token 里有 passToken 就直接用它登录，`MI_USER`/`MI_PASS` 根本不参与。**
token 若是另一个小米账号的，表现是「音箱永远 offline（ubus 返回 `Device is offline` 608）+
米家 0 设备」，跟跨境网络故障一模一样。排障第一步：核对 token 的 `userId` 等于 `MI_USER`；
米家里出现以陌生数字命名的空家庭就是这个信号。

⚠️ 海外 IP 用密码登录大陆账号会被风控拒（`KeyError: 'userId'`），只能用浏览器取的 passToken；
它每次登录都轮换，所以落在 PVC 上，Vault 里那份只是种子。**单实例**：两个实例会重复回答并互相
轮换掉 token。「无日志」≠ 正常：对话接口为空时 xiaogpt 什么都不打。

---

新增服务的完整流程（manifest → HTTPRoute → homepage → monitor）见
[runbooks/add-service.md](../runbooks/add-service.md)（skill `.agents/skills/add-service/SKILL.md` 只是它的入口壳）；
「写 HTTPRoute 即建 DNS」的机制见 [networking-ingress.md](networking-ingress.md)。
