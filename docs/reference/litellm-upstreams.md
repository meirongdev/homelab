# LiteLLM 网关的上游与兼容层

> Last updated: 2026-12-23
> Status: 生效事实
> Scope: 网关背后各上游的生效事实（DGX 主力栈、Mac Studio、思维链模型的共性陷阱、OpenRouter 免费档），
> 以及两个兼容 hook（坑 D `codex_compat`、坑 E `upstream_compat`）。2026-11-25 从
> [litellm-gateway.md](litellm-gateway.md) 拆出；网关本身的配置生效路径、key 白名单（坑 A–C）、路由与消费方仍在那篇。

> ⚠️ **2026-12-22 M2 损坏下线**：下面「M2 文生图」「M2 文生视频」两节，以及 OMLX 的 embedding / TTS / ASR 别名（见 [litellm-gateway.md](litellm-gateway.md)），上游都指着 M2（`100.89.15.120`），
> 下面写 M2 的几节里，**embedding / TTS / ASR 四个别名的上游已换成 M3**（`100.97.3.5:8000`，同名模型，别名与模型 ID 不变）：`litellm.yaml` 的 `api_base`、oracle `litellm` 的 egress 策略、Tailscale ACL（node0 与 k8s-node / worker → m3 `tcp:8000`）、Prometheus 的 `omlx-*` 抓取都已指向 M3。☠️ 上线顺序有依赖，缺一个就是静默不通：M3 上 `just firewall mbp-m3-pro`（放行 OMLX 的 Python.app，否则 Tailscale 进来的连接挂起超时）、`just power mbp-m3-pro`（禁睡眠，否则它一睡四条同时断）、`just tailscale apply`（ACL），再 push 让 ArgoCD 同步 LiteLLM。
>
> 文生图的可用上游现在是 M3 的 FLUX.2 klein（见「M3 文生图」一节）；下面 M2 的文生图、文生视频两节**没有可用上游**：Tailscale ACL 里 node0 → M2 的授权已删，egress 也不再放行 M2 的 IP（请求立刻被拒），M3 的 18G 装不下 Qwen-Image-2.1 与 LTX；路由保留是因为 OpenMAIC 的配置还引用它们，等迁到新主机或整体退役，两节正文保留作为参考。

## DGX 主力栈：DeepSeek-V4.1-Flash-1214（TensorFold Zig 双机 TP=2，2026-12-19 起）

上游 `~/projects/meirongdev/nv-dgx-spark` 单方面换栈，本仓库只跟着改引用；本节是本仓库关于该上游的唯一真相源
（换栈理由与压测在上游仓库）。☠️ 再换模型或回滚，照
[runbooks/dgx-model-swap-homelab-followup.md](../runbooks/dgx-model-swap-homelab-followup.md) 走（改哪几处、为什么必须动 key、
哪些阈值要重估、怎么验收，改本节也是其中一步）。减负方案
[plans/2026-09-03-dgx-model-swap-optimizations.md](../plans/2026-09-03-dgx-model-swap-optimizations.md) 📐 未实施，门禁还不存在。

**对客户端的名字**（2026-12-05 起）：`dgx/main` 只打 DGX、不降级（名字不带模型，DGX 换模型只改 deployment）；
`homelab/dgx-first` 是 DGX → Studio 两级（外发 key 的首选；12-07 前还有第 3 级 M2）。这个组 12-19 前叫 `qwen3.8-flash-next-tp2`
（11-17 → 12-19 那个 Qwen 栈的 served name）：12-19 换栈先只改了 deployment，同日用户决定外发的名字一律不带模型，旧名删掉、不留兼容。
从此对客户端的名字全部不带模型，DGX 换模型只改三条 DGX deployment 的 `model:`。2026-11-15 上游换成 DeepSeek-V4.1-Flash-1017（TensorFold）时网关跟着
建了 `DeepSeek-V4.1-Flash-1017` 与 `custom_dgx/DeepSeek-V4.1-Flash-1017`；11-17 13:43 上游换回 Qwen3.8-Flash-Next 后这两个
名字名不副实了半个月，12-05 用户决定直接删掉、不留兼容，消费方改用 `dgx/main` / `studio/main`。
判断 DGX 现在跑什么只看 `/v1/models`：上游 checkout 的 `stacks/PRIMARY` 与现网对不上过（2026-11-25 仍写 `dsv41`）；
12-19 两者一致（`dsv411214`）。

