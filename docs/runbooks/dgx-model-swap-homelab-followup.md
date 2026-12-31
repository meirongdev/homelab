# DGX 换了主力模型：homelab 侧跟进 SOP

> Last updated: 2026-12-31
> Status: 生效事实 + 切换 SOP
> 触发条件：`100.97.87.120:<port>/v1/models` 返回的 served name 与仓库里的引用不一致
> —— 上游（`~/projects/meirongdev/nv-dgx-spark`）换栈、改 served name、或从换栈中
> **回滚**。也包括它的先兆症状：网关报 404、jobs-sg 富化静默退回规则、
> Open Notebook 选中某模型就报错。任何一次上游模型变更都走本文。
>
> 成功判定（五条全绿，逐条可跑，缺一条就是没做完）：
> 1. `kubectl --context oracle-k3s -n litellm get deploy litellm -o jsonpath='{.spec.template.metadata.annotations.checksum/config}'`
>    的值 = 本地 `just gen-embedded-scripts` 刚写出来的那个，且 pod 是在那之后起的；
> 2. **master key** 查 `/v1/model/info`，三条指向 DGX 的 deployment 的 `litellm_params.model` 都是新 served name（§5 有命令。
>    对客户端的名字不变，看 `/v1/models` 看不出换没换）；
> 3. 用**消费方那把虚拟 key** 对 `dgx/main` 真发一次补全，回 200 且有 `content`，响应头 `x-litellm-model-name` 是新模型
>    （不是 403，也不是 `/v1/models` 里"看见"就算，见坑 B）；
> 4. §1 采到的事实都核对过：推理档位、中间的 system、关思考的写法、上下文声明；
> 5. §4 的指标前缀与告警表达式在线上 Prometheus 实跑非空。
>
> 回滚：本文的每一步都可逆，但**回滚 = 再做一次换栈**（§7）。上游权重/镜像保留期就是
> 回滚窗口，那之前别在上游清盘。

## 0. 先分流：是"换了模型"还是"上游挂了"

☠️ **先确认端口**：换栈可能连端点一起换（2026-09-19 从 `:8000` 换到 `:8888`，旧端口 connection refused，不是 404）。
端口也区分不了后端（同一个端口被几个上游栈轮流用过），所以判据是 served name，不是端口。现取上游的真相源：

```bash
# 上游 stacks/ 注册表登记"谁是主力"；它与现网对不上过，最终以 /v1/models 为准
cd ~/projects/meirongdev/nv-dgx-spark
PRIMARY=$(cat stacks/PRIMARY)
grep -E '^STACK_(PORT|MODEL|HEAD|RUNTIME|ENGINE|CTXWIN|LOAD_TIME)=' "stacks/$PRIMARY/stack.env"
```

```bash
PORT=8000   # ← 上面读出来的 STACK_PORT
curl -s -m 8 http://100.97.87.120:$PORT/v1/models | python3 -c 'import sys,json
d=json.load(sys.stdin)["data"]
[print(m["id"],"| root=",m.get("root"),"| ctx=",m.get("max_model_len")) for m in d]'
```

消费方打的是 S1 上的缓冲入口 `:8001`，再转给引擎端口。引擎端口变了，入口要由上游 `make ingress-install` 跟上：
`curl -s http://100.97.87.120:8001/v1/models` 报的名字要和上面一样。

| 现象 | 结论 | 去哪 |
|---|---|---|
| 200，但 served name 不是仓库里那个 | **换栈**，走本文 | 本文 |
| 新端口 200、旧端口 refused | **换栈且换了端点**，走本文（端点也要改，见 §2）| 本文 |
| 连不上 / 非 200，而 node-exporter 在线 | 引擎挂了 | 告警 `DgxSparkInferenceDown` 的 description |
| 两个 target 都抓不到 | 整机或整条出网没了 | 告警 `DgxSparkNodeDown`（盯两台：TP=2，任一台掉线 = 推理整个没了）|
| 200、name 也没变，但生成超时 | 引擎卡死 | `DgxSparkInferenceStuck` |

☠️ 别用 `/v1/models` 判活：卡死时它照样 200，要真发一次生成（TensorFold 的 `/health` 另有 `pair.stalled` / `pair.broken`；
SGLang 有 `/health_generate`）。
☠️ 也别用「请求成功了」判断模型名对不对：**TensorFold 和 SGLang 接受任意 model 名**，只有 vLLM 会 404。
（SGLang 把请求里的名字原样回显；TensorFold 响应体里的 `model` 才是真名。）

