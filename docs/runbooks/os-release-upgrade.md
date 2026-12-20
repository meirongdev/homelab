# Ubuntu 发行版原地升级（三台 k3s 节点）

> Last updated: 2026-12-20
> Status: SOP：2026-12-13 三台 24.04 → 26.04 按本文执行（见 §7）。流程全在剧本里，本文只讲顺序、停机面、回滚和剧本管不到的事。
> 触发条件：新 LTS 出了第一个点版本（节点上 `do-release-upgrade -c` 提示 `New release 'XX.04.1 LTS'`），
> 且 Cilium、Tetragon、k3s 在那一代内核上已有人跑通（26.04 那次，7.0 内核先在 `k8s-node` / oracle 上跑了几周）。
> 成功判定：每台的 `apply` 配方退出 0（含重启后的 k8s 验收、节点侧核对与 `verify-node` / `verify-oracle-node.sh`）。
> 回滚：VM 回到升级前的冷快照，oracle 换回启动卷备份（§5）。
> ⛔ 不适用于：例行补丁（[os-patching.md](os-patching.md)）· PVE 宿主（Debian，[proxmox-host-upgrade.md](proxmox-host-upgrade.md)）·
> 节点重建（[homelab-rebuild.md](homelab-rebuild.md)、[oracle-k3s-rebuild.md](oracle-k3s-rebuild.md)）。

为什么原地升级而不重建节点：[os-release-upgrade-in-place.md](../decisions/os-release-upgrade-in-place.md)。

## 1. 配方

| 节点 | 配方 | 回滚点 |
|------|------|--------|
| `k8s-worker-106` / `k8s-node` | `just ansible os-release-upgrade <节点> [check\|apply]` | 剧本自己在宿主上打冷快照 `pre-<版本>-<日期>` |
| `oracle-k3s` | `just oracle-ansible os-release-upgrade [check\|apply]` | 启动卷全量备份，先在 Terraform 里声明（§3），剧本查不到就拒绝 |

`check`（默认）只跑预检：当前版本已补齐且不欠重启、`/` 至少 4 GiB（含 apt 缓存）、`/boot` 至少 200 MiB、
升级器确实提供目标版本。预检不过先跑 [os-patching.md](os-patching.md) 的 `os-patch apply`。

`apply` 的流程：worker 先 drain → 冷快照（VM）或核对备份（oracle）→ 升级器在 systemd 单元里跑 →
写 AppArmor 兼容设置 → 重启 → Tailscale 源换到新 codename → 补装 → k8s 验收（bootID 变了且 Ready、
内核是新装的最高版本、Tetragon 策略全部 enabled、全集群 pod 就绪）→ 节点侧核对（版本、无失败 unit、
tailscaled 与 ip rule 守护、开机以来无容器信号被拒、`apt-get update` 无 W:/E:），最后列出升级换掉或搁在一边的
配置文件，留给 §5 收尾时逐个比对。

**可续跑**：中途断了就再跑同一条 `apply`。节点已是目标版本时跳过预检闸门、快照和升级本身，只做后半段
（需要时重启 → 收敛 → 验收 → uncordon）；都做完了再跑只是重新验收。

**收尾配方**（升级跑稳一周、跨过至少一次每日轮转与一次补丁之后；不重启、不 drain，`check` 默认）：
`just ansible os-release-cleanup [check|apply]` 与 `just oracle-ansible os-release-cleanup [check|apply]`，做什么见 §5。
回滚点（VM 快照 / 启动卷备份）不归它。

## 2. 顺序

1. `k8s-worker-106` 先试水：有快照兜底，影响面只是钉在它上面的服务。
2. `oracle-k3s`：先打备份（§3），再升。
3. `k8s-node` 最后。

每台都跑完验收再动下一台。升级器每一代的行为都不一样（§6 全是这次才撞上的），试水那台的验收要看到 dmesg 这一层。

⚠️ 跑剧本的机器别睡：笔记本合盖睡眠会挂起轮询，升级器早已跑完、节点却迟迟不重启（12-13 `k8s-node` 因此多等了一个多小时，
期间在新用户态、旧内核上照常服务）。接电源、别合盖；电池供电下 `caffeinate` 拦不住合盖睡眠。

## 3. oracle 的备份

在 `cloud/oracle/terraform/boot-volume-backups.tf` 的 `boot_volume_backups` 默认值里加一个名字（如 `pre-2604-20261213`），然后：

```bash
just oracle-terraform plan    # 只应有 1 to add
just oracle-terraform apply
```

实例在跑时打的是崩溃一致的备份，45 秒左右可用。Always Free 共 5 份卷备份。

## 4. 停机面

