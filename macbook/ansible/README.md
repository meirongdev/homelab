# Mac (M2 MacBook + Mac Studio + M5 工作站) — Ansible 配置归档

对两台**远程无头 Apple Silicon Mac** 做可复现配置，都只经 **Tailscale** 访问、都被 homelab
Prometheus 监控、都跑 OMLX 推理，2026-10-22 起也都是 M5 的 herdr agent 主机（替 M5 跑 agent 任务，
见「把任务派给 Studio / M2」一节）。另外管**本机 M5 的开发环境**（只装软件，见「开发环境」一节）：

| inventory 主机 | 机器 | 连接 | Prometheus job |
|---|---|---|---|
| `mbp-m2-pro` | MacBook Pro M2，合盖运行 | `matthew@100.89.15.120` | `node-exporter-macbook`（`cluster=macbook`）|
| `mac-studio` | Mac Studio M5 Max / 128G，台式机 | **`matstudio`**`@100.98.220.75` | `node-exporter-mac-studio`（`cluster=mac-studio`）|
| `m5` | MacBook Pro M5，日常工作机（跑 Ansible 的这台） | 本地连接 | 无 |
| `mba-m1` | MacBook Air M1 / 8G，家人的日用机，靠电池、会睡眠 | `100.66.141.0`，用户见 `host_vars/mba-m1.yaml` | 无 |

- key `~/.ssh/vgio`（见 `ansible.cfg`；登录用户默认 matthew，Studio 在 inventory 里覆盖）。
  `mba-m1` 的登录用户名是真人姓名，这个仓库公开，所以写在 gitignored 的 `host_vars/mba-m1.yaml`，只在 M5 上有；
  缺了它 Ansible 会用 matthew 登录，报 `Permission denied (publickey…)`，补一行 `ansible_user: <用户名>` 即可。
- **哪台跑哪些 playbook 由 [inventory.yaml](inventory.yaml) 的分组决定**：`macs`（两台远程机）·
  `macbook`（只有 M2：AI CLI、multica）· `omlx`（两台远程机）· `mlx_serve`（只有 M2：图像 / 音乐生成）·
  `ltx_serve`（只有 M2：文生视频）· `herdr`（两台远程机 + Air）· `qwen`（两台远程机）·
  开发环境三层 `base` / `dev` / `ops`（三台）· `family`（只有 Air：`ping`、只读的 `os-updates`、精简的 brew 包、agy、Qwen Code 的网关配置；Air 另在 `qwen` 组）。
  ⚠️ `m5` 刻意不在 `macs` 里：那个组会被 `power`（禁睡眠）、`os-update`（无人值守重启）、`node-exporter` 作用到。
  ⚠️ `mba-m1` 除了 `qwen`、`herdr` 刻意哪个功能组都不进：`macs` 同上；`base` 会跑 `mac-sync`，给它免密 SSH 进 Studio / M2 的能力，
  那两台持有全部凭据；8G 内存也跑不了 OMLX。
- 控制端依赖：`ansible-core` + 集合 `community.general` / `ansible.posix`（本机已装）。

## 用法

带 `target` 的配方不传参数就作用于该 playbook 的整个主机组，传主机名只跑一台。

```bash
just ping                    # 连通性检查（两台）
just packages [host]         # 开发环境的软件：base 层 + ops 层（三台）（无需 sudo，幂等）
just mise [host]             # 语言运行时（mise，三台）（无需 sudo，幂等）
just ai-clis [host]          # AI CLI：claude 仅 M2，codex M2 与 Studio，qwen（钉版本）M2、Studio 与 Air，Antigravity CLI 三台与 Air（无需 sudo，幂等）
just llm-clients [host]      # 三台的 Qwen Code + codex 统一走 LiteLLM 网关，清掉直连上游的旧配置并验收（无需 sudo，幂等）
just magpie [host]           # Magpie + homelab 网关 provider（两台；每台的 LiteLLM key 从 Vault 取，无需 sudo，幂等）
just omlx [host]             # OMLX 本体：brew + LaunchAgent + settings.json 的 host/port/key（key 从 Vault 取）
just mlx-serve [host]        # M2 的图像 / 音乐生成 mlx-serve：LaunchAgent + key（回环也要 key；key 从 Vault 取，无需 sudo，幂等）
just ltx-serve [host]        # M2 的文生视频包装 ltx-serve（:11235，OpenAI /v1/videos 形状；key 从 Vault 取，无需 sudo，幂等）
just node-exporter [host]    # 装/升级 node_exporter LaunchAgent（无需 sudo，幂等）
just omlx-metrics [host]     # 装/升级 OMLX 指标采集 LaunchAgent（无需 sudo，幂等）
just macmon [host]           # 装/升级 macmon 功耗/温度/风扇 exporter（:9090，两台，无需 sudo，幂等）
just orbstack [host]         # OrbStack 容器/虚拟化环境（cask + 无头免密 + 开机自启 + 启动服务；三台，无需 sudo，幂等）
just power [host]            # headless 电源策略（逐台问 sudo 密码）
just firewall [host]         # 应用防火墙：开启并放行常驻服务二进制（三台，逐台问 sudo 密码，幂等）
just ssh-key-only [host]     # SSH 只允许公钥登录（三台，防自锁，逐台问 sudo 密码，幂等）
just multica-daemon          # 装/升级 Multica daemon LaunchAgent（仅 M2，认证全自动，从 Vault 取 PAT）
just herdr [host]            # herdr：开机拉起 server 的 LaunchAgent + 已装 agent 的 integration（两台 + Air，无需 sudo，幂等）
just mac-sync [host]         # 新 Mac 初始化工具：部署 mac-sync 脚本、建立 SSH 互信与 Host 别名（三台，无需 sudo，幂等；日常同步走 git）
just site [host]             # 上面几个一起跑（逐台跑、逐台问 sudo 密码）

just os-updates [host]       # 只读：列出待装的 macOS 更新 + 本次会装什么（不要密码，可一次看两台）
just os-update <host>        # 装系统小版本/安全更新 + Safari/CLT，需要时自动重启并验收（一次一台）
just os-update-no-restart <host>  # 只装免重启的更新（Safari/CLT 等），需重启的留给下次
just os-upgrade-major <host> # 大版本升级（如 26 → 27），见下文风险
```

⚠️ 需要 sudo 的配方逐台跑：两台的登录密码不同，`--ask-become-pass` 只问一次，一次跑两台
必有一台认证失败。`os-update` 另有断言，一次只允许一台（还因为两台同时重启就同时失联）。

## Ansible 自动化的部分（幂等）