## 1. 采集新模型的事实（只读，约 5 分钟）

**先采再改**——下面每个数字都直接决定某条配置或某条告警的阈值，抄上游 commit message
会漏掉本仓库特有的耦合。

| 要采什么 | 怎么采 | 谁在用它 |
|---|---|---|
| served name | 上面那条 `/v1/models` | 网关三条 DGX deployment 的 `model:`（§2）|
| `max_model_len` | 同上 `max_model_len` | 网关三条 DGX deployment 的 `max_input_tokens`。☠️ 自报值不一定能用满：要按 KV 池 ÷ 并发路数算每路摊到多少 |
| **端点端口** | 上游 `stacks/$(cat stacks/PRIMARY)/stack.env` 的 `STACK_PORT` | 上游的缓冲入口（`make ingress-install`）+ Prometheus scrape target（§4，直连引擎端口）。网关与 codex 打 `:8001`，不用动 |
| **指标前缀** | `curl -s :$PORT/metrics \| head -1` —— `tensorfold:`、`vllm:` 还是 `sglang:` | 四条告警的表达式 + 整个 dashboard（§4）。☠️ 写错 = 表达式恒空 = 永不触发，且不报错 |
| 并发上限 | TensorFold 读 `/metrics` 的 `tensorfold:lanes`；SGLang 读 `/server_info` 的 `max_running_requests` / `max_total_num_tokens`；vLLM 读 `/metrics` 的 `cache_config_info` | `DgxSparkRequestsQueued` 的阈值（§4）、jobs-sg 的 `LLM_CONCURRENCY` |
| 冷启动时长 | 上游 `stack.env` 的 `STACK_LOAD_TIME` | `DgxSparkInferenceDown` 的 `for`（§4） |
| 有没有自愈 | 上游栈有没有 liveness 探针（现在是 docker：**无探针、无 `--restart`**）| 决定 `DgxSparkInferenceStuck` 的窗口松紧（§4）|
| 关思考的 kwargs 名与 effort 枚举 | 见下方"三条静默失效"。effort 集合：对 `dgx/main` 传 `"reasoning_effort": "bogus"`，400 原文会列出（别传 `high` 之类的已知档位，声明了档位集合时会先被网关改写） | jobs-sg 的 `DisableThinking`、codex profiles 的 `model_reasoning_effort`、网关三条 DGX deployment 的 `model_info.upstream_reasoning_efforts`（§2 第 1 行）|
| 工具调用 | 发一次带 `tools` 的请求看 `finish_reason=tool_calls` | codex / 一切 agentic 消费方 |
| 中间的 system | chat 与 `/v1/responses` 各发一条对话中间带 `role: system` 的请求 | 网关的 `upstream_system_first` 声明（§2 第 1 行）|
| 严格 JSON | 用**消费方自己的提示词**打一次，`json.loads` 其 `content` | calibre 元数据、jobs-sg enrich |

☠️ **这一节存在的理由是三条"看着成功其实没生效"**（全部 2026-09-03 实测过）：

