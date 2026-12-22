# MacBook — 本地 macOS 自动化

管理 Apple Silicon Mac 舰队：**远程无头推理/agent 主机**（M2 MacBook Pro 与顶替它的 M3、Mac Studio）、本机 **M5 工作站**（仅软件环境与工具链），以及一台**家人 Air**（精简包 + `qwen`/`herdr`）：

| inventory 主机 | 机器 | Tailscale | 登录用户 | Prometheus |
|---|---|---|---|---|
| `mbp-m2-pro` | MacBook Pro M2（合盖运行） | `100.89.15.120` | `matthew` | `cluster=macbook` |
| `mbp-m3-pro` | MacBook Pro M3 Pro / 18G（2026-12-22 顶替损坏的 M2） | `100.97.3.5` | `matthew` | `cluster=macbook`（`nodename=mbp-m3-pro`） |
| `mac-studio` | Mac Studio M5 Max / 128G（2026-10-03 入列） | `100.98.220.75` | **`matstudio`** | `cluster=mac-studio` |
| `m5` | MacBook Pro M5（控制端/工作站） | 本地 | `matthew` | 无 |
| `mba-m1` | MacBook Air M1 / 8G（家人日用机，**非**推理节点） | `100.66.141.0` | 见 `host_vars/mba-m1.yaml` | 无 |

目录名仍叫 `macbook/`（十几个文件里的路径、根 justfile 的 `mod macbook` 都指着它，改名收益抵不上代价），
实际管的是两台；哪台跑哪些 playbook 由 [ansible/inventory.yaml](ansible/inventory.yaml) 的分组决定。
`mba-m1` 只在 `family`、`qwen` 和 `herdr` 组：`just ping mba-m1`、`just os-updates mba-m1`（只读）、`just packages mba-m1`（精简的 brew 包）、
`just ai-clis mba-m1`（Qwen Code、agy）、`just llm-clients mba-m1`（它自己的网关 key + 配置）、`just herdr mba-m1`（M5 经 herdr 派活，saved machine `air`），别的都不跑。
它的登录用户名是真人姓名，不进公开仓库，写在本机 gitignored 的 `ansible/host_vars/mba-m1.yaml`
（缺了这个文件 Ansible 会用 matthew 登录，报 `Permission denied`）。

当前内容只有 Ansible 配置归档，入口见:

## 快速上手

```bash
cd macbook/ansible && just ping     # 连通性（两台）
just site mac-studio                # 全量，一次一台（逐台问 sudo 密码）
just os-updates                     # 系统更新：先看计划（只读，两台），再 just os-update <host>
just os-update-no-restart <host>    # 系统更新：只装免重启的
```

## 详见

- 架构事实与实测基线（唯一真相源）: [docs/reference/mac-fleet.md](../docs/reference/mac-fleet.md)
- Ansible 操作与配方速查: [ansible/README.md](ansible/README.md) · 局部红线: [AGENTS.md](AGENTS.md)
- 模型接线（Open Notebook → Mac OMLX）: [docs/reference/open-notebook.md](../docs/reference/open-notebook.md)
- OMLX 指标采集与面板（**OMLX 无原生 `/metrics`**，集群内 json-exporter 翻两个 JSON 端点）:
  [docs/reference/omlx-inference-metrics.md](../docs/reference/omlx-inference-metrics.md)
- ☠️ **OMLX 0.7 起没配 API key 就起不来**：重启后 launchd 崩溃循环，直到有人发现，
  2026-09-29 M2 就这样挂了 34h。2026-10-03 起 `just omlx` 管住了这一点（只合并
  host/port/key 四个键，key 从 Vault 取）；重装、升级或在 admin 面板里重置设置之后重跑它。
  其余 OMLX 设置与模型仍归 admin 面板，不归 Ansible。
