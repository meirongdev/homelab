# Mac 舰队架构与运维事实 (Mac Fleet)

> Last updated: 2026-12-31
> Status: 生效事实
> Scope: Apple Silicon Mac 舰队（M3 MacBook Pro / Mac Studio / M5 工作站 / 家人 M1 Air；M2 已于 2026-12-22 损坏下线）的角色分工、推理栈（OMLX / mlx-serve / DFlash2）、开发环境边界、`herdr` 远端派活、系统更新与 Homebrew 升级策略、无头 GUI 手动基线。
> Ansible 配方与操作入口见 [macbook/ansible/README.md](../../macbook/ansible/README.md)，局部红线见 [macbook/AGENTS.md](../../macbook/AGENTS.md)。

## 1. 节点角色与分组边界

| inventory 主机 | 机器 | 连接 | Prometheus job | 角色 |
|---|---|---|---|---|
| `mac-studio` | Mac Studio M5 Max / 128G | **`matstudio`**`@100.98.220.75` | `node-exporter-mac-studio`（`cluster=mac-studio`） | 主对话 OMLX（Muse Glimmer 1.5，2026-12-29 起；备用 Qwen4-35B-A3B）· mlx-serve（LTX-2.5 文生视频，tailnet 内仅个人设备可调、不进网关）· 全权限 + 受限 Multica daemon · herdr 远端 |
| `mbp-m3-pro` | MacBook Pro M3 Pro / 18G，顶替坏掉的 M2（2026-12-22） | `matthew@100.97.3.5` | `node-exporter-macbook`（`cluster=macbook`，`nodename=mbp-m3-pro`） | 软件环境 · agent CLI · herdr 远端 · OMLX（embedding / ASR / TTS）；multica 尚未接入（见下） |
| `m5` | MacBook Pro M5，日常工作机 | 本地连接 | 无 | 控制端与日常开发（`base`/`dev`/`ops`/`workstation`） |
| `mba-m1` | MacBook Air M1 / 8G（家人日用，电池/睡眠） | `100.66.141.0`（用户在 gitignored `host_vars/mba-m1.yaml`） | 无 | 精简 brew 包 + `qwen` + `herdr`（不碰 homelab 凭据） |

- 全舰队 SSH 密钥 `~/.ssh/vgio`；`mba-m1` 登录用户名是真人姓名，不进公开仓库，缺 `host_vars/mba-m1.yaml` 时 Ansible 会用 `matthew` 登录报 `Permission denied`。
- ☠️ `m5` 刻意不进 `macs` 组（避免被 `power` 禁睡眠、`os-update` 无人值守重启、`node-exporter` 影响）。
- ☠️ `mba-m1` 刻意不进 `macs` / `base` 组：`base` 的 `mac-sync` 会赋予免密 SSH 进 Studio 的能力，且 8G 内存跑不了 OMLX。
- **M2（`mbp-m2-pro`）2026-12-22 损坏下线**，已从 inventory、Prometheus、Tailscale ACL 移除；它在 LiteLLM 里的 `m2/*` 两条路由、`ltx-serve` 剧本与 `ltx_serve` 组 2026-12-23 也一并删除（OpenMAIC 出图改指 M3 的 klein、不再配出片）。它的 OMLX 向量/语音（embedding / TTS / ASR）同日在 M3 上用同名模型重新部署（见下）；`mlx-serve` 文生图换到了 M3，只剩 FLUX.2 klein（见下）；全权限 Multica daemon 现在没有主机。
- **`mbp-m3-pro`（M3 Pro / 18G，2026-12-22 起）**：
  - 连接用 Tailscale IP：它的 LAN 地址是 DHCP、改过一次；`node-exporter` / `macmon` / `omlx` 也断言 `ansible_host` 是本机的 `100.x`。
  - 在 `mlx_serve` 里，上限单独算（18G）、且只放 FLUX.2 klein 4B 4-bit：Qwen-Image-2.1 的 8-bit 要 17.7G，4-bit 约 10.5G 按预检的算法也塞不进与 OMLX 共用的余量（没实测）。OMLX 只放 M2 当年网关里接线的四个小模型（下面「OMLX」）。
  - 还没接入：`multica`、`k8s_agents`（k8s 只读身份要它自己的 ZITADEL 服务用户，别复用 M2 的）。
    `mac-sync` 仍有意没跑：`~/projects` 已于 2026-12-23 从 Studio 一次性复制过去，之后两边只走 git。
  - dotfiles 于 2026-12-23 按 `role=agent` 下发。claude 的登录不随 chezmoi 走，要在本机登录一次；qwen / codex 不用登录，跑 `just llm-clients mbp-m3-pro` 即可（2026-12-29 已跑）。
    新机器没跑 chezmoi 之前，`mise` 剧本末尾的 `.zshrc` 断言会失败，不是剧本坏了。
  - ☠️ 远程首次入列的 sudo 步骤要人在自己的终端里输一次密码，Claude Code 的 `!` 没有 TTY。`brew install --cask` 装 `.pkg` 类
    （Tailscale.app）时 sudo 过不去：brew 的 Ruby 只放行白名单环境变量，自定义的密码变量会被丢掉。改成 `brew fetch --cask` →
    `pkgutil --check-signature`（要 Tailscale Inc. 的 Developer ID Installer）→ `sudo -S /usr/sbin/installer -pkg … -target /`，密码走 stdin。
  - macOS 27.3 起 `sshd -T` 输出驼峰关键字（`PasswordAuthentication no`），`ssh-key-only.yaml` 的断言已先转小写再比。

