# Mac 舰队架构与运维事实 (Mac Fleet)

> Last updated: 2026-12-22
> Status: 生效事实
> Scope: Apple Silicon Mac 舰队（M2 与顶替它的 M3 MacBook Pro / Mac Studio / M5 工作站 / 家人 M1 Air）的角色分工、推理栈（OMLX / mlx-serve / ltx-serve / DFlash2）、开发环境边界、`herdr` 远端派活、系统更新与 Homebrew 升级策略、无头 GUI 手动基线。
> Ansible 配方与操作入口见 [macbook/ansible/README.md](../../macbook/ansible/README.md)，局部红线见 [macbook/AGENTS.md](../../macbook/AGENTS.md)。

## 1. 节点角色与分组边界

| inventory 主机 | 机器 | 连接 | Prometheus job | 角色 |
|---|---|---|---|---|
| `mbp-m2-pro` | MacBook Pro M2，合盖运行 | `matthew@100.89.15.120` | `node-exporter-macbook`（`cluster=macbook`） | 向量/语音 OMLX · `mlx-serve` 文生图 · `ltx-serve` 文生视频 · 全权限 Multica daemon · herdr 远端 |
| `mac-studio` | Mac Studio M5 Max / 128G | **`matstudio`**`@100.98.220.75` | `node-exporter-mac-studio`（`cluster=mac-studio`） | 主对话 OMLX（Qwen4-35B-A3B）· 全权限 + 受限 Multica daemon · herdr 远端 |
| `mbp-m3-pro` | MacBook Pro M3 Pro / 18G，顶替坏掉的 M2（2026-12-22） | `matthew@100.97.3.5` | `node-exporter-macbook`（`cluster=macbook`，`nodename=mbp-m3-pro`） | 软件环境 · agent CLI · herdr 远端；推理与 multica 尚未接入（见下） |
| `m5` | MacBook Pro M5，日常工作机 | 本地连接 | 无 | 控制端与日常开发（`base`/`dev`/`ops`/`workstation`） |
| `mba-m1` | MacBook Air M1 / 8G（家人日用，电池/睡眠） | `100.66.141.0`（用户在 gitignored `host_vars/mba-m1.yaml`） | 无 | 精简 brew 包 + `qwen` + `herdr`（不碰 homelab 凭据） |

- 全舰队 SSH 密钥 `~/.ssh/vgio`；`mba-m1` 登录用户名是真人姓名，不进公开仓库，缺 `host_vars/mba-m1.yaml` 时 Ansible 会用 `matthew` 登录报 `Permission denied`。
- ☠️ `m5` 刻意不进 `macs` 组（避免被 `power` 禁睡眠、`os-update` 无人值守重启、`node-exporter` 影响）。
- ☠️ `mba-m1` 刻意不进 `macs` / `base` 组：`base` 的 `mac-sync` 会赋予免密 SSH 进 Studio/M2 的能力，且 8G 内存跑不了 OMLX。
- **`mbp-m3-pro`（M3 Pro / 18G，2026-12-22 起）**：
  - 连接用 Tailscale IP：它的 LAN 地址是 DHCP、改过一次；`node-exporter` / `macmon` / `omlx` 也断言 `ansible_host` 是本机的 `100.x`。
  - ☠️ 18G 不进 `mlx_serve` / `ltx_serve`（19G 上限与 27G wired 预算都是按 M2 的 32G 定的）。`omlx` 要先定好 18G 下的模型清单与内存上限才能加。
  - 还没接入：`omlx`、`multica`、`k8s_agents`（k8s 只读身份要它自己的 ZITADEL 服务用户，别复用 M2 的）。
    `mac-sync` 也有意没跑：M3 在 `base` 里，跑了就拿到免密 SSH 进 Studio/M2 的能力，等 `role=agent` 凭据的决定。
    没有 chezmoi 时 `mise` 剧本末尾的 `.zshrc` 断言会失败，agent CLI 没有登录与网关 key，都是 chezmoi 的活，不是剧本坏了。
  - ☠️ 远程首次入列的 sudo 步骤要人在自己的终端里输一次密码，Claude Code 的 `!` 没有 TTY。`brew install --cask` 装 `.pkg` 类
    （Tailscale.app）时 sudo 过不去：brew 的 Ruby 只放行白名单环境变量，自定义的密码变量会被丢掉。改成 `brew fetch --cask` →
    `pkgutil --check-signature`（要 Tailscale Inc. 的 Developer ID Installer）→ `sudo -S /usr/sbin/installer -pkg … -target /`，密码走 stdin。
  - macOS 27.3 起 `sshd -T` 输出驼峰关键字（`PasswordAuthentication no`），`ssh-key-only.yaml` 的断言已先转小写再比。

