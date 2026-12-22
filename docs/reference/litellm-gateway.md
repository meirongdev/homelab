# LiteLLM 网关（运维事实与坑）

> Last updated: 2026-12-23
> Status: 生效事实
> Scope: `llm.meirong.dev` 这个 LLM 网关的配置生效路径、鉴权分层、路由与 key（上游与兼容层在 [litellm-upstreams.md](litellm-upstreams.md)），
> 本文是 source of truth。为什么选 LiteLLM、上游怎么选、兜底为何几经更换（从 M2 换到 Studio），见
> [decisions/litellm-llm-gateway.md](../decisions/litellm-llm-gateway.md)（决策与实测数据）。

> ⚠️ **2026-12-22 M2 损坏下线**：文中 `m2/*`（文生图、文生视频）与 OMLX 的 embedding / TTS / ASR 别名，上游都是 M2，目前没有可用上游（详见 [litellm-upstreams.md](litellm-upstreams.md) 文首）；其中 OMLX 的四个别名，上游已换成 M3（同名模型，别名不变），`m2/*` 两条仍没有后端。

> ✅ **已迁到 oracle（node0），2026-12-20 收尾**：网关本体、公网入口（路由 + DNS）、数据库都在 oracle；homelab 的 `litellm` ns 只剩 Namespace 与一个无 selector 的
> 全局影子 Service，老实例、nginx 转发器、NodePort、老库与 Vault 里 homelab 的 `litellm` 角色都已退役，没有回退路径（见坑 D）。
> **集群内的调用都写 `litellm.litellm.svc:4000`**：oracle 内是本地 Service；homelab 里是 **ClusterMesh 全局 Service**（影子，backend 在 oracle）。
> jobs-sg 的 `enrich` 非流式、单次可超 100s，Cloudflare 有 100s 上限，所以它走这条而不走公网。
> 公网走 `https://llm.meirong.dev`（Cloudflare → oracle）；tailnet 运维入口是 oracle node0 的 NodePort `100.107.166.37:31400`（不经 Cloudflare，长请求也行）。

## 速览

| | |
|---|---|
| 集群 / ns | oracle / `litellm`（node0：到 DGX / Studio / M2 都是直连；homelab 的 `litellm` ns 只剩全局影子 Service）|
| 集群内入口 | `litellm.litellm.svc:4000`（两集群都写这个名字；homelab 侧是 ClusterMesh 全局 Service，要 `service.cilium.io/global` 两侧都带；⚠️ mesh 断了 homelab 的消费方就连不上，告警见 `clustermesh-alerts.yaml`）|
| 公网入口 | `llm.meirong.dev`（Cloudflare Tunnel → oracle 的 Cilium Gateway → HTTPRoute，`cloud/oracle/manifests/litellm/route-litellm.yaml`）|
| tailnet 入口 | `100.107.166.37:31400`（oracle node0 的 NodePort Service `litellm-external`；运维命令与长请求走这里，不经 Cloudflare。2026-12-20 前是 homelab 的 `100.94.186.7:31400`，已退役）。经 Cloudflare 的 `error code: 1010`(403) 只挡 `Python-urllib` 这类默认 UA（2026-12-20 实测 curl / requests / httpx / OpenAI SDK / Go / Node 的默认 UA 都放行），脚本用 urllib 的要自带 UA，或像 oracle 的作业那样走集群内 Service |
| 推理鉴权 | master key + 虚拟 key（`Authorization: Bearer sk-…`）|
| 管理面 | `/ui`，LiteLLM 自带登录（`UI_USERNAME`/`UI_PASSWORD`，Vault→ESO）|
| 路由表 | `cloud/oracle/manifests/litellm/litellm.yaml` 的 ConfigMap（在 git 里）|
| key / spend | 同集群共享 Postgres `databases/apps-pg` 的 `litellm` 库（**不在 git 里**，见坑 A）|

**配置真相源分成两半，这是本文档存在的理由**：

| 东西 | 存在哪 | 改法 |
|---|---|---|
| 模型列表 / `api_base` / 降级顺序与健康检查 | git 的 ConfigMap | 改清单 → push → ArgoCD |
| **虚拟 key 能访问哪些模型** | Postgres | 只能调 API（坑 A）|
| **哪些 key 改道到 Studio 首选**（key 级 `aliases`）| Postgres | 只能调 API（「按 key 分首选」）|
| 花费账本 / key 有效期 | Postgres | `/ui` 或 API |

### 别名