1. **用虚拟 key 查 `/v1/models` 看到的是白名单视图**，不是 live config → 必用 master key（坑 B）。
2. **关思考的 kwargs 名写错也回 200**。有的栈只认 `enable_thinking`，`thinking` 打上去不报错也不生效。
   ☠️ **判据随引擎变**：`usage.completion_tokens_details.reasoning_tokens` vLLM 与 TensorFold 有值，
   **SGLang 恒为 `null`**，看到 `reasoning_tokens= None` 与"推理确实被关掉了"**完全同形**。SGLang 栈上改看
   `choices[0].message.reasoning_content` 的**字符数**（关掉时是 0）。
   下面这段脚本两种判据都打，换栈后看哪一个非空就用哪一个：
   ```bash
   GW=http://100.107.166.37:31400   # 别走 llm.meirong.dev：WAF 对非浏览器 UA 回 1010
   MK=$(kubectl --context oracle-k3s -n litellm get secret litellm-secret \
         -o jsonpath='{.data.master-key}' | base64 -d)
   NEW=dgx/main
   # 三种写法都回 200，区别只在后面打出来的推理量
   for kw in '' ',"chat_template_kwargs":{"thinking":false}' \
                ',"chat_template_kwargs":{"enable_thinking":false}'; do
     curl -s -m 60 -H "Authorization: Bearer $MK" -H 'Content-Type: application/json' \
       -d "{\"model\":\"$NEW\",\"messages\":[{\"role\":\"user\",\"content\":\"reply with exactly: OK\"}],\"max_tokens\":128$kw}" \
       $GW/v1/chat/completions \
     | python3 -c 'import sys,json;d=json.load(sys.stdin);u=d.get("usage") or {}
   m=(d.get("choices") or [{}])[0].get("message") or {}
   print("reasoning_tokens=",(u.get("completion_tokens_details") or {}).get("reasoning_tokens"),
         "| reasoning_content_chars=",len(m.get("reasoning_content") or ""),
         "| completion_tokens=",u.get("completion_tokens"))'
   done
   ```
   静默无效长这样（2026-09-19，SGLang 栈）：默认 216 字符 / 59 token；`{"thinking":false}` 417 字符 / 117
   token（**没生效**）；`{"enable_thinking":false}` **0 字符 / 7 token**（生效）。
3. **`finish_reason=tool_calls` 不等于 JSON 契约通过**：工具调用与"按提示词返回严格 JSON"
   是两件事，后者要用真提示词复验（历史反例：NVIDIA 侧同模型换 provider，思维链分离就变）。

## 2. 改引用（网关一处 + 监控两处）

**对客户端的名字一律不带模型**（`dgx/main`、`studio/main`、`homelab/*-first`，用户决定），所以换 DGX 模型只改下表第 1 行，
消费方清单和 §3 的 key 白名单都不用动。

| # | 文件 | 字段 | 备注 |
|---|---|---|---|
| 1 | `cloud/oracle/manifests/litellm/litellm.yaml` | **三条**指向 DGX 的 deployment 的 `model: openai/<served name>` 与 `model_info` 声明（含 `supports_reasoning: true`）：`dgx/main`、`homelab/dgx-first` 的 order 1、内部改道组 `homelab/studio-first` 的 order 2（各组另一级是 Studio，不动）。**别名一个都不改** | 名字不动，所以外发 key 白名单、`aliases` 与 `general_settings.background_health_check_model_groups` 都不用碰（哪天真要改组名，三处一起改，漏改健康检查 = 不再探活，DGX 整机离线时每个请求先挨约 406s，[自动降级](../reference/litellm-gateway.md)）；☠️ §1 采到的档位集合或中间的 system 有一项会 400，就在三条上都加回 `upstream_reasoning_efforts` / `upstream_system_first`（现在的栈都收，没有声明，[坑 E](../reference/litellm-upstreams.md)）；`max_input_tokens` 一起核；☠️ 改完**必须** `cd k8s/helm && just gen-embedded-scripts` |
| 2 | `k8s/helm/manifests/jobs-sg/cronjob-enrich.yaml` | `LLM_CONCURRENCY`；关思考的键名变了还有 `LLM_THINKING_KWARG` | `LLM_MODELS` 是 `dgx/main`（不带兜底），不用改 |
| 3 | `cloud/oracle/manifests/calibre-metadata/metadata-llm.yaml` | 不用改（`studio/main`）| 它在 Studio 不通时会降到 DGX，护栏要重验（DRY_RUN=1）|

Open Notebook（`open-notebook-provision.yaml`）用 `studio/main`，也不用改；里面的**凭据名 `dgx-vllm` 别跟着改**
（provisioner 只增不删，改名 = 多一条新凭据 + 一条死条目）。
☠️ **head 地址变了**才要改第 1 行的 `api_base` 与 codex 的 `DGX_DIRECT`（§6）；只变引擎端口时由缓冲入口 `:8001` 挡住。

**监控侧还有两处**（§4 展开），换端口或换引擎时是"必改"而不是"重估"：

| # | 文件 | 改什么 |
|---|---|---|
| 4 | `k8s/helm/values/kube-prometheus-stack.yaml` | `dgx-inference` job 的 target 端口（直连引擎，不经 `:8001`）|
| 5 | 告警 `prometheus-rules.yaml` + 面板 `dashboards/dgx-vllm-dashboard.yaml` | **指标前缀**（`tensorfold:` / `vllm:` / `sglang:`）与随之而来的指标名映射。告警现在是 tensorfold 与 vllm 两族并集，在这两个引擎之间换不用改 |