## 2. 推理服务、模型配置与实测数据

### OMLX / `mlx-serve` / `ltx-serve` 部署要点

- **OMLX**（`omlx` 组：`mbp-m2-pro` + `mac-studio`）：formula 在 `jundot/omlx` 主仓（不带 URL 的 `brew tap` 会拉不存在的 `homebrew-omlx`）。只合并 `~/.omlx/settings.json` 四个键：`server.host=<Tailscale IP>,127.0.0.1`（☠️ Tailscale 必须排第一，排反了开机早于 Tailscale 时静默只剩回环）、`server.port=8000`、`auth.api_key`（Vault `secret/homelab/omlx`）、`auth.allow_unauthenticated_inference=true`。0.7 起无 API key 拒绝监听非回环会 crash-loop（[复盘](../records/2026-09-29-omlx-07-no-api-key-crashloop.md)）。
- **`mlx-serve`**（仅 M2，`mlx_serve` 组）：`ddalcu/mlx-serve` tap，LaunchAgent `com.meirongdev.mlx-serve` 听 `127.0.0.1:11234`，经 `tailscale serve` 暴露。内存上限 19G（Qwen-Image-2.1-Turbo 预检 ~18.8G；M2 上 OMLX 相应压到 8G，合计 27G wired 上限，2026-12-09 起）、单模型驻留、闲置 900s 卸载。☠️ 必带 `--api-key-strict`（经 `tailscale serve` 转发进入时被视为回环，回环默认免 key）。
- **`ltx-serve`**（仅 M2，`ltx_serve` 组）：把 `mlx-learning` 的 `ltx-2-mlx` CLI（`--low-ram` 流式读 22B，权重约 75G）包成异步 OpenAI `/v1/videos` 形态，听 `127.0.0.1:11235` + `tailscale serve`（`make ltxs-tailnet`）。串行执行，开跑前等 `mlx-serve` 卸载（120s），队列满 3 回 429。☠️ 生成 2s 约 4 分钟、6s 约 10 分钟，经 `llm.meirong.dev` 受 Cloudflare 100s 源站超时限制，调用方必须走异步轮询。上游接线见 [litellm-upstreams.md](litellm-upstreams.md)。

### Mac Studio 主对话模型与 DFlash2 实测（2026-12-16 核）

