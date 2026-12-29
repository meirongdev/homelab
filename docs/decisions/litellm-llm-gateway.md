# LLM 网关迁移到 LiteLLM（双自托管来源）

> 日期: 2026-08-01（2026-08-16 实施，纳入 Mac OMLX 第二上游）
> 状态: ✅ 已实施
> 生效事实与运维坑（虚拟 key 白名单 / 配置生效路径 / 上游可用性）:
>   [reference/litellm-gateway.md](../reference/litellm-gateway.md)
> 修订: 2026-08-25：Mac 兜底模型由 `Qwen3.6-35B` 换为 `Ornith-1.5-35B-A3B`，
>   网关别名 `mac/qwen3.6-35b` → `mac/ornith`（下方 Decision 记录的是 2026-08-01 的原始决策，
>   不改写；换型理由与实测见本文件末尾「2026-08-25 修订」）。
> 修订: 2026-09-02：DGX 主力模型由 `DeepSeek-V4-Flash` 换为 `Qwen3.8-Flash-Next`（NVFP4），
>   别名 `custom_dgx/deepseek-v4-flash` / `deepseek-v4-flash` →
>   `custom_dgx/qwen38-flash-next` / `qwen38-flash-next`。换栈由上游 nv-dgx-spark 单方面做出，
>   本仓库只是跟着改引用；生效事实见
>   [reference/litellm-upstreams.md](../reference/litellm-upstreams.md) 的「DGX 主力栈」，
>   换栈理由与压测在 nv-dgx-spark 仓库。本文件的 Decision 仍不改写，见末尾「2026-09-03 修订」。
> 修订: 2026-09-19：DGX 主力栈由 `Qwen3.8-Flash-Next` 换为 `Qwen3.8-27B-Uncensored`
>   （NVFP4 + **SGLang** + DFlash2，单节点），别名 → `custom_dgx/qwen3.8-27b-sglang` /
>   `qwen3.8-27b-sglang`。☠️ **这次连 `api_base` 一起变**（`:8000` → `:8888`）—— 上一次
>   换栈端点没动，于是"端点是常量"这个隐含假设进了本仓库的多处注释与运行簿，这次被打脸。
>   命名约定（下方 2026-09-03 修订）经受住了第二次检验，**不改**。
> 修订: 2026-09-19（二）：☠️ **本决策的"双自托管来源 fallback"从落地起就没有真正生效**。
>   兜底一直声明在模型条目的 `litellm_params.fallbacks` 里，而 LiteLLM 只认顶层
>   `router_settings.fallbacks`；放错位置时它被当成 SDK 级 fallback，拿裸别名去找 provider，
>   主上游一挂就回 `LLM Provider NOT provided ... You passed model=mac/ornith`。
>   已用线上同 digest 镜像 + 真实渲染配置实测并修复，**Decision 本身（DGX 主 + Mac 兜底、
>   严格主→兜底、不做双向均衡）不变**，变的只是声明位置。复现、对照表与"400 不该兜底"
>   见 [records/2026-09-19-litellm-fallbacks-never-active.md](../records/2026-09-19-litellm-fallbacks-never-active.md)。
> 修订: 2026-11-11：Decision 里「**网关只接对话/生成模型**，embedding/STT/TTS 仍由 Open Notebook 直连 Mac」
>   与「jobs-sg 直连 DGX」**作废**：集群内的推理请求统一走网关。动因是网络策略
>   （[plans/2026-11-10-cilium-network-policy.md](../plans/2026-11-10-cilium-network-policy.md) §11-3）：
>   直连要给 personal-services、jobs-sg 开 tailnet 例外，而 except 不能限定端口，同 ns 的任何 pod 都能连 DGX / M2
>   的任意端口；经网关后这两个 ns 只放行 litellm:4000、碰不到 tailnet，并多了按 key 的用量计量。
>   Mac 的 embedding / TTS / ASR 经网关实测可用（TTS 出 WAV 再送 ASR 转写一字不差）。
>   open-notebook 的 Mac 别名按 OMLX 原名建（它的模型改名要删了重建），jobs-sg 用不带兜底的 `custom_dgx/` 别名
>   （它的模型名是缓存键）。生效事实见 [reference/litellm-gateway.md](../reference/litellm-gateway.md) 的消费方表。
> 修订: 2026-11-15：兜底由 M2 的 `mac/ornith`（Ornith-1.5-35B-A3B）换成 Mac Studio 的 `studio/qwen3.8-27b`
>   （用户决定）。Decision 的形状不变（DGX 主 + Mac 兜底、严格主→兜底），换的只是哪台 Mac。换前经网关实测：
>   Studio 接得住 DGX 现在接的全部请求形状（`reasoning_effort` 七档、对话中间的 system、工具调用，chat /
>   responses / messages 三条路），上下文同为 262k；池天花板 ~106G、模型常驻，没有 M2 那种换入换出期间回
>   `is busy` 的故障模式。代价两条：OMLX 不校验 `reasoning_effort`，裸别名上的参数级 400 全被兜底吞掉；
>   兜底流量与 xiaogpt 等指名调用挤同一个进程。M2 的别名全部保留，只是不再进兜底链。
>   生效事实见 [reference/litellm-upstreams.md](../reference/litellm-upstreams.md) 的「Mac Studio 上游」。
> 修订: 2026-11-15（二）：「严格主→兜底」从**两级 + 手工切换**改为**三级自动降级**（用户要求故障时自动切换、
>   保证基本可用）。同日 DGX 宕机时还得人手把裸别名改指 Studio、恢复后再改回；现在裸别名是同组三条 deployment
>   （`order` DGX → Studio → M2）+ 后台健康检查剔除，宕机和恢复都不用动配置，M2 重新进链当第 3 级。
>   弃用 `router_settings.fallbacks` 的原因是实测：它挂的是单上游组，没有冷却，主上游整机离线时**每个请求**
>   要先挨约 406s 才降级；健康检查剔除后同一场景 0.3s。语义仍是严格主→降级、不做均衡（DGX 健康就只打 DGX）。
>   生效事实与实测表见 [reference/litellm-gateway.md](../reference/litellm-gateway.md)「自动降级」。
> 修订: 2026-11-15（三）：首选按**调用方**分开（用户决定）：给出去的 key 仍是 DGX 首选、Studio 兜底；homelab 内部
>   反过来，Studio 的 Qwen3.8-27B 首选、DGX 兜底，M2 两边都是第 3 级。两边请求同一批名字，所以按 key 分：内部 key 带
>   LiteLLM 的 key 级 `aliases`，改道到新组 `homelab/qwen3.8-27b`，客户端不改。代价是又一处路由事实落在 Postgres
>   （与 key 白名单同类），换栈改名时 `aliases` 的键要跟着改，否则静默不改道。没选的两条：按名字分（两边用的是同一批
>   名字，分不开）；改内部客户端去调新名字（要动 Mac / magpie / open-notebook / calibre 四处配置，且 open-notebook 的
>   模型改名要在 UI 里删了重建）。生效事实见 [reference/litellm-gateway.md](../reference/litellm-gateway.md)「按 key 分首选」。
> 修订: 2026-12-05：Studio 的网关名字不再带模型（用户决定）：指名别名 `studio/qwen3.8-27b` → `studio/main`，内部改道组
>   `homelab/qwen3.8-27b` → `homelab/studio-first`。起因是同日 Studio 后端换成 Qwen4-35B-A3B，带模型的名字每换一次模型
>   就要改白名单、`aliases`、四处客户端。代价：名字看不出模型，要看响应头 `x-litellm-model-name` 或 `/v1/model/info`。
>   旧名留作兼容别名，spend log 连续两周无调用再删。DGX 那几个带模型的名字（`DeepSeek-V4.1-Flash-1017` 等）没动。
> 修订: 2026-12-05（二）：`DeepSeek-V4.1-Flash-1017` 与 `custom_dgx/DeepSeek-V4.1-Flash-1017` 从网关删掉，**不留兼容**（用户决定）。
>   DGX 11-17 起跑的就是 Qwen3.8-Flash-Next，这两个名字名不副实了半个月；外发 key 14 天里只调过 1 次裸名，实际都用
>   `qwen3.8-flash-next-tp2`。只打 DGX 不降级改用新名 `dgx/main`（不带模型，与 `studio/main` 对称）；内部消费方改用 `studio/main`，
>   它们的 key 带 aliases，原来请求 DeepSeek 时也改道到 `homelab/studio-first`，路由行为不变。没选：留兼容别名（用户明确不要）。
> 修订: 2026-12-07：M2 不再提供对话模型（用户在 M2 上删掉了 Ornith 等全部对话模型，OMLX 只留 embedding / TTS / ASR；
>   另起的 mlx-serve 只跑图像 / 音乐生成，未接入网关）。两个降级组去掉第 3 级 M2，回到两级（DGX ↔ Studio，按调用方分首选不变）；
>   `mac/ornith`、`mac/ornith-fast` 与对话模型原名别名删除，不留兼容（没有可指向的模型）。代价：DGX 和 Studio 同时不可用时
>   对话请求直接失败；不再有关思考的别名，k8sgpt 改用 `studio/main`（实测思考长度在它的 2048 截断之内）。
> 修订: 2026-12-07（二）：M2 的 mlx-serve 接进网关，文生图 `m2/flux.2-klein-4b`（用户决定）。M2 不跑对话，
>   10 月 Studio 出图撤下的原因（抢对话的 GPU）在这里不成立。这是第一个要真 key 的自托管上游：mlx-serve 只听回环、
>   经 `tailscale serve` 转发，回环默认免 key，所以开了 strict；key 在 Vault，M2 与网关各取一份。只进 `LITELLM_VK` 的白名单，
>   外发 key 不给。没接：Qwen-Image-2.1-Turbo（现有内存天花板下装不进）、ACE-Step 作曲（不是 OpenAI 接口）。
> 修订: 2026-12-09：Qwen-Image-2.1-Turbo 接进网关（`m2/qwen-image-2.1-turbo`，用户决定），M2 上唯一能画中文字的出图模型。
>   代价在 M2 的内存分配：mlx-serve 17G → 19G（它的预检要 ~18.8G），OMLX 10G → 8G（4 个语音 / embedding 小模型合计约 8.4G，
>   同时都在用时会有一个被换出），合计仍是 27G wired 上限；另外它驻留时出片必失败。白名单同 FLUX，只进 `LITELLM_VK`。
> 修订: 2026-12-09（二）：`m2/flux.2-klein-4b` 撤出网关（用户决定），出图只留 `m2/qwen-image-2.1-turbo`，`LITELLM_VK` 白名单同步去掉。
>   代价：不要字的配图也要等约 120s（FLUX 1024² 约 45s），经 Cloudflare 必 524，只能走 tailnet NodePort。
> 修订: 2026-12-19：外发的名字也不带模型（用户决定）。DGX 当天换成 DeepSeek-V4.1-Flash-1214，外发首选 `qwen3.8-flash-next-tp2`
>   名不副实；改名 `homelab/dgx-first`（与 `homelab/studio-first` 对称：前者 DGX → Studio，后者 Studio → DGX），旧名删掉、
>   **不留兼容**（用户明确「完全去掉」）。从此对客户端的名字全部不带模型（`dgx/main`、`studio/main`、两个 `homelab/*-first` 组），
>   换模型只改 deployment，白名单、`aliases`、客户端都不动。没选：让外发 key 请求 `dgx/main` 再用 key 级 `aliases` 改道到两级组
>   （名字更短，但每把外发 key 多一份 git 管不到的改道状态，新发 key 漏带就静默没有兜底）。代价：仍在用旧名的外发客户端
>   在改配置前会报错。
> 修订: 2026-12-22：M3 的 FLUX.2 klein 4B 4-bit 接进网关（`m3/flux.2-klein-4b`，用户决定），撤销 12-09 对 klein 的撤出。
>   起因：M2 损坏下线，M3 的 18G 装不下 Qwen-Image-2.1，网关的文生图没了后端；klein 4.3G 装得下。代价：画不了中文字（实测乱码），
>   M3 上与 OMLX 共用内存（各 6G 上限）。白名单仍在 Postgres，只进 `LITELLM_VK`，要手动加。
> 修订: 2026-12-23：别名由 `m3/flux.2-klein-4b` 改叫 `macpro/flux.2-klein-4b`（按机器角色命名、不带芯片代数，用户决定；做法同 `studio/main`）。
>   M2 的两条路由 `m2/qwen-image-2.1-turbo`、`m2/ltx-2.5-22b-q8` 随 M2 删除（上游已不存在）；OpenMAIC 出图改指 klein、不再配出片。
>   代价：中文字画不出来（Qwen-Image 那条路没了）；视频生成在网关里没有后端。
> 修订: 2026-12-29：Studio 后端由 Qwen4-35B-A3B 换为 Muse Glimmer 1.5（用户决定），对外名字不变。代价：中文解码与预填充慢约 4 倍，
>   思考关不掉（封顶紧的消费方要带 `low`）。Qwen4 权重留在 Studio 作回退。