| 别名 | 上游 | 降级 |
|---|---|---|
| `homelab/dgx-first` | **外发 key 的首选**（2026-12-19 起；组 2026-11-15 建，此前叫 `qwen3.8-flash-next-tp2`，12-19 删掉旧名、不留兼容）。两级：DGX（2026-12-19 起实际跑 DeepSeek-V4.1-Flash-1214，见 [litellm-upstreams.md](litellm-upstreams.md)）→ Studio（Qwen4-35B-A3B），由网关按健康状况决定谁作答，DGX 宕机、恢复都不用改配置。名字不带模型（用户决定：外发的名字不显示具体模型），换模型只改 deployment。只进外发 key 与 openmaic 的白名单，内部 key 指名调它是 403 | 自动，见「自动降级」|
| `homelab/studio-first` | homelab 内部的首选（2026-11-15 建；12-05 前叫 `homelab/qwen3.8-27b`）。两级，顺序与 `homelab/dgx-first` 相反：Studio（Qwen4-35B-A3B）→ DGX。**只进带 key 级 `aliases` 的内部 key 的白名单**（1.108 起白名单按改道后的组名查，不进就 403），外发 key 不进，指名调它是 403 | 自动，见「按 key 分首选」|
| `dgx/main` | DGX（2026-12-05 起，名字不带模型，DGX 换模型只改 deployment；12-19 起是 DeepSeek-V4.1-Flash-1214）| 刻意不降级：给「就要打 DGX」的消费方，静默换成别的模型反而有害（DGX 不通时如实报连接错误）|
| `studio/main` | Mac Studio 的 OMLX，当前是 Qwen4-35B-A3B（见 [litellm-upstreams.md](litellm-upstreams.md)「Mac Studio 上游」）。名字不带模型（2026-12-05 起）：Studio 换模型只改 deployment，白名单、aliases、客户端都不动 | 外发 key：无（同一份权重是 `homelab/dgx-first` 的第 2 级）。内部 key：被改道到 `homelab/studio-first`，多了 DGX 兜底 |
| OMLX 模型 ID 原文 ×4：`mlx-community__Qwen3-Embedding-4B-4bit-DWQ`（embedding）、`mlx-community__Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit`（TTS 备选）、`mlx-community__Ming-3.0-tts-0.5B-8bit`（TTS 默认，2026-12-08 接入）、`mlx-community__Qwen3-ASR-1.7B-8bit`（ASR）| M2 的 OMLX | 给 open-notebook：它的模型按名字绑在凭据上、改名要删了重建，所以网关按原名建别名（2026-11-11）。M2 上 2026-12-07 起只有这几个，没有对话模型 |
| `m3/flux.2-klein-4b` | 文生图（2026-12-22 起，目前网关唯一有后端的出图别名）：M3 上的 mlx-serve + FLUX.2 klein 4B 4-bit；☠️ 画不了中文字；1024² 约 38s，更大会撞 Cloudflare 的 100s。白名单在 Postgres，要手动加进 `LITELLM_VK`（坑 A）。见 [litellm-upstreams.md](litellm-upstreams.md)「M3 文生图」 | 无 |
| `m2/qwen-image-2.1-turbo` | 文生图（`/v1/images/generations`，2026-12-09 起；M2 下线后无后端）：M2 上的 mlx-serve，自托管上游里唯一要真 key 的；能画中文字（不是逐字准确）。☠️ 1024² 约 120s，经 Cloudflare 必 524，走 tailnet NodePort；它驻留的 900s 里出片必失败。只进三台 Mac 共用的 `LITELLM_VK` 的白名单。用法、鉴权与没接的模型见 [litellm-upstreams.md](litellm-upstreams.md)「M2 文生图」 | 无（只有一个上游）|
| `m2/ltx-2.5-22b-q8` | 文生视频（`/v1/videos`，2026-12-09 起）：M2 上的 ltx-serve（`:11235`，把只有 CLI 的 ltx-2-mlx 包成 OpenAI 视频接口）。☠️ 只有异步形状，2s 的片子约 216s，经 Cloudflare 会被 100s 源站超时掐掉；同时只跑一个、且要和出图让内存。只进 `LITELLM_VK` 的白名单。见 [litellm-upstreams.md](litellm-upstreams.md)「M2 文生视频」 | 无（只有一个上游）|
| `openrouter/*` | OpenRouter 全量透传 | 免费档不能当兜底（见 [litellm-upstreams.md](litellm-upstreams.md)「哪些模型能免费用」）|

## ☠️ 坑 A：虚拟 key 的模型白名单在 Postgres 里，git 完全管不到

每个虚拟 key 带一份 `models` 白名单，值是别名字面量。在 git 里改别名（重命名、删除、新增），key 不会跟着变，
于是「清单正确 + ArgoCD Synced + 调用全挂」。症状：

```
key not allowed to access model. This key can only access models=[...]. Tried to access <新别名>
```

☠️ 这条错误和「配置写错了」长得一样，但 ConfigMap 是新的、ArgoCD `Synced`/`Healthy`、pod `Running`、探针全绿。
**症状在 key，不在配置**；用虚拟 key 查 `/v1/models` 还会把它误判成配置没生效（坑 B）。

- ⚠️ **改别名必须同步改 key**，顺序无所谓，两件都要做。白名单散在多把 key 里，只改「自己那把」必然漏
  （两次换栈都是 16 把里 8 把引用了 DGX 别名）。
- ⚠️ `/key/update` 是**整表替换**，不是增量：先读原列表，只映射要改的项，其余原样带回。
- `/key/list` 只认 GET + 分页（POST 回 405），返回的是 token 的 sha256 而不是原文，白名单要逐把 `key/info` 看。
  本机的 `LITELLM_VK` 是哪把：`printf %s "$LITELLM_VK" | sha256sum` 去匹配列表。
- ✅ 白名单只约束「你能指名什么」：降级在同一个别名组内完成，只含 `homelab/dgx-first` 的窄 key
  照样被降到 Studio，但直接指名 `studio/main` 仍 403。窄 key（如 `calibre-metadata-llm`）不需要为降级放宽。

本机任意目录（`VK` = 要查或要改的那把虚拟 key）：

