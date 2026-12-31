# 系统例行补丁（六台 Linux）

> Last updated: 2027-01-01
> Status: SOP：2026-12-13 首次按本文执行（见 §6）。流程全在剧本里，本文只讲顺序、停机面和剧本管不到的事。
> 触发条件：`apt list --upgradable` 有积压（尤其宿主，它们没有任何自动升级）；或节点欠重启
> （`/var/run/reboot-required` 在，运行的内核比已装的旧）。
> 成功判定：下面四条 `apply` 配方全部退出 0（含重启后的验收与 `verify-node` / `verify-oracle-node.sh`）；
> 之后再跑一遍 `check`，每台都没有待装包、没有 `reboot owed`。
> 回滚：内核见 §5；软件包没有干净的整体降级路径，剧本也因此从不 `autoremove`，旧内核只按 §5 的保留规则删。
> ⛔ 不适用于：换 PVE 内核系列 / ZFS 大版本（会被闸门拦下，走 [proxmox-host-upgrade.md](proxmox-host-upgrade.md) §4）·
> Ubuntu 换发行版（[os-release-upgrade.md](os-release-upgrade.md)）· k3s 版本（[k3s-cluster-upgrade.md](k3s-cluster-upgrade.md)）。

## 1. 为什么要手动跑

| 机器 | 平时怎么升 | 要靠本文补的 |
|------|-----------|-------------|
| `pve` / `storage-106`（Debian 13 + PVE） | 只有本文这条路 | 全部：Debian 更新、PVE 小版本、同系列新内核 |
| `k8s-node` / `k8s-worker-106` / `oracle-k3s`（Ubuntu 26.04） | unattended-upgrades，**只装 `-security`** | `-updates`（systemd、apparmor、netplan…）、第三方源（tailscale），以及重启换上已装好的新内核 |
| `vps-1`（Ubuntu 26.04，公网 VPS，oracle-k3s 的 edge agent：无业务 pod、重启无需 drain） | `just vps-ansible auto-upgrades` 装 unattended-upgrades（**只装 `-security`**，不自动重启） | 同上一行：`-updates`、第三方源与重启 |

装好的新内核要重启才生效，没有任何自动机制替你重启。

## 2. 剧本与配方

四条配方都从仓库根目录跑，默认 `check`（只预检，不改机器），`apply` 才动手：

| 配方 | 剧本 | 管哪几台 |
|------|------|---------|
| `just ansible os-patch [check\|apply\|apply-no-reboot]` | `k8s/ansible/playbooks/os-patch.yaml` | `k8s-worker-106` 先，`k8s-node` 后 |
| `just proxmox-ansible install-updates [check\|apply\|apply-no-reboot]` | `proxmox/ansible/playbooks/install-updates.yaml` | `pve` 先，`storage-106` 后 |
| `just oracle-ansible os-patch [check\|apply\|apply-no-reboot]` | `cloud/oracle/ansible/playbooks/os-patch.yaml` | `oracle-k3s` |
| `just vps-ansible os-patch [check\|apply\|apply-no-reboot]` | `cloud/vps-1/ansible/playbooks/os-patch.yaml` | `vps-1`（与上面同构但没有 k8s 部分，不复用共享任务；重启后跑 `just vps-ansible verify`） |

闸门、停客户机的顺序、重启后验收哪几项，写在各剧本的文件头里（唯一真相源），这里不重复。homelab 与 oracle 的节点剧本共用
`k8s/ansible/tasks/os-patch.yaml`，前三条剧本重启后的 k8s 验收共用 `k8s/ansible/tasks/node-postboot-checks.yaml`。

例行清理也在剧本里，不另设定时任务：装完清 apt 下载缓存；宿主的旧内核在装之前按 §5 的保留规则删。
其余几类本来就有上限或有人管：没人用的镜像由 kubelet 在磁盘到 85% 时回收，journal 和 snap 旧版本自带上限，
六台的根分区都有磁盘告警兜底。残留配置包（`dpkg -l | grep ^rc`）刻意不自动 purge：卸载脚本有的会删数据，
要人看过再清（[os-release-upgrade.md](os-release-upgrade.md) §5）。

⚠️ `just` 的参数是**位置参数**：`just ansible os-patch apply=true` 收到的是字符串 `apply=true`。配方会拒绝不认识的
mode；直接跑 `ansible-playbook -e os_patch_apply=…` 时，值不是布尔就当 false，只跑预检。

## 3. 顺序

先挑时间：每天 02:00–03:30（Asia/Shanghai）是 restic 夜备，周日 03:30 / 05:00 还有两台宿主的 vzdump。
剧本只拦**正在跑**的备份，拦不住「重启到一半备份开始了」。

```bash
# 0) 四条预检，看清每台要装什么、欠不欠重启
just ansible os-patch
just proxmox-ansible install-updates
just oracle-ansible os-patch
just vps-ansible os-patch

# 1) homelab 两台 VM 只装不重启：下一步宿主重启会把它们一起带起来，省一次控制面停机
just ansible os-patch apply-no-reboot

# 2) 两台宿主：装 → 停客户机 → 重启 → 验收（pve 先、106 后，中间等前一台完全恢复）
just proxmox-ansible install-updates apply

# 3) oracle：装 → 重启 → 验收 → verify-oracle-node.sh
just oracle-ansible os-patch apply

# 4) vps-1：装 → 需要时重启 → `just vps-ansible verify` 同款验收
just vps-ansible os-patch apply
```