| Playbook | 主机组 | 内容 | sudo |
|---|---|---|---|
| `packages.yaml` | base · family · ops | family（Air）：只装 node、python@3.15、uv、ripgrep、fzf、gh、tmux、htop，不进 base 层。base：Homebrew(`/opt/homebrew`)+ 基础 CLI + AWS/GCP CLI（`awscli` + `gcloud-cli` cask）+ 克隆 oh-my-zsh/两个插件/TPM；ops：k8s/IaC 工具，HashiCorp 的 terraform/vault **先逐个 `brew trust` 再装**。以登录用户身份跑(brew 不能 root)，只补装不升级。Homebrew 缺失才跑官方安装器——**首次安装需交互式 admin 密码**,故重建机器时单独手动跑一次。包清单与理由见 playbook 本身和下面「开发环境」 | 否 |
| `mise.yaml` | dev | 写 `~/.config/mise/config.toml`（整份覆盖，版本写前缀不写 latest）→ `mise ls --missing` 有缺才 `mise install` → 再查一遍断言全部装齐。缺 mise 本体时提前失败并指向 `just packages` | 否 |
| `ai-clis.yaml` | macbook · macs · qwen · base · family | base（三台）与 family（Air）：`agy`（`antigravity-cli` brew cask，装的是关掉自更新的 command wrapper，升级走 `brew upgrade`；cask 没登记却有个独立的 `/opt/homebrew/bin/agy` 时，先挪进 `~/.local/var/backup/agy-stray-<时间>/` 再装，M2 / Studio 原来就是这样，`just ai-clis` 在这两台一直失败，2026-12-05 修；装完去隔离标记并限时断言 `--version`）。macbook 只有 M2：`claude`(`@anthropic-ai/claude-code` npm)，只补装不升级。macs（M2 + Studio，2026-11-15 前只有 M2）：`codex`(brew cask, 自含 arm64 二进制)，装完去掉 Caskroom 里的隔离标记并限时断言 `--version`（☠️ 带隔离标记时经 ssh 启动会永久卡在 `_dyld_start`）。qwen 组（M2 + Studio + Air）：`qwen`(`@qwen-code/qwen-code`，装在 Homebrew node 下)**钉版本**（`qwen_code_version`，版本不一致就装成它；原来的 present 让 M2 停在 0.19.0，multica daemon 用的就是这份），要求 Node ≥ 22。（M2 原来另有一份装在 fnm 下，2026-11-01 fnm 已移除。）hermes 2026-10-11 起不再安装（三台都已卸载） | 否 |
| `llm-clients.yaml` | base · family | family（Air）单独一个 play：它有自己的网关 key（只放行 `studio/main`），`just llm-clients mba-m1` 从 Vault `secret/homelab/llm-clients` 现取，写进那台的 `~/.secrets.sh`（0600），`~/.zshrc` 加一段 source 它，只配 Qwen Code，最后经网关答一句验收。以下是 base 三台：三台的 Qwen Code 与 codex 连哪个模型（2026-11-15 起统一）：全部经 LiteLLM 网关，默认是 `studio/main`（`LITELLM_VK` 带 aliases：Studio → DGX），另可指名 `dgx/main`（只打 DGX）。codex 默认仍走 ChatGPT 登录，自建模型用 `codex -p litellm\|studio`（指名 M2 的 `mac` profile 2026-12-07 退役：M2 不再有对话模型）。逻辑在 `files/llm-clients/llm_clients.py`：qwen 只改模型 / 网关相关的键，codex 只改文件顶部的托管区（codex 会把项目信任写回 profile 文件，整份覆盖会丢）；顺带清掉直连上游的旧 profile（`dgx` / `fndgx` / `m2` / `local`，信任记录并进 `litellm`）、cwd 已不存在的 MCP、配置文件里的占位 key 和明文 key。改前备份、没变化不写。key 不进文件：三台的 `LITELLM_VK` 在 chezmoi 写的 `~/.secrets.sh`。验收是两个客户端各经网关答一句。⚠️ M5 上 nv-dgx-spark 的 `qwen-model-switch.sh` 会把 qwen 的启动默认值改回直连，跑过它就重跑本 playbook Qwen Code 的 `studio/main`、`dgx/main` 声明能看图（`modalities.image`；不声明时它按名字猜成纯文本，见 [litellm-upstreams.md](../../docs/reference/litellm-upstreams.md)「看图」），Air 那份也一样。 | 否 |
| `omlx.yaml` | omlx | OMLX 本体：tap（☠️ formula 在 `jundot/omlx` 主仓，不带 URL 的 `brew tap` 会去拉不存在的 `homebrew-omlx`，报的却是「could not read Username」）→ `brew install`（**只 present，不升级**）→ 往 `~/.omlx/settings.json` **合并**四个键（`server.host=<Tailscale IP>,127.0.0.1`：局域网连不上，☠️ Tailscale 必须排第一，排反了开机早于 Tailscale 时静默只剩回环 · `server.port=8000` · `auth.api_key`=Vault `secret/homelab/omlx` · `auth.allow_unauthenticated_inference=true`），其余设置不碰 → `brew services` 的 LaunchAgent `sh.brew.omlx`。没 key 时在启动前失败（0.7 起没 key 就 crash-loop）。运行版本落后于 brew 已装版本（升级后没重启）就重启。验收：`/v1/models` 免 key 200、`/api/status` 无 key 401 / 带 key 200、Tailscale IP 200、本机 LAN IP 拒绝连接、运行版本 = 已装版本 | 否 |
| `mlx-serve.yaml` | mlx_serve | M2 的 mlx-serve（`ddalcu/mlx-serve` 第三方 tap，只 present）→ LaunchAgent `com.meirongdev.mlx-serve`：`--host 127.0.0.1 --port 11234`，内存参数：19G 天花板（Qwen-Image-2.1-Turbo 的预检要 ~18.8G；OMLX 相应压到 8G，合计 27G wired 上限，2026-12-09 起）、只驻留 1 个模型、闲置 900s 卸载，加 `--api-key-file ~/.mlx-serve/api-key`（0600，值 = Vault `secret/homelab/mlx-serve`）与 ☠️ `--api-key-strict`：tailnet 经 `tailscale serve` 转发进来，在它看来是回环，而回环默认免 key。没 key 时启动前失败；端口被手工起的那份占着时失败、不替人杀；运行版本落后于已装版本就重启。验收：回环无 key 401 / 带 key 200，从跑 playbook 的机器经 tailnet 无 key 401（顺带证明转发在）。网关 `m2/*` 的上游，见 [litellm-upstreams.md](../../docs/reference/litellm-upstreams.md)「M2 文生图」 | 否 |
| `ltx-serve.yaml` | ltx_serve | M2 的文生视频：视频在这台机器上只有 CLI（`ltx-2-mlx`，`--low-ram` 从 SSD 流式读 22B；mlx-serve 拒 LTX 的 pack），CLI 没有端口，所以把 mlx-learning 仓的 `src/mlx_learning/ltx_serve.py` 包成 OpenAI 的 `/v1/videos` 异步形状（建任务 → 查状态 → 取 mp4）→ LaunchAgent `com.meirongdev.ltx-serve`，只听 `127.0.0.1:11235`，tailnet 经 `tailscale serve` 转发（转发由 mlx-learning 的 `make ltxs-tailnet` 建，这里只验收）。key = Vault `secret/homelab/ltx-serve` → `~/.ltx-serve/api-key`（0600），☠️ 回环也要 key（转发进来的连接在它看来就是回环），验收在回环上断言无 key 401 / 带 key 200。前置：M2 上的 mlx-learning 仓要有视频栈（`make ltx-install` + `make ltx-model-download`，约 75G 权重），缺一样提前失败；端口被手工 nohup 起的那份占着时失败、不替人杀。服务自己守内存：同时只跑一条，开跑前等 mlx-serve 的模型闲置卸载（120s）等不到就如实失败，多出来的排队、队满 3 回 429。☠️ 一条片子 2s 约 4 分钟、6s 约 10 分钟，调用方必须走异步形状——经 `llm.meirong.dev` 有 Cloudflare 的 100s 源站超时。网关 `m2/ltx-*` 的上游，见 [litellm-upstreams.md](../../docs/reference/litellm-upstreams.md)「M2 文生视频」 | 否 |
| `node-exporter.yaml` | macs | 下载校验 `darwin-arm64` 二进制 → `~/.local/bin/node_exporter`；写 LaunchAgent（只听 `<Tailscale IP>:9100` + `127.0.0.1:9100`，任一地址绑不上就退出、KeepAlive 重试；KeepAlive, RunAtLoad, **`--collector.textfile.directory`**）→ `~/Library/LaunchAgents/com.prometheus.node_exporter.plist`；`launchctl bootstrap` 到 GUI 域；校验 `/metrics` 200（回环 + Tailscale）、本机 LAN IP 拒绝连接、`node_textfile_scrape_error == 0` | 否 |
| `omlx-metrics.yaml` | omlx | OMLX 推理指标的**生产端**：LaunchAgent `com.meirongdev.omlx-textfile-collector` 每 60s 把 `~/.omlx/stats.json` 渲染成 `omlx.prom`，投进上面那个 textfile 目录。☠️ **StartInterval 不是 KeepAlive**（渲染器跑 0.03s 就退，KeepAlive 会变重启风暴）。☠️ 渲染器是 **`mlx-learning` 仓 venv 里的 console script**（跨仓依赖），缺了会明确失败并给出 `uv sync` 的修法。`stats.json` 还不存在（OMLX 没服务过请求）时装好 plist 但**不启动**。验收会一路查到 node_exporter 那端 | 否 |
| `macmon.yaml` | macmon | 功耗 / 温度 / 风扇：`brew install macmon`（只 present）→ LaunchAgent `com.meirongdev.macmon` 跑 `macmon serve --host <Tailscale IP> --port 9090 --interval 15000`（采样间隔与 Prometheus 抓取对齐；`--host` 只收一个地址，所以没有回环、局域网连不上。☠️ 地址不在时 macmon 不退出也不监听，plist 先等 Tailscale IP 出现再 exec）。Darwin 版 node_exporter 没有任何温度/功耗指标，靠它补。**不要 sudo**（读 IOReport + SMC）。☠️ macOS 27 上 CPU/内存/ANE 功耗恒为 0（不是空闲，CPU 满载时也是 0；两台都这样），抓取时已丢掉；☠️ M2 的 CPU 温度是坏的（P 核断电时探头读 0–8°C，均值乱跳），也已丢掉，M2 看 GPU 温度；整机功耗是 SMC `PSTR`，不是墙插功率。两台的口径与压测数字在 playbook 文件头。别用 `macmon serve --install`（另一个 label、抢同一端口、不能设采样间隔）。验收断言整机功耗与 GPU 温度非 0 | 否 |
| `orbstack.yaml` | base | OrbStack 容器/虚拟化环境：检查 `/Applications/OrbStack.app` 是否存在，缺失时才通过 Homebrew cask 安装（避免强行覆盖已有的 app 触发 sudo 提示）；配置 `setup.use_admin false`（避免无头机弹窗要求管理员密码）、`app.start_at_login true` 开机自启；非运行状态自动 `orb start` 并断言状态为 `Running` | 否 |
| `magpie.yaml` | macs | Magpie（官方安装器，只在缺失时装）→ `homelab` provider 指向 `llm.meirong.dev`，key 每台一把，由 `just magpie` 从 Vault `secret/homelab/magpie` 现取（字段名 = 主机名，带 key 的任务 `no_log`）→ 不暴露 `custom_dgx`、建 `qwen` 路由组（DGX 优先、Studio 兜底）→ `provider test`。☠️ 换 key 只能 `provider key`：`provider add` 给一把不同的 key 会静默新建 `homelab-2`。key 曾明文进过公开仓库，见 [records](../../docs/records/2026-10-26-litellm-keys-in-public-repo.md) | 否 |
| `multica-daemon.yaml` | multica | M2 与 Studio 的登录用户各跑一份（全权限）。装 `multica` CLI（**`darwin-arm64` 预编译包**，固定版本 + sha256，不走 Homebrew；版本在 `vars/multica.yaml`，与 chart 同版本）→ 指向自建 service → 用 Vault 里的 PAT 认证 → LaunchAgent `ai.multica.daemon`。⚠️ 未认证时**刻意不 bootstrap**（否则 KeepAlive 会把必然失败的进程反复拉起）。☠️ daemon 默认会自己追 GitHub 最新版，plist 里用 `MULTICA_DAEMON_AUTO_UPDATE=false` 关掉了。以登录用户（M2 的 matthew、Studio 的 matstudio）身份跑，任务能用它的全部凭据，所以接 Telegram/告警的 agent 不绑在这里。☠️ 同一台机器上的第二份 daemon 必须用命名 profile：本地端口由 profile 名决定（默认 19514），Studio 上受限那份已占着，这份用 `--profile full`（19950，设备名 `mac-studio-full`，见 inventory）。这是 Multica「执行任务的那一半」，整体安装见 [docs/runbooks/multica-install.md](../../docs/runbooks/multica-install.md)。LaunchAgent 经 `/bin/sh` 起，只从 `~/.secrets.sh` 取 `LITELLM_VK` 交给 daemon：Qwen Code 的网关 key 靠这个环境变量，LaunchAgent 不读 `~/.zshrc`，2026-12-07 前两份全权限 daemon 都没有它，派到 Qwen Code 的任务全报 `Missing API key` | 否 |
| `multica-daemon-restricted.yaml` | multica_restricted | Studio 上的**受限**执行端：建专用标准用户 `multica`（home 0700，☠️ 主组是独立的 `multica` 组而不是 `staff`，并把登录用户的 home 收成 0700：macOS 默认 home 0750 + 属组 staff，留在 staff 里就能读到 matstudio 名下 0644 的 `vault-keys.json`）→ 同版本 CLI + Qwen Code 经 LiteLLM 网关调 `homelab/studio-first`（Studio → DGX 自动降级，2026-12-16 起；专用窄 key `multica-restricted`，值在 Vault `secret/homelab/multica` 的 `studio_litellm_key`，白名单只有这一组）（可选：Vault 里有 `studio_claude_oauth_token` 时再装该用户自己的 Claude Code，token 放 0600 env 文件）→ 只读 kubeconfig（ZITADEL 服务用户 `svc-agent-triage`，角色 `k8s-viewer-homelab`：`view` + 只读查 Prometheus，只在 homelab 有权限；exec 插件同 `k8s-agent-access.yaml`）→ LaunchDaemon `ai.multica.daemon.restricted`（system 域 + `UserName`，因为这个用户从不 GUI 登录）。没有 gh/ssh/Vault/git 写权限。验收会实测 `kubectl auth can-i`（能 list pods，不能 get secrets / exec / delete）、不在 staff 组里，并以这个用户跑一次 `qwen -p` 确认整条模型链路能答。入口 `just multica-studio`。☠️ PAT 是你账号的，任务能借它把活转派给 M2，见文件头 | 是 |
| `k8s-agent-access.yaml` | k8s_agents | Studio、M2 登录用户的集群只读身份（2026-12-08，K3s 身份方案 P3）：每台一个 ZITADEL 服务用户（inventory 的 `k8s_agent_identity`，角色 `k8s-viewer`），`just k8s-agent-access` 从 Vault `secret/homelab/k8s-agent/<agent>` 现取 client secret。装 exec 插件 `~/.local/bin/kube-zitadel-token`（client_credentials 换 12h 的 JWT，secret 只经 curl `--variable` 从 0600 文件读），往 `~/.kube/config` **增量**写 `k3s-homelab` / `oracle-k3s` context（同名即覆盖，P0 起这两台不该有 admin），结尾实测身份与只读边界。停用一台：ZITADEL 里停用它的服务用户 |
| `herdr.yaml` | herdr | M5 派活的远端：herdr 本体（官方安装器，只在缺失时装）→ `config.toml` 关掉首次引导 → LaunchAgent `com.meirongdev.herdr-server`，**跑的是一次性启动器 `herdr remote-client-bridge </dev/null`，不是 `herdr server`**（原因见下面「把任务派给 Studio / M2」）→ 断言 `detached_server_daemon: true` → 给已装的 claude / codex / qwen / agy 装或刷新 integration（agy 要先在那台跑过一次，否则跳过）。启动器重载不影响正在跑的 pane | 否 |
| `mac-sync.yaml` | base | 新 Mac 初始化：部署 `mac-sync` 脚本（只把目录整份复制到新机器，对端已有的目录跳过；日常跨机同步走 git）、配置全网状 SSH 互信与 Host 别名、分发过滤规则（清单不进 git，保存在本地 `~/.config/mac-sync/dirs.list`）。指南见 [mac-sync-setup.md](../../docs/guides/mac-sync-setup.md) | 否 |
| `power.yaml` | macs | `pmset -c disablesleep 1`——插电时保持**系统**唤醒，合盖也不睡，从而 Tailscale 远程常在线（让"保持唤醒"不依赖 Amphetamine GUI）。inventory 里 `pmset_autorestart: true` 的主机（Studio，无电池）另加 `pmset -a autorestart 1`：断电恢复后自己开机 | 是 |
| `ssh-key-only.yaml` | base | 写 sshd drop-in `/etc/ssh/sshd_config.d/050-key-only.conf`，关密码/键盘交互/root 登录，仅留公钥认证；前置检查 authorized_keys 防自锁，`sshd -T` 校验生效 | 是 |
| `firewall.yaml` | base | 开启 macOS 应用防火墙并放行 `node_exporter` / `macmon` / `herdr` 等常驻服务二进制（`omlx` 组另放行 OMLX 背后的 Python.app），先放行后开启避免无头弹窗阻断；程序升级后签名变了会删掉重加（见下）；保持 block-all 与 stealth mode 关闭 | 是 |
| `os-update.yaml` | macs · family | macOS 软件更新，需要重启时无人值守地重启并验收。**不在 `site` 里**（它会重启机器），见下节。`family`（Air）只允许只读的 `just os-updates mba-m1`，真装在问密码前就拒绝 | 是（自己问密码） |

