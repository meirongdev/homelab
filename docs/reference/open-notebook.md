# Open Notebook — AI 研读知识库（架构事实）

> Last updated: 2026-12-29
> Status: 生效事实
> Scope: Open Notebook（NotebookLM 自托管替代）在 homelab 集群的部署形态、模型接线、
> 配置真相源地图、备份口径，本文是 source of truth。
> 批量摄取操作见 [../runbooks/open-notebook-ingest.md](../runbooks/open-notebook-ingest.md)；

> ⚠️ **2026-12-22 M2 损坏下线**：下表 Embedding / STT / TTS 四行的上游原来是 M2 上的 OMLX，现在由 M3 的 OMLX 提供：网关的别名与模型名不变，只是 `api_base` 指向 M3，Open Notebook 一侧不用动。依赖 M3 常开与防火墙放行（见 [litellm-upstreams.md](litellm-upstreams.md) 文首的上线顺序）。

## 部署形态

| 项 | 值 |
|---|---|
| 集群 / ns | homelab / `personal-services`（ArgoCD `personal-services` App，目录源自动纳管） |
| 清单 | `k8s/helm/manifests/personal-services/open-notebook*.yaml`（app + provision）；摄取 Job 在 oracle 的 `cloud/oracle/manifests/personal-services/open-notebook-ingest.yaml` |
| 形态 | 两容器：`lfnovo/open_notebook` + `surrealdb:v2`（rocksdb；`-single` 变体上游已弃用） |
| 对外 | `notebook.meirong.dev` → HTTPRoute 只路由 8502（Next.js 前端把 `/api/*` 内部转发到 5055 的 FastAPI，5055 不直接对外） |
| 认证 | 应用自带 `OPEN_NOTEBOOK_PASSWORD`：浏览器走登录页；**API 走 `Authorization: Bearer <该口令>`**，它是公网 `/api/*` 的唯一屏障 |
| 探针 | startup/liveness 打 `:5055/health`（免鉴权、连得上 DB 才 200）；readiness 打 `:8502/` |

**为什么在 homelab 不在 oracle**：两台 DGX Spark 是跨 tailnet 共享节点，按"人"授予，
`meirongdev@` 的设备可达，oracle 的 tagged-device 在 netmap 里根本没有它们。
批量摄取 Job 则跟着书库在 oracle（它挂书库 PVC，PVC 不能跨集群），经公网
`notebook.meirong.dev/api` 把文件推回来，见 [摄取 runbook](../runbooks/open-notebook-ingest.md)。

## 模型接线（provisioner 声明式管理）

**真相源是 `k8s/helm/manifests/personal-services/open-notebook-provision.yaml`**（PostSync hook
幂等 reconcile，改模型 = 改它 + git push；不 prune UI 手工加的实验项）。当前指向：

2026-11-11 起**全部模型调用经 LiteLLM 网关**：两个凭据（`dgx-vllm`、`mac-omlx`，名字只剩历史含义）的
`base_url` 都是 `http://litellm.litellm.svc.cluster.local:4000/v1`，`api_key` 是虚拟 key `key_alias=open-notebook`
（Vault `secret/homelab/open-notebook` 的 `litellm_key` → Secret `open-notebook-litellm` → provisioner 每次 sync 写入）。
personal-services 的网络策略随之只放行 litellm:4000，不再给 DGX、M2 开 tailnet 例外。

| 角色 | 网关别名（= open-notebook 里的模型名） | 网关后面 |
|---|---|---|
| 对话/转换/长上下文/工具（默认）、播客台本 | `studio/main`（2026-12-05 起；此前默认位是 `DeepSeek-V4.1-Flash-1017`、备选位是 `studio/qwen3.8-27b`，12-05 合并成这一个对话模型） | key 带 `aliases`：Studio 首选、DGX 兜底；按 262k 用 |
| Embedding | `mlx-community__Qwen3-Embedding-4B-4bit-DWQ`（2560 维） | M3 OMLX |
| STT | `mlx-community__Qwen3-ASR-1.7B-8bit` | M3 OMLX |
| TTS | `mlx-community__Ming-3.0-tts-0.5B-8bit`（36 个具名音色，2026-12-08 起）| M3 OMLX |
| TTS 备选（非默认，UI 手动切） | `mlx-community__Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit`（9 个具名音色）| M3 OMLX |

Mac 那四个别名在网关里按 OMLX 的模型 ID **原名**建（litellm.yaml「open-notebook 专用」）：这里的模型按名字
绑在凭据上、API 没有 PUT，改名得在 UI 删了重建，所以是网关迁就这边。上游模型的事实（served name / 端点 /
ctx / 冷启动 / 回滚）以 [litellm-upstreams.md](litellm-upstreams.md) 的「DGX 主力栈」为准。

- ☠️ 模型名必须同时在网关的 model_list 里、且在 `open-notebook` 那把 key 的白名单里（[litellm-gateway.md](litellm-gateway.md) 坑 A）。
  写错当场 400，不再像直连 SGLang 时那样静默回显。