宿主这次**不需要**重启时（预检里没有新的 `proxmox-kernel-*`），第 1 步改成 `just ansible os-patch apply`，
由节点剧本自己 drain、重启、验收。

## 4. 停机面

| 步骤 | 停什么 | 多久（实测见 §6） |
|------|-------|------|
| 重启 `pve` | homelab 控制面：Vault、Prometheus/Grafana/Alertmanager、`cloudflared` 公网入口全断 | 宿主 + VM 起来再到 pod 全绿 |
| 重启 `storage-106` | worker 上钉死 nodeSelector 的服务（jellyfin 等）、媒体只读 NFS、三个夜备的目标、`pve` 的 `backups` 存储 | 从 drain 到 uncordon |
| 重启 `oracle-k3s` | oracle 整个集群：ArgoCD 控制面、ZITADEL 登录、LiteLLM 网关、Loki/Tempo、oracle 上的应用与隧道，外加 DGX 的备用出口 | 节点起来到 pod 全绿 |
| 重启 `vps-1` | DGX 的主用出口 `vps1-us`（要紧就先切到备用：[egress-proxy.md](../reference/egress-proxy.md) §3） | 一两分钟 |

预期内、不用去修的：

- `pve` 重启窗口里，oracle 上读 Vault 的 ExternalSecret 会短暂失败，ArgoCD 把对应 App 标成 `Degraded`，
  Vault 回来后自己恢复（[proxmox-host-upgrade.md](proxmox-host-upgrade.md) §4.5）。
- 宿主重启会把客户机的 `qm pending` 一起落地。剧本会先打印它；有 `discard=on` 时，VM 起来后用
  `qm guest exec <vmid> -- fstrim -av` 补一次 trim。

## 5. 回滚：回到旧内核

上一个内核一直在：

- Ubuntu 节点：更旧的由 unattended-upgrades 自动删，正在跑的和最新两个受 apt 保护。
- 宿主：`install-updates` 在装新包之前删掉 Proxmox 保留名单之外的内核。名单就是 `proxmox-boot-tool kernel list`
  列出的那些：正在跑的、最新两个、上一个系列的最新一个、钉住的。删之前有两道检查，名单读不出来或删完剩不到两个都会停下。

- **宿主**：[proxmox-host-upgrade.md](proxmox-host-upgrade.md) §6（`grub-reboot` 一次性引导旧内核）。
- **Ubuntu 节点**（VM 用 `qm terminal <vmid>` 进串口控制台；oracle 用 OCI 控制台）：

  ```bash
  # 节点上（root）：先看菜单项标题，再一次性引导旧内核
  grep -E "^\s*menuentry '" /boot/grub/grub.cfg | sed -n '1,8p'
  grub-reboot "Advanced options for Ubuntu>Ubuntu, with Linux <旧版本>-generic"
  reboot
  ```

  换内核后 eBPF 组件出问题（Tetragon 策略没全 enabled、agent 被 OOM），按
  [tetragon-runtime-detection.md](../reference/tetragon-runtime-detection.md) 的「已知坑」排查，别急着回滚。

## 6. 执行记录

| 日期 | 范围 | 结果 |
|------|------|------|
| 2026-12-13 | 五台全量（当时还没有 `vps-1`） | 两台宿主 PVE 9.2.11 → 9.3.1、内核 7.0.14-14 → 7.0.14-33（ZFS 2.4.4 不变），三台节点同批补齐。停机：控制面 VM 关机到 k3s 起来不到 2 分钟，worker 关机到 uncordon 约 3 分钟。踩到一个剧本 bug：控制面节点重启后 Ready 是重启前遗留的，oracle 的内核核对读到旧值误判失败（节点实际已换上新内核），已改为先等 `bootID` 变化，剩余验收补跑通过 |
| 2026-12-31 ～ 2027-01-01 | 六台全量，逐台重启、一台验完再下一台（pve → 106 → oracle → `vps-1`） | 宿主内核 7.0.14-37-pve，两台 VM 7.0.0-56，oracle 7.0.0-1020 → 7.0.0-1021，`vps-1` 7.0.0-48 → 7.0.0-56，系列都没变。踩到四处：① k8s-node 装着 `-edge` 内核元包，自动升级会把它抬到别的系列，剧本加了「先模拟清掉 edge 轨道」和内核系列闸门；② oracle 开机时锁库在 startup VACUUM 之后，库长大的部分没锁上，锁库计时器加了开机 30 分钟重锁，`just oracle verify-node` 开机 40 分钟内只报 warn；③ `vps-1` 验收报 `networking.service` 失败：12-27 服务商侧关机再开机把镜像的 `/etc/network/interfaces` 写回、eth1 又回来了，重跑 `just vps-ansible host-hygiene` 修好；验收另补上出口代理（sing-box 是 Restart=always，崩溃循环进不了 failed），从关机到代理重新监听不到半分钟；④ 重启潮之后 Lynis 的「有未装安全更新」要等它下一次跑完才回分，`HostHardeningRegressed` 会一直响，手动跑一次即可；`TetragonAppSpawnedShell` 也被容器入口的 shebang 跳转触发过（apps-pg、calibre-web），已精确放行，见 [tetragon-runtime-detection.md](../reference/tetragon-runtime-detection.md) |