| | |
|---|---|
| 模型 / 引擎 | DeepSeek-V4.1-Flash-1214（EXL3 2.92bpw 权重，MiaAI-Lab v1.4.5 配方），TensorFold Zig（`tensorfold:server_info` 报 1.4.2），双机 TP=2，DSpark 草稿做投机解码 |
| served name | `DeepSeek-V4.1-Flash-1214`（上游栈 id `dsv411214`）。☠️ TensorFold 什么 model 名都收（`whatever` 也 200），「请求成功」证明不了别名指对了，判据只有 `/v1/models` |
| 端点 | 消费方一律打 `100.97.87.120:8001/v1`：S1 上的 nginx 缓冲入口，先收完请求体再经 loopback 转给引擎 `:8000`（引擎端口随栈变，入口由 nv-dgx-spark 仓库的 `make ingress-install` 跟上）。网关三条 DGX deployment 与 codex 的 `DGX_DIRECT` 都已改打 `:8001`（2026-12-19）|
| 传输 | ☠️ homelab 与 M5 到两台 DGX 都**没有 Tailscale 直连**，走 DERP 中继（`tailscale ping` 显示 `via DERP(…)`），上传慢且波动大（同一天测到 8–120 KB/s）。S1 是硬 NAT，两个公网出口 IP、没有 IPv6，打不通。TensorFold 读请求体限时 **30 s + 体积 ÷ 64 KiB/s**（写死，无旗标），直打引擎 `:8000` 时传不完就回 400 `incomplete request body`，codex 长会话（每轮重发整段历史，数百 KiB 起）最容易撞上。`:8001` 只限两次读之间停顿 ≤ 300 s、不限总时长，所以改打 `:8001` 就不再撞读体时限，但慢上传仍让每轮多等。判别：发大 `input` + `reasoning.effort: "bogus"`，回「reasoning_effort must be …」= 读完了，回 `incomplete request body` = 没读完，不占 GPU |
| 上下文 | **按 512k 用**（用户口径）。引擎 `/v1/models` 自报 `max_model_len` 1048576，但 KV 池共 2M token、4 路并发，每路只摊到 512K（上游 recipe 的 `POOL_TOKENS`）；网关三条 DGX deployment 声明 `max_input_tokens: 524288` 盖掉自报值（2026-12-19）|
| `reasoning_effort` | 七档全收：`none` / `minimal` / `low` / `medium` / `high` / `xhigh` / `max`（12-19 逐档实测 200，`bogus` 的 400 原文也列这七档）。`none` 真能关思考（推理 0 字）。所以三条 DGX deployment 不再声明 `upstream_reasoning_efforts`（坑 E）|
| 中间的 system 消息 | 收（12-19 实测：chat 与 `/v1/responses` 都 200），不再声明 `upstream_system_first` |
| 关思考 | `chat_template_kwargs {"enable_thinking": false}`、`{"thinking": false}`、`reasoning_effort: none` 三种都生效（12-19 实测：推理 0 字、2 个 completion token）。默认开思考，思维链在 `reasoning_content`；`usage.completion_tokens_details.reasoning_tokens` 有值 |
| 看图 / 工具调用 | 都行（12-19 直连实测：左蓝右黄的 PNG 答对；带 `tools` 回 `finish_reason=tool_calls`）|
| 速度 | 单流 decode 约 58 tok/s（800 token 三次 13.7–14.0s，草稿接受率约 0.6），短提示首字约 0.15s（直连，不含网关）|
| 并发 | `tensorfold:lanes` = 4，第 5 路起在引擎里排队。jobs-sg 的 `LLM_CONCURRENCY` 是 4，正好占满（[ROADMAP](../ROADMAP.md) 第 9 条那个「换回 vLLM 后要不要调回 8」的问题随之消失）|
| 冷启动 | 上游 `STACK_LOAD_TIME`：首次 567.8s（含写 prepared 缓存），之后预计 1–2 分钟 |
| 指标与告警 | `tensorfold:*`（与 11-15 那版同前缀）。⚠️ Zig 版**不导出** `tensorfold:pair_stalled` / `pair_broken` / `pair_busy_ms` / `pair_stall_ms` / `pair_failed` / `service_refused`（12-19 抓 `/metrics` 实测），`DgxSparkInferenceStuck` 的 rank 对分支和面板上对应几格因此恒空；其余告警用到的指标都在 |
| 起停 / 换栈 / 回滚 | 只用上游的 `make restart` / `make switch TO=<stack-id>`（`make stack-check` 列出可选）。集群内消费方（jobs-sg、open-notebook、oracle calibre）都经网关：别名名字不变时只改网关的上游；集群外唯一的直连方是三台 codex 的默认（`llm_clients.py` 的 `DGX_DIRECT`），换模型不用动、换端点要改；别名改名时消费方与 [litellm-gateway.md](litellm-gateway.md) **坑 A 的 key 白名单**一起改 |

上一个栈 Qwen3.8-Flash-Next（vLLM，11-17 → 12-19；档位只收四档、中间的 system 400、`max_model_len` 409600）与更早的
DeepSeek-V4.1-Flash-1017 / TensorFold 那三天（11-15 ~ 11-17）的实测表对现网不适用，只留在 git 历史
（`git log -p -- docs/reference/litellm-upstreams.md`、`git show 0fc3f02:docs/reference/litellm-gateway.md`）。换回哪个栈都照 runbook 重测，别照抄。

- ✅ 经网关能传推理档位：chat 的 `reasoning_effort` 一直可以；`/v1/responses` 的 `reasoning.effort` 与 `/v1/messages` 的
  `thinking` 要靠 `model_info` 的 `supports_reasoning`（2026-11-26 起，见「推理档位经网关」）。想看 DGX 对档位的 400 原文（换栈后核档位集合就靠它），
  对 `dgx/main` 传一个**不认识的值**，比如 `"bogus"`：声明了档位集合的栈上，`high` 这类已知档位会先被
  `upstream_compat` 改写（坑 E；12-19 起 DGX 没有声明，传什么就原样到 DGX）。
- ☠️ **两级组上，参数错误会被降级悄悄吞掉**：DGX 回 400 → 第 2 级 Studio 接受这个参数 → 200，只有响应头
  `x-litellm-model-api-base` 看得出换了上游。Studio 的 OMLX 从不因档位报错（连 `bogus` 都 200，见「Mac Studio 上游」），
  所以**任何**档位错误都会被吞。
  调参数用 `dgx/main`（只打 DGX、不降级）。机制见 [litellm-gateway.md](litellm-gateway.md)「自动降级」，Qwen 栈上的实例见坑 E。

## Mac Studio 上游：`studio/main`