- 2026-11-11 删掉了两个经网关后不可用的旧条目：`qwen3.8-27b-sglang`（本来就是死条目）、
  `mlx-community__Qwen3.6-35B-A3B-nvfp4`（原先直连 OMLX 的第二备选；网关刻意不暴露它，M2 装不下两个 35B）。
  删前按下面第 3 条直扫 SurrealDB 19 张表，外部引用为 0。第二备选改由 `studio/qwen3.8-27b` 接替（12-05 改名 `studio/main` 并成默认）。
- ⚠️ 网关到 M3 的 OMLX 用 `api_key: dummy`，能用**只是因为** Mac 上开着 `allow_unauthenticated_inference: true`。
  它一丢，Mac 那四个角色一起失败，见 [omlx-inference-metrics.md 的「鉴权」](omlx-inference-metrics.md#鉴权omlx-07-起)。

### ☠️ DGX 换主力栈时要核的三件事

1. **长上下文有硬上限 262144**：`large_context_model` 与三个播客 episode profile 塞整本书会
   超窗（它的 key 带 `aliases`，平时先到 Studio 的 Muse Glimmer 1.5，`/v1/models` 报 1M ctx；降到 DGX 才撞这个上限）。长书截断或报超窗时先按这条判，别先怀疑上游挂了。
2. **端点只在网关改**：凭据的 `base_url` 指向网关，换栈、换端口都只改 litellm.yaml。
   网关别名若跟着改名，这里的模型名、默认位、播客 profile 和 key 白名单要一起改（第 3 条的旧条目问题随之而来）；
   别名不改名就什么都不用动。凭据名**刻意不随引擎改名**（provisioner 只增不删，改名只会多一条死凭据）。
3. **改名不带走旧条目**：unmanaged models 只打 note，旧条目得在 UI 手删。删前确认没有引用，
   ☠️ **判据是直查 SurrealDB 全部表**（`ws://open-notebook-surrealdb…` 的 HTTP `/sql`，
   `INFO FOR DB` 取表名后逐表 `SELECT *` 再 grep model id），别只扫 API：本版本
   `/podcasts`、`/search-templates` 是 404，扫不到不代表没有。
   - 扫描脚本的写法：在 open-notebook 容器里用 `SURREAL_*` 环境变量拼 HTTP `/sql`（`surreal-ns` / `surreal-db` 头 +
     Basic auth），`INFO FOR DB` 取表名后逐表 `SELECT *`，在结果里数 model id 的出现次数；只在 `model` 表命中才算无引用。

### 语音模型换不动：调用口径把选择锁死了

Mac 上另有 4 个新语音模型全部不采纳，理由、实测与复现见
[decisions/omlx-speech-model-selection.md](../decisions/omlx-speech-model-selection.md)。
决定结果的是两条调用口径而不是模型能力：TTS（`podcast_creator/nodes.py:273`）只发
`text` / `voice` / `output_file`，所以 `/v1/audio/voices` 返回 `[]`、要 `instruct` 或参考音频的
TTS 不可用（只在合成那步 500）；STT（`content_core/processors/media/audio.py:146`）按 10 分钟
切段，所以能不能扛住 10 分钟才是判据，☠️ 两个新 ASR 在长音频上一个截断、一个重复崩塌，
**都返回 HTTP 200**。换模型前先跑 ADR 末尾那段复现。

### 播客 profiles 是第二套接线，不吃上面这张表

`/models/defaults`（上表）与播客的 episode/speaker profile 是两套独立配置。前端的
`needsModelSetup()` 只看三个字段（episode 的 `outline_llm`/`transcript_llm`、speaker 的
`voice_model`），上游首启 seed 出来全是 null，所以 defaults 全配好、test 全绿，Podcasts 页
照样常驻黄条 `Setup required: Some profiles don't have models configured yet`。

第二层：**seed 的 `speaker.voice_id` 是 OpenAI 音色名**（`nova`/`alloy`/`echo`/`shimmer`/`ash`），
Qwen3-TTS 一律 `500 Speaker 'nova' not supported`。只补 `voice_model` 会让黄条消失、播客推迟到
合成那步才炸，**音色必须一起换**。可用音色在 provisioner 的 `TTS_VOICES` 里写死（2026-11-11 起；
provisioner 所在 ns 碰不到 tailnet，而音色表是 OMLX 自己的端点、网关不代理）。换 TTS 模型时从能连 tailnet 的
机器现取，更新 `TTS_VOICES`：

```bash
curl -s "http://<OMLX 节点 Tailscale IP>:8000/v1/audio/voices?model=mlx-community__Ming-3.0-tts-0.5B-8bit"
```

现由同一个 provisioner 的 `EPISODE_PROFILE_LLMS` / `SPEAKER_VOICES` / `PODCAST_LANGUAGE` 纳管。
它是 read-modify-write：`PUT` 收的是 *Create* 模型即整体替换，故 seed 的文案/backstory 原样回填，
只覆盖这几个字段。

- 音色分配以清单的 `SPEAKER_VOICES` 为准（三个 speaker profile `tech_experts` / `business_panel` /
  `solo_expert`，profile 内不重复）。2026-12-08 起是 Ming 的音色：性别与旧 CustomVoice 映射一致，
  基频（男档 116–127Hz / 女档 ≥188Hz）与中英双语覆盖率实测过——音色名不能按名字猜（皮六/悟空名字像
  男的、实为女档），见 [omlx-speech-model-selection.md](../decisions/omlx-speech-model-selection.md)「Ming-3.0-tts 评估」。
  声明了后端不认的音色时 provisioner 拒绝写入只告警（黄条继续亮就是告警本身）。
- `PODCAST_LANGUAGE` 目前 `None`（上游默认英文），要中文播客填 `"zh"`。

### 已知边界

- **Rerank 无消费位**：Mac 的 OMLX `/v1/rerank` 可用，但 Open Notebook v1.14 的
  providers/defaults/search 都没有 rerank 概念，刻意未注册。
- **TTS 的 model test 永远 WARN**：上游 test 硬编码 voice=`alloy`，Qwen3-TTS 不认。功能本身是好的
  （voice=`serena` 直打出真 WAV），但同一个原因让 seed 的 speaker profile 生不出播客，见上一节。
- mp3 是默认口径（esperanto TTS 默认 `response_format=mp3`，STT 分段也重编码成 mp3），OMLX
  两头都吃，不是故障点。
- **DGX 是跨境链路**（k8s-node 在 SG，spark 在 CN，经 DERP hkg 中继，RTT 数十 ms）：流式对话无感，
  逐条同步调用会被 RTT 吃掉。
- **Mac 是笔记本**，多模型按需换入换出，embedding 批任务与 TTS/35B 并发时延迟会跳。
  ☠️ 被选中卸载的模型进入 `unload pending` 后对所有请求报 `is busy`，直到对面在飞的请求跑完，
  会整集打掉播客。重试耐心已从上游 ~15s 提到 ~135s（`PODCAST_RETRY_*`），仍跨不过一个
  10 分钟音频的 STT 请求，所以在 Mac 上跑批量模型活儿时别同时生成播客。→
  [records/2026-08-22-podcast-tts-unload-pending.md](../records/2026-08-22-podcast-tts-unload-pending.md)

## 配置真相源地图

| 什么 | 活在哪 | 丢了怎么办 |
|---|---|---|
| Deployment/Service/Route/探针 | git（manifests） | ArgoCD 重建 |
| 模型 credentials/models/defaults | git 声明（provisioner）→ SurrealDB | 任意一次 sync 的 hook 重建 |
| 播客 profiles 的模型/音色接线 | 同上 provisioner（profile 文案/backstory 只活在 DB，是上游 seed 的默认值、非我们的决策，不纳管） | hook 重建接线；文案随 SurrealDB 恢复 |
| 摄取参数（notebook id / pattern / 上限） | git（`open-notebook-ingest.yaml` 的 params ConfigMap）| 即历史记录，"灌过什么"可追溯 |
| 三个密钥（encryption-key / app-password / surreal-password） | Vault `secret/homelab/open-notebook` → ESO | ⚠️ **encryption-key 丢失 = 库内所存模型凭据永久解不开** |
| notebooks / sources / 笔记 / 向量 | SurrealDB（PVC `open-notebook-surreal-local`） | restic 夜备的 `open-notebook.surql`（逻辑导出）恢复 |
| 对话线程状态 | `checkpoints.sqlite`（PVC `open-notebook-data-local`） | restic 夜备按 `*.sqlite*` 模式收录 |
| 上传原件 / 播客音频 | 同上 PVC，不备份 | 书库里的可重灌；**UI 直传且不在书库的原件是唯一真丢项**（提取文本/向量仍在 DB） |

备份/恢复细节见 [../runbooks/backup-recovery.md](../runbooks/backup-recovery.md)（SurrealDB 走
HTTP `/export`/`/import`，与 Vault raft snapshot 同属"逻辑 dump"路线）。

## 运维备忘

- 轮换 `app-password`：`vault kv put secret/homelab/open-notebook …`（三键一起写，KV v2 整体替换）
  → ESO 立即同步 → 重启（env 注入，不重启不生效）：

  ```bash
  kubectl --context k3s-homelab -n personal-services annotate externalsecret open-notebook-secret \
    force-sync="$(date +%s)" --overwrite
  kubectl --context k3s-homelab -n personal-services rollout restart deploy/open-notebook
  ```
- 后台任务并发 `OPEN_NOTEBOOK_WORKER_MAX_TASKS=2`（5600H 笔记本控制面资源约束，别与 LGTM/Vault 抢 CPU）。
- HTTPRoute 首次部署若见 `ResolvedRefs=False/BackendNotFound`：Cilium 不会因 Service 后到而重算，
  给路由加个临时注解碰一下，见 [runbooks/add-service.md](../runbooks/add-service.md) 步骤 3。