## Context

homelab LLM 网关（llm.meirong.dev）原为一个自托管的 LLM 网关。其配置（enforce 开关/路由/
虚拟 key）存 PVC-SQLite，管理面无鉴权需 oauth2-proxy+ZITADEL 配套，且该旧网关实际未被使用，已于
2026-08-08 独立退役。

用户考虑换 LiteLLM 的契机是"Rust 重写"，但核实：截至 2026-08-01 Rust 网关只覆盖 `/v1/realtime`，
生产 proxy 仍是 Python。

本仓库有两个**自托管推理源**，都可从 homelab 控制面直连（Open Notebook 已生产验证接线）：
- **DGX Spark vLLM**（`100.97.87.120:8000`，`deepseek-v4-flash`，1M ctx）：跨境共享节点（SG↔CN，DERP hkg，RTT 66–83ms），常驻但他人机器、无告警、不可控。
- **MacPro M2 OMLX**（`100.89.15.120:8000`，`Qwen3.6-35B`，262k ctx）：境内低延迟但**笔记本无 SLA**（电池/合盖/负载可能掉）。

两者互不能全信，需要一个网关统一入口 + 自动 failover。

## Decision

- 用 **LiteLLM proxy**（v1.94.1，官方 Python proxy）替换旧 LLM 网关，hostname 不变（`llm.meirong.dev`）。
- **配置进 git**（config.yaml 的 ConfigMap），keys/spend 落同集群 Postgres（2026-08-25 起是共享实例 `databases/apps-pg` 的 `litellm` 库；此前为本 ns 自带的 `litellm-pg`）。
- **砍掉 oauth2-proxy/ZITADEL client**：LiteLLM 管理面**自带认证**（`UI_USERNAME/UI_PASSWORD`，
  Vault→ESO），符合 security.md「自带认证」矩阵。备选（保留 oauth2-proxy 复用旧的 oauth2-proxy client）因双重登录
  +维护面被否决。