升级 node_exporter：改 `node-exporter.yaml` 里的 `node_exporter_version` + `node_exporter_sha256`，再 `just node-exporter`。

☠️ **换了放行名单里的程序，先 `just firewall <host>`，再跑它自己的 playbook**（`just node-exporter` / `just macmon` / `just omlx`）。
这些程序都是 ad-hoc 签名，应用防火墙按签名（CDHash）认程序，不按路径：`brew upgrade`（macmon、OMLX 用的 python@3.11）
或换 node_exporter 版本之后，旧条目对不上，`--listapps` 照样显示 Allow，入站连接却被挂起等人点「允许」，
对端只看到超时。`firewall.yaml` 记着放行时的 CDHash，变了就删掉重加。2026-12-05 M2 的 macmon 升到 0.12.2 后就是这样。

⚠️ **OMLX 指标是两个 playbook 合起来才成立的一条链路**：`node-exporter.yaml` 是读取端
（加 textfile flag），`omlx-metrics.yaml` 是生产端（写 `.prom`）。只跑一个**不会报错**，
指标静默不出现 —— 所以两个 playbook 都会跨过自己那一半去验收整条链路，并在缺另一半时
直接告诉你该跑哪条命令。`just site` 已按正确顺序（先读取端后生产端）包含两者。
口径/陷阱/单段排查 → [docs/reference/omlx-inference-metrics.md](../../docs/reference/omlx-inference-metrics.md)。