| | |
|---|---|
| 别名 → 上游 | `studio/main` → `openai/Qwen__Qwen4-35B-A3B` @ `100.98.220.75:8000/v1`（2026-12-05 起；此前是 `Qwen3.8-27B-MLX-4bit`）。名字不带模型（用户决定）：Studio 换模型只改指向 Studio 的三条 deployment 的 `model:`，白名单、`aliases`、客户端都不动。旧名 `studio/qwen3.8-27b` 是兼容别名，上游一致，spend log 连续两周无调用再删 |
| 机器 | Mac Studio M5 Max / 128G，OMLX 0.8.7（2026-12-19 核）；内存守卫 `balanced`，进程天花板约 102G |
| 模型 | Qwen4-35B-A3B（MoE，VLM，`/v1/models` 报 1M ctx；实际是 mlx-community 的 oQ4e 混合精度 4-bit 包，权重 35.2 GB，2026-12-22 核对），目录 `~/.omlx/models/Qwen__Qwen4-35B-A3B/`（平铺目录，所以 ID 带 `org__`；放在 `<org>/<name>/` 下的 ID 是裸名，换模型前先看 `/v1/models` 原文）。思维链分离到 `reasoning_content`。常驻约 36G（`/v1/models/status`），池上限自动档约 105G，余量充足；此前这里写的「未量化 111G、PLE 留 SSD、实占约 68G」是换成 oQ4e 包之前的状态。2026-12-16 起 Studio 只剩这一个模型：`Qwen3.8-27B-MLX-4bit`（约 19.5G）当天下线（最后一个固定消费方受限 multica 改走网关 `homelab/studio-first`；权重已删），此前两者同时常驻约 92G、余量只有约 10G |
| 降级 | 2026-11-15 起是 DGX 首选降级组（现名 `homelab/dgx-first`，12-19 前叫 `qwen3.8-flash-next-tp2`）的第 2 级（[litellm-gateway.md](litellm-gateway.md)「自动降级」）、内部改道组 `homelab/studio-first` 的第 1 级（同篇「按 key 分首选」）。换 Qwen4 前直连实测（2026-12-05，短提示）：`reasoning_effort` none…max 七档和 `bogus` 全 200；对话中间的 system 在 chat 与 `/v1/responses` 都 200；工具调用 `finish_reason=tool_calls`；图片输入 200 |
| key 白名单 | 有 `studio/main` 的（2026-12-05 起；calibre 同日加；旧名 `studio/qwen3.8-27b` 2026-12-16 从网关、各 key 白名单与 `aliases` 删掉，只剩已过期的 `ext-mint` 和没动的 `ext-team-1` 账户层还写着它）：`LITELLM_VK`（sha256 前缀 2c15baf776…）、三把 magpie、`key_alias=xiaogpt`（只有这一个模型及改道组）、`key_alias=open-notebook`（第二备选）、4 把 `ext-*`、`ext-team-1` 账户层。其余窄 key 刻意没加，谁要用按 [litellm-gateway.md](litellm-gateway.md) 坑 A 单独加 |

主机侧（OMLX 安装、key、模型下载、Qwen4 的 per-model 设置、DFlash2 与实测性能）→ [mac-fleet.md](mac-fleet.md)；指标 →
[omlx-inference-metrics.md](omlx-inference-metrics.md)。

- ⚠️ **Studio 的容量**（homelab 内部流量首选它，外发 key 的流量在 DGX 挂掉时降到它）：Qwen4 预填充约 3300 tok/s
  （46.8k token 用 14.2s，2026-12-05，两个模型同时常驻时测）；短提示单请求解码 2026-12-16 开 DFlash2 后约 150–190 tok/s
  （默认采样，中文低、代码高；开前 139），细节见 [mac-fleet.md](mac-fleet.md)；更长的窗口没测，内存余量见上表「模型」行。
  homelab 内部的全部流量与外发 key 的降级流量挤同一个 OMLX 进程；Qwen3.8 时 N=2 总吞吐不涨、每路减半（2026-10-22），
  Qwen4 的并发没测。Studio 忙到探测超时（60s）时内部请求会降到 DGX，这是设计如此。
- **推理档位交给模型自己的 chat template，OMLX 从不因档位报错**（2026-12-05 直连 Qwen4 实测）：七档与 `bogus` 全 200；
  `none` 与 `chat_template_kwargs {"enable_thinking": false}` 都真关思考（推理 0 token，chat 与 Responses 都是）。
  其余档位各自变成什么没测（简单题上都只有几个推理 token，看不出差别）。不传档位时模型默认思考，`model_settings` 没开
  `thinking_budget`，思考不封顶。Qwen3.8 模板的档位分析（`max` 不存在、档位几乎不改思考长度）见本文件的 git 历史。