- **双自托管来源 fallback：DGX 主 + Mac 兜底**。config.yaml 里 `deepseek-v4-flash`（逻辑名）声明
  `fallbacks: ["mac/qwen3.6-35b"]`，DGX 不可达时自动切 Mac；Mac 也作为独立 `mac/qwen3.6-35b` 模型，
  供想绕开 fallback 的消费方直接指名。**不做双向均衡**（Mac 是笔记本，不该平摊生产性对话流量）。
- **网关只接对话/生成模型**，不接 Mac 的 embedding/STT/TTS/rerank（那些仍由 Open Notebook 直连 Mac）。
- 不接入 Rust ai-gateway（仅 `/v1/realtime`）。
- 镜像按 digest 钉死（v1.94.1 + postgres:17-alpine，amd64）。

## Consequences

- +一个 Postgres 运行时依赖（单副本 local-path，restic 通过 `pg_dump` 兜底，H4 白名单）。
- admin UI 由强口令（Vault 生成）而非 SSO 守护；单用户 + CF WAF 威胁模型下可接受。
- 网关**必须钉在控制面**：只有控制面的 netmap 里有 DGX/Mac，worker-106 是
  tagged-device 看不到这两个源；钉在 worker 既连不上上游、又会在 3G VM 上 OOM（实测）。