## 2. 推理服务、模型配置与实测数据

### OMLX / `mlx-serve` 部署要点

- **OMLX**（`omlx` 组：`mbp-m3-pro` + `mac-studio`；Studio 2026-12-29 升到 0.8.9（当时最新的正式版），M3 还是 0.8.8。`omlx.yaml` 平时 `state: present` 不升级，升级是有意识的动作：`just omlx-upgrade <host>`，一次一台，brew update → 升 formula（旧 keg 留作回退）→ 重启并验收，验收后手动 `brew cleanup omlx`；python@3.11 被连带升级时会在重启前停下，先 `just firewall <host>` 再 `just omlx <host>`）：新机器第一次装有三个坑，playbook 已处理：① Homebrew 7 拒绝加载未信任 tap 的 formula，`brew trust --formula` 只信 omlx 一个；② 没装完整 Xcode 时 formula 交互问「不带自定义内核安装吗」，非交互读到 EOF 就取消（brew 只报 `SystemExit: exit`），playbook 替它答 `y`，自定义内核只加速 GLM / MiniMax / Qwen3.5+ 这类对话 LLM（两台现在都没编译出内核二进制）；③ 装完要先 `just firewall <host>` 放行 Python.app，否则 Tailscale 进来的连接挂起超时。
- **模型与运行时设置由 IaC 管**（2026-12-22 起）：`macbook/ansible/vars/omlx-models.yaml` 声明每台该有哪些模型（来源仓库、对外 ID）、每模型设置与全局的内存档位 / 并发，`just omlx-models <host>` 同步（`--check` 只看差异）。走 OMLX 自己的 admin API，改动立即生效、不重启服务。**只增不删**：磁盘上多出来的模型只报告为 unmanaged；**只比声明了的键**，没写的仍归 admin 面板；☠️ 写了的键在面板里改了会在下次同步时被改回来。同步脚本 `files/omlx-models/omlx_models_sync.py` 的坑都已处理：下载器固定落两层目录 `<org>/<name>/`、对外 ID 变成裸名，脚本下完改成平铺的 `org__name` 再 `POST /admin/api/reload`（0.8.8 上不用重启。☠️ 但 reload 会把所有已加载的模型立即卸载，日志写的是 `Unloading model: … (immediate abort)`，生产模型也在内，下一个请求要等它重新载入，Qwen4 约 6 秒；2026-12-29 下载 Nano 时实测。所以下载新模型挑没人用的时候）；下载任务按 `task_id` 轮询（已完成的旧任务一直留在列表里，按仓库名找会误判）；`PUT /admin/api/models/<id>/settings` 是合并语义但请求体严格校验，只发有差异的键，别把 `GET` 回来的整份送回去。没有 API 的部分：DFlash 草稿模型只校验目录在不在，要手工放。
- **M3 上的模型（2026-12-22，M2 原先网关里接线的那四个）**：`mlx-community__Qwen3-Embedding-4B-4bit-DWQ`（2560 维）、`mlx-community__Qwen3-ASR-1.7B-8bit`、`mlx-community__Qwen3-TTS-12Hz-1.7B-CustomVoice-8bit`（9 个音色）、`mlx-community__Ming-3.0-tts-0.5B-8bit`（36 个音色），合计约 8.5 GiB。内存 `memory_guard_tier=custom` + `memory_guard_custom_ceiling_gb=6`、`max_concurrent_requests=2`、四个模型 `ttl_seconds=900`。上限从 10 压到 6 是为了和 mlx-serve 同机：OMLX 单独跑时 10G 能让四个同时驻留且无换页，但此时再出图，系统会把约 10 GB 压进换页；压到 6G 后 OMLX 自己更勤地换出模型（重新载入约 1–2 秒，实测），同驻出图的换页降到 1–2 GB 量级，OMLX 没有驻留时出图零换页。网关这四条（`litellm.yaml` 的 `api_base`）、oracle `litellm` 的 egress、ACL（node0 与 k8s-node / worker → m3 `tcp:8000`）与 Prometheus 的 `omlx-*` 抓取都指向 M3。☠️ 作为网关上游要先过三关，缺一关就是静默不通：`just firewall mbp-m3-pro`（放行 OMLX 的 Python.app）、`just power mbp-m3-pro`（禁睡眠，新机默认空闲 1 分钟就睡，睡了 tailnet 就断）、`just tailscale apply`。累计计数器（`omlx_alltime_*`）另需 `just omlx-metrics mbp-m3-pro`：它依赖 `mlx-learning` 仓 venv 里的渲染器（M3 上没有，playbook 会明确报错、不装半截），不装也不影响 `omlx-status` / `omlx-models` 两个抓取。
- **OMLX 通用**：formula 在 `jundot/omlx` 主仓（不带 URL 的 `brew tap` 会拉不存在的 `homebrew-omlx`）。`omlx.yaml` 只合并 `~/.omlx/settings.json` 四个键：`server.host=<Tailscale IP>,127.0.0.1`（☠️ Tailscale 必须排第一，排反了开机早于 Tailscale 时静默只剩回环）、`server.port=8000`、`auth.api_key`（Vault `secret/homelab/omlx`）、`auth.allow_unauthenticated_inference=true`。0.7 起无 API key 拒绝监听非回环会 crash-loop（[复盘](../records/2026-09-29-omlx-07-no-api-key-crashloop.md)）。
- **`mlx-serve`**（`mlx_serve` 组：M3 + Studio；原先在 M2）：`ddalcu/mlx-serve` tap（formula 只做 rpath 修补与重签名，只信这一个），LaunchAgent `com.meirongdev.mlx-serve` 听 `127.0.0.1:11234`。内存上限**按主机在 inventory 里给**（`mlxs_gpu_ceiling_gib`，没写剧本断言失败）：M2 当年 19G（Qwen-Image-2.1-Turbo 预检 ~18.8G，OMLX 压到 8G，合计 27G wired 上限）；M3 是 6G（FLUX.2 klein 预检 = 模型 4.3G + 预热缓冲 1.5G ≈ 5.8G，给 5 实测被 503 拒绝），单模型驻留、闲置 900s 卸载。☠️ 必带 `--api-key-strict`（经 `tailscale serve` 转发进入时被视为回环，回环默认免 key）。
  - **模型走 IaC**：`mlxs_models`（HF 的 org/name）→ `files/mlx-serve/hf_fetch.py`，逐文件下载、可续传、校验 LFS 的 sha256，下完让服务重扫、不重启。不用 `mlx-serve pull`：它只认权重在根目录的仓库，mflux 布局（FLUX.2 klein）会报 `has no weights this pull can fetch`。
  - **M3 上的 FLUX.2 klein 4B 4-bit（2026-12-22 实测）**：`mlx-community/FLUX.2-Klein-4B-4bit`，权重约 4.3G，1024² 一张约 38 秒（Metal 上限 14.7G 的机器上，OMLX 不驻留时零换页）。画质：写实场景好；**中文招牌文字是乱码**（要求写「春节快乐」得到的是形似汉字的笔画），需要画中文字的场景它不合适。tailscale serve 的 tailnet 转发由 `just mlx-serve` 建（先在回环上验过「无 key 401」才建，Tailscale 自己持久化），再经 tailnet 验一次无 key 401；ACL 放行 node0 → m3 `tcp:11234`，网关路由 `macpro/flux.2-klein-4b`。不想对 tailnet 暴露的主机在 inventory 里写 `mlxs_tailnet_forward: false`。
