# macbook/ — Mac 舰队 Ansible 局部 Agent 上下文

> 适用于修改 `macbook/ansible/` 剧本与主机配置。架构事实与实测数据真相源在 [../docs/reference/mac-fleet.md](../docs/reference/mac-fleet.md)，全局红线见 [../AGENTS.md](../AGENTS.md)。

## 1. 主机分组硬边界（[ansible/inventory.yaml](ansible/inventory.yaml)）

- 角色：`mbp-m3-pro`（M3 Pro 18G，软件环境 + herdr + OMLX 语音/向量小模型 + mlx-serve 文生图）、`mac-studio`（Studio，主对话 OMLX + mlx-serve 跑 LTX 视频与 Qwen-Image（仅个人设备可调、不进网关；☠️ key 非 Vault，别对它跑 `just mlx-serve`）+ 受限/全权限 multica）、`m5`（本机工作站，仅软件与音乐工具链）、`mba-m1`（家人 Air，电池/睡眠，仅精简包 + `qwen` + `herdr`）。
- ☠️ **`m5` 不得加入 `macs` 组**：`macs` 会施加禁睡眠（`power`）、无人值守重启（`os-update`）与 `node-exporter`。
- ☠️ **`mbp-m3-pro` 在 `mlx_serve` 里，上限单独算**（`mlxs_gpu_ceiling_gib`），与 OMLX 的上限一起改、一起测；`mac-sync` 有意没跑，见 mac-fleet.md §1。
- ☠️ **`mba-m1` 不得加入 `macs` / `base` 组**：`base` 会下发 `mac-sync` 给它免密 SSH 进 Studio 的能力，且该机无 `role=agent` 凭据。它的登录用户名在 gitignored 的 `host_vars/mba-m1.yaml`，绝不提交真名。

## 2. 执行与变更陷阱

- **需要 sudo 的配方必须逐台跑**（`power` / `firewall` / `ssh-key-only` / `os-update` / `multica-studio`）：各台登录密码不同，`--ask-become-pass` 只问一次，并发跑两台必有一台失败。
- ☠️ **升级放行清单内的常驻程序前，先跑 `just macbook firewall <host>` 再跑其自身 playbook**（`node-exporter` / `macmon` / `omlx`）：ad-hoc 签名程序按 CDHash 放行，升级后旧条目对不上但 `--listapps` 仍显示 Allow，入站会被无头静默挂起。OMLX 放行的是 python@3.11 的 Python.app：升 OMLX 走 `just macbook omlx-upgrade <host>`，python 没变就不用 firewall，变了它会在重启前停下。
- **边界分离**：Ansible 只管软件与 LaunchAgent，dotfiles（`~/.zshrc`、`~/.tmux.conf`、`~/.secrets.sh`）归 chezmoi；不要在剧本里覆写 `~/.zshrc` 或启用 `mise --shims`（`shims_dir` 刻意挪到 `shims-hidden`）。
- **OMLX 的模型与设置归 `vars/omlx-models.yaml`**：`just omlx-models <host>`（`--check` 先看差异）；只增不删，写了的键在 admin 面板里改了会被改回来。
- **OMLX 指标是双剧本闭环**：`node-exporter`（读端）+ `omlx-metrics`（生产端，`StartInterval` 非 `KeepAlive`），缺一半会静默无指标。
- **`herdr` 远端启动器**：LaunchAgent 必须跑 `herdr remote-client-bridge </dev/null`（不可改为 `herdr server`），否则无 `detached_server_daemon` 能力。
- 凭据一律由 `just` 从 Vault 现取经环境变量传入、任务带 `no_log: true`，不落明文到仓库或 argv。