- Python proxy 内存占用比旧 LLM 网关（Go）高：limit 需 ≥2Gi（1Gi 实测首启跑 Prisma migration 时 OOMKilled）。
- 双自托管来源 fallback（替代原"双 DGX"设想）由 LiteLLM 原生 `fallbacks` 承载。
- 消费方（本机 codex）改用 `--profile litellm`，旧网关的 virtual key 迁移为 `LITELLM_VK`；
  可选 `--profile mac` 显式用 Mac 兜底模型。

## 相关文档

- [cluster-placement-for-new-services](cluster-placement-for-new-services.md)（落点判据）
- [dgx-clustermesh-not-adopted](dgx-clustermesh-not-adopted.md)（DGX 网络边界）
- `/docs/reference/open-notebook.md`（双上游接线唯一真相源）

## 2026-08-25 修订：Mac 兜底模型换成 Ornith-1.5-35B-A3B

**换型理由不是「Qwen3.6 有 bug」**，而是它思考得太多，在小 `max_tokens` 下必然被截断：

思维链模型的 `reasoning_content` 切分依赖 `</think>` 闭合标签。token 用完时标签不会出现，
OMLX 的 parser 就失去切分依据，**把整段思维链原样放进 `content`**：不报错、不告警，
只是答案变成一坨思考过程。实测（同一提示词，`max_tokens=4096`）：