## 开发环境（base / dev / ops）

按层装，每台只进它需要的组（[inventory.yaml](inventory.yaml)）：

| 层 | 组 | 主机 | 装什么 | playbook |
|---|---|---|---|---|
| 1 基础 | `base` | M5 · M2 · Studio | awscli、gcloud、gh、glab、tmux、chezmoi、age、mise、uv、fzf、ripgrep、yq、htop、just、lazygit、hugo；oh-my-zsh + zsh-autosuggestions + zsh-syntax-highlighting；TPM | `packages.yaml` |
| 2 运行时 | `dev` | M5 · M2 · Studio | mise 管：node、pnpm、bun、go、python、java（temurin）、maven、gradle、kotlin、rust（rustup）、gemini-cli、kilocode；读 `.nvmrc` / `.node-version` / `.sdkmanrc` / `.ruby-version` | `mise.yaml` |
| 3 运维 | `ops` | M5 · M2 · Studio | kubectl、kubelogin（int128，K8s 的 OIDC 登录）、helm、kubectx、k9s、cilium-cli、hubble、argocd、ansible、gitleaks、kind、tilt、k6、kubeconform、terraform、vault | `packages.yaml` |

Antigravity CLI（`agy`）也是三台都装，但归 `ai-clis.yaml`（和其它 AI CLI 放在一起）。