改完在仓库根跑 `just check`（渲染层 `just check-render` 本机
需要 `kubeconform`，CI 覆盖）。

## 3. ☠️ 改了别名或组名时：同步 Postgres 里的虚拟 key 白名单

只换模型、名字不动时**跳过本节**（2026-12-19 换栈就是零把 key 要改）。

git 管不到这一半。改了名字却不做本节 = 「清单正确 + ArgoCD Synced + 调用全 403」，
这是本网关最贵的一条坑（全文见 [litellm-gateway.md](../reference/litellm-gateway.md) 坑 A）。
名字还带模型的那几次换栈，约一半的 key 都要改，不是"改自己那把"；
☠️ 权限也可能在**账户**上（key 自己 `models=[]`），只扫 key 会漏。

```bash
GW=http://100.107.166.37:31400
MK=$(kubectl --context oracle-k3s -n litellm get secret litellm-secret \
      -o jsonpath='{.data.master-key}' | base64 -d)
# 列全量：POST 是 405，要 GET + 分页；返回的 keys 是 token 的 sha256（不是 key 原文）
for p in 1 2 3; do curl -s -H "Authorization: Bearer $MK" "$GW/key/list?page_size=50&page=$p"; echo; done
# 逐把看白名单（models 只在 info 里）
curl -s -H "Authorization: Bearer $MK" "$GW/key/info?key=<sha256>" | python3 -c 'import sys,json;d=json.load(sys.stdin);print((d.get("info") or {}).get("models"))'
```

`/key/update` 是**整表替换**，不是增量。脚本必须先读原列表、只映射要改的那几项、其余
原样带回，并且**先 DRY-RUN 打印新旧对照再落库**。分两步改（先追加新名、部署验证后再删旧名），切换期间零 403。想找出哪把是本机的 `LITELLM_VK`：
`printf %s "$LITELLM_VK" | sha256sum` 去匹配列表（别把 key 打进日志）。

## 4. 监控侧：先改"必改"，再重估三个量

### 4.0 ☠️ 必改：换引擎 = 换指标前缀

**换引擎（vLLM / SGLang / TensorFold）时，每一条 PromQL 的指标名都要改，端口可能也变。**
这一类失效是**双重静默**的：

- 过期的 scrape target → 该 job `up==0` → `DgxSparkInferenceDown` 会误报一次 critical
  （2026-09-19 它是唯一响过的信号，报的原因还是错的）；
- 过期的 `vllm:*` 表达式 → **求值为空 = 永不触发**，Prometheus 不报错、规则页显示 ok，
  面板则全部空白，与"最近没流量"长得一模一样。

☠️ **不能逐字替换前缀了事**，指标名与标签集都不是一一对应的。**前缀相同也不等于指标集相同**：同是 `tensorfold:*`，
现在的 Zig 版没有 `pair_*` 与 `service_refused`，要逐个指标比对。vLLM ↔ SGLang 的映射（2026-09-19 实测）：

| vLLM | SGLang | 注意 |
|---|---|---|
| `vllm:num_requests_running` | `sglang:num_running_reqs` | |
| `vllm:num_requests_waiting` | `sglang:num_queue_reqs` | |
| `vllm:kv_cache_usage_perc` | `sglang:token_usage` | 都是 0–1 |
| `vllm:iteration_tokens_total_count` | `sglang:generation_tokens_total` | ☠️ **标签集不同**，见下 |
| `vllm:request_queue_time_seconds_bucket` | `sglang:queue_time_seconds_bucket` | 名字少了 `request_` |
| `vllm:prefix_cache_hits/queries_total` | `sglang:prefill_effective_tokens_total{mode}` | ☠️ 口径从**请求数**变成 **token 数**，两栈数值不可比 |
| `process_start_time_seconds` | **不存在** | SGLang 不导出，改用 `resets(sglang:process_cpu_seconds_total[30m]) > 0` |
| `vllm:engine_sleep_state` | **不存在** | 改用 `up` |
| `vllm:num_requests_waiting_by_reason` | **不存在** | 改成 queue/grammar/paused/retracted 四个计数 |

☠️ **两个标签陷阱，踩了就是恒空且不报错**（这是本节最贵的部分）：

