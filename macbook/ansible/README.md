# Mac 舰队 Ansible 配置（M3 · Studio · M5 · Air）

> 本目录只作**操作入口与剧本速查**。四台 Mac 的架构角色、OMLX/DFlash2 模型配置与实测数据、`herdr` 派活、开发环境边界、系统更新策略及无头 GUI 手动基线已迁入唯一真相源：**[docs/reference/mac-fleet.md](../../docs/reference/mac-fleet.md)**；局部变更红线见 **[../AGENTS.md](../AGENTS.md)**。

## 主机与分组速查（[inventory.yaml](inventory.yaml)）

| 主机 | 机器 | 连接 | 关键分组 |
|---|---|---|---|
| `mbp-m3-pro` | MacBook Pro M3 Pro / 18G | `matthew@100.97.3.5` | `macs` · `macbook` · `omlx` · `mlx_serve` · `herdr` · `qwen` · `macmon` · `base/dev/ops`（☠️ 18G：`mlx_serve` 的上限单独算；`multica` / `k8s_agents` 还没接入） |
| `mac-studio` | Mac Studio M5 Max / 128G | **`matstudio`**`@100.98.220.75` | `macs` · `omlx` · `mlx_serve` · `macmon` · `multica` · `multica_restricted` · `k8s_agents` · `tailscale_autoconnect` · `herdr` · `qwen` · `base/dev/ops` |
| `m5` | MacBook Pro M5（控制端） | 本地 | `base/dev/ops` · `workstation`（☠️ 刻意不在 `macs`） |
| `mba-m1` | MacBook Air M1 / 8G（家人） | `100.66.141.0`（`host_vars/mba-m1.yaml`） | `family` · `qwen` · `herdr`（☠️ 不在 `macs`/`base`） |

控制端依赖：`ansible-core` + `community.general` / `ansible.posix`；SSH key `~/.ssh/vgio`。

## 常用配方

在仓库根加 `just macbook <配方>` 或在本目录直接 `just <配方>`（带 `[host]` 默认跑整组）：

```bash
just ping                           # 连通性检查
just packages [host]                # brew 软件：base / ops / workstation / family（幂等）
just brew-upgrade [host] [dry]      # 三台并行 brew update + upgrade，无人值守、每台限时 1 小时（dry=1 只列出）
just mise [host]                    # 语言运行时（mise，三台）
just ai-clis [host]                 # AI CLI（agy / claude / codex / qwen）
just llm-clients [host] [scope]     # Qwen Code 接 LiteLLM 网关；codex 默认直连 DGX、-p litellm 走网关（scope=codex 只改 codex）
just magpie [host]                  # Magpie + homelab 网关 provider（key 取自 Vault）
just omlx [host]                    # OMLX 本体 + settings.json 关键四键（key 取自 Vault）
just omlx-upgrade <host>            # 升到 Homebrew formula 当前版本并重启验收（一次一台；python@3.11 变了就在重启前停下）
just omlx-models [host] [--check]   # 模型清单 + 每模型/全局设置 → vars/omlx-models.yaml 的声明（只增不删）
just mlx-serve mbp-m3-pro           # 文生图/视频 mlx-serve + 声明的模型（key 取自 Vault）。☠️ 目标别含 Studio：会盖掉它自己的 key，见 mac-fleet.md §2
just node-exporter [host]           # node_exporter LaunchAgent（仅 Tailscale + 回环）
just omlx-metrics [host]            # OMLX 指标 textfile 采集器（依赖 node-exporter）
just macmon [host]                  # 功耗/温度/风扇 exporter（:9090，仅 Tailscale）
just orbstack [host]                # OrbStack 容器环境（三台）
just tailscale-autoconnect          # 重启后 Tailscale 自动连上（登录时补连一次的 LaunchAgent；Studio，幂等）
just multica-daemon                 # 全权限 Multica daemon（Studio --profile full）
just multica-studio                 # Studio 受限 Multica daemon（专用 multica 用户，需 sudo）
just k8s-agent-access [host]        # agent 主机（目前只有 Studio）的 ZITADEL 集群只读 kubeconfig
just herdr [host]                   # herdr 远端 server LaunchAgent + agent integrations
just mac-sync [host]                # 新 Mac 整份初始化同步脚本与 SSH 互信
just power [host]                   # 无头电源策略（逐台 sudo）
just firewall [host]                # 应用防火墙放行常驻服务（逐台 sudo）
just ssh-key-only [host]            # SSH 仅公钥登录（逐台 sudo）
just site [host]                    # 上述配置全量跑（逐台 sudo；☠️ 同样会对 Studio 跑 mlx-serve）

just os-updates [host]              # 只读：列出待装 macOS 更新
just os-update <host>               # 装系统小版本/安全更新并自动重启验收（一次一台）
just os-update-no-restart <host>    # 只装免重启更新（Safari / CLT 等）
just os-upgrade-major <host>        # 大版本升级（需有人可现场处理）
```