```bash
just packages m5 && just mise m5 && just ai-clis m5   # 一台：先 packages（装 mise 本体）再 mise
just packages && just mise && just ai-clis            # 全部（按各自的组）
```

**边界：Ansible 只装软件，配置文件归 chezmoi**（dotfiles 仓库 `meirongdev/dotfiles`，
含 age 加密的凭据）。`~/.zshrc`、`~/.tmux.conf` 都不在这里写，所以：

- oh-my-zsh 是 `git clone` 下来的，**不跑它的 `install.sh`**（那个会改写 `~/.zshrc` 并 `chsh`）。
  还没有 `.zshrc` 的机器装完 oh-my-zsh 也不生效，要等 chezmoi 写出 `.zshrc`（Studio 的那份由 chezmoi
  `role=agent` 在 2026-10-22 写出；M2 和 M5 用各自手写的）。
- mise 装好的运行时，要等 `.zshrc` 里有 `eval "$(mise activate zsh)"` 才会用上，在那之前
  PATH 上仍是 brew 的 node/go。三台各自的写法：Studio 来自 chezmoi 的 `create_dot_zshrc`；M5 在文件**末尾**
  （要排在 markitdown venv 等 PATH 导出之后）；M2 在 `go env GOPATH` **之前**（那行要用 mise 的 go）。
  `mise.yaml` 末尾有断言：交互 login shell 里的 node 不在 mise 下就失败，不再「装了三台只有一台在用」。
- 2026-11-01 起三台的 node / java·maven·gradle / go / bun 都只走 mise：sdkman（M5、M2）、fnm（M2）已从 `.zshrc` 摘掉，
  brew 的 `go` / `rust` / `bun` / `fnm` / `pnpm` / `maven` 已卸。**别再装回来**：brew 的 `rust` 在 PATH 上排在
  `~/.cargo/bin` 前面，会让项目的 `rust-toolchain.toml` 静默失效。**不归 mise 的**：rustup（`rust = "stable"` 只是指向它）、
  uv（项目自己的 `.python-version` + `uv.lock`）、brew 的 `python@3.x`（ansible / awscli / omlx 的依赖）、
  brew 的 `node`（claude / qwen 和 multica / herdr 的 LaunchAgent 靠它，PATH 不经过 `mise activate`）。
- 项目要的版本 mise 没装时只报一行 `mise WARN missing: node@18.18.2`、然后用全局版本继续跑，**不会失败**；
  进项目先 `mise install`。
- ☠️ **mise 的 shim 不在默认位置**（`shims_dir = ~/.local/share/mise/shims-hidden`，写在 `mise.yaml` 管的全局配置里）。
  GUI 应用看不到 shell 的 PATH，有的会无条件把默认的 `~/.local/share/mise/shims` 拼到自己 PATH 的最前面（排在 fnm/Homebrew 前），
  shim 一出现，它拉起的所有进程就静默改用 mise 的 node/python/java（2026-10-11 撞上过）。
  我们走 `mise activate` 不用 shim，挪走无损失。别改回默认，也别在这台机器上 `mise activate --shims`。
- AWS/GCP CLI 装上≠能管资源。`~/.aws/config` 与 gcloud 配置由 chezmoi 按 role 下发，
  `~/.aws/credentials` 只发 `workstation` 和 `agent`（Studio、M2；dotfiles README 里的「暂定」）；gcloud 的登录令牌
  不在 chezmoi 里：agent 主机是 2026-10-22 从 M5 一次性拷过去的，其他机器自己 `gcloud auth login --no-launch-browser`。

**新机器从零开始**：先手动做 Ansible 做不了的两步，再跑上面两条命令。

1. `xcode-select --install`：没装 CLT 时，`/usr/bin/python3` 只是个会弹 GUI 安装框的占位程序，
   Ansible 的任何模块都跑不起来（无头机上那个框没人看得见）。
2. Homebrew 官方安装器：要交互输入 admin 密码。

要在新机器上改这个仓库（密钥、kubeconfig、pre-push 钩子、要从旧机拷的 gitignored 文件），
完整流程见 [docs/guides/dev-machine-bootstrap.md](../../docs/guides/dev-machine-bootstrap.md)。

## 把任务派给 Studio / M2（herdr）