1. `sglang:generation_tokens_total` 的标签是 `{engine_type,is_streaming,model_name}`，
   而 `sglang:num_running_reqs` 还多 `moe_ep_rank/pp_rank/tp_rank`。默认的 `and` 要求
   **标签全等** → 直接把两者 `and` 起来**恒为空**。必须显式 `and on(nodename)` 并先
   `sum by (nodename)` 掉 `is_streaming`。
2. `sglang:http_responses_total` **没有 `model_name` 标签** → 面板里加 `$model` 过滤会恒空。

✅ **验证方法（别只靠肉眼比对）**：拿线上 `/metrics` 存成文件，起一个一次性 Prometheus
把规则跑一遍，**正反用例都要**（健康态不报 + 合成故障态真的 firing）。
2026-09-19 就是这么抓到上面第 1 条的：朴素的逐字移植版返回 0 series，显式 join 版返回 1。
☠️ 两个环境坑：Docker 连不到 `100.64/10`（所以要用本地回放而不是直连 DGX），
且 Prometheus 3.x 拒收 `python -m http.server` 的 `application/octet-stream`
（要自己发 `text/plain`）—— 这两个现象都与"我的表达式没匹配上"长得一样。

**2026-11-15 换 TensorFold 时的映射**（`tensorfold:*` 没有 `model_name` 标签，面板的 `$model` 变量已删）：

| 用途 | TensorFold | 注意 |
|---|---|---|
| 忙 / 等 | `requests_running` / `requests_waiting` | 另有 vLLM 同名镜像 `num_requests_*`，挑一套用 |
| 进度 | `generation_tokens_total`、`prompt_tokens_total` + `generation_tokens_running` | ☠️ 前两个**请求结束时**才累加，只用它们会把长生成误报成卡死；第三个是实时 gauge，要一起看 |
| 卡死 / 断开 | `pair_stalled` / `pair_broken` | 引擎自报，Stuck 用了；现在的 Zig 版**不导出**，这个分支恒空，只剩进度信号 |
| 重启 | `resets(prompt_tokens_total)` | 没有 `process_*` |
| 排队延迟 | **无** | 面板换成 prefill 耗时（`request_prefill_seconds`）|
| HTTP 状态码 | **无** | 换成 `client_disconnections_total` / `pair_failed` / `service_refused`（后两个是 counter 但没有 `_total`）|
| prefix cache | `prompt_tokens_cached_total / prompt_tokens_total` | token 口径 |
| 投机解码 | `mtp_accepted_total / mtp_drafted_total`；`generation_tokens_total / decode_rounds_total` ≈ accept length | |

验证换了做法：规则用 `promtool test rules`（与现网同版本 v3.13.0）喂合成序列，9 组正反用例
（含「长生成不误报」「瞬时 stall 不误报」「整机掉线只报 NodeDown」）；再把每个子表达式和
面板的 36 条查询拿到线上 Prometheus 实跑，**非空才算过**。合成数据的标签是自己写的，
只有线上实跑才能抓到标签对不上。

### 4.1 重估三个量（别机械等比）

| 量 | 重估方法 | 现状与历次教训 |
|---|---|---|
| `DgxSparkInferenceDown` 的 `for` | 必须 > 新栈冷启动（读 `STACK_LOAD_TIME`），且留得住余量 | 现为 **10m**。现栈重启约 1 分钟内；首次加载要写 prepared 缓存，约 9.5 分钟，贴着 10m。栈**没有自动重启**，这条是唯一叫人的信号，别放太松 |
| `DgxSparkRequestsQueued` 的 `> 4` | 看**有效**并发上限：条数上限与 KV 池取小的 | 有效上限在 4 到 64 之间变过几次，阈值一直没动：它量的是"有没有人在挨饿"，不是"用了几成容量"，按比例抬高会让它几乎不可能触发。现栈上限 4，jobs-sg 一个作业就占满 |
| `DgxSparkInferenceStuck` 的窗口 | 要跨过**正常的**零进度空窗：长 prefill、客户端不排空 socket | 现为 `[20m]` + `for 5m`。☠️ 2026-09-19 收紧到 `[3m]` + `for 2m`，7 天误报 110 次；良性空窗实测最长 17 分钟。要改先拿历史数据回放，出现更长的良性空窗先抬窗口，别先降 severity |