- **Studio 上的 LTX-2.5 4-bit 文生视频（2026-12-22 试装后保留）**：`ddalcu/LTX-2.5-MLX-Serve-4bit`（磁盘约 36G），走 mlx-serve 自带的 `/v1/video/generations`，上限 60G、闲置 900s 卸载。
  - **实测**：1280×704、121 帧（约 5 秒、24 fps）约 2–2.5 分钟，mlx-serve 内存峰值约 12 GB、无换页；同时解码的 Qwen4 降到基线的约 70%，出完立刻恢复（只测了一个提示词）。画质：画面干净、全程稳定，镜头偏平；4-bit 包没有 Diffusion 解码器（只有 8-bit 带）。
  - **tailnet 内直连 `http://100.98.220.75:11234`（2026-12-23 起），没进网关**：响应是未封装的 rgb8 帧 + PCM（5 秒约 440MB 的 JSON），要自己用 ffmpeg 封装（`-f rawvideo -pix_fmt rgb24 -video_size WxH -framerate 24` + `-f s16le -ar 16000 -ac 2`）；经 Cloudflare 必然 524。要进网关得先有一个 `/v1/videos` 形态的异步包装层（ltx-serve 的活）。
  - **谁够得着**：只有 `mbpm5`、`phone`（ACL 里 `*:*` 那条）；node0 / k8s-node / worker / m3 刻意不通，tests 里有 deny。要让别的机器调，先在 `tailscale/terraform/main.tf` 加 grant 与 test，别靠 key 单兜。验证：M5 经 tailnet 带 key 生成 512×320、25 帧约 21 秒（16.5 MB JSON），无 key 返回 401；5 秒 1280×704 的 440MB 整包没走过 tailnet。
  - **调用方取 key**：`ssh matthew@100.98.220.75 'cat ~/.mlx-serve/api-key'` 经管道交给调用方，别放进命令行参数（Tetragon 会把 argv 送进 Loki）。出 mp4 的最小客户端写法见 `macbook/ansible/files/mlx-serve/ltx_client.py`。
  - ☠️ **key 是本机随机值，不是 Vault 那把**：Studio 上有全权限 agent，读得到这个用户目录。`just mlx-serve` 的默认目标是整个组，会把 Vault 的 key 也写进 Studio 并重启它，只动 M3 请 `just mlx-serve mbp-m3-pro`。tailnet 转发由 `just mlx-serve mac-studio` 建（那样跑时 Vault 的 key 不会被写进来，Studio 沿用它自己那把；整组默认目标才有这个坑）。
  - **评估过 MiniMax-H3（4-bit，2026-12-23）后撤下**：同尺寸同提示词 Turbo 约 5 分钟、内存峰值约 28 GB、同时解码的 Qwen4 降到约 27%；画面更有电影感、狐狸毛发细节丰富得多，音频也更有起伏，但许可证默认不授权美国 / 欧盟 / 英国 / 韩国，对共用对话主机的代价太大。包已删（模型目录要手工删，剧本不管删除，删后要重启 mlx-serve 才会让它从模型列表消失）。