| 节点 | 停什么 | 多久 |
|------|--------|------|
| worker | 钉在它上面的服务（media、external-dns 等）从 drain 到 uncordon 一直 Pending | 整个升级期间，几十分钟 |
| oracle | 升级期间 k3s 照跑；重启时整个 oracle 集群停（ArgoCD 控制面、Loki/Tempo、oracle 应用与隧道） | 重启到全部 pod 就绪约 5–8 分钟 |
| `k8s-node` | homelab 整个停两次：冷快照（关机 → 拍 → 开机）和最后的重启 | 每次几分钟 |

## 5. 回滚与收尾

VM（快照名在执行输出的 `Rollback point` 里）：

```bash
ssh -i ~/.ssh/vgio root@<宿主> 'qm rollback <vmid> <快照名> && qm start <vmid>'
```

回滚丢掉快照之后这台节点盘上的全部写入。oracle：控制台 Block Storage → Boot Volume Backups → 那份备份 →
Restore Boot Volume，再到实例 → Boot volume → Replace boot volume（未实测；公网 IP 与 Tailscale 身份留在实例上）。

跑稳几天后清掉回滚点：lvmthin 快照拖慢写入、占 thin pool，卷备份占 Always Free 名额。

```bash
ssh -i ~/.ssh/vgio root@<宿主> 'qm delsnapshot <vmid> <快照名>'
# oracle：从 boot_volume_backups 里删掉名字，再 just oracle-terraform plan / apply
```

收尾时把上一代的遗留一起清掉。这些只在发行版升级后出现一次，例行补丁不管（例行的清理见 [os-patching.md](os-patching.md) §2）：

- **被换掉的配置**：节点侧核对最后的 `config leftovers to review` 列出的 `.dpkg-old` / `.dpkg-dist` / `.dpkg-bak`，
  逐个和现用文件比对非注释行，确认本地设置没丢再删。oracle 早年手工开的 BBR 就是这样丢的：2024 年那次升级
  换掉了 `sysctl.conf`，留下的 `.dpkg-old` 两年没人看（2026-12-13 起改由 `setup-k3s.yaml` 写进单独的 sysctl 文件）。
- **残留配置包**（`dpkg -l | grep ^rc`）：purge 会跑包的卸载脚本，有的会删数据（`docker.io` 会清空 `/var/lib/docker`）。
  先 `grep -n 'rm -r' /var/lib/dpkg/info/<包>.postrm` 看它删哪里、那里有什么，再 `apt-get purge`。
- **上一代的包**（旧发行版的内核、`libpython3.12*` 这类）：走 `os-release-cleanup`，每台要清什么写在剧本的
  `os_cleanup_per_host` 里（含为什么）；下一次升级照实际盘点重填。剧本先 `apt-get -s purge` 模拟，模拟结果与点名不完全一致
  （多删或少删）就拒绝执行，也拒绝清正在跑的内核，从不 autoremove。
  ☠️ 别按 `apt list '?obsolete'` 批量删：oracle 正在跑的内核来自 24.04 的 backport 线，版本号比 26.04 源里的还高，
  所以也被列成 obsolete。oracle 上的 `libpython3.12t64` 也先留着，正在跑的那个内核的 `linux-tools` 还依赖它（剧本里 oracle 一个包都不清）。
  26.04 上的上一个内核（`k8s-node` 的 7.0.0-44、oracle 的 7.0.0-1016）不算「上一代」：那是 [os-patching.md](os-patching.md) §5 的回滚内核，要留。
- **重复的 logrotate 配置**：升级新装了 `cloud-init-base`，旧 `cloud-init` 里留着字节相同的 `/etc/logrotate.d/` 配置，
  同一份日志被定义两次，`logrotate.service` 从升级后第一次每日轮转起天天失败（日志照常轮转，只是 unit 一直红）。
  `os-release-cleanup` 删掉 `cloud-init-base` 那份（字节一致才删）并实跑一次 unit 验证。
  ☠️ 升级当天的「无失败 unit」核对跑在第一次每日轮转之前，看不到它：收尾那天要再查一次 `systemctl --failed`。
- **不用专门清**：没人用的容器镜像由 kubelet 在磁盘到 85% 时自己回收。要提前腾地方，就逐个 `crictl --timeout 60s rmi`，
  并跳过 pause 镜像（`crictl rmi --prune` 会把它一起删，新 pod 就得等重新拉）。默认 2 秒超时下，删大镜像会报失败，
  但其实已经删掉了。

## 6. 26.04 升级撞上的坑（剧本已处理）