2026-10-22 起两台远程 Mac 都是 M5 的 agent 主机：M5 用 [herdr](https://herdr.dev) 把 agent 任务派过去跑。
三块分别归三个地方管：

| 哪一块 | 归谁管 | 内容 |
|---|---|---|
| 远端常驻 | 本目录 `herdr.yaml`（`just herdr`） | herdr 本体、开机拉起 server 的 LaunchAgent、已装 agent（claude / codex / qwen / agy）的 integration |
| 凭据 | dotfiles 仓库，chezmoi `role=agent` | 和 M5 相同，只少 Terraform（当初的理由是 state 只在 M5 上、有 token 没 state 时 `apply` 会把资源再建一份；2026-11-09 state 已迁 R2，这条理由不再成立，但仍未下发）。kubeconfig、gcloud 这类工具自己维护的登录状态是从 M5 一次性拷的，命令和 M2 的差异都写在 dotfiles README |
| M5 这端 | `herdr machine add studio` / `m2` / `air`，一次性，存在 M5 的 herdr 配置里 | SSH 目标就是 `~/.ssh/config` 里的 `studio`、`m2`、`air` 三个 Host（也由 dotfiles 下发） |

在 M5 上（`herdr` TUI 的侧栏里也能直接切到这两台）：

```bash
herdr machine status                     # studio / m2 应是 reachable；air 睡着时是 unreachable
herdr --machine studio workspace create --cwd /Users/matstudio/projects/homelab --label <任务名> --no-focus
#   → 返回里的 .result.root_pane.pane_id
herdr --machine studio agent start <名字> --kind claude --pane <pane_id>
herdr --machine studio agent prompt <名字> "<任务>" --wait --timeout 600000
herdr --machine studio agent read <名字> --source recent-unwrapped --lines 120
herdr --machine studio workspace close <workspace_id>
```

- ⚠️ `--cwd` 写**远端**的绝对路径：Studio 的家目录是 `/Users/matstudio`，M2 是 `/Users/matthew`。代码要先在那台机器上
  clone 好（herdr 不同步代码）。
- ☠️ `herdr --machine` 的 CLI 转发**从不启动**远端 server，server 不在时只报连不上。开机由 LaunchAgent 拉起；
  手动 `herdr server stop` 之后，在那台机器上 `launchctl kickstart gui/$(id -u)/com.meirongdev.herdr-server`
  （或在 M5 打开 TUI，侧栏重连时也会拉起）。
- ☠️ 远端 server 必须是 herdr **自己 detach 出来的**（`herdr status server --json` 的
  `capabilities.detached_server_daemon` 为 `true`），否则 `machine add` 和侧栏只报一句
  「remote server is not ready for saved machines」，不说原因。launchd 拉起的进程已经是进程组组长，
  setsid 不了，所以 LaunchAgent 跑的是一次性启动器 `herdr remote-client-bridge </dev/null`（saved machine
  经 SSH 调的就是这条），不是 `herdr server`。也别在这两台上手动跑 `herdr server`。
- 升级：`herdr update` 只换二进制，跑着的 server 仍是旧版，等远端没有 agent 在跑时 `herdr server stop`
  再 kickstart。之后重跑 `just herdr`，把显示 `outdated` 的 integration 刷新掉。
- integration 的 hook 只在 herdr pane 里生效（脚本先查 `HERDR_ENV`），M2 上 multica 拉起的 claude / codex / qwen 不受影响。
- 两台的 claude 登录的是个人 Pro 账号，不是 M5 的 Team 账号（2026-10-22），额度小得多，
  首次派活就碰到了 usage limit。要换账号，在那台机器的 claude 里 `/login`。
- 提交身份：agent 主机的 `~/.gitconfig` 按 remote 地址选个人/工作身份（dotfiles `role=agent`），
  不会再出现 `matstudio@Matthews-Mac-Studio.local` 这种 git 自己凑的身份。

家人的 Air（saved machine `air`，inventory `mba-m1`，2026-12-06 起）也能派活，但和上面两台不是一回事：

- ⚠️ 它**没有** chezmoi `role=agent`，没有 M5 的凭据（kubeconfig、gh、Vault、git 身份都没有），
  任务以那台机主的身份跑，能读到机主家目录里的文件。适合交给它的是不碰 homelab 的活。
- 能用的 agent：`qwen`（它自己的网关 key，只放行 `studio/main`，见 `just llm-clients mba-m1`）、`agy`、
  `claude`（机主自己装、自己登录的 Claude Code，用的是机主的账号额度）。没有 codex。
  agy 的 integration 要等机主第一次运行 agy 之后再 `just herdr mba-m1` 补上。
- 靠电池、会睡眠：睡着时 `machine status` 是 unreachable，`just herdr mba-m1` 也连不上；
  派出去的任务在它睡着时跟着挂起。刻意不改它的睡眠设置（不进 `macs` 组的理由同上）。
- `--cwd` 写那台机器上的绝对路径，家目录是 `/Users/<机主用户名>`（用户名见 `host_vars/mba-m1.yaml`）。

## 系统更新（`os-update.yaml`）

系统设置里的自动更新开关全开着，但在无头机上不生效（2026-09-26 M2 实测：26.7 挂着没装，
已 96 天没重启），所以改由 Ansible 触发。先 `just os-updates` 看计划，再 `just os-update`。

- **装什么**：不需要重启的（Safari、CLT…）全装，同一产品线只装最新版；需要重启的
  **一次只装一个**（版本最高的那个），其余下次再跑。大版本默认跳过；需要**关机**才能完成的
  一律不装（远程关了机没人按电源键）。`just os-update-no-restart` 只装免重启的，
  需重启的留给下次 `os-update`。
- **密码**：确认计划后问一次登录密码。sudo 和 Apple Silicon 的 volume owner 认证
  （`softwareupdate --user --stdinpass`）共用它，所以没用 `--ask-become-pass`（`-K` 拿到的
  密码不暴露给任务）。密码不进命令行参数。
- **重启前拒绝继续的情况**：FileVault 开着、自动登录用户不是该机的登录用户（`matthew` / `matstudio`）、没插电、空闲空间
  不够（小版本 20 GiB、大版本 40 GiB）、已有 `softwareupdate` 在跑。前两条不满足时重启后
  这台机就回不来了（停在解锁界面或登录窗口）。Tailscale「Run when logged out」
  （下面手动步骤 5）CLI 查不了，没法断言，靠你自己保证。
- **重启后验收**：版本到位、控制台用户是该机的登录用户（自动登录生效）、node_exporter
  `/metrics` 200、重启前**在运行的** LaunchAgent 全部重新跑起来（按运行时快照比对，
  没写死清单，vllm 这类非本 repo 管的也覆盖）、`SleepDisabled` 仍为 1
  （丢了就跑 `just power`）。
- **日志**：`/var/log/macbook-os-update.log`（root）。安装失败时 playbook 会直接把末尾打出来；
  重启前就失败的（认证、找不到该更新）会立刻报错，不用等超时。
- ☠️ **`os-upgrade-major`**：大版本升级后可能要重新批准 Tailscale 系统扩展，或停在升级后的
  设置助手。任何一个都会让它失联，只能去现场处理。确认有人能碰到机器再跑。

## 手动 / 仅 GUI 的步骤（Ansible 做不了，列在此处归档）

这些要么需要**登录密码作为参数**、要么是**GUI-only 的 app/系统设置**，无头 SSH + Ansible 无法可靠完成：

1. **开启「远程登录」(SSH)**（GUI）—— 系统设置 → 通用 → 共享 → **远程登录**。
   ☠️ **这是所有其它步骤的前提**：不开它 Ansible 根本连不上，而本机是无头运行，
   只能先经 Screen Sharing 或临时接显示器做这一次。同理需要先装好并登录 **Tailscale**
   （勾 *Run Tailscale when logged out*），否则重启后在登录前无隧道、SSH 也进不来。

2. **Amphetamine 允许显示器休眠**（CLI 可做，不必进 GUI；**2026-10-22 已改**）—— **停掉航拍壁纸 CPU 的关键**。
   Amphetamine 出厂默认 `Allow Display Sleep = 0`，又开着 `Start Session At Launch`（无限期），
   于是每次登录都起一个同时挂 `PreventUserIdleSystemSleep` 和 `PreventUserIdleDisplaySleep` 的会话：
   显示器永不空闲休眠（合盖也一样，系统照样认为屏是亮的），`WallpaperAerialsExtension` 24h 解码视频。
   改之前整机功耗 24h 中位数 8.2W，关屏后 ~4W。
   显示器开关**与 Wi‑Fi / 远程访问无关**：掉线只发生在整机睡眠，那由 `SleepDisabled 1`（`just power`）
   和 Amphetamine 的 `Allow Closed-Display Sleep = 0` 管，这两项都别动。
   改法是写沙盒容器里的偏好再重启 app（app 停的那几秒靠 `SleepDisabled 1` 保持唤醒）：
   ```bash
   D=~/Library/Containers/com.if.Amphetamine/Data/Library/Preferences/com.if.Amphetamine
   killall Amphetamine; sleep 2
   defaults write "$D" "Allow Display Sleep" -int 1
   open -a Amphetamine; sleep 5
   pmset -g assertions | grep Amphetamine   # 只剩 PreventUserIdleSystemSleep 才算生效
   ```
   改完后 `pmset -g` 的 `displaysleep 10` 后面不再带 `(display sleep prevented by Amphetamine)`。
   要立刻关屏（不等 10 分钟空闲）：`pmset displaysleepnow`，无需 sudo。

3. **自动登录**（`sysadminctl`，需登录密码；**已设置**，开机后无人值守自动进会话，Tailscale + node_exporter 才会随登录起来）：
   ```bash
   sudo sysadminctl -autologin set -userName matthew -password '<登录密码>'
   sysadminctl -autologin status     # 验证
   ```
   前提：FileVault 必须**关**（已关）。

4. **立即锁屏**（`sysadminctl`，需登录密码；防止开盖直接看到桌面。默认有 300s 宽限）：
   ```bash
   sysadminctl -screenLock immediate -password '<登录密码>'
   sysadminctl -screenLock status    # 应为 immediate
   ```

5. **Tailscale 无人值守 / 登录项**（GUI）：菜单栏 Tailscale → Settings → **Run Tailscale when logged out**，让隧道在登录前就起；并确认 Tailscale 的 LoginItemHelper 为 enabled（开机自连）。

6. **桌面壁纸换静态/纯色**（GUI）：macOS 26 的默认航拍壁纸**忽略** CLI（`osascript set picture` 无效、`killall` 会被 WallpaperAgent 拉回）。经 Screen Sharing：系统设置 → 墙纸 → 选纯色。注意：做了第 2 条（允许显示器休眠）后，屏一关航拍就停，本条可有可无。

> 检测屏幕当前是否关闭（无需 sudo）：
> ```bash
> ssh -i ~/.ssh/vgio matthew@100.89.15.120 \
>   'pmset -g log | grep -E "Display is turned (on|off)" | tail -1; \
>    ps -Ao %cpu,comm | awk "/WallpaperAerials/&&!/awk/{print \"aerial \"\$1\"%\"}"'
> ```
> 最近事件 `off` 且航拍 ≈0% → 屏已关。

### Mac Studio 的现状（2026-10-03 逐项核对）

上面是按 M2 写的。Studio 上对应各条的状态，以及它独有的两步：

| 项 | Studio 现状 |
|---|---|
| 1 远程登录 | ✅ `com.openssh.sshd => enabled`；Tailscale 用的是 **Tailscale.app**（macsys 系统扩展），登录项 enabled、`TailscaleStartOnLogin=1` |
| 1/5 Run when logged out | ❓ CLI 查不到。目前靠自动登录兜着：自动登录一旦失效（例如改了登录密码），重启后就只剩局域网 `192.168.50.33` 能 SSH |
| 2/6 Amphetamine / 航拍壁纸 | 不适用：没装 Amphetamine，`displaysleep 10` 本来就会关屏 |
| 3 自动登录 | ✅ `matstudio`；FileVault Off |
| 4 立即锁屏 | 未核对 |
| ⚠️ 第二个 Tailscale | brew 的 `tailscale` formula 也装了，它的 `tailscaled` 以 root LaunchDaemon（`sh.brew.tailscale`）常驻，处于 **Logged out**，占着一个 utun。隧道是 App 那个的，这个是多余的；两套 daemon 并存是隐患，清掉：`sudo brew services stop tailscale && brew uninstall tailscale` |
| 渲染器 venv（omlx-metrics 的跨仓依赖）| ✅ 已手动建：`git clone https://github.com/meirongdev/mlx-learning.git ~/projects/meirongdev/mlx-learning && cd $_ && uv sync`（公开仓，走 https 不需要 GitHub 凭据）|

**模型**（2026-12-16 起只有一个）：`Qwen__Qwen4-35B-A3B`，网关上 Studio 四条 deployment 的后端（2026-12-05 起），
也是这台 OMLX 的默认模型（`is_default`，请求不带 model 时用它；`model_fallback` 关着，写错的模型名照样 404）。
受限 multica 2026-12-16 起也经网关 `homelab/studio-first` 调它，本机已没有直连 OMLX 的固定消费方。
目录 `~/.omlx/models/Qwen__Qwen4-35B-A3B/`（平铺目录，所以模型 ID 带 `org__`），未量化，OMLX 报 111 GB，带自定义代码。
`~/.omlx/model_settings.json` 里它的条目（2026-12-16 核；归 admin 面板管，这里只是照抄现状）：

```json
"Qwen__Qwen4-35B-A3B": {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "mtp_enabled": false, "trust_remote_code": true,
                        "chat_template_kwargs": {"reasoning_effort": "xhigh"}, "is_default": true,
                        "dflash_enabled": true, "dflash_draft_model": "/Users/matstudio/.omlx/drafts/RadixArk/Qwen4-35B-A3B-Dflash2"}
```

**Qwen4 的 DFlash2**（2026-12-16 起，用户要求；OMLX 0.8.6 起原生引擎支持 Qwen4）：草稿模型是 0.8.6rc1 说明里指定的
`RadixArk/Qwen4-35B-A3B-Dflash2`（5 层 causal、全 sliding attention，bf16 753 MB，加载时默认量化成 4-bit）。
⚠️ 别用源码里 `incoai/Qwen4-35B-A3B-DFlash2`：那是给另一个引擎 Splash（`brew install incoai/tap/splash`）的默认。
⚠️ `mtp_enabled` 与 `dflash_enabled` 不能同时为 true（OMLX 会拒绝）。重建机器时：

```bash
D=~/.omlx/drafts/RadixArk/Qwen4-35B-A3B-Dflash2      # 同样不放 ~/.omlx/models
HF_HUB_DISABLE_XET=1 /opt/homebrew/opt/omlx/libexec/bin/hf download RadixArk/Qwen4-35B-A3B-Dflash2 --local-dir "$D"
# model_settings.json 里 Qwen4 加 dflash_enabled / dflash_draft_model 两个键（见上），再 kickstart
```

生效判据：`~/.omlx/logs/server.log` 里 `DFlash drafter attached to engine: …Qwen__Qwen4-35B-A3B (kind=dflash2, …)`。
实测（2026-12-16，热启动单请求、512 token、关思考，开前 139 tok/s，与提示类型无关）：

| | 贪婪（temperature 0）| 模型默认采样（temperature 1.0，客户端不传时就是它）|
|---|---|---|
| 写代码 | 228 tok/s（+64%）| 189 tok/s（+36%）|
| 中文长文 | 166 tok/s（+19%）| 152 tok/s（+9%）|

第一个热请求会因自适应深度校准很慢（实测 19 tok/s），别拿它判回退。开思考的请求与图片输入经网关实测正常。

⚠️ 它比内存天花板大：OMLX 加载时把 PLE 留在 SSD 上 mmap 读（日志 `Qwen4-Exp PLE forced to SSD`，并提示比全常驻慢约 2.5 倍），
实占约 68 GB，冷装载约 12s。日志另报 Metal 上限 107.5 GB 低于 OMLX 静态天花板 120 GB（`iogpu.wired_limit_mb` 未设），没动。

**加模型**：OMLX 0.7 起的目录布局是 `~/.omlx/models/<org>/<name>/`，模型 ID **不带 org**；平铺的 `org__name`
目录是旧版布局，两种都能识别。命令行下载与 admin 面板等价，但 OMLX **只在启动时扫描**，下完要
`launchctl kickstart -k gui/$(id -u)/sh.brew.omlx` 才会出现在 `/v1/models`：
```bash
ssh -i ~/.ssh/vgio matstudio@100.98.220.75
D=~/.omlx/models/<org>/<name>
HF_HUB_DISABLE_XET=1 /opt/homebrew/opt/omlx/libexec/bin/hf download <org>/<name> --local-dir "$D"
```

**`Qwen3.8-27B-MLX-4bit` 已下线**（2026-10-03 上线，12-05 前是网关后端；2026-12-16 应用户要求下线，
最后一个固定消费方受限 multica 当天改走网关，此前 7 天日志里没有对它的调用）。权重与 DFlash2 草稿模型**挪走、没删**，
放在 `~/.omlx/retired-20261216/` 下（保持 `models/lmstudio-community/…`、`drafts/z-lab/…` 原相对路径），
`model_settings.json` 里它的 DFlash 条目也留着。恢复：两个目录挪回 `~/.omlx/` 下原处，再 kickstart。确定不要了就删整个
`~/.omlx/retired-20261216/`。下面 DFlash 与预填充两段是它在线时的实测。

**DFlash2 投机解码**（2026-10-03 在 Qwen3.8-27B 上开启，生成提速 1.3–3.4 倍。草稿模型猜、主模型逐个验证，
设计上不改变输出分布；但 temp=0 下实测与基线**不逐字相同**（中文长文 444 vs 454 token），
是批量验证的数值差异，不是质量退化的证据，也没做过质量对比）。这是 OMLX 的 per-model 设置，归 admin 面板/`~/.omlx/model_settings.json`，
不归 Ansible；重建机器时照抄：

```bash
# 草稿模型：z-lab（DFlash 作者）为 Qwen3.8-27B 训练的 5 层 DFlash2 drafter，3.85 GB
D=~/.omlx/drafts/z-lab/Qwen3.8-27B-DFlash2      # 刻意不放 ~/.omlx/models，否则会被当成模型列进 /v1/models
HF_HUB_DISABLE_XET=1 /opt/homebrew/opt/omlx/libexec/bin/hf download z-lab/Qwen3.8-27B-DFlash2 --local-dir "$D"
# ~/.omlx/model_settings.json 里该模型加两个键，然后 launchctl kickstart -k gui/$(id -u)/sh.brew.omlx
#   "Qwen3.8-27B-MLX-4bit": {"dflash_enabled": true, "dflash_draft_model": "/Users/matstudio/.omlx/drafts/z-lab/Qwen3.8-27B-DFlash2"}
```

生效判据是 `~/.omlx/logs/server.log`（OMLX 0.8 起；0.7 在 `/opt/homebrew/var/log/omlx.log`）里的
`DFlash drafter attached to engine ... kind=dflash2`。
`qwen3_5` 架构 + VLM 引擎走的是**批处理引擎内的 drafter**，视觉输入与并发都保留
（其它架构会退到单流 DFlashEngine）。实测（同一组 prompt，512 token，关思考）：

| | 基线 | DFlash temp=0 | DFlash temp=0.7 |
|---|---|---|---|
| 写代码 | 31.9 tok/s | 96–109 tok/s | 91–94 tok/s |
| 中文长文 | 31.9 tok/s | 43.8 tok/s | 39–42 tok/s |

基线 31.9 已接近带宽上限（稠密 27B 每 token 读一遍 16.6G 权重），不靠投机解码调参快不了多少。
可预测的文本（代码）收益最大；中文散文草稿命中率低，只多 25–37%。
⚠️ 没走 MTP：这一版（以及 mlx-community 的 4bit）转换时**删掉了 MTP 权重**，OMLX 的
Lightning MTP 没有头可用。

**预填充**（2026-10-03 实测）：3.7k token 865 tok/s（TTFT 4.2s）、14.8k token 1000 tok/s（TTFT 14.8s），
长文档/长对话时首 token 的等待才是瓶颈。OMLX 的 `qwen35_prefill` native 内核（q4 affine qmm、
head_dim 256 注意力）专门加速这一段，但**默认安装不带**（日志里自定义内核全部 import 失败就是这个），
`brew reinstall jundot/omlx/omlx --with-custom-kernel` 在 Studio 上**编译失败**：
`xcrun: error: unable to find utility "metal"` —— 要**完整 Xcode** 里的 Metal 编译器，
Command Line Tools 不够。Homebrew 失败时会还原原安装，服务不受影响。装了 Xcode
（`sudo xcode-select -s /Applications/Xcode.app/Contents/Developer`，`xcrun -sdk macosx metal --version` 能出版本号）
之后再重跑那条 reinstall，再按上面的数字对比。

## 相关（在本 repo 别处）

- **Multica daemon**（这台机跑的「执行任务那一半」）：安装/重建/退役全流程见 [docs/runbooks/multica-install.md](../../docs/runbooks/multica-install.md) 的步骤 6；⚠️ daemon 掉线时**服务端一切正常**（页面 200、监控全绿），判据在服务端 `agent_runtime` 表

- Prometheus 抓取 job `node-exporter-macbook` / `node-exporter-mac-studio`：`k8s/helm/values/kube-prometheus-stack.yaml`
  （⚠️ 两个 job 用 YAML 锚点共用 `metric_relabel_configs`：`omlx_*` → `omlx_alltime_*`，理由见下面那篇）
- Prometheus 抓取 job `macmon`（功耗/温度/风扇，`:9090`，每台 Mac 一个 target）：同一文件；看板是下面这张的「🌡️ 功耗 / 温度」行
- Grafana 看板 "Mac / Node Exporter"（两台共用，顶部选机器）：`k8s/helm/manifests/monitoring/dashboards/macbook-node-dashboard.yaml`（`Hardware` 文件夹）
- **OMLX 推理指标**（两条链路的口径、陷阱、验收）：[docs/reference/omlx-inference-metrics.md](../../docs/reference/omlx-inference-metrics.md)
  · 看板 "Hardware / Mac OMLX 推理"：`k8s/helm/manifests/monitoring/dashboards/omlx-dashboard.yaml`