### Mac Studio 备用模型 Qwen4 与 DFlash2 实测（2026-12-16 测；12-29 前是主模型）

- `Qwen__Qwen4-35B-A3B`：2026-12-29 起是备用，主模型换成 Muse Glimmer 1.5（见下一节），网关不再指向它；没设闲置卸载，载入后会一直占着内存，直到被踢（目录 `~/.omlx/models/Qwen__Qwen4-35B-A3B/`，来源 [mlx-community/Qwen4-35B-A3B-oQ4e-mtp](https://huggingface.co/mlx-community/Qwen4-35B-A3B-oQ4e-mtp)：oQ 混合精度 4-bit 包、带 MTP 头，权重 35.2 GB、`/v1/models/status` 报常驻约 36 GB，**不是**未量化原版；`model_fallback` 关闭；`Qwen3.8-27B-MLX-4bit` 已于 2026-12-16 下线删除）。受限 multica 同日起经网关 `homelab/studio-first` 调用，本机无直连固定消费方。
- `~/.omlx/model_settings.json` 关键配置（2026-12-22 起由 `vars/omlx-models.yaml` 声明并同步，实测与下面一致）：
  ```json
  "Qwen__Qwen4-35B-A3B": {
    "temperature": 1.0, "top_p": 0.95, "top_k": 20, "mtp_enabled": false,
    "trust_remote_code": true, "chat_template_kwargs": {"reasoning_effort": "xhigh"},
    "dflash_enabled": true,
    "dflash_draft_model": "/Users/matstudio/.omlx/drafts/RadixArk/Qwen4-35B-A3B-Dflash2"
  }
  ```
- **DFlash2 草稿模型**：OMLX 0.8.6 起原生支持 Qwen4，草稿用 `RadixArk/Qwen4-35B-A3B-Dflash2`（5 层 causal，bf16 753 MB，加载量化为 4-bit），放在 `~/.omlx/drafts/` 下避免混入 `/v1/models`。⚠️ 勿用 `incoai/Qwen4-35B-A3B-DFlash2`（给 Splash 引擎用）；`mtp_enabled` 与 `dflash_enabled` 互斥。
- **重建下载与生效判据**：
  ```bash
  D=~/.omlx/drafts/RadixArk/Qwen4-35B-A3B-Dflash2
  HF_HUB_DISABLE_XET=1 /opt/homebrew/opt/omlx/libexec/bin/hf download RadixArk/Qwen4-35B-A3B-Dflash2 --local-dir "$D"
  ```
  生效日志（`~/.omlx/logs/server.log`）：`DFlash drafter attached to engine: …Qwen__Qwen4-35B-A3B (kind=dflash2, …)`。
- **热启动单请求实测**（2026-12-16，512 token，关思考；开前基线 139 tok/s；首请求因深度校准约 19 tok/s，勿拿它判回退）：

| 场景 | 贪婪（`temperature=0`） | 默认采样（`temperature=1.0`） |
|---|---|---|
| 写代码 | 228 tok/s（+64%） | 189 tok/s（+36%） |
| 中文长文 | 166 tok/s（+19%） | 152 tok/s（+9%） |

- 内存：全局用自动档（`memory_guard_tier=balanced`、上限 0=自动，池上限实测约 105 GB 且随可用内存浮动）、并发 8、不设闲置卸载。Qwen4 的 n-gram 表（12.8 GB）默认常驻内存，`qwen4_ple_ssd_offload`（SSD n-gram 卸载，可把常驻降到约 21 GiB）没开；此前文档写的「未量化 111 GB、PLE 走 SSD、实占 68 GB」是换成 oQ4e 包之前的状态（目录里文件时间 12-06 / 12-09）。
- **加新模型**：写进 `vars/omlx-models.yaml` 再 `just omlx-models <host>`（见上）。手工放目录时：放 `~/.omlx/models/<org>/<name>/` 的 ID 不带 org，平铺的 `<org>__<name>` 才带；0.8.8 上放好后 `POST /admin/api/reload` 即可，不必重启（旧版本只在启动时扫描，要 `launchctl kickstart -k gui/$(id -u)/sh.brew.omlx`）。
- **DFlash 通用经验**：代码命中率高提速最大，中文散文收益最小；`temp=0` 与基线存在批量验证数值差异，不代表质量退化。
- **自定义 Metal 内核未装**：默认安装 `custom_kernels` 为 `import_error`；`brew reinstall jundot/omlx/omlx --with-custom-kernel` 需要完整 Xcode 的 `metal` 编译器（CLT 不够）。

### Mac Studio 主对话模型：Muse Glimmer 1.5（2026-12-29 起，12-27 起试用）

- **接线**：网关指向 Studio 的三条 deployment 都是它，也是 OMLX 的默认模型（`is_default`，只许一个）。☠️ 思考关不掉、长提示词会挡住探活，对消费方的影响见 [litellm-upstreams.md](litellm-upstreams.md)「Mac Studio 上游」。
- **ID 与来源**：`meta-models__Muse-Glimmer-1.5-30B`，来源是 [seudonym/Muse-Glimmer-1.5-30B-QAD-INT4-MLX-4bit](https://huggingface.co/seudonym/Muse-Glimmer-1.5-30B-QAD-INT4-MLX-4bit)。这个包把 Meta 官方 QAD INT4 的 4-bit 码原样重排成 MLX affine gs=64，没有重新量化；常见的社区 4-bit 包是从 BF16 重新量化的。chat 模板、tokenizer 与各 config 跟 Meta 原版逐字节一致，权重校验和全部对上（2026-12-27）。ID 用 Meta 原名、不带打包者，换量化来源时下游不用改名。设置见 `vars/omlx-models.yaml`。
- **模型形态**：稠密模型，约 28B 文本参数加 1.8B 视觉编码器，每个 token 全部参与计算；Qwen4 是 MoE，每个 token 只激活约 3B。思考档用 `chat_template_kwargs.reasoning_effort`（`low` / `medium` / `high` / `xhigh`）调，默认声明为 `xhigh`，请求里可以覆盖。
- **DFlash2 草稿**：`seudonym/Muse-Glimmer-1.5-30B-QAT-INT4-DFlash2-MLX-4bit`（Meta 官方 INT4-assistant 原码重排，约 1.9 GB），放在 `~/.omlx/drafts/seudonym/` 下。它已经是 4-bit，必须配 `dflash_draft_quant_enabled: false`，否则 0.8.8 会在加载时再量化一遍。`dflash_block_size: 8` 取自打包者在同款 M5 Max 上的扫描结果。重建下载：
  ```bash
  D=~/.omlx/drafts/seudonym/Muse-Glimmer-1.5-30B-QAT-INT4-DFlash2-MLX-4bit
  HF_HUB_DISABLE_XET=1 /opt/homebrew/opt/omlx/libexec/bin/hf download seudonym/Muse-Glimmer-1.5-30B-QAT-INT4-DFlash2-MLX-4bit --local-dir "$D"
  ```
  生效日志：`DFlash drafter attached to engine: …meta-models__Muse-Glimmer-1.5-30B (kind=dflash2, block=8, …)`。
- **OMLX 0.8.8 已原生支持**：自带 `muse_glimmer` 解析器和 mlx-vlm 兼容层，其中包括非方图的位置编码修正（缓存签名 `glimmer-position-ij-1`），不用像模型卡说的那样另打 mlx-vlm 补丁。
- **2026-12-27 直连验收**：中文问答、`reasoning_content` 单独分出、工具调用、640×240 非方图识图、请求里覆盖思考档全部正常。加载后实占 19.0 GB，两个模型合计 55.4 GB，在池上限之内。
- **与 Qwen4 的速度对比**（同一台 Studio，采样温度 1.0，`reasoning_effort=low`，热启动，每场景两次、最多生成 768 token）：

| 场景 | Muse Glimmer 1.5 | Qwen4-35B-A3B |
|---|---|---|
| 写代码，解码 | 82–103 tok/s | 202–208 tok/s |
| 中文长文，解码 | 36–37 tok/s | 148–156 tok/s |
| 长提示词预填充（同一份约 87 KB 文档） | 26,681 token，约 1,040 tok/s，首字 25.7 s | 28,797 token，连生成共 6.7 s |

  稠密模型的代价主要在中文散文与长输入上：中文解码约慢 4 倍，预填充也慢约 4 倍；DFlash 对中文散文的提速本来就最少（见上）。加载后的第一个请求在做深度校准，只有约 28 tok/s，别拿它判速度。同一份文本 Muse 切出的 token 约少 7%。2026-12-29 在 0.8.9 上同法复测略快一些，数字见下一节的三方对比。

### 试用过 NemoChonk Nano（2026-12-29 → 12-31，已删，没进过网关）

- **已撤下**：2026-12-31 用户决定删除，模型目录（约 58 GB）与 `vars/omlx-models.yaml` 里的声明都去掉了；用量库里它只有 12-29 验收与对比那 23 次请求。下面的实测留给以后选型参考，当时的声明在提交 `3b61d0cb` 里。
- **ID 与来源**：`mistralai__NemoChonk-Nano-95B-A7B-Preview`，即 2026-12-17 发布的 Mistral 5 Nano 预览版。来源是 [mlx-community/NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp](https://huggingface.co/mlx-community/NemoChonk-Nano-95B-A7B-Preview-oQ4e-mtp)：用 OMLX 的 oQ 从 Mistral 原版 checkpoint 直接量化，路由专家保留原版的 MXFP4，其余按层敏感度量化，带视觉编码器与 MTP 头。这个包 12-22 重做过一次（trunk 先舍入到 FP8，与官方部署一致）。许可证是 Mistral 5 Ecosystem Open-Weight License（MIT 改版，年营收超过 10 亿美元的组织或做模型即服务要另签协议）。
- **模型形态**：MoE，95.2B 总参数、每个 token 激活 6.7B，线性注意力与稀疏 MQA 混合，收文字和图片（不收视频）。OMLX 0.8.6 起原生支持（[jundot/omlx#6567](https://github.com/jundot/omlx/pull/6567)），类型名是 `mistral_large5`。思考档只有 `low` / `high` / `max`（模板默认 `high`；思考关不掉，`none` / `minimal` 也按 `low`），当时声明的默认是 `max`。投机解码用包里自带的 MTP 头（Lightning MTP，对它 `mtp_enabled` 默认就是开的），没有 DFlash 草稿。
- **☠️ 内存：和 Qwen4 合计超过 OMLX 的准入软上限**（2026-12-29 日志）。Nano 加载后实占约 55–59 GB，加上 Qwen4 的约 32–35 GB，超过了当时约 88 GB 的准入软上限。于是 Nano 加载时、以及它预填充要腾空间时（长提示词最明显），OMLX 会把闲着的 Qwen4 踢出去（日志 `Evicting idle model 'Qwen__Qwen4-35B-A3B' for prefill headroom …`），下一个打到 Qwen4 的请求（网关探活或真实请求）要多等它重新载入的 5–7 秒。这几个上限随可用内存浮动：当天测试的头几分钟踢过几次，上限升高以后两个就稳定同时常驻了，全程没有失败的请求，也没有用到换页。所以 Nano 设了闲置 900 秒卸载；Muse 再同时常驻就一定超。要让 Qwen4 不被踢，得给它开 `is_pinned`（没开，开了 Nano 的长提示词会怎样没测）。
- **2026-12-29 直连验收（OMLX 0.8.9）**：中文问答、`reasoning_content` 单独分出、工具调用、640×240 非方图识图、请求里覆盖思考档、`json_schema` 结构化输出（先推理再出合法 JSON）全部正常。
- **三个模型对比**（同一台 Studio、OMLX 0.8.9、方法同上一节：采样温度 1.0，速度测试用 `reasoning_effort=low`，热启动，最多生成 768 token；Nano 与 Qwen4 每场景 4 次，Muse 2 次；效果题用 `high`）：

| 场景 | NemoChonk Nano | Muse Glimmer 1.5 | Qwen4-35B-A3B |
|---|---|---|---|
| 写代码，解码 | 89–99 tok/s | 98–106 tok/s | 154–293 tok/s |
| 中文长文，解码 | 61–93 tok/s | 40–43 tok/s | 153–163 tok/s |
| 长提示词预填充（同一份约 87 KB 文档，冷缓存） | 2,885 tok/s，首字 9.4 s | 1,106 tok/s，首字 24.1 s | 4,679 tok/s，首字 6.2 s |
| 写代码题（Prometheus 风格时长解析，21 个隐藏用例） | 3 次全过 | 1 次，全过 | 3 次里有 1 次把单位顺序检查写反（过 12 个），另 2 次全过 |
| 长文档里找一处事实 | 答对，但多编了一句「表现为挂起或超时」 | 答对，只说文档里有的 | 答对，同样多编了「挂起超时」 |
| 问「现在最新的 k8s 版本是什么」（实际是 2026-12-16 的 v1.38.0） | 不给版本号，说没法联网核对、不编造，给出查法 | 说知识截止 2026-02、最新 1.36，连带的发布月份与维护状态都说错 | 说只知道到 1.33（2025-04），列的发布月份都对，并提醒已过时 |

  投机解码的命中率随每次采样的内容波动，同一场景单次能差到将近 2 倍，别拿一两次判回退。Nano 的中文解码约是 Muse 的 2 倍、Qwen4 的一半多；写代码和 Muse 差不多，约是 Qwen4 的一半。两道效果题区分不出高下；榜单上的差距（AA 智能指数 v5.1.1：Nano 34、Muse 31、Qwen4 24）要拿真实任务去验。
- **再试之前先升 OMLX**：0.8.9 上约 700K token 之后的文本被忽略、`preserve_thinking: false` 不生效，这两处到 0.8.10.dev1 才修。

## 3. 指标采集、防火墙与 Multica 隔离

- **监听面收口**：`node_exporter`（`:9100`，仅 Tailscale + `127.0.0.1`）与 `macmon`（`:9090`，仅 Tailscale，启动前先等 Tailscale IP 出现）均不暴露局域网。
- **`macmon` 传感器口径**：macOS 27 上 M5 Max / M2 的 CPU/内存/ANE 功耗恒为 0，在 Prometheus 抓取侧一律丢弃（M2 当年还有 CPU 温度探头坏值 0–8°C，随 M2 下线其专属规则已删）；整机功耗读 SMC `PSTR`。
  M3 Pro 反过来：CPU 温度与功耗是真的，GPU 温度探头只在 GPU 醒着时才有值（空闲时整个系列消失，不是 0），所以 inventory 里它设 `macmon_temp_probe: cpu`，部署验收看 CPU 温度；默认仍是 GPU。
- **OMLX 指标双剧本闭环**：`node-exporter.yaml`（读端，开 `--collector.textfile.directory`）+ `omlx-metrics.yaml`（生产端，60s `StartInterval` 非 `KeepAlive`，跨仓依赖 `mlx-learning` venv 渲染器）。详查 [omlx-inference-metrics.md](omlx-inference-metrics.md)。
- ☠️ **应用防火墙 CDHash 陷阱**：ad-hoc 签名程序按签名（CDHash）放行而非路径，`brew upgrade` 或换二进制后 `--listapps` 仍显示 Allow 但入站被静默挂起。**升级 `node_exporter` / `macmon` / `omlx` 前先跑 `just macbook firewall <host>`** 刷新记录。
- **Multica daemon（两档权限）**：
  - 全权限（Studio `matstudio`；M2 的那份随它下线）：`multica` CLI 钉版本+sha256，关自动更新（`MULTICA_DAEMON_AUTO_UPDATE=false`），LaunchAgent 经 `/bin/sh` 注入 `~/.secrets.sh` 的 `LITELLM_VK`。Studio 第二份 daemon 用 `--profile full`（端口 19950）避开受限 daemon 的默认端口 19514。
  - 受限（仅 Studio，`multica` 专用用户）：独立主组 `multica`（非 `staff`），home 0700 且登录用户 home 收紧为 0700（防读 `vault-keys.json`）；仅配窄网关 key `multica-restricted`（`homelab/studio-first`）与 ZITADEL 只读 kubeconfig（`svc-agent-triage`），无 gh/ssh/Vault/git 写权限。安装流程见 [runbooks/multica-install.md](../runbooks/multica-install.md)。
- **Agent 主机集群只读身份**：`k8s-agent-access.yaml` 给 agent 主机（`k8s_agents` 组，目前 Studio）的登录用户配置各自的 ZITADEL 服务用户（`k8s-viewer`）与 12h JWT exec 插件 `~/.local/bin/kube-zitadel-token`，增量覆盖同名 context，不留 admin 证书（[credentials.md](credentials.md)）。

## 4. 开发环境边界（`base` / `dev` / `ops`）

- **分层**：`base`（brew 基础 CLI + awscli/gcloud + oh-my-zsh/TPM）· `dev`（`mise` 管 node/pnpm/bun/go/python/java/maven/gradle/kotlin/rust/gemini-cli/kilocode）· `ops`（k8s/IaC 工具，HashiCorp 包先 `brew trust` 再装）· `workstation`（仅 M5：`beets`/`ffmpeg`/`flac`/`rsync`/`yt-dlp`）· `family`（Air 精简包）。
- **Ansible 只装软件，dotfiles 归 chezmoi**（`meirongdev/dotfiles`）：不跑 oh-my-zsh `install.sh`；`mise` 依赖 `.zshrc` 里的 `eval "$(mise activate zsh)"`；2026-11-01 起 node/java/go/bun 全走 mise（勿装回 brew 的 `rust`/`go`/`bun`/`fnm`/`pnpm`/`maven`，brew `rust` 会遮蔽 `rust-toolchain.toml`）。保留 brew 的 `node`（供 LaunchAgent 下的 claude/qwen/multica/herdr 使用）和 `python@3.x`（ansible/omlx 依赖）。
- ☠️ **mise shim 目录刻意挪走**（`shims_dir = ~/.local/share/mise/shims-hidden`）：部分 GUI 应用会把默认 `~/.local/share/mise/shims` 强插到 PATH 最前导致劫持进程版本。只用 `mise activate`，勿跑 `mise activate --shims`。
- **LLM 客户端走网关，codex 默认是唯一例外**（`llm-clients.yaml`）：三台 Qwen Code 默认 `studio/main`（带 aliases Studio → DGX），支持 `dgx/main`，声明 `modalities.image`；codex 默认（2026-12-19 起）**直连 DGX**（`llm_clients.py` 的 `DGX_DIRECT`，不鉴权；slug 仍叫 `dgx/main`，DGX 不看 model 名，换模型不用改），推理档位 `max`。直连是因为经网关的大请求会间歇 400，见 [litellm-upstreams.md](litellm-upstreams.md) DGX 表的「传输」行。`codex -p litellm|studio` 经网关打 `studio/main`；另下发模型清单 `~/.codex/homelab-models.json` 消掉「Model metadata … not found」（清单是全部：ChatGPT 的模型从此查不到元数据）。`just llm-clients base codex` 只改 codex、Qwen Code 原样。`ai-clis.yaml` 对 `agy`/`codex` 装完去隔离标记（带隔离标记经 SSH 启动会永久卡 `_dyld_start`），`qwen` 钉版本。
- 新机器手工前置仅两步：`xcode-select --install`（否则 `/usr/bin/python3` 是 GUI 占位符）与交互式安装 Homebrew。完整步骤见 [guides/dev-machine-bootstrap.md](../guides/dev-machine-bootstrap.md)。

## 5. 把任务派给 Studio / M3 / Air（`herdr`）

| 模块 | 归属 | 说明 |
|---|---|---|
| 远端常驻 | `macbook/ansible/playbooks/herdr.yaml` | LaunchAgent + claude/codex/qwen/agy integration |
| 凭据 | dotfiles `role=agent` | Studio 持有与 M5 相近的非 admin 工具配置；Air 无 `role=agent`；M3 于 2026-12-23 下发，claude 要先在本机登录才能接任务，qwen / codex 已配好（2026-12-29） |
| M5 侧 | `herdr machine add studio / m3 / air` | 对应 `~/.ssh/config` Host |

常用派活命令（在 M5 执行）：
```bash
herdr machine status
herdr --machine studio workspace create --cwd /Users/matstudio/projects/homelab --label <任务名> --no-focus
herdr --machine studio agent start <名字> --kind claude --pane <pane_id>
herdr --machine studio agent prompt <名字> "<任务>" --wait --timeout 600000
herdr --machine studio agent read <名字> --source recent-unwrapped --lines 120
herdr --machine studio workspace close <workspace_id>
```

- ☠️ `herdr --machine` 不自动拉起远端 server；远端 server 必须由 `herdr remote-client-bridge </dev/null` 自行 detach 启动（`detached_server_daemon: true`），LaunchAgent 不可直接跑 `herdr server`。停服后用 `launchctl kickstart gui/$(id -u)/com.meirongdev.herdr-server` 拉起；`herdr update` 后同样需停服重启并重跑 `just macbook herdr`。
- ☠️ codex 的 hook 要先信任才会执行：新装 integration 或 `herdr update` 改了 hook 之后，在那台机器上开一次 `codex` 选「Trust all and continue」，否则派过去的 codex 停在「Hooks need review」，herdr 也收不到它的状态（2026-12-19 M2 / Studio 都卡在这里）。
- `--cwd` 写远端绝对路径（Studio `/Users/matstudio`、M3 `/Users/matthew`）；两台远程机的 claude 登的是个人 Pro 账号（非 M5 Team 账号）；Air 靠电池会睡眠、无 homelab 凭据，仅派非 homelab 任务。

## 6. 无头 macOS 系统更新与 GUI 手动基线

### 系统更新策略（`os-update.yaml`）
- 无头机系统自动更新不生效，改由 Ansible 触发（先 `just macbook os-updates` 看计划，再 `just macbook os-update <host>`，一次一台）。
- 免重启更新全装；需重启更新一次只装最新一个；需关机的跳过；`just macbook os-update-no-restart <host>` 仅装免重启项。密码供 sudo 与 `softwareupdate --user --stdinpass` 共用，不进 argv。
- **前置拒绝条件**：FileVault 开启、自动登录用户不匹配、未插电、磁盘余量不足（小版本 20 GiB / 大版本 40 GiB）、已有 `softwareupdate` 运行。
- **重启后验收**：版本到位、控制台为登录用户、node_exporter 200、重启前在跑的 LaunchAgent 全恢复、`SleepDisabled == 1`。日志在 `/var/log/macbook-os-update.log`。
- ☠️ `os-upgrade-major` 可能触发 Tailscale 系统扩展重新审批或设置助手，仅在有人可现场接触机器时执行。

### Homebrew 升级（`brew-upgrade.yaml`）
- `just macbook brew-upgrade` 让 base 三台（M5 / M3 / Studio）同时 `brew update` + `brew upgrade`，各跑各的（`strategy: free`），每台限时 1 小时（async，到点整组杀掉）；`dry=1` 只列出会升什么。结果按台列出 `UPGRADED` / `HELD` / `LEFT`，完整日志在各台 `~/.cache/homelab/brew-upgrade.log`。
- **不卡住**：stdin 接 `/dev/null`；`SUDO_ASKPASS=/usr/bin/false` 让 brew 改用 `sudo -A`，要密码的 cask 当场失败、留在 `LEFT`；`HOMEBREW_CURLRC` 让 curl 低于 50KB/s 持续 60s 就断开重试续传（防 ghcr 那种单连接卡死）；控制端 M5 用 `caffeinate -i` 防睡眠。
- ☠️ **常驻服务扣着不升**：omlx、macmon、mlx-serve 以及 omlx 依赖的 `python@3.x` 在升级期间临时 `brew pin`，结束（含超时被杀）后解开，有新版的列在 `HELD`。它们要单独升：`brew upgrade <包>` → `just macbook firewall <host>`（应用防火墙按签名放行）→ 跑各自 playbook 把进程重启到新版本。
- 升完自动去掉 codex / agy 的 Gatekeeper 隔离标记（带着它经 SSH 启动会永远卡在 `_dyld_start`）。

### 无头 GUI 手动基线（Ansible 无法可靠代劳）
1. **远程登录（SSH）+ Tailscale「Run when logged out」**：所有后续自动化的前提（须先经 Screen Sharing 或接显示器开一次）。
2. **显示器空闲休眠**：Studio 与 M3 未装 Amphetamine，默认 10 分钟关屏，`SleepDisabled = 1` 只保系统不睡、与显示器无关。（M2 当年装了 Amphetamine，出厂 `Allow Display Sleep = 0` 会让合盖后航拍壁纸 24h 解码、整机功耗翻倍，所以新装这类常开软件时先确认它不挡显示器休眠。）
3. **自动登录 + 立即锁屏**（FileVault 必须关闭）：`sysadminctl -autologin set` + `sysadminctl -screenLock immediate`。
4. **Studio 核对备忘**（2026-10-03）：SSH 与自动登录 `matstudio` 正常；开机后 Tailscale 连上由 `just macbook tailscale-autoconnect` 兜底（2026-12-22）；`mlx-learning` 渲染器 venv 已就位；若曾通过 brew 额外装过 `tailscale` formula 导致出现第二个 Logged-out `tailscaled`，应卸载保留 Tailscale.app。

## 相关监控落点

- Prometheus 抓取 job `node-exporter-macbook`（M3 一个 target，`nodename=mbp-m3-pro`）/ `node-exporter-mac-studio`（共用 `omlx_*` → `omlx_alltime_*` relabel）与 `macmon` 均在 `k8s/helm/values/kube-prometheus-stack.yaml`。
- Grafana 看板 `Hardware / Mac / Node Exporter`（`macbook-node-dashboard.yaml`）与 `Hardware / Mac OMLX 推理`（`omlx-dashboard.yaml`）在 `k8s/helm/manifests/monitoring/dashboards/`。