- **告警里的 runbook 指针与名字不用再改**：指针用栈无关的 `make status/restart/logs/test`（读 `stacks/PRIMARY`），job 名 `dgx-inference`、
  告警名 `DgxSparkInference*` 都不带引擎名。
- **`DgxSparkNodeDown` 的范围**看第二台承不承载推理：TP=2 时两台都盯；某台变成纯备用再收窄，免得为闲置机器半夜发 🆘。
  ☠️ 反过来漏盯一台更糟，2026-08-13 事故就是这么来的。
- 面板在**只换模型名**时不用改（`tensorfold:*` 没有 `model_name` 标签，scrape target 也不含模型名）；**换引擎时整张都要改**（§4.0），
  有些指标没有等价物，只能换口径重画。

## 5. 下发与验收

`git push` → ArgoCD 轮询 3 分钟自动同步（**不要 `kubectl apply` 覆盖**）。按文首"成功判定"
逐条验，注意三条"Synced ≠ 生效"：

| 静默失效 | 为什么 | 判据 |
|---|---|---|
| 网关按**旧路由表**继续跑 | subPath 挂载不收 ConfigMap 更新 + LiteLLM 只在启动时读 config | 看 pod 模板的 `checksum/config` 与 pod AGE（[litellm-gateway.md](../reference/litellm-gateway.md) 坑 C） |
| 调用全 403（只在改了名字时）| 白名单在 Postgres | §3 复跑 = 0 把待改 |
| Open Notebook 默认角色没动 | provisioner 是 PostSync hook，得看它跑没跑 | ArgoCD `syncResult.resources` 里 `kind: Job` 的 `hookType: PostSync` = Synced |

集群内取值的命令形态（别只信 git）：

```bash
# 网关现在每个名字背后是什么（MK 取法见 §3；三条 DGX 的 model 都要是新 served name）
export MK; curl -s --variable %MK --expand-header 'Authorization: Bearer {{MK}}' \
  http://100.107.166.37:31400/v1/model/info | python3 -c 'import sys,json
for m in json.load(sys.stdin)["data"]:
    p = m["litellm_params"]
    if "100.97.87.120" in (p.get("api_base") or ""): print(m["model_name"], p["model"], p.get("order"))'
kubectl --context k3s-homelab -n jobs-sg get cronjob enrich \
  -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[0].env}' | tr ',' '\n' | grep -A1 LLM_MODELS
kubectl --context oracle-k3s -n personal-services get cronjob calibre-metadata-llm \
  -o jsonpath='{.spec.jobTemplate.spec.template.spec.containers[0].env}' | tr ',' '\n' | grep -A1 LLM_MODEL
```

Open Notebook 的接线只能在应用里看（值存的是模型 id，不是名字），照
[open-notebook.md](../reference/open-notebook.md) 那节口径查 `/models`、
`/models/defaults`、`/episode-profiles`。

## 6. 消费方与收尾清理

- **codex 默认直连 DGX**（2026-12-19 起）：地址在 `macbook/ansible/files/llm-clients/llm_clients.py` 的 `DGX_DIRECT`，
  打的是 S1 的缓冲入口 `:8001`（网关的 DGX `api_base` 同样）。换栈只变引擎端口时 homelab 这边都不用改，由 DGX 那边重跑
  `make ingress-install`；换栈后先 `curl -s http://100.97.87.120:8001/v1/models` 确认入口已指到新栈。
  现在的引擎不看请求里的 model 名，codex 发的是 `dgx/main`，**换模型不用动**（☠️ 换成 vLLM 会 404，那时要改）；head 换地址时改它，再 `cd macbook/ansible && just llm-clients base codex`。
- **Qwen Code / codex 的配置由 `just llm-clients` 下发**，走网关的那几条名字不带模型，不用动。⚠️ 上游的 `make switch` 会跑
  `scripts/qwen-model-switch.sh`，把跑它的那台 Mac 的 Qwen Code 启动默认改成直连 DGX；要改回网关就再跑一次 `just llm-clients`。
  `~/Library/Application Support/k8sgpt/k8sgpt.yaml` 走网关的 `studio/main`，不用动。
  ☠️ 手工改端点时**先看主机名再看端口**：Mac 的 OMLX（Studio `100.98.220.75:8000`、M3 `100.97.3.5:8000`）和 DGX 引擎都用 8000。
  **只改 model 名不改 base_url = 指向空端口**，而状态命令照样报正常（上游 `docs/reference/gotchas.md` #9 记着这次事故）。