```bash
GW=http://100.107.166.37:31400        # tailnet NodePort，不经 Cloudflare WAF
MK=$(kubectl --context oracle-k3s -n litellm get secret litellm-secret \
      -o jsonpath='{.data.master-key}' | base64 -d)

# 列全量（翻 page=2、3… 直到为空）
curl -s -H "Authorization: Bearer $MK" "$GW/key/list?page_size=50&page=1"

# 看一把 key 的白名单（key= 填原文或列表里的 sha256 都行）
curl -s -H "Authorization: Bearer $MK" "$GW/key/info?key=$VK" \
  | python3 -c 'import sys,json; d=json.load(sys.stdin); print((d.get("info") or d).get("models"))'

# 覆盖白名单（整个列表替换）
curl -s -H "Authorization: Bearer $MK" -H "Content-Type: application/json" \
  -d '{"key":"'"$VK"'","models":["homelab/dgx-first","studio/main",
       "openrouter/*"]}' \
  "$GW/key/update"
```

## 自动降级：两级组的上游（2026-11-15 起）

同一个 `model_name` 下两条 deployment，`order` 1 DGX → 2 Studio，叠加后台健康检查（2026-12-07 前还有第 3 级 M2，M2 同日删掉了全部对话模型）。配置在
`litellm.yaml`，下表是用线上同 digest 镜像（1.103.1）在本地对假上游实测的结果：

| 主上游怎么坏 | 只有 `order` | 加上健康检查剔除（现行）|
|---|---|---|
| 拒绝连接（引擎停了、主机在线；11-15 DGX 就是这样）| 同一请求内降级，多花 <0.5s；chat / responses、流式与否都过 | 同左 |
| 黑洞（整机离线，SYN 没回应）| ☠️ **每个请求先挨约 406s**（内核 SYN 重试约 127s × SDK 共 3 次）才降级，且单上游组默认不冷却，下一个请求照挨 | 探测标记后 0.3s 直接走第 2 级 |
| 两级都坏 | 请求失败（如实报上游错误）| 同左 |
| 主上游恢复 | — | 下一轮探测通过即切回 order 1，不用改配置 |

- 看这次是谁答的：响应头 `x-litellm-model-name`（实际上游模型，如 `openai/Qwen__Qwen4-35B-A3B`）与 `x-litellm-model-api-base`，任何 key 都能看到（响应体的 `model` 永远是别名本身）。某个名字背后是什么：用自己的 key 调 `/v1/model/info`，看各条的 `litellm_params.model`（多级别名会列出全部几级）。⚠️ 这两处都会把上游的 tailnet 地址给外发 key 看到（tailnet 外连不上）；`/v1/models` 给 Studio 报 `max_input_tokens` 1M，是模型自报，Studio 的内存撑不到。
- 健康检查每 30s 一轮、16 token，单条超时 DGX 30s、Studio 60s。所以上游**刚**坏的头一轮（DGX 最长约 60s）里，
  请求照常先打它：拒绝连接无所谓，黑洞或「收连接但不回」的那几个请求要等满超时才降级。之后的请求不受影响。
- ☠️ 超时要按「坏」和「忙」区分，别统一调小：上线当天统一 15s，DGX 宕机、全部流量压到 Studio 时，一个 2.8 万 token
  的预填充就让探测排队 10s 以上，Studio 两次被误判、请求被降到 M2（会话中途换模型，前缀缓存作废）。
  判据：`LiteLLM_HealthCheckTable`（只在状态变化时写一行）里 Studio 的 `Timeout exceeded`，对照 Studio 的
  `~/.omlx/logs/server.log` 同一时刻有没有大 `prompt:` 的请求（OMLX 0.8 起完整日志在这里，`brew services` 的
  `/opt/homebrew/var/log/omlx.log` 只剩警告和错误）。
- ☠️ `background_health_check_model_groups` 必须列明：不列就探全部模型，包括 `openrouter/*`（真花钱）和
  M2 的 TTS / ASR / embedding（会让 OMLX 换入换出）。列明后范围外的组 0 次探测（实测）。换栈时这里的名字要跟着换，
  漏了 = 不再探活，整机离线时退回每请求 406s。
- ☠️ `health_check_staleness_threshold`（现为 180s）必须大于「最长单条超时 + 间隔」：健康状态一过期，过滤整个失效、
  所有上游重新放行。默认是间隔 ×2，太紧。
- ⚠️ 别设 router 级 `allowed_fails` / `allowed_fails_policy`：设了以后健康检查过滤被跳过，而且所有单上游别名也开始冷却。
- ⚠️ 不按错误类型区分：DGX 回参数级 400 也会降级，见 [litellm-upstreams.md](litellm-upstreams.md) DGX 一节「参数错误会被降级悄悄吞掉」。
- ⚠️ 别用 YAML 锚点给这 9 条去重：PyYAML 的别名是同一个 dict 对象，LiteLLM 会往 `model_info` 里写各自的 id。

**历史**：2026-11-15 前用的是 `router_settings.fallbacks: [{"<主>": ["<兜底>"]}]` 串别名。它是单上游组，没有冷却，
整机离线时就是上表左列的 406s。更早（08-01 至 09-19）`fallbacks` 写在模型条目的 `litellm_params` 里，那是透传给
SDK 的 kwarg，从来没生效过，主上游一失败就 500 `LLM Provider NOT provided ...`：
[records/2026-09-19-litellm-fallbacks-never-active.md](../records/2026-09-19-litellm-fallbacks-never-active.md)。

## 按 key 分首选：外发 DGX 首选，homelab 内部 Studio 首选（2026-11-15 起）