## Playbook 索引

| Playbook | 组 | 用途 | sudo |
|---|---|---|---|
| `packages.yaml` | base · workstation · family · ops | Homebrew 软件包、oh-my-zsh/TPM（首次装 brew 需人工） | 否 |
| `brew-upgrade.yaml` | base | 并行 `brew upgrade`；临时 pin 住 omlx / macmon / mlx-serve 与 omlx 的 python，升完去 codex / agy 隔离标记 | 否 |
| `mise.yaml` | dev | 写 `~/.config/mise/config.toml` 并装齐运行时 | 否 |
| `ai-clis.yaml` | base · macbook · macs · qwen · family | `agy` / `claude` / `codex`（去隔离标记）/ `qwen`（钉版本） | 否 |
| `llm-clients.yaml` | base · family | 配置 Qwen Code（经 LiteLLM 网关）与 codex（默认直连 DGX）并验收 | 否 |
| `omlx.yaml` | omlx | 装 OMLX、合并 4 个关键设置、配 LaunchAgent | 否 |
| `omlx-models.yaml` | omlx | 模型与运行时设置同步成 `vars/omlx-models.yaml`（下载缺的、改有差异的键、只报告多出来的；走 admin API、不重启） | 否 |
| `mlx-serve.yaml` | mlx_serve | `mlx-serve` LaunchAgent（按主机的内存上限 + `--api-key-strict`）+ 声明的模型（`files/mlx-serve/hf_fetch.py`）；M3 + Studio | 否 |
| `node-exporter.yaml` | macs | 装 `darwin-arm64` 二进制与 LaunchAgent（开 textfile） | 否 |
| `omlx-metrics.yaml` | omlx | 60s `StartInterval` 渲染 `omlx.prom`（跨仓 `mlx-learning` venv） | 否 |
| `macmon.yaml` | macmon | 装 `macmon` 与等待 Tailscale IP 的 LaunchAgent | 否 |
| `orbstack.yaml` | base | 缺失时安装并启动 OrbStack（关闭 admin 弹窗） | 否 |
| `magpie.yaml` | macs | 装 Magpie、配置每机独立 LiteLLM key 与 `qwen` 路由组 | 否 |
| `multica-daemon.yaml` | multica | 全权限 Multica daemon（钉版本 + 关自更新） | 否 |
| `multica-daemon-restricted.yaml` | multica_restricted | Studio 专用受限用户 `multica` + 只读 kubeconfig + 窄网关 key | 是 |
| `k8s-agent-access.yaml` | k8s_agents | 下发 ZITADEL 只读服务用户 exec 插件与 kubeconfig | 否 |
| `herdr.yaml` | herdr | 配 `herdr remote-client-bridge` 启动器与 agent hooks | 否 |
| `mac-sync.yaml` | base | 下发新机初始化脚本 `mac-sync`（指南见 [mac-sync-setup.md](../../docs/guides/mac-sync-setup.md)） | 否 |
| `tailscale-autoconnect.yaml` | tailscale_autoconnect | LaunchAgent `com.meirongdev.tailscale-autoconnect`：登录时跑一次，等 20s 后隧道还没连就 `scutil --nc start`，后端停着就 `tailscale up`。☠️ Tailscale.app「登录时启动」只管打开 App，连上靠的是 VPN On Demand，而 App 自动更新会把它丢掉且看不出来（2026-12-22 Studio 三次重启都没连上）。前提是自动登录；登录态丢了只记日志。平时手动 Disconnect 不受影响，下次登录才连回来 | 否 |
| `power.yaml` | macs | `pmset -c disablesleep 1`（Studio 另开 `autorestart`） | 是 |
| `ssh-key-only.yaml` | base | 禁用密码/root SSH 登录（前置核对 `authorized_keys`） | 是 |
| `firewall.yaml` | base | 开启应用防火墙并按 CDHash 放行常驻二进制 | 是 |
| `os-update.yaml` | macs · family | 无人值守 macOS 更新、安全前置断言与重启后验收 | 是 |

## 必避的 3 个坑（其余详见 [mac-fleet.md](../../docs/reference/mac-fleet.md)）

1. **sudo 配方必须逐台跑**：各台密码不同，`--ask-become-pass` 只问一次。
2. ☠️ **升级放行清单内程序前先跑 `just firewall <host>`**：ad-hoc 签名升级后 CDHash 变化，入站会被无头静默挂起。OMLX 放行的是 python@3.11 的 Python.app，所以 `just omlx-upgrade` 只在 python 也变了时才要 firewall（它会在重启前停下提示）。
3. **OMLX 指标靠 `node-exporter` + `omlx-metrics` 两条链合体**：单跑一个不会报错但指标静默缺失（详查 [omlx-inference-metrics.md](../../docs/reference/omlx-inference-metrics.md)）。