| 现象 | 处理在哪 |
|------|---------|
| 升级途中 sshd 停了几分钟、`/usr/bin/sudo` 有一段不存在（sudo 换 sudo-rs 的空档）。用 Ansible async 轮询会卡死，升级早已成功它还在等 | 升级器改在 systemd transient unit 里跑，控制机用不带 sudo 的 SSH 读单元状态（`k8s/ansible/tasks/os-release-upgrade-run.yaml`） |
| Ansible 开头探测到的解释器路径 `/usr/bin/python3.12` 被升级器换成 3.14，升级之后第一个模块就失败 | 两个升级剧本钉 `ansible_python_interpreter: /usr/bin/python3` |
| 升级器把单行 `.list` 迁成 deb822：tailscale 源在 worker 上被改名 `.disabled`，在 oracle 上被迁成没有 Signed-By 的 `.sources`、与重写的 `.list` 重复 | tailscale role 的 `tasks/apt.yaml`：按节点 codename 重写，删掉升级器留下的各种副本 |
| ☠️ apparmor 包把 `kernel.apparmor_restrict_unprivileged_unconfined` 设成 1：容器 profile 被叠加，连进程给自己发信号都被拒，jellyfin 启动时 SIGSEGV。「全部 pod 就绪」照样绿，看 dmesg 才发现 | `k8s/ansible/tasks/apparmor-container-compat.yaml`（设回 0，重启前写入；三个 setup-k3s 剧本也带上）；节点侧核对查开机以来的信号拒绝 |
| oracle 上 fail2ban 1.1 把找不到日志的 jail（早年主机 nginx 的残留）当配置错误整个拒启，sshd jail 跟着没了 | `cloud/oracle/ansible/playbooks/setup-k3s.yaml` 的 `host-hygiene` 段 |

验收顺带查出的 oracle 旧问题（与升级无关，同在 `host-hygiene` 段）：`systemd-networkd-wait-online` 等一块
改名前的网卡、每次开机白等 120 秒（开机从两分多钟降到 28 秒）；一个从没跑起来过的 x86-64 `v2ray` 单元（只停用）。

不用处理的：sudo-rs 解析不了 oracle-cloud-agent 自带 sudoers 里的两条通配规则，每次 sudo 打几行警告，
但同一用户另有不限参数的 `systemctl` 授权，功能不受影响；26.04 给主机 `who` 命令的 AppArmor profile 不让读
`/etc/passwd`，是发行版打包问题，与集群无关。

## 7. 执行记录：2026-12-13，24.04 → 26.04.1（+08）

| 时间 | 事件 |
|------|------|
| 15:09 | worker 冷快照，15:15 升级器启动，15:34 完成；剧本卡在 async 轮询（§6 第一条），16:18 人工停掉 |
| 16:22 | worker 续跑：重启进 7.0.0-48。jellyfin 启动 SIGSEGV 两次，dmesg 61 条 AppArmor DENIED |
| 16:32 | 写 AppArmor 兼容设置后再重启 worker；16:37 验收通过，信号拒绝 0 |
| 16:35 | oracle 启动卷备份（45 秒）；16:40 升级器启动，约 16:55 完成，剧本因解释器路径失败（§6 第二条） |
| 16:59 | oracle 续跑重启；17:07 k8s 验收过、节点侧查出 3 个失败 unit；修完 17:13 再重启验证，17:20 `verify-oracle-node.sh` 37/37 |
| 17:24 | `k8s-node` 冷快照；17:26 升级器启动，17:41 完成。控制机 17:35 合盖睡眠，轮询被挂起，18:53 才重启 |
| 18:57 | `k8s-node` 验收通过、`verify-node` 8/8。三台都是 26.04.1：全部 pod 就绪、ArgoCD 全 Synced/Healthy、ClusterMesh 双向就绪、Vault 已解封、公网入口正常 |
| 20:30 | 先做不影响回滚的那部分收尾（§5）：三台节点与两台宿主的残留配置包、apt 缓存，oracle 与 `k8s-node` 上没人用的镜像，两台宿主的 6.14 内核，比对后删掉被换掉的配置。上一代的包留到删回滚点时一起清 |

12-14 起三台的 `logrotate.service` 每天失败（§5 最后一条），一周后收尾时才看到。**12-20 收尾**（升级后第 7 天，三台一直稳定），按顺序：

1. 盘点：worker 还有 6.8 内核系 6 个包与 `libpython3.12*` 3 个；`k8s-node` 只有 26.04 上的上一个内核（要留）；oracle 的 `libpython3.12t64` 被 `linux-tools` 依赖（要留）。
2. 新写 `os-release-cleanup`，三台上先 `check`；用「清正在跑的内核」「点名不全」两个反例确认它拒绝执行；再 `apply`：worker 清掉 9 个包，三台各删一份重复的 logrotate 配置，`logrotate.service` 实跑成功，failed unit 归零，运行内核不变。
3. 删两台 VM 的冷快照 `pre-2604-20261213`（`qm delsnapshot`），宿主 thin pool 占用回落；两个集群的节点仍 Ready，`/readyz` ok。
4. oracle 启动卷备份 `pre-2604-20261213`：从 `boot_volume_backups` 删名字，`just oracle-terraform plan` 再 `apply`（做的时候 Vault token 已过期，等用户 `just vault login` 后做）。