- **Open Notebook 的旧条目不会自动消失**：provisioner 只增不删。删之前先扫引用
  （notebook / profile 里搜那个 model id），确认无引用再走 `DELETE /models/<id>`。
- 护栏依赖模型行为的作业（calibre 元数据），改模型后**先 `DRY_RUN=1` 跑一轮**再置 0；
  合成输入的复验不等于真书库的 DRY-RUN。

## 7. 回滚（上游退回旧栈时）

上游动作在它自己的仓库：**`make switch TO=<stack-id>`**（2026-09-19 起统一成这一个动词，
`make stack-check` 列出可选栈；旧权重/镜像保留期内有效）。
☠️ 回滚**不是**"git revert 一次就完"：把旧栈当"下一个新栈"，照本文从头执行。上下文、档位、中间的 system、并发上限都要重新采，
退到**不同引擎**的栈时 §4.0 的指标映射还要反向做一遍；这些漏了都是静默的。

## 8. 历史与后续优化（本节的目的是让下一次更快）

| 时间 | 事件 | 记下的一课 |
|---|---|---|
| 2026-08-01 | 网关落地（DGX 主 + Mac 兜底） | [decisions/litellm-llm-gateway.md](../decisions/litellm-llm-gateway.md) |
| 2026-08-25 | Mac 兜底换 Ornith，别名改名 → key 白名单没跟着改，**全挂** | 坑 A 的由来；从此"改别名必同步改 key" |
| 2026-09-02/03 | DGX 换 Flash-Next，本文全流程 | 约一半的 key 受影响；两条阈值要重估；`{"thinking":false}` 变静默空操作 |
| 2026-09-19 | DGX 换 qwen38un（**换引擎 + 换端点 + 变单节点**），本文全流程 | 换的不只是模型名：端点、指标前缀（且 3 个指标无等价物）、拓扑（告警范围、冷启动阈值、Stuck 窗口）全变。☠️ 两条判据同时失效：`reasoning_tokens` 在 SGLang 恒 null、"请求成功"不再证明模型名对（SGLang 原样回显）|
| 2026-11-15 | DGX 换 dsv41（DeepSeek-V4.1-Flash-1017，**换引擎 TensorFold + 换名，同端点**），本文全流程 | 多数 key 要改，外加一个**账户层**的白名单（只扫 key 会漏）。新引擎和 SGLang 一样**接受任意 model 名**；并发上限 64→4，jobs-sg 并发跟着降；指标前缀换成 `tensorfold:*` |
| 2026-12-19 | DGX 换 dsv411214（DeepSeek-V4.1-Flash-1214，TensorFold Zig，同端点 `:8000`），只做了 §1 与 §2 第 1 行 | §3 零把 key 要改：对客户端的名字从此都不带模型。新栈七档档位与中间的 system 都收，三条 DGX deployment 的 `upstream_compat` 声明撤掉。☠️ 同是 `tensorfold:*` 前缀，Zig 版却**没有** `pair_*` 与 `service_refused`：前缀相同不等于指标集相同，§4.0 要逐个指标比对 |

更省事的方案（脚本化采集、契约回归、served name 与指标族消失的哨兵）见
[plans/2026-09-03-dgx-model-swap-optimizations.md](../plans/2026-09-03-dgx-model-swap-optimizations.md)，都没实施，细节以那份为准。

## 9. 附录：本仓库管不到的依赖（谁有权限改）

换栈这件事**大部分东西不在 git 里**，也不在本仓库能写的地方。出事先照这张表定位归属，
别在 `homelab` 里找不存在的那一半。

### A. 上游推理源（本仓库只有消费权，没有写权限）