分工是用户定的：给出去的 key 用 DGX 当首选（`homelab/dgx-first`，实际跑什么见 [litellm-upstreams.md](litellm-upstreams.md)）、Studio 兜底；homelab 内部反过来。
外发 key 直接指名 `homelab/dgx-first`，不需要改道；内部 key 带 LiteLLM 的 key 级 `aliases`（`{"请求名": "改道到的组"}`），
把 `studio/main` 改道到 `homelab/studio-first`，客户端一个字不用改。改道表里原来的 `studio/qwen3.8-27b`（2026-12-16）
与 `qwen3.8-flash-next-tp2`（2026-12-19）都随旧名删掉了。

| 谁 | 请求 `homelab/dgx-first` | 请求 `studio/main` |
|---|---|---|
| 外发 key（`ext-*`、`ext-team-1` 账户下的 key）、openmaic、master key | DGX → Studio | 只有 Studio，不降级 |
| 带 `aliases` 的内部 key | 403（不进白名单；要 DGX 就用 `dgx/main`）| 改道 `homelab/studio-first`：Studio → DGX |

带 `aliases` 的内部 key（2026-11-26 才真正写入，见下方「写完必须回读」）：`LITELLM_VK`（sha256 前缀 2c15baf776…，三台 Mac 的 Qwen Code / codex / k8sgpt）、
`m2-magpie`、`m5-magpie`、`studio-magpie`、`open-notebook`、`calibre-metadata-llm`、`xiaogpt`，
以及 2026-12-05 新增的 `mba-m1`（家人的 Air）、2026-12-08 新增的 `exam-website`、2026-12-16 新增的 `multica-restricted`、2026-12-17 新增的 `music-bot`（另含 `mlx-community__Qwen3-ASR-1.7B-8bit`）。
`jobs-sg` 刻意没带：它只用 `dgx/main`（就要打 DGX、不降级），这个名字也不在改道表里。

- ☠️ **白名单查哪个名字随版本变了**，内部 key 的白名单因此必须带 `homelab/studio-first`：
  - 1.103.1（2026-11-15 实测，临时 key）：按客户端请求的**原名**查，白名单只有目标组、没有原名的 key 是 403。
  - 1.108.26（2026-12-07 实测，`LITELLM_VK`）：按**改道后的组名**查。升级后 8 把内部 key 请求 `studio/main` 全部
    403 `key_model_access_denied`（0.1s 返回、没到上游），`dgx/main` 不受影响；给 8 把 key 的白名单加上
    `homelab/studio-first` 后恢复。原名不在白名单也能过：`LITELLM_VK` 白名单里没有 `qwen3.8-flash-next-tp2`，
    加组后请求它 200（落到 Studio），所以对改道名来说，原名写不写进白名单已经无所谓。
  - 外发 key 不加这个组，指名调它仍是 403。升级 LiteLLM 的回归要带一把有 `aliases` 的内部 key 测 `studio/main`。
- 改道后响应体的 `model` 仍是原名，客户端看不出来。
- 谁答的：响应头 `x-litellm-model-api-base`。spend log 的 `model_group` 记的是改道后的组名，
  内部 key 的调用在那里显示为 `homelab/studio-first`，不是客户端填的名字；`original_model_group` 也是改道后的组名
  （11-26 实测），客户端原本填了什么在库里查不到。
- ☠️ `/key/update` 传 `aliases` 是**整表替换**（实测：只传一条，原来那条就没了），改完立即生效，不用重启。
- ☠️ 改道目标组在 config 里不存在时，请求直接 400 `There are no healthy deployments for this model`（实测）。
  所以顺序是先 push 新组、等 pod 换上，再写 `aliases`；删组时反过来，先清 `aliases`。
- ☠️ 这又是一处不在 git 里的路由事实（与坑 A 同类）。换栈改名时，`aliases` 的**键**（客户端请求的原名）要跟着改：
  键对不上不会报错，只是不再改道，内部流量悄悄回到 DGX 首选。
- ☠️ **写完必须回读，别只改文档**：11-15 只上线了改道组，写 `aliases` 那一步漏了，本文与 CHANGELOG 却写成已完成，
  内部流量 10 天都是 DGX 首选（`LITELLM_VK` 431 次 DGX、8 次 Studio），11-25 查 400 时才发现。11-26 补写，判据两条：
  下方 psql 回读有 7 行；spend log 里内部 key 的 `model_group` 是 `homelab/studio-first`、`api_base` 是 Studio。
- 改道组里 DGX 是第 2 级，那条 deployment 同样带 `upstream_compat` 声明。hook 按 deployment 改写（2026-11-25 起），
  降到 DGX 时照样改写，Studio 收到原样请求（[litellm-upstreams.md](litellm-upstreams.md) 坑 E）。
- 新增内部 key 时在 `/key/generate` 里带上同样的 `aliases`，`models` 里同时带上 `homelab/studio-first`
  （1.108 起少了它，改道名全部 403）。新发外发 key 不带 `aliases`，`models` 给 `homelab/dgx-first` 与 `studio/main`。
- 2026-12-05 改名（组 `homelab/qwen3.8-27b` → `homelab/studio-first`，`aliases` 加 `studio/main`）照上面的顺序做：先 push 新组、等 pod 换上，再 `/key/update` 7 把 key（回读确认没有指向旧组的），最后删旧组。

