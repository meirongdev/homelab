# Proxmox — VM 预配与宿主运维

两台 Proxmox VE 宿主，各跑一台 K3s 节点的 VM：

| 宿主 | 地址 | 上面的 VM | 目录 |
|------|------|-----------|------|
| `pve`（Ryzen 5600H 笔记本） | `192.168.50.4` | homelab **控制面** `k8s-node`（10 vCPU / 13312MB / 120G，真值 = `variables.tf` 默认值） | `terraform/` |
| `storage-106`（Celeron J4105 NAS） | `192.168.50.106` | VMID 200 = homelab **worker** `k8s-worker-106`（2c/4G/30G，VM 名仍是 `k3s-exp`） | `terraform-storage/` |

⚠️ 106 不只是"备份机"：它同时是 worker 的宿主和媒体 NFS 的源，宕机会拿走一个节点和上面的全部服务。→ [docs/reference/storage.md](../docs/reference/storage.md)

## 目录

- **`terraform/`** — pve 上的 k8s-node VM。`just init/plan/apply`（自动起 SSH 隧道，与 106 root 同构）。
  ⚠️ 两个 root 的 VM 改动分两类：description/tags/protection 立即生效；磁盘选项/scsihw/vga/cores/memory
  **pending 到 VM 重启**（`qm pending <id>`），provider 的自动重启已显式关掉，重启由人挑窗口。
- **`terraform-storage/`** — 106 上的 worker VM。同样用 `just`。
  详见该目录 README；内存分配链在 `variables.tf` 的注释里。
- **`ansible/`** — 两台宿主 OS 的运维：例行补丁、宿主网络、sshd 加固、安全监控、省电/散热、exporter、106 的
  ZFS / NFS / restic 用户、worker VM 周备。配方表见 [ansible/README.md](ansible/README.md)。
  ⚠️ sanoid 的配置**不在**剧本里，是 106 上的手工文件。

## 相关文档

- 宿主功耗/散热/内存分配（唯一真相源）：[docs/reference/homelab-host-power-thermal.md](../docs/reference/homelab-host-power-thermal.md)
- 106 的角色与三重身份：[docs/reference/storage.md](../docs/reference/storage.md)
- worker 入编决策：[docs/decisions/storage106-as-homelab-worker.md](../docs/decisions/storage106-as-homelab-worker.md)
- 例行补丁：[docs/runbooks/os-patching.md](../docs/runbooks/os-patching.md) · 大版本升级：[docs/runbooks/proxmox-host-upgrade.md](../docs/runbooks/proxmox-host-upgrade.md)
- VM 跨宿主机迁移：[docs/runbooks/vm-host-migration.md](../docs/runbooks/vm-host-migration.md)