- Studio 当前唯一模型：`Qwen__Qwen4-35B-A3B`（目录 `~/.omlx/models/Qwen__Qwen4-35B-A3B/`，未量化 111 GB，`is_default: true`，`model_fallback` 关闭；`Qwen3.8-27B-MLX-4bit` 已于 2026-12-16 下线删除）。受限 multica 同日起经网关 `homelab/studio-first` 调用，本机无直连固定消费方。
- `~/.omlx/model_settings.json` 关键配置（归 admin 面板管理）：
  ```json
  "Qwen__Qwen4-35B-A3B": {
    "temperature": 1.0, "top_p": 0.95, "top_k": 20, "mtp_enabled": false,
    "trust_remote_code": true, "chat_template_kwargs": {"reasoning_effort": "xhigh"},
    "is_default": true, "dflash_enabled": true,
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

- ⚠️ 模型大于 Metal 上限（107.5 GB），OMLX 自动将 PLE 留在 SSD mmap 读（实占 ~68 GB，冷装 ~12s）。
- **加新模型**：OMLX 0.7+ 布局 `~/.omlx/models/<org>/<name>/`（ID 不带 org），仅启动时扫描，下完需 `launchctl kickstart -k gui/$(id -u)/sh.brew.omlx`。
- **DFlash 通用经验**：代码命中率高提速最大，中文散文收益最小；`temp=0` 与基线存在批量验证数值差异，不代表质量退化。
- **自定义 Metal 内核未装**：默认安装 `custom_kernels` 为 `import_error`；`brew reinstall jundot/omlx/omlx --with-custom-kernel` 需要完整 Xcode 的 `metal` 编译器（CLT 不够）。

## 3. 指标采集、防火墙与 Multica 隔离

- **监听面收口**：`node_exporter`（`:9100`，仅 Tailscale + `127.0.0.1`）与 `macmon`（`:9090`，仅 Tailscale，启动前先等 Tailscale IP 出现）均不暴露局域网。
- **`macmon` 传感器口径**：macOS 27 上 CPU/内存/ANE 功耗恒为 0、M2 CPU 温度探头坏值（0–8°C），均在 Prometheus 抓取侧丢弃；M2 看 GPU 温度，整机功耗读 SMC `PSTR`。
  M3 Pro 反过来：CPU 温度与功耗是真的，GPU 温度探头只在 GPU 醒着时才有值（空闲时整个系列消失，不是 0），所以 inventory 里它设 `macmon_temp_probe: cpu`，部署验收看 CPU 温度；默认仍是 GPU。
- **OMLX 指标双剧本闭环**：`node-exporter.yaml`（读端，开 `--collector.textfile.directory`）+ `omlx-metrics.yaml`（生产端，60s `StartInterval` 非 `KeepAlive`，跨仓依赖 `mlx-learning` venv 渲染器）。详查 [omlx-inference-metrics.md](omlx-inference-metrics.md)。
- ☠️ **应用防火墙 CDHash 陷阱**：ad-hoc 签名程序按签名（CDHash）放行而非路径，`brew upgrade` 或换二进制后 `--listapps` 仍显示 Allow 但入站被静默挂起。**升级 `node_exporter` / `macmon` / `omlx` 前先跑 `just macbook firewall <host>`** 刷新记录。
- **Multica daemon（两档权限）**：
  - 全权限（M2 `matthew`、Studio `matstudio`）：`multica` CLI 钉版本+sha256，关自动更新（`MULTICA_DAEMON_AUTO_UPDATE=false`），LaunchAgent 经 `/bin/sh` 注入 `~/.secrets.sh` 的 `LITELLM_VK`。Studio 第二份 daemon 用 `--profile full`（端口 19950）避开受限 daemon 的默认端口 19514。
  - 受限（仅 Studio，`multica` 专用用户）：独立主组 `multica`（非 `staff`），home 0700 且登录用户 home 收紧为 0700（防读 `vault-keys.json`）；仅配窄网关 key `multica-restricted`（`homelab/studio-first`）与 ZITADEL 只读 kubeconfig（`svc-agent-triage`），无 gh/ssh/Vault/git 写权限。安装流程见 [runbooks/multica-install.md](../runbooks/multica-install.md)。
- **Agent 主机集群只读身份**：`k8s-agent-access.yaml` 给 Studio/M2 登录用户配置各自的 ZITADEL 服务用户（`k8s-viewer`）与 12h JWT exec 插件 `~/.local/bin/kube-zitadel-token`，增量覆盖同名 context，不留 admin 证书（[credentials.md](credentials.md)）。

## 4. 开发环境边界（`base` / `dev` / `ops`）

- **分层**：`base`（brew 基础 CLI + awscli/gcloud + oh-my-zsh/TPM）· `dev`（`mise` 管 node/pnpm/bun/go/python/java/maven/gradle/kotlin/rust/gemini-cli/kilocode）· `ops`（k8s/IaC 工具，HashiCorp 包先 `brew trust` 再装）· `workstation`（仅 M5：`beets`/`ffmpeg`/`flac`/`rsync`/`yt-dlp`）· `family`（Air 精简包）。
- **Ansible 只装软件，dotfiles 归 chezmoi**（`meirongdev/dotfiles`）：不跑 oh-my-zsh `install.sh`；`mise` 依赖 `.zshrc` 里的 `eval "$(mise activate zsh)"`；2026-11-01 起 node/java/go/bun 全走 mise（勿装回 brew 的 `rust`/`go`/`bun`/`fnm`/`pnpm`/`maven`，brew `rust` 会遮蔽 `rust-toolchain.toml`）。保留 brew 的 `node`（供 LaunchAgent 下的 claude/qwen/multica/herdr 使用）和 `python@3.x`（ansible/omlx 依赖）。
- ☠️ **mise shim 目录刻意挪走**（`shims_dir = ~/.local/share/mise/shims-hidden`）：部分 GUI 应用会把默认 `~/.local/share/mise/shims` 强插到 PATH 最前导致劫持进程版本。只用 `mise activate`，勿跑 `mise activate --shims`。
- **LLM 客户端走网关，codex 默认是唯一例外**（`llm-clients.yaml`）：三台 Qwen Code 默认 `studio/main`（带 aliases Studio → DGX），支持 `dgx/main`，声明 `modalities.image`；codex 默认（2026-12-19 起）**直连 DGX**（`llm_clients.py` 的 `DGX_DIRECT`，不鉴权；slug 仍叫 `dgx/main`，DGX 不看 model 名，换模型不用改），推理档位 `max`。直连是因为经网关的大请求会间歇 400，见 [litellm-upstreams.md](litellm-upstreams.md) DGX 表的「传输」行。`codex -p litellm|studio` 经网关打 `studio/main`；另下发模型清单 `~/.codex/homelab-models.json` 消掉「Model metadata … not found」（清单是全部：ChatGPT 的模型从此查不到元数据）。`just llm-clients base codex` 只改 codex、Qwen Code 原样。`ai-clis.yaml` 对 `agy`/`codex` 装完去隔离标记（带隔离标记经 SSH 启动会永久卡 `_dyld_start`），`qwen` 钉版本。
- 新机器手工前置仅两步：`xcode-select --install`（否则 `/usr/bin/python3` 是 GUI 占位符）与交互式安装 Homebrew。完整步骤见 [guides/dev-machine-bootstrap.md](../guides/dev-machine-bootstrap.md)。

## 5. 把任务派给 Studio / M2 / M3 / Air（`herdr`）

| 模块 | 归属 | 说明 |
|---|---|---|
| 远端常驻 | `macbook/ansible/playbooks/herdr.yaml` | LaunchAgent + claude/codex/qwen/agy integration |
| 凭据 | dotfiles `role=agent` | M2/Studio 持有与 M5 相近的非 admin 工具配置；Air 无 `role=agent`；M3 在 2026-12-22 还没下发，派过去的 claude / qwen 没有登录 |
| M5 侧 | `herdr machine add studio / m2 / m3 / air` | 对应 `~/.ssh/config` Host |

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
- `--cwd` 写远端绝对路径（Studio `/Users/matstudio`、M2 与 M3 `/Users/matthew`）；两台远程机的 claude 登的是个人 Pro 账号（非 M5 Team 账号）；Air 靠电池会睡眠、无 homelab 凭据，仅派非 homelab 任务。

## 6. 无头 macOS 系统更新与 GUI 手动基线

### 系统更新策略（`os-update.yaml`）
- 无头机系统自动更新不生效，改由 Ansible 触发（先 `just macbook os-updates` 看计划，再 `just macbook os-update <host>`，一次一台）。
- 免重启更新全装；需重启更新一次只装最新一个；需关机的跳过；`just macbook os-update-no-restart <host>` 仅装免重启项。密码供 sudo 与 `softwareupdate --user --stdinpass` 共用，不进 argv。
- **前置拒绝条件**：FileVault 开启、自动登录用户不匹配、未插电、磁盘余量不足（小版本 20 GiB / 大版本 40 GiB）、已有 `softwareupdate` 运行。
- **重启后验收**：版本到位、控制台为登录用户、node_exporter 200、重启前在跑的 LaunchAgent 全恢复、`SleepDisabled == 1`。日志在 `/var/log/macbook-os-update.log`。
- ☠️ `os-upgrade-major` 可能触发 Tailscale 系统扩展重新审批或设置助手，仅在有人可现场接触机器时执行。

### Homebrew 升级（`brew-upgrade.yaml`）
- `just macbook brew-upgrade` 让 base 三台（M5 / M2 / Studio）同时 `brew update` + `brew upgrade`，各跑各的（`strategy: free`），每台限时 1 小时（async，到点整组杀掉）；`dry=1` 只列出会升什么。结果按台列出 `UPGRADED` / `HELD` / `LEFT`，完整日志在各台 `~/.cache/homelab/brew-upgrade.log`。
- **不卡住**：stdin 接 `/dev/null`；`SUDO_ASKPASS=/usr/bin/false` 让 brew 改用 `sudo -A`，要密码的 cask 当场失败、留在 `LEFT`；`HOMEBREW_CURLRC` 让 curl 低于 50KB/s 持续 60s 就断开重试续传（防 ghcr 那种单连接卡死）；控制端 M5 用 `caffeinate -i` 防睡眠。
- ☠️ **常驻服务扣着不升**：omlx、macmon、mlx-serve 以及 omlx 依赖的 `python@3.x` 在升级期间临时 `brew pin`，结束（含超时被杀）后解开，有新版的列在 `HELD`。它们要单独升：`brew upgrade <包>` → `just macbook firewall <host>`（应用防火墙按签名放行）→ 跑各自 playbook 把进程重启到新版本。
- 升完自动去掉 codex / agy 的 Gatekeeper 隔离标记（带着它经 SSH 启动会永远卡在 `_dyld_start`）。

### 无头 GUI 手动基线（Ansible 无法可靠代劳）
1. **远程登录（SSH）+ Tailscale「Run when logged out」**：所有后续自动化的前提（须先经 Screen Sharing 或接显示器开一次）。
2. **M2 显示器空闲休眠（Amphetamine）**：出厂 `Allow Display Sleep = 0` 会让合盖后航拍壁纸 24h 解码（整机中位功耗 8.2W → 关屏 ~4W）。沙盒偏好已改为 `Allow Display Sleep = 1`（`SleepDisabled = 1` 保系统不睡，与显示器无关）；Studio 未装 Amphetamine，默认 10 分钟关屏。
3. **自动登录 + 立即锁屏**（FileVault 必须关闭）：`sysadminctl -autologin set` + `sysadminctl -screenLock immediate`。
4. **Studio 核对备忘**（2026-10-03）：SSH 与自动登录 `matstudio` 正常；`mlx-learning` 渲染器 venv 已就位；若曾通过 brew 额外装过 `tailscale` formula 导致出现第二个 Logged-out `tailscaled`，应卸载保留 Tailscale.app。

## 相关监控落点

- Prometheus 抓取 job `node-exporter-macbook`（M2 与 M3 各一个 target，靠 `nodename` 区分）/ `node-exporter-mac-studio`（共用 `omlx_*` → `omlx_alltime_*` relabel）与 `macmon` 均在 `k8s/helm/values/kube-prometheus-stack.yaml`。
- Grafana 看板 `Hardware / Mac / Node Exporter`（`macbook-node-dashboard.yaml`）与 `Hardware / Mac OMLX 推理`（`omlx-dashboard.yaml`）在 `k8s/helm/manifests/monitoring/dashboards/`。