```bash
# 回读：哪些 key 带改道、白名单里有没有改道组（在 Postgres 里，git 看不到）
# 判据：带 aliases 的每一行 has_group 都是 t，且没有 has_aliases=f、has_group=t 的行（外发 key 不该有这个组）
kubectl --context oracle-k3s -n databases exec apps-pg-1 -c postgres -- psql -U postgres -d litellm -c \
  "select coalesce(key_alias, left(token,10)) k, aliases::text <> '{}' has_aliases, 'homelab/studio-first' = any(models) has_group, aliases
   from \"LiteLLM_VerificationToken\" where aliases::text <> '{}' or 'homelab/studio-first' = any(models) order by 1;"

# 给一把内部 key 加改道（整表替换：先 /key/info 看原值，原来有别的条目要一起带上）
curl -s -H "Authorization: Bearer $MK" -H "Content-Type: application/json" \
  -d '{"key":"<token>","aliases":{"studio/main":"homelab/studio-first"}}' \
  "$GW/key/update"
```

## 搜索：SearXNG 经网关（2026-12-09 起）

`litellm.yaml` 的 `search_tools` 里有一条 `searxng-search`，后端是集群内的 SearXNG（`searxng.personal-services.svc:8080`，仅集群内、
无认证，见 [services.md](services.md#searxng--仅集群内无认证)）。网关因此多出 Perplexity 形状的搜索接口：

```bash
# 本机任意目录；VK 是虚拟 key。tailnet 入口不经 Cloudflare WAF（非浏览器 UA 会被 1010 挡）
GW=http://100.107.166.37:31400
curl -sS -H "Authorization: Bearer $VK" -H "Content-Type: application/json" \
  -d '{"query":"cilium clustermesh"}' "$GW/v1/search/searxng-search"
# → {"object":"search","results":[{"title":…,"url":…,"snippet":…}, …]}
```

以下用线上同 digest 镜像（1.108.26）+ 现网 config + 三个 callback，本地对真实 SearXNG 实测（2026-12-09）：

- ☠️ **所有虚拟 key 默认都能调**（用户决定，没开 `general_settings.search_tool_deny_by_default`）。仅带模型白名单、没设任何搜索权限的 key
  （外发 key 的形状）实测 200；模型白名单不拦搜索。后果：外发 key 也能经网关用家宽出口搜索，SearXNG 自己不上公网正是为了不开这个口子。
  无 key 401。
- 收紧某把 key：搜索权限是 key 的 `object_permission.search_tools`，列表里没有 `searxng-search` 就是 403
  （`key_model_access_denied`，`Key not allowed to access search tool`）。实测的是 `/key/generate` 时带；
  `/key/update` 的语义没测，改之前先 `/key/info` 回读。团队级授权与「默认拒绝」开关的行为只见于官方文档，未实测。
- ⚠️ `/search_tools/list` 是管理员路由，虚拟 key 调它回错误，调用方得自己知道工具名 `searxng-search`。
- ⚠️ 每次约 20 条：SearXNG 不支持 `max_results`，LiteLLM 也不截断。结果要塞进模型上下文时记得自己截。
- ⚠️ spend log 里调用的 `call_type` 是 `asearch`、花费 0、按 key 别名归属，**没有客户端 IP**（`client_ip` 层对搜索也生效，
  但搜索的日志不记 IP）。要查谁在用，看 key 别名。
- 没接 `websearch_interception`：那是「对话请求带搜索工具时由网关替模型搜」，需要 DGX / Studio 上的模型稳定输出工具调用，没验证过。
- 改 `search_tools` 与改任何路由一样，靠 `checksum/config` 自动滚动重启（坑 C）。上线后用主密钥或带搜索权限的 key 打一次，
  不要只看 pod `Running`。

## ☠️ 坑 B：`/v1/models` 返回的是「这个 key 能访问什么」，不是 live config

拿虚拟 key 查 `/v1/models`，看到的是白名单过滤后的结果；改完配置用它自查会看到旧别名，从而误判「配置没生效」，
真实原因是坑 A。**验证配置有没有生效，只能用 master key**（本机任意目录，`MK` 取法见坑 A）：

```bash
curl -s -H "Authorization: Bearer $MK" https://llm.meirong.dev/v1/models \
  | python3 -c 'import sys,json; print([m["id"] for m in json.load(sys.stdin)["data"]])'
```

master key 看到新别名 = 配置已生效，问题在 key；master key 也看不到 = 配置还没进容器，往坑 C 查。

## ☠️ 坑 C：改了 ConfigMap 而 pod 不重启（已自动化，但要知道机制）

两个原因叠加：config 是 `subPath` 挂载（`/app/config.yaml`），subPath **不接收 ConfigMap 更新**；LiteLLM 只在启动时
读一次 config。不重启的后果是 ArgoCD `Synced`/`Healthy`，网关按旧路由表继续服务。两个 hook 的 `.py` 同理。

现由 pod 模板注解 `checksum/config`（hook 各有一个 `checksum/*-py`）自动化：内容一变哈希就变，ArgoCD 自然滚动重启。
CI 强制（`scripts/check-embedded-scripts.py` 的 `STAMP_ONLY`），机制见 [manifest-safety-checks.md](manifest-safety-checks.md) 的 E1。

⚠️ **别手改注解**：改完 config 在 `k8s/helm/` 跑 `just gen-embedded-scripts`。注解一旦被摘掉，静默失效原样回来。

## ☠️ 坑 D：跨集群形态（2026-12-20 迁到 oracle 后）

网关在 oracle，消费方大多在 homelab，所以多了一层「跨集群」的约束。方案文件已删，结论都在这里。

- **形态**：oracle 的 `litellm` Service 带 `service.cilium.io/global: "true"` + `shared: "true"`；homelab 的 `litellm` Service 是**无 selector 的影子**，
  带 `global` + `shared: "false"` + `affinity: "remote"`。homelab 里的工作负载继续写 `litellm.litellm.svc:4000`，Cilium 把它负载到 oracle 的 pod，清单一行不用改。
  先例：searxng（方向相反）、apps-pg-vault。
- **为什么集群内不走公网**：Cloudflare 免费档 100s 无响应就回 524，而 enrich 非流式、30 天内最长一次 1267s；默认 UA（`Python-urllib`）还会被 1010 挡。
- ☠️ **CNP 里 `toEndpoints` 不写集群标签就只匹配本集群**（`policy-default-local-cluster=true`）：对 oracle 的后端不生效，被静默丢包，客户端表现为超时。
  homelab 里有出口默认拒绝的消费方（`open-notebook-egress`、`openmaic-egress`、`jobs-sg-egress`）都带了 `io.cilium.k8s.policy.cluster: oracle-k3s` 的规则；
  **新增有出口默认拒绝的消费方要照写**。对端 oracle 的入口白名单同理，要放行带 `io.cilium.k8s.policy.cluster: homelab` 的来源。其余 ns 只有「拒私网段」的 guard，远端 pod 的身份不是 CIDR，不受影响。
- ☠️ **把「有 selector 的 Service」改成影子时，旧的 `Endpoints` 与 EndpointSlice 不会被清掉**：里面还留着已删后端的 IP，Cilium 当本地 backend 与 oracle 的并存，
  新连接约一半落进黑洞。同一次操作里要手工清：**先删 `Endpoints/litellm`，再删两个 EndpointSlice**（只删切片会被镜像控制器从 Endpoints 重建回来）。
  **验收要同一请求连打 8 次**，打一两次会漏掉。
- ⚠️ **mesh 断了 homelab 的消费方就失去网关**：`affinity: remote` 的本地兜底只在远端一个 backend 都没有时生效，隧道断了 Cilium 仍保留最后一次同步的远端 backend。
  所以 `clustermesh-alerts.yaml` 里三条「mesh 坏了」的规则是 critical。重建跑 `just helm connect-clustermesh`（[tailscale-network.md](tailscale-network.md)）。
- **数据库与凭据**：库在 oracle 的 `databases/apps-pg`（CNPG，`databases/litellm-tenant.yaml`）；Vault 的 role 叫 **`litellm-oracle`**——homelab 与 oracle 共用同一个 database 挂载，
  role 名全局唯一，同名会静默覆盖对方（实测过）。动态凭据 48h 刷新、7d 过期，Secret 带 Reloader 标签，所以**换凭据时网关会重启**。
  `SpendLogs` 迁移时没带，新库只留 14 天。
- **备份**：oracle 夜备逐库 `pg_dump` 出 `litellm.sql`（漏了会静默不备份，库租户要在 03:30 夜备前建好）。homelab 夜备里不再有 litellm。
  **没有回退路径**：homelab 的老库（连同 Vault 角色）2026-12-20 已删，要回去只能从 restic 里 12-20 03:00 之前的快照取 dump 重建，且那批快照会按保留策略滚掉。
- **算力与内存**：node0 到 DGX / Studio / M2 是 Tailscale 直连（homelab 的 k8s-node 到 DGX 只走 DERP 中继，所以搬过来）。oracle-k3s 只有 node0 一个节点，requests 余量很薄，
  之后在 oracle 加任何东西前先看 `free -m` 的 available。

## 上游与兼容层（在 litellm-upstreams.md）

网关背后各上游的事实拆在 [litellm-upstreams.md](litellm-upstreams.md)：「DGX 主力栈」（☠️ 对外别名与 DGX 实际跑的
模型刻意不一致）、「Mac Studio 上游」、思维链模型的小 `max_tokens` 陷阱、坑 D（codex 派 subagent 就 400）、
坑 E（DGX 回 400 的请求被兜底静默接走）、「哪些模型能免费用」。

## 每把 key 的用量与来源 IP（spend log）

每次调用（含失败）在 oracle `apps-pg` 的 `litellm` 库写一行 `LiteLLM_SpendLogs`：

| 列 | 内容 |
|---|---|
| `api_key` | key 的 sha256，不是原文 |
| `metadata->>'user_api_key_alias'` | 发 key 时给的 `key_alias`，没给就是空 |
| `"startTime"` / `model_group` / `call_type` / `status` | 时间、别名、路由、`success`/`failure` |
| `prompt_tokens` / `completion_tokens` / `total_tokens` | 用量。☠️ 别看 `spend`：自托管模型没有单价，全表 spend 都是 0 |
| `metadata->>'user_agent'` | 客户端 UA |
| `requester_ip_address` | 来源 IP，见下 |

- ⚠️ 不存对话内容（没开 `store_prompts_in_spend_logs`）。别为排障顺手打开，那会把外部使用者的 prompt 落进库。
- 没设 `maximum_spend_logs_retention_period`，行会一直留着，量级上不用管。
- `requester_ip_address`：公网调用记 Cloudflare 的 `CF-Connecting-IP`（真实客户端 IP，IPv6 客户端就是 IPv6；伪造不了），
  tailnet NodePort 记调用方的 `100.x`，集群内走 Service 记 pod IP。公网那条靠 `client_ip.py` hook 改写，为什么不用
  `general_settings.use_x_forwarded_for`、信任边界与防伪造实测都在它的文件头。
- ☠️ hook 上线（2026-10-03）前的行，公网调用一律是 `10.42.0.152`（k8s-node 的 CiliumInternalIP），补不回来。
- ⚠️ 被限流拒掉的 `/v1/responses` 请求，IP 是空串（LiteLLM 本身行为，与 hook 无关；chat 被限流的行有 IP）。
- hook 是否加载：每个 pod 首次改写打一条 WARNING，`kubectl --context oracle-k3s -n litellm logs deploy/litellm | grep client_ip`。

按 key × IP 看近 7 天用量（本机任意目录；没有别名的 key 显示哈希前 12 位，对照方法见坑 A）：

```bash
kubectl --context oracle-k3s -n databases exec apps-pg-1 -c postgres -- psql -U postgres -d litellm -c "
select coalesce(nullif(metadata->>'user_api_key_alias', ''), left(api_key, 12)) as key,
       requester_ip_address as ip,
       count(*) as calls, count(*) filter (where status = 'failure') as failed,
       sum(total_tokens) as tokens, max(\"startTime\")::timestamp(0) as last_seen
from \"LiteLLM_SpendLogs\" where \"startTime\" > now() - interval '7 days'
group by 1, 2 order by calls desc;"
```

## 发给外部的 key

⚠️ 存量 key 大多没有 `key_alias`，也都没设 rpm/tpm/并发上限（2026-10-03 盘点 18 把里 17 把无 alias）。
对外发 key 这样建（本机任意目录，`MK` / `GW` 见坑 A）：

```bash
curl -s -H "Authorization: Bearer $MK" -H "Content-Type: application/json" \
  -d '{"key_alias":"ext-<谁>","models":["studio/main"],"duration":"30d",
       "rpm_limit":60,"max_parallel_requests":2}' \
  "$GW/key/generate"
```

| 参数 | 为什么 |
|---|---|
| `key_alias` | spend log 聚合按它分组；必须唯一，重名直接拒绝 |
| `duration` | 到期自动失效，调用方拿到 401 `expired_key` |
| `rpm_limit` / `max_parallel_requests` | 超了回 429 `throttling_error`（同 digest 镜像本地实测过）。☠️ 别用 `max_budget` 限额：自托管模型 spend 恒为 0，限不住 |

- 吊销用 `/key/delete`（`{"key_aliases": [...]}` 或 `{"keys": [...]}`）。☠️ 删完别拿 `key/info` 核验：已删除的 key
  照样 200 并返回完整信息。看 `/key/list?key_alias=<别名>` 为空，或拿旧 key 调用得 401
  （[records/2026-10-26-litellm-keys-in-public-repo.md](../records/2026-10-26-litellm-keys-in-public-repo.md)）。
- 给使用者看的公开说明（不含密钥）→ [guides/llm-gateway-external-users.md](../guides/llm-gateway-external-users.md)。

## 消费方

| 消费方 | 用哪个别名 | 配置在哪 |
|---|---|---|
| 三台 Mac 的 Qwen Code 与 codex | 默认 `studio/main`（`LITELLM_VK` 带 `aliases`，Studio 首选、DGX 兜底），可指名 `dgx/main`。codex 默认（2026-12-19 起）**直连 DGX、不经网关**（经网关的大请求间歇 400，见 [litellm-upstreams.md](litellm-upstreams.md) DGX 表「传输」行），档位 `max`；`codex -p litellm\|studio` 经网关打 `studio/main`、档位 `high`（档位原样发到上游，见 [litellm-upstreams.md](litellm-upstreams.md)「推理档位经网关」）| `cd macbook/ansible && just llm-clients` 统一下发（2026-11-15 起；直连上游的旧 profile 已清掉，指名 M2 的 `mac` profile 2026-12-07 退役）|
| 本机任意 OpenAI 兼容客户端 | `studio/main`；出图 `m3/flux.2-klein-4b`（2026-12-22 起，要先加白名单）；出片 `m2/ltx-2.5-22b-q8`（无后端）| 读 `LITELLM_VK`；目前没有固定消费方，也还没有给 agent 配出图/出片 |
| 家人的 MacBook Air（`mba-m1`）的 Qwen Code | 只有 `studio/main`，专用 key `key_alias=mba-m1`（带 `aliases`，Studio 首选、DGX 兜底；rpm 60、并发 8，不过期），2026-12-05 起。并发 12-06 从 2 提到 8：机主同时开几个 Qwen Code 会话，2 路时大部分请求 429。不拿三台共用的 `LITELLM_VK` | key 原文在 Vault `secret/homelab/llm-clients`（字段 `mba-m1`）；`cd macbook/ansible && just llm-clients mba-m1` 写进那台的 `~/.secrets.sh` |
| Studio 受限 multica daemon（专用用户 `multica`，接 Telegram / 告警等不可信输入）的 Qwen Code | 直接请求 `homelab/studio-first`（Studio → DGX，不写具体模型），专用 key `key_alias=multica-restricted`（白名单只有这一组，另带同样的 `aliases`，好让上面的回读判据照旧成立；rpm 60、并发 4，不过期），2026-12-16 起。此前直连 Studio OMLX 的 Qwen3.8-27B、刻意不给网关 key；任务读得到这把 key，所以只给一组 | key 原文在 Vault `secret/homelab/multica`（字段 `studio_litellm_key`）；`cd macbook/ansible && just multica-studio` 写进该用户 `~/.qwen/settings.json` 的 `env`（0600）|
| k8sgpt（默认 `--backend openai`，唯一的后端）| `studio/main`（`LITELLM_VK`，改道 Studio → DGX）| `~/Library/Application Support/k8sgpt/k8sgpt.yaml`（本机）。⚠️ k8sgpt 实际按 2048 token 截断（无视 `maxtokens: 4096`），思维链模型想太久就 explain 为空（网关记 `success`、`completion_tokens=2048`，10 月 DGX 那次就是）。网关上没有关思考的别名可退：Studio 的 Qwen4-35B-A3B 实测一条 explain 连思考约 400 token，够用；换模型后 explain 变空，先查 spend log 是不是顶到 2048 |
| oracle 上的 calibre 元数据作业 | `studio/main`（2026-12-05 起；2026-12-20 起走集群内 `litellm.litellm.svc:4000`，此前经 homelab 的 NodePort；key 带 `aliases`，Studio 首选、DGX 兜底）。⚠️ 护栏没在 Studio 的 Qwen4-35B-A3B（12-05 起）上复验过，下次跑先 `DRY_RUN=1` | [清单内嵌脚本](../../cloud/oracle/manifests/calibre-metadata/metadata-llm.yaml) |
| xiaogpt（小爱音箱，homelab `personal-services`）| `studio/main`，专用 key `key_alias=xiaogpt`（带 `aliases`，改道后多了 DGX 兜底）| [xiaogpt.yaml](../../k8s/helm/manifests/personal-services/xiaogpt.yaml) 的 ConfigMap |
| Open Notebook（homelab `personal-services`）| `studio/main`（默认位与播客接线，2026-12-05 起；key 带 `aliases`，Studio 首选、DGX 兜底）+ OMLX 原名的 4 个别名（embedding / ASR / TTS×2：2026-12-08 起 Ming-3.0-tts 默认、CustomVoice 备选；原 chat 别名 12-07 已删），专用 key `key_alias=open-notebook`，2026-11-11 起 | [open-notebook.md](open-notebook.md)；key 由 provisioner 写进两个凭据 |
| exam-website 写作 AI 预批（homelab `personal-services`）| `studio/main`，专用 key `key_alias=exam-website`（带 `aliases`，Studio 首选、DGX 兜底；rpm 60、并发 1，不过期），2026-12-08 起。并发 1 与应用的串行 worker 一致。☠️ 发的是学生作文，白名单只放自托管别名，不得加 `openrouter/*`。Studio 不可用时由 DGX 作答，但应用的草稿表照样记 `studio/main`，分清谁答的要看 spend log 的 `api_base` | key 原文在 Vault `secret/homelab/exam-website`（字段 `llm_api_key`），ESO 注入；接线见 [exam-website.yaml](../../k8s/helm/manifests/personal-services/exam-website.yaml) 的 `LLM_*` |
| OpenMAIC（homelab `personal-services`，2026-12-13 起）| 对话 `homelab/dgx-first`（12-19 前叫 `qwen3.8-flash-next-tp2`；不带 `aliases`：DGX 首选、Studio 兜底）、TTS `mlx-community__Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit`（默认音色 serena；Ming 在句中乱停顿，12-13 换掉，白名单里还留着）、ASR `mlx-community__Qwen3-ASR-1.7B-8bit`、出图 `m2/qwen-image-2.1-turbo`、出片 `m2/ltx-2.5-22b-q8`（借 OpenMAIC 的 `openrouter-video` 适配器，形状与 `/v1/videos` 相同），专用 key `key_alias=openmaic`。白名单只放自托管别名 | [openmaic.yaml](../../k8s/helm/manifests/personal-services/openmaic.yaml) 的 ConfigMap `openmaic-config` |
| jobs-sg enrich（homelab `jobs-sg`）| `dgx/main`（刻意不带兜底，2026-12-05 起），专用 key `key_alias=jobs-sg`，2026-11-11 起 | [jobs-sg-enrich.md](jobs-sg-enrich.md) |
| 外部使用者（UI 账户 `ext-team-1`）| 5 个自托管别名（12-05 加 `studio/main`、删两个 DeepSeek）+ 17 个 OpenRouter `:free` 模型。不带 `aliases`：DGX 首选 | Postgres（账户与 key 各一层白名单），见「发给外部的 key」|
| M2 / Studio 上的 magpie（`homelab` provider）| `studio/main`（magpie 的 `group/qwen` 唯一成员；组 id 是历史名，换栈没改，免得每个 agent 重设。三把 magpie key 都带 `aliases`，Studio 首选、DGX 兜底，降级由网关做）。⚠️ magpie 0.1.1572 的暴露列表是显式勾选的，网关新名字要 playbook 显式暴露，另暴露若干 `openrouter/*` | 每台一把（`key_alias` 为 `m2-magpie` / `studio-magpie`），值在 Vault `secret/homelab/magpie`，`cd macbook/ansible && just magpie` 下发。☠️ 别写进 playbook：[泄露复盘](../records/2026-10-26-litellm-keys-in-public-repo.md) |

⚠️ 三台 Mac 的消费方全部读同一个 `LITELLM_VK`（chezmoi 写进各自的 `~/.secrets.sh`），坑 A 一旦发生是全体受影响。