| 依赖 | 在哪 | 换栈时的角色 | 坏了是响的还是哑的 |
|---|---|---|---|
| DGX 两台 GB10（`100.97.87.120` head / `100.67.164.92`，同一个 TP=2 栈的两个 rank） | **别人 tailnet 的共享节点**，经 Tailscale node sharing 进来 | served name / **端点** / **引擎** / ctx / 冷启动 / 并发上限 / **拓扑**全部由它单方面决定 | 引擎死 = 响（定向告警）；**换栈 = 哑**（只有第一张空面板或第一个异常回答才发现） |
| `nv-dgx-spark` 仓库 | 本机 `~/projects/meirongdev/nv-dgx-spark` | `stacks/PRIMARY` + `stacks/<id>/stack.env` 登记"谁是主力"（与现网对不上过，以 `/v1/models` 为准）；memwatch、**权重与镜像保留期 = 我们的回滚窗口** | 那边换栈而我们没跟上，表现是哑的（见上一行）|
| M3 上的 OMLX（`100.97.3.5:8000`） | 另一台机器（笔记本） | embedding / TTS / STT 全在这，没有对话模型；与换 DGX 模型无关 | 哑的 |
| Mac Studio 上的 OMLX（`100.98.220.75:8000`） | 另一台机器 | DGX 首选组 `homelab/dgx-first` 的兜底上游、内部流量的首选 | 兜底拿不拿得到是哑的（不受 key 白名单影响，见 [坑 A](../reference/litellm-gateway.md)） |
| OpenRouter | 第三方 SaaS | 第三来源；**目录与限额在对方手里**（以接口的 pricing 为准） | 免费档 429/503 是响的；目录漂移是哑的 |

### B. 运行时状态：在本仓库部署、但**不在 git 里**

| 状态 | 真身 | 后果 |
|---|---|---|
| 虚拟 key 的模型白名单、花费账本 | LiteLLM 在 `databases/apps-pg` 的 `litellm` 库 | §3；改了名字却漏改它 = 清单正确 + Synced + 全 403 |
| Open Notebook 已注册的模型与 defaults | 应用自己的数据库 | provisioner 只增不删 → 旧条目变死选项，得手删（§6） |
| Calibre 书库内容与 `#meta_src` 标记 | oracle 节点上的 `calibre-books-local` PVC | 元数据作业跑没跑成只能查库，git 里看不出来 |

### C. 消费方配置：在本机 dotfiles

由 `cd macbook/ansible && just llm-clients` 下发：`~/.codex/config.toml`、`~/.codex/*.config.toml`、`~/.codex/homelab-models.json`
（窗口靠它的 `context_window`，不是 `model_context_window`）、`~/.qwen/settings.json`（真正生效的端点是 `security.auth.baseUrl`）。
另有手工维护的 `~/Library/Application Support/k8sgpt/k8sgpt.yaml`。
key `LITELLM_VK` 在 `~/.secrets.sh`，本机走网关的消费方共用一把，坑 A 一旦发生是全体。

### D. 应用源码在别的仓库：homelab 只给 env

| 镜像 | 源码 | 我们改不动的东西 |
|---|---|---|
| `ghcr.io/meirongdev/jobs-sg` | `~/projects/meirongdev/jobs-sg` | 提示词、严格 JSON 契约、**关思考的 kwargs 名**（env `LLM_THINKING_KWARG` 可换）、`DefaultTimeout` |
| `litellm/litellm@sha256:…` | 上游开源 | 通配别名的拼接行为（`openrouter/*`；已删的 `nvidia/*` 就是因此多带一层前缀、全部 404） |
| calibre 镜像 | KovidG 上游 | 我们内嵌的脚本在 git，但 calibre 本体与书库格式不在 |

**这一类最贵**：一条静默失效（关思考的开关名）源头在别人的仓库与镜像里，
本仓库 grep 不到。判据只能是运行时的 `usage.completion_tokens_details.reasoning_tokens`。

### E. 密钥真值在 Vault，git 里只有引用

`secret/homelab/litellm*`（master key / UI 口令 / OpenRouter）、
`secret/oracle-k3s/calibre-metadata`（那把窄白名单 key），经 ESO → Deployment env。
所以"改一把 key"往往是 Vault + Postgres 两处，而不是改一个文件。

### F. 第三方与网络

Cloudflare（Tunnel / DNS / WAF —— 管理接口经公网会被 `error code: 1010` 挡，所以走
NodePort）、Tailscale（DGX 是别人 tailnet 共享进来的节点，能不能直连由两边 NAT 决定，见
[litellm-upstreams.md](../reference/litellm-upstreams.md) DGX 表「传输」）、GitHub（ArgoCD 的 git 源 + CI + pre-push 钩子）、
镜像与权重分发（litellm 镜像按 digest pin；推理引擎的镜像与权重由上游拉，本仓库不碰）。
