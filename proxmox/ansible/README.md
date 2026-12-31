# proxmox/ansible — 两台 PVE 宿主的 OS

只管 `pve` 与 `storage-106` 的宿主 OS；跑在上面的 VM 是 k3s 节点，归 [`k8s/ansible/`](../../k8s/README.md)，不在这里重复登记。
inventory 里的别名是 `pve-1`（= `pve`）与 `storage`（= `storage-106`）。

```bash
cd proxmox/ansible && just --list      # 或仓库根 just proxmox-ansible <配方>
```

| 要做什么 | 配方 | 先看 |
|---|---|---|
| 例行补丁 | `just install-updates [check\|apply\|apply-no-reboot]` | ☠️ `apply` 换了内核会重启宿主，流程见 [os-patching.md](../../docs/runbooks/os-patching.md) |
| 宿主层安全监控 | `just host-security` | [host-security-monitoring.md](../../docs/reference/host-security-monitoring.md) |
| sshd 只认 key | `just sshd-harden` | 8006 网页登录不受影响 |
| pve 宿主网络（USB 上行网卡挂回 / 看门狗、`/etc/hosts`） | `just pve-network` | 剧本文件头；网桥与 NAT 本身仍在 `/etc/network/interfaces` 里手工维护 |
| 省电 / 散热 | `just power-optimize` · `just power-tune-pve1` | [homelab-host-power-thermal.md](../../docs/reference/homelab-host-power-thermal.md) |
| node_exporter / smartctl / vzdump 采集器 | `just node-exporter` · `just node-exporter-storage`（只 106） | |
| 106 的 NFS 导出 | `just storage-nfs --check --diff` 看完再跑 | ☠️ 改 `/storage` 那行前先读 `storage-playbook.yaml` 里的注释 |
| 106 的 ZFS ARC 上限 | `just storage-arc-limit` | 让出的内存给 worker VM 用 |
| 106 上 restic 仓库的 sftp 用户 | `just restic-sftp-user` | |
| worker VM 周备 | `just vzdump-worker` | [storage.md](../../docs/reference/storage.md) |
| 重建 `k8s-node` 用的 cloud image | `just download-cloud-image` | 只下到 pve；106 的由 `../terraform-storage` 下载 |

## pve 屏幕自动断电

`pve` 是笔记本，内置屏幕 10 分钟无键盘 / 控制台活动后自动断电（内核 console blanking + DPMS powerdown）。

```bash
just console-screen-off    # 部署 / 修复 service，并立即熄屏
just console-screen-check  # 只读健康检查（service / consoleblank / CRTC）
```

看到屏幕亮着先跑 check：唤醒事件（键盘、触摸板、控制台输出）后要重新等 10 分钟才断电，`active=1` 不一定是坏了。
坑（setterm `--powersave` 需要 stdin 指向 tty）见
[复盘](../../docs/records/2026-07-12-pve-screen-backlight-always-on.md)。