| 模型 | finish_reason | completion | content | reasoning_content |
|---|---|---|---|---|
| Qwen3.6-35B-A3B | `length` | 4096（截断） | 8438 字符（思维链） | 字段消失 |
| Qwen3.6-35B-A3B（`max_tokens=16384`）| `stop` | 3761 | 232 字符 | 9485 字符 ✅ |
| Ornith-1.5-35B-A3B | `stop` | 278 | 298 字符 | 813 字符 ✅ |

⚠️ **Ornith 并没有消除这个失效模式**，只是把触发概率降下来：给它一个需要深想的设计题
（多集群 Postgres 故障转移），同样 `max_tokens=4096` 下它一样 `finish_reason=length`、
一样把 16362 字符思维链漏进 `content`。**结构性的解只有两条**：把 `max_tokens` 给够，
或者走 OMLX 的 `fast` profile（`enable_thinking: false`，两个模型都已建好，
暴露为 `<model>:fast`，与基础模型共用同一份驻留权重、不触发换入换出）：
网关已把它接成别名 **`mac/ornith-fast`**，k8sgpt 用的就是这条。

☠️ **只暴露一个 Mac 35B**：OMLX 池天花板 30GB 装不下两个（Qwen3.6 19.95GB + Ornith 19.08GB
= 39.03GB）。两个别名并存 = 交替调用持续换入换出，按 `load_seconds_per_gb ≈ 0.88` 每次
~18s，期间 OMLX 对请求回 `is busy`（这台机器的头号故障模式，见
[reference/omlx-inference-metrics.md](../reference/omlx-inference-metrics.md)）。
Qwen3.6 仍在盘上、仍可直连 OMLX 指名调用，只是不再从网关暴露。

Mac 侧的 `is_default` 已于 2026-08-25 指向 Ornith，因此**不带模型名**的 OMLX 调用
（直连 OMLX 的客户端）也随之切换。


---

## 2026-09-03 修订：DGX 主力换成 Qwen3.8-Flash-Next

决策**不变**（双自托管来源 + 严格的"主→兜底"单向 fallback + 别名与裸 vLLM 同名），
换栈本身也不是本仓库的判断 —— 上游 nv-dgx-spark 把 :8000 换了模型，旧名直接从
`/v1/models` 消失，跟着改引用是唯一选项。这里只记两件对以后决策有影响的事：

1. **本文件 Context 里「DGX = 1M ctx」这条依据失效了**（新栈 `max_model_len=262144`）。
   按它做过长上下文规划的下游要重算，已知受影响的是 Open Notebook 的长上下文角色。
   同理 NVIDIA 侧曾按"与 DGX 主力同款"选兜底候选的思路也失效了。
2. **"别名与裸 vLLM 同名"这个选择的代价被量化了一次**：一次改名要动 5 处配置
   （网关清单 / jobs-sg 直连 / Open Notebook 接线 / oracle calibre 作业 / 告警与面板注释），
   外加 **8 把虚拟 key 的白名单**（16 把里有 8 把引用了 DGX 别名，见
   [reference/litellm-gateway.md](../reference/litellm-gateway.md) 坑 A）。
   当初图的是"下游换 base_url 就能绕过网关"，代价就是上游动一次模型，本仓库要跟着扫一遍。
   **下次再改名仍然按真实模型名命名**（不要为了少改一处就把别名做成与模型无关的稳定名 ——
   那会让"清单说 deepseek、实际给 Qwen"这种谎话进网关）。