- ☠️ **`mac/*` 与 `studio/*` 的 `api_key: dummy` 能用，是 Mac 上一个开关的结果**：OMLX 0.7 起非回环监听必须配 key，
  现行配法是 key + `allow_unauthenticated_inference: true`。开关一丢就全部 401，而网关清单正确、ArgoCD Synced。
  → [omlx-inference-metrics.md 的「鉴权」](omlx-inference-metrics.md#鉴权omlx-07-起)
- 文生图现在只有 M3 的 FLUX.2 klein 一个可用上游（M2 已下线），见下两节。Studio 上的 `studio/qwen-image-2.1` 2026-10-03 同日上线同日撤下（抢对话的 GPU）→
  [decisions/studio-image-generation.md](../decisions/studio-image-generation.md)。

## M3 文生图：`m3/flux.2-klein-4b`（2026-12-22 起），在 mlx-serve

M2 下线后网关里唯一有后端的出图别名。2026-12-09 它曾被撤出网关（当时 M2 上有能画中文字的 Qwen-Image）；M2 没了、
M3 的 18G 装不下 Qwen-Image，所以回来（[决策修订](../decisions/litellm-llm-gateway.md)）。上游同样是 mlx-serve（`:11234`，
`just mlx-serve` 管；M3 的内存账与模型下载见 [mac-fleet.md](mac-fleet.md)）。

| 项 | 现状 |
|---|---|
| 调用 | 同 M2：`POST /v1/images/generations`，`model: m3/flux.2-klein-4b`、`prompt`、`size`；`seed` / `steps` 放请求体顶层。只回 `b64_json` |
| 速度 | 1024² 约 38s（OMLX 模型不驻留时），1536² 约 102s（2026-12-22 在 M3 上实测）。☠️ 超过 Cloudflare 的 100s，经 `llm.meirong.dev` 会 524。上游串行出图 |
| 画字 | ☠️ 画不了中文字：要求写「春节快乐」得到形似汉字的乱码。要字的图别用它 |
| 内存 | M3 上 mlx-serve 上限 6G（预检要模型 4.3G + 预热缓冲 1.5G ≈ 5.8G，给 5 会 503）、OMLX 6G。两边模型同时驻留时出图把 1–2 GB 压进换页；OMLX 不驻留时零换页 |
| 谁能调 | ☠️ 白名单在 Postgres（坑 A）：要让 `LITELLM_VK` 能用，得用管理员权限 `/key/update` 把本别名加进它的 `models`（先读回现有 `models` 与 `aliases` 再改，别覆盖）。git 管不到，不加就是 403 `key_model_access_denied`。外发 key 不给 |
| 网络 | 同 M2：只听 127.0.0.1，tailnet 经 `tailscale serve --tcp=11234` 转发进来（M3 上由 `just mlx-serve` 建，先在回环验过无 key 401 再建），ACL 放行 node0 → m3 `tcp:11234` |
| 鉴权 | 同 M2：`--api-key-strict`，Vault `secret/homelab/mlx-serve` → `api_key`，网关经 ESO（`litellm-mlx-serve-secret`）拿同一把 |

## M2 文生图：`m2/qwen-image-2.1-turbo`（2026-12-09 起），在 mlx-serve

M2 不跑对话模型，出图不跟任何对话抢 GPU，这正是 10 月 Studio 那次缺的前提。上游是 M2 上的
[mlx-serve](https://github.com/ddalcu/mlx-serve)（`:11234`，第三方 brew tap），由 `cd macbook/ansible && just mlx-serve`
管成 LaunchAgent `com.meirongdev.mlx-serve`；模型、内存账与基准在 [mlx-learning 仓的 serving 文档](https://github.com/meirongdev/mlx-learning/blob/main/docs/serving.md#mlx-serve-image-video-music)。

| 项 | 现状 |
|---|---|
| 调用 | `POST /v1/images/generations`，`model: m2/qwen-image-2.1-turbo`、`prompt`、`size`；`seed` / `steps` 直接写在请求体顶层（OpenAI SDK 里放 `extra_body`），同 seed 出图逐字节相同。只回 `b64_json` |
| 速度 | 1024² 约 120s（8 步写死在权重里；2026-12-09 在 M2 回环上实测，含冷装载 121s），☠️ 超过 Cloudflare 的 100s，经 `llm.meirong.dev` 必 524。上游串行出图 |
| 画字 | 能画中文字，但不是逐字准确（12-09 一张黑板图 12 个字错 1 个）|
| 内存 | Qwen-Image 驻留 15.8G，预检要「模型 + 预热缓冲」约 18.8G。M2 的 27G GPU wired 上限分成 mlx-serve 19G + OMLX 8G 才装得下（12-09 从 17G + 10G 调过来；17G 时日志报 `InsufficientMemory`）。⚠️ 但预检的「可用」按整机算（总内存 − wired − 压缩区 − 系统预留），不看这份分配：M2 的 OMLX 不设闲置卸载，装着几个向量 / 语音模型时可用就跌破 18.8G，出图直接 503 `Not enough free memory`，重启 OMLX 清空后恢复（2026-12-19 核，26.12.2 与 26.12.6 的预检代码相同）。分配写在 `macbook/ansible/playbooks/mlx-serve.yaml` 文件头，OMLX 那半在 M2 的 `~/.omlx/settings.json`，不归本仓库管 |
| 谁能调 | 只有三台 Mac 共用的 `LITELLM_VK`（白名单显式加的，坑 A）。外发 key 不给：内容风险，且排队会超 Cloudflare 的 100s |
| 网络 | mlx-serve 只听 127.0.0.1，tailnet 经 `tailscale serve --tcp=11234` 转发进来（mlx-learning 的 `make mlxserve-tailnet` 建，Tailscale 自己持久化），局域网用不了 |
| 鉴权 | 自托管上游里唯一要真 key 的。Vault `secret/homelab/mlx-serve` → `api_key`，M2 上写进 `~/.mlx-serve/api-key`，网关经 ESO（`litellm-mlx-serve-secret`）拿同一把 |

- ☠️ **mlx-serve 必须带 `--api-key-strict`**：它默认对回环免 key，而经 `tailscale serve` 转发进来的连接在它看来就是回环。
  只配 key 不配 strict，整个 tailnet（ACL `*:*`）照样免 key。`just mlx-serve` 的验收在回环和 tailnet 上都断言无 key 401。
- ☠️ **这条 deployment 的 `drop_params: true` 不能删**（12-07 在 pod 内用 1.103.1 复测）：LiteLLM 不认识这个模型名，
  把 `response_format` 当成不支持的参数直接 400，连显式写 `b64_json` 也拒，而 OpenAI SDK 常这么写。代价是要 `url` 的客户端静默拿到 `b64_json`。
- ⚠️ **轮换 key 两边要一起动**：改 Vault → ESO 刷新（≤1h）并重启 LiteLLM，同时在 M2 上重跑 `just mlx-serve`。只动一边就出图全 401。
  ☠️ 写进 Vault 的值要字节精确（别把换行带进去），怎么回读、怎么让 ESO 立刻重取见下方「M2 文生视频」。
- ⚠️ 别再用 mlx-learning 的 `make mlxserve-start/stop`：start 会因端口被占退出，stop 只认它自己的 pid 文件，停不掉 LaunchAgent 的进程。
- ☠️ **Qwen-Image 驻留时出片必失败**：它出完图要闲置 900s 才卸载，而 ltx-serve 开跑前只等 mlx-serve 卸载 120s（见下方「M2 文生视频」的内存行）。
  出图和出片排在同一段时间里，先出片。
- **M2 上有、网关没接的**：ACE-Step 1.5 作曲（`/v1/audio/music-generations` 不是 OpenAI 接口，LiteLLM 没有对应路由；
  pass-through 路由能转发，但用虚拟 key 鉴权（`auth: true`）在 LiteLLM 文档里标的是 Enterprise，不鉴权就是公网网关上一条谁都能调的路由）。
  OMLX 上的 Ming-3.0-tts-0.5B-8bit 已于 2026-12-08 评估并接入为 open-notebook 的默认 / 播客 TTS（CustomVoice 降为备选、仍在网关）→
  [omlx-speech-model-selection.md](../decisions/omlx-speech-model-selection.md)。

```bash
# 经 tailnet NodePort 出一张图（不经 Cloudflare，没有 100s 限制；约 2 分钟）；key 不进 argv
curl -s http://100.107.166.37:31400/v1/images/generations \
  --variable %LITELLM_VK --expand-header 'Authorization: Bearer {{LITELLM_VK}}' \
  -H 'Content-Type: application/json' \
  -d '{"model":"m2/qwen-image-2.1-turbo","prompt":"a red fox in snow, watercolor","size":"1024x1024","seed":7}' \
  | python3 -c 'import sys,json,base64; open("out.png","wb").write(base64.b64decode(json.load(sys.stdin)["data"][0]["b64_json"]))'
```

## M2 文生视频：`m2/ltx-2.5-22b-q8`（ltx-serve，2026-12-09 起）

上游不是 mlx-serve：LTX 的 pack 要 ~25.6 GB 常驻，32 GB 的 M2 装不下，视频在这台机器上只有 CLI（`ltx-2-mlx`，
`--low-ram` 从 SSD 流式读 22B transformer，峰值 ~15 GB Metal）。CLI 没有端口，网关无从指向，所以
mlx-learning 仓的 `src/mlx_learning/ltx_serve.py` 把它包成 OpenAI 的 `/v1/videos` 形状，由
`cd macbook/ansible && just ltx-serve` 管成 LaunchAgent `com.meirongdev.ltx-serve`（`:11235`）。
LiteLLM 1.108.x 本来就实现了 OpenAI 的视频接口，网关侧只是多一条 deployment。

| 项 | 现状 |
|---|---|
| 调用 | ☠️ **只有异步形状**：`POST /v1/videos` 拿 `{id, status:"queued"}` → 轮询 `GET /v1/videos/{id}` → `GET /v1/videos/{id}/content` 取 mp4（H.264+AAC）。上游收 multipart / urlencoded / JSON，字段 `prompt`（必填）、`seconds`、`size`、`seed`、`audio`；网关按 `openai/…` 前缀发 multipart，LiteLLM 会把 provider+model 编进返回的 id 再解出来 |
| 尺寸与时长 | `size` 默认 768×512，宽高都要是 32 的倍数、256–1280 之间；帧数上限 145（约 6.0s @24fps），超了 400。这条别名的实测点就是 768×512 |
| 速度 | 2s 约 216s、5.7s 约 618s（约 107s 计算 / 每秒视频）。☠️ 经 `llm.meirong.dev` 走 Cloudflare 有 **100s 源站超时**，同步等就是 524 —— 异步形状正是为绕开它（12-09 经公网实测：POST 0.19s 就回 `queued`，约 204s 后 completed，content 取回 560KB 的 h264+aac）|
| 谁能调 | 只有 `LITELLM_VK`（白名单显式加的，坑 A）。外发 key 不给：排队 + 分钟级时长 + 内容风险 |
| 内存 | ☠️ **同时只跑一个**（队满 3 就 429），且开跑前等 mlx-serve 闲置卸载驻留模型（最多 120s），等不到就如实失败不抢内存 —— 一次生成 ~15 GB，和 Qwen-Image-2.1（15.8 GB）同框会爆 27 GB wired 上限。也就是说**出图和出片在这台机器上互斥**，没有降级路径。判据是 mlx-serve 报的 `loaded`/`state`，**不看驻留多大**：12-09 实测 FLUX.2 只驻 4.6 GB 也照样让路，等到 120s 后任务 `failed`，error 里点名是哪个模型 |
| 网络 | 同 mlx-serve：只听 127.0.0.1，tailnet 经 `tailscale serve --tcp=11235` 转发（mlx-learning 的 `make ltxs-tailnet` 建），局域网用不了 |
| 鉴权 | Vault `secret/homelab/ltx-serve` → `api_key`，M2 上写进 `~/.ltx-serve/api-key`（0600），网关经 ESO（`litellm-ltx-serve-secret`）拿同一把。**对回环也要 key**：转发进来的连接在它看来就是回环 |

- ☠️ **改 mlx-learning 的 `ltx_serve.py` 之后要重跑 `just ltx-serve`**：plist 里写死的是仓里的路径，LaunchAgent
  不会自己捡新代码；而手工 `make ltxs-start` 起的那份会占住端口，playbook 会拒绝启动并提示先停掉它（它手上可能有正在跑的生成）。
- **上游自己守的两条**（网关侧看不到，出问题先看上游日志 `~/.local/var/log/ltx-serve.{out,err}.log` 与
  `artifacts/ltx/served/<id>.log`）：子进程带 `AGX_RELAX_CDM_CTXSTORE_TIMEOUT=1`，否则 macOS 的 GPU watchdog 会在屏幕
  亮着时杀掉持续 Metal 负载（macOS 26.x + MLX 0.31.x 回归，mlx#3267）；子进程 PATH 补上 Homebrew 前缀，否则最后一步
  ffmpeg 混流失败（LaunchAgent 的 PATH 是极简的）。mp4 留 24h / 20 个，取更早的 410。
- ⚠️ **轮换 key 两边一起动**：改 Vault → ESO 刷新（≤1h）并重启 LiteLLM，同时在 M2 上重跑 `just ltx-serve`。
  ☠️ **Vault 里的值要字节精确**：`vault kv put … api_key=-` 会把 stdin 里的换行一起存进去，而 ESO 原样写进 Secret、
  ansible 那边经命令替换又把它去掉，于是网关多一个 `\n`、两边对不上（12-09 首次接线就中了：网关 65 字节 / M2 64 字节）。
  写完回读 `vault kv get -field=… \| wc -c`；改完不用等 1h，删掉那份 Secret ESO 会立刻按新值重建，再重启 LiteLLM 即可。
- 网关这边记两行 spend log：`avideo_generation`（POST）与 `avideo_status`（轮询），`model_group` 是别名、
  `model_id` 是 deployment 哈希。查法同坑 A 里的 psql（表 `LiteLLM_SpendLogs`）。

```bash
# 经 tailnet NodePort 下一条片子（key 从环境取、不进 argv；也不走 Cloudflare，那条路 100s 就断）
ID="$(curl -s http://100.107.166.37:31400/v1/videos \
  --variable %LITELLM_VK --expand-header 'Authorization: Bearer {{LITELLM_VK}}' \
  -F model=m2/ltx-2.5-22b-q8 -F prompt='a red fox crossing snow, watercolor' -F seconds=2 \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["id"])')"
# 2s 的片子约 216s；status 从 queued → in_progress → completed，failed 时 error 里有原因
curl -s "http://100.107.166.37:31400/v1/videos/$ID" \
  --variable %LITELLM_VK --expand-header 'Authorization: Bearer {{LITELLM_VK}}'
curl -s "http://100.107.166.37:31400/v1/videos/$ID/content" \
  --variable %LITELLM_VK --expand-header 'Authorization: Bearer {{LITELLM_VK}}' -o out.mp4
```

## 看图：哪些上游认 image 输入（2026-12-06 实测）

经网关发 `image_url`（data URL 的 PNG，左蓝右黄）问颜色：

| 别名 | 上游 | 结果 |
|---|---|---|
| `studio/main` | Studio Qwen4-35B-A3B | ✅ 答对 |
| `dgx/main` | DGX DeepSeek-V4.1-Flash-1214（2026-12-19 直连复测） | ✅ 答对 |

- 两个降级组里的上游都认图（M2 2026-12-07 起没有对话模型，不在组里）。
- 客户端要自己声明模型能看图。Qwen Code 不声明就按模型名猜，而它先去掉最后一个 `/` 及之前的部分，
  `studio/main` 和 `dgx/main` 都成了 `main`，猜不中，图片被换成 `[Unsupported image file …]` 占位文本。
  四台 Mac 的声明由 `macbook/ansible/files/llm-clients/llm_clients.py` 的 `MODELS` 第三列下发（只开 image，video 没测）。
- 换模型时重测这张表，并改那一列。

## 推理档位经网关（`supports_reasoning`，2026-11-26）

☠️ LiteLLM 在 `/v1/responses` 与 `/v1/messages`（翻译成 Responses）上按自带模型表查 `supports_reasoning`，自托管模型不在表里：
不声明时，带 `reasoning.effort` 的请求在网关就回 400 `UnsupportedParamsError … lacks supports_reasoning`，哪个上游都到不了；
Claude Code 的 `thinking` 会被翻成档位，所以它经网关时首轮必 400。chat 路径不查。现在全部自托管 chat deployment 的
`model_info` 都带 `supports_reasoning: true`（embedding / TTS / ASR 不带），**新加自托管 chat 模型也要带**。

放行后发给上游的形状（本地同 digest 镜像实测）：Responses 只多 `reasoning: {"effort": …}`；`thinking` 那条路另带
`include: ["reasoning.encrypted_content"]`（budget 1024 → `low`）。2026-11-26 不经网关、直连上游实测（Studio 一列
2026-12-05 换成 Qwen4 后重测；当时还有 M2 一列，12-07 M2 删掉对话模型后去掉）：

| 形状 | DGX | Studio |
|---|---|---|
| 集合内档位 | 200 | 200 |
| `thinking` 翻译后的形状（`effort: low` + `include`） | 200 | 200 |
| `reasoning.summary: auto` | 200 | 200 |
| `effort: none` | 200，推理 0 token（chat 与 Responses 都是） | 200，推理 0 token（chat 与 Responses 都是） |
| `developer` 消息（开头或中间） | 200 | 200 |
| Responses 的 `input` 中间夹 `system` | **400**，`upstream_compat` 并进 `instructions`（坑 E） | 200 |

- ✅ 上线后经网关用 `LITELLM_VK` 实测（2026-11-26）：带 `high` 的 Responses 打 `custom_dgx/` → DGX 200（hook 记
  `high→xhigh`）；打 `studio/qwen3.8-27b` → 改道后 Studio 200；Claude Code 形状的 `thinking`（budget 1024）打 `custom_dgx/`
  → 200，不再首轮 400；Responses 中间夹 `system` 打 `custom_dgx/`（这个别名不降级）→ DGX 200，即 hook 已并进 `instructions`。
- ✅ codex 把 profile 的 `model_reasoning_effort` 原样发成 `reasoning: {"effort": …, "summary": "auto"}`，对网关上不认识的
  模型也发（2026-12-19 三台实测：M5 0.174 经本地代理看到请求正文，Studio / M2 0.172 发非法档位被 DGX 400 打回）。
  11-26 时 codex 还不发：45 天 spend log 里 11 次 Responses 请求无一带档位。所以 `llm_clients.py` 里每个 profile 的档位
  真会到上游：codex 默认（直连 DGX，slug `dgx/main`）发 `max`（用户定），`-p litellm|studio` 经网关发 `high`。

## 上游是思维链模型：小 `max_tokens` 会把思维链漏进 `content`

`reasoning_content` 的切分依赖 `</think>` 闭合标签；token 用完标签不出现，parser 就把整段思考原样放进 `content`
（不报错、不告警）。受影响的是全部自托管上游（DGX、Studio），不是某个模型的缺陷。

- DGX 关思考的写法与 `reasoning_effort` 档位见 DGX 一节，别跨栈照抄。
- ☠️ **关思考的 kwargs 名写错是静默空操作**：旧栈那套 `{"thinking": false}` 打到新栈照样 200，思考却没关。判据只能看
  `usage.completion_tokens_details.reasoning_tokens`，不能看请求成没成。踩中这条的是 jobs-sg 的 `DisableThinking`（[jobs-sg-enrich.md](jobs-sg-enrich.md)）。
- 网关上没有关思考的别名。要短输出的消费方先实测思考长度够不够，k8sgpt 的例子见 [litellm-gateway.md](litellm-gateway.md)「消费方」。

## ☠️ 坑 D：codex 一派 subagent 就 400，上游不认 `agent_message`

- 症状：codex 经网关或直连自托管上游跑会派 subagent 的 skill，第一批 dispatch 就
  `Agent errored: ... validation errors ... Input should be 'shell_call'`。☠️ 与 shell 工具无关：codex v2 多 agent 协议发的
  私有 item `agent_message` 不在上游（vLLM / OMLX）校验用的 union 里，pydantic 把每个分支的失败都列了出来。
- 已修：`cloud/oracle/manifests/litellm/codex_compat.py` 的 `async_pre_call_hook` 在转发前降级上游不认的 4 种 item type，
  其余原样透传。改写规则、作用域与失败模式在它的文件头。
- 验证（本机任意目录）：`kubectl --context k3s-homelab -n litellm logs deploy/litellm | grep codex_compat`。每个 pod 只有首次改写
  打一条 WARNING（`本层已生效（首次改写…）`），之后降到 INFO。☠️ 本部署没设 `LITELLM_LOG`，`verbose_proxy_logger` 生效级别是
  WARNING，全用 INFO 的话「没在干活」和「今天没流量」分不出；要看每请求一条就给 Deployment 加 `LITELLM_LOG=INFO`。
- ☠️ **修掉 400 不等于 v2 能用**：v2 派任务时 NEW_TASK 的 payload 是空的，与网关无关。所以**别给自托管模型写 codex catalog 条目**：
  没有条目时协作走客户端侧投递（任务作为普通 `role=user` message），是唯一能干活的组合；`multi_agent_version: "v2"` 派出去的
  任务为空，`"v1"` 或不写这个键则没有 collab 工具。代价：启动警告 `Model metadata … not found`，且 `model_context_window`
  不驱动自动压缩阈值（只有 catalog 的 `context_window` 才行），长会话可能中途被服务端拒收。
- hook 仍保留：codex 改默认或有人手开 v2 不会再撞 400，另三种 type 也不限于多 agent 场景。

证据与排查经过：[records/2026-09-08-codex-subagent-agent-message-400.md](../records/2026-09-08-codex-subagent-agent-message-400.md)。

## ☠️ 坑 E：DGX 回 400 的请求被兜底静默接走（已由 `upstream_compat` 改写）

- 症状：调用方没有任何报错，只是慢（兜底上游比 DGX 慢一个数量级），响应头 `x-litellm-model-name` 变成兜底上游。
  2026-11-13 查外发 key 时发现，claude-cli 的主循环请求和 magpie 的大请求全部落在当时的兜底上游上，DGX 空着。
- 两种 400（拿 `dgx/main` 打才看得到原文，降级组上已被兜底吞掉）：

  | 原文 | 谁会触发 |
  |---|---|
  | `System message must be at the beginning.`（Qwen chat template） | Claude Code 2.1.31x 起把 `# Environment` 块作为 `messages[1]` 的 `role: "system"` 发出来。标题生成之类的旁路请求不带它，所以同一个 session 里有的请求能打到 DGX |
  | `Unexpected reasoning effort high. Supported types are …` | 透传客户端档位的代理（magpie 0.1.2138），或直接传 `high` / `minimal` 的客户端 |

- ⚠️ `/v1/messages` 打 `openai/` 上游时，LiteLLM 1.103.1 与 1.108.26 都走 Responses API（DGX 收到的是 `instructions` + `input`），
  不是 chat；Claude Code 带的 `thinking` 被翻成 `reasoning.effort`。2026-11-26 前 deployment 没声明 `supports_reasoning`，这一步
  在 LiteLLM 参数层就被拒（`UnsupportedParamsError …`），客户端去掉 thinking 重试，重试那次才撞到上面第一种 400。
- 修法：`cloud/oracle/manifests/litellm/upstream_compat.py` 在请求发往 DGX 之前，按那条 deployment `model_info` 里的声明改写：
  `upstream_system_first` 把中间的 system 并进开头（chat 并进 `messages[0]`、Anthropic 并进 `system`、Responses 并进
  `instructions`，后者 11-26 加），`upstream_reasoning_efforts` 把集合外的档位换成不低于它的最小档。
  规则、作用域与失败模式在它的文件头。☠️ **换栈时这两条声明要跟着重核**（档位集合每个栈都变过），runbook 已列为必改项。
  ✅ **2026-12-19 起三条 DGX deployment 都不带声明**：DeepSeek-V4.1-Flash-1214 两种请求都收（见上方 DGX 一节），hook 对 DGX
  暂时是空操作。Qwen 栈那一个月（11-18 → 12-19）声明写在**三条**指向 DGX 的 deployment 上（`dgx/main`、`qwen3.8-flash-next-tp2`
  组的 order 1、内部改道组 `homelab/studio-first` 的 order 2），档位集合 `none` / `low` / `medium` / `xhigh`；再换上会拒的栈时三条一起加回。2026-11-25 起 hook 挂在
  `async_pre_call_deployment_hook`，**按 deployment 改写**：只改发往带声明那条的请求，同组的 Studio 收到原样请求，
  组内降级每一跳重新判断。此前挂在 pre_call_hook 上按组取声明，而 key 级 `aliases` 先于它套用，内部改道组只能在
  「DGX 那条不加声明，降到 DGX 时 400」与「加了，连发给 Studio 的请求一起改写」之间二选一。新旧行为都用线上同 digest
  镜像对假上游实测过：chat / responses / messages 三条路与流式，Studio 收到原样请求，DGX 收到改写版，改写不污染降级到
  下一级的请求。11-15 ~ 11-17 的 DeepSeek / TensorFold 栈两种都接受，那三天声明撤掉过。
- 验证 hook 已加载：`kubectl --context k3s-homelab -n litellm logs deploy/litellm | grep upstream_compat`（每个 pod 首次改写打一条 WARNING）。
- 这类问题不会自己报出来。查最近哪些本该 DGX 作答的请求落到了别处（本机任意目录；正常只剩 DGX 宕机或忙到探测超时
  时段的行）。降级在组内按 order 走，`model_group` 不变，只有 `api_base` 看得出（`original_model_group` 也是组名，没用）：

```bash
kubectl --context k3s-homelab -n databases exec deploy/apps-pg -- psql -U postgres -d litellm -c "
select coalesce(nullif(metadata->>'user_api_key_alias', ''), left(api_key, 12)) as key,
       split_part(metadata->>'user_agent', ' ', 1) as ua,
       model_group, split_part(api_base, '/', 3) as served_by, count(*) as n, max(\"startTime\")::timestamp(0) as last
from \"LiteLLM_SpendLogs\"
where \"startTime\" > now() - interval '7 days' and status = 'success'
  and model_group = 'homelab/dgx-first' and api_base not like '%100.97.87.120%'
group by 1, 2, 3, 4 order by n desc;"
```

## 怎么查「哪些模型能免费用」

挑模型从这里查，别凭印象。⚠️ NVIDIA build.nvidia.com 的 `nvidia/*` 路由 2026-10-04 已删：写成 `openai/nvidia/*`
会给上游模型名多带一层前缀，全部 404。当时的排查与模型筛选（仓库根目录）：
`git show 8214ee8:docs/reference/litellm-gateway.md`。

### OpenRouter：按模型分免费/付费，公开 API 免鉴权可查

| 入口 | 用途 |
|---|---|
| `https://openrouter.ai/models` | UI，可按价格筛选 |
| `GET https://openrouter.ai/api/v1/models` | 免鉴权，全量模型元数据（含 pricing / context_length / knowledge_cutoff）|
| [openrouter.ai/docs/api_reference/limits](https://openrouter.ai/docs/api_reference/limits) | 官方限额（路径是下划线 `api_reference`，连字符版本 404）|

判据是 pricing 两个字段都为 0（本机任意目录）：

```bash
curl -s https://openrouter.ai/api/v1/models | python3 -c '
import sys,json
d = json.load(sys.stdin)["data"]
def is_free(m):
    p = m.get("pricing") or {}
    return float(p.get("prompt") or 1) == 0 and float(p.get("completion") or 1) == 0
free = sorted(filter(is_free, d), key=lambda m: -(m.get("context_length") or 0))
print("免费模型:", len(free), "/", len(d))
for m in free:
    print(" ", m["id"].ljust(56), "ctx=", m.get("context_length"))'
```

- ⚠️ 别用 `:free` 后缀当判据：有零价模型不带后缀（如 `openrouter/free`、`google/lyria-3-{clip,pro}-preview`）。pricing 字段才权威。
- 免费档限额（官方原文）：20 请求/分；终身购买信用 < $10 → 50 请求/天，≥ $10 → 1000 请求/天（买过一次永久提档）。
  负余额会让免费模型也报 402。
- ⚠️ 免费档不能当兜底：503 / 超时 / 429 都撞到过，只配当「碰运气的额外一档」，别进 `fallbacks` 链。
- ☠️ **思维链能否分离取决于 provider 的托管实现，不是模型本身**：同一个 `nemotron-3.5-lightning`、同一提示词，
  NVIDIA 直连 `reasoning_content` 干净分离；经 OpenRouter（`:free`）`finish=length`，思维链原文落在 `content`。
  「这个模型能用吗」必须按 `(provider, model)` 组合发一次真实请求，看 `message` 的 key 与 `content` 首行。

