# pve 换硅脂后开机，USB 上行网卡晚到，宿主开着却 20 分钟不在网上

> 日期: 2026-12-07 19:32–19:53（+08）
> 影响: homelab 控制面所在的 `pve` 计划内停机换硅脂（19:07 关机）后，19:32 那次开机网络没起来，
>       直到 19:53 再次重启才恢复。期间 homelab 的公网服务全部是 Cloudflare 530；Vault 不可用，oracle 上
>       读 Vault 的 ExternalSecret 失败、对应 App 标 Degraded（Vault 回来后自愈，见
>       [proxmox-host-upgrade.md §4.5](../runbooks/proxmox-host-upgrade.md#45-重启并验证)）；Prometheus/Alertmanager 也在 homelab，
>       集群侧告警全哑。
> 根因: ifupdown2 只在 `networking.service` 运行那一刻配 `bridge-ports`。上行是 USB 网卡（RTL8153），那次开机它
>       晚了约 90 秒才枚举，`vmbr0` 没有挂上它；之后网卡出现，没有任何东西把它挂回网桥。
> 结果: `proxmox/ansible/playbooks/pve-network.yaml`（`just pve-network`）加了网卡出现即挂回网桥的单元，
>       顺带把 `/etc/hosts` 里残留的 `.3` 改成真实地址。

## 经过

| 时间（+08） | 事件 |
|---|---|
| 19:07:08 | 关机换硅脂（计划内） |
| 19:32:16 | 开机 |
| 19:32:21 | `networking.service`：`error: vmbr0: bridge port enx00e04c6803c7 does not exist`，网桥起来了、没有上行口；`post-up` 照常加了 `10.10.10.1` 和 NAT，k8s-node VM 也起来了，只是整机出不去 |
| 19:33:46 | 内核才枚举出这块 USB 网卡（`usb 2-1`，r8152）。日志分不出是插晚了还是枚举慢。网卡没被拉起、也没进网桥 |
| ~19:45 | 排查：Tailscale 上 pve / k8s-node 离线；106 与 pve 同一 L2，ARP 不应答；路由器设备表没有 pve，pve 那个 LAN 口（第 5 口）39 秒内收包增量为 0 |
| ~19:52 | 控制台欢迎语显示 `https://192.168.50.3:8006/`，被怀疑成「IP 变了」。实为下文的 `/etc/hosts` 残留 |
| 19:52:53 | 重启 |
| 19:53:52 | 开机，这次网卡开机即在，正常挂进 `vmbr0`；约 2 分钟后两节点 Ready、Vault 自动解封 |

## 为什么不会自己好

- `/etc/network/interfaces` 里网卡是 `auto enx… / inet manual`，`vmbr0` 的 `bridge-ports` 指向它。这两条都只在
  `networking.service` 启动时处理一次，ifupdown2 不监听热插拔。
- 运行中网卡掉线再枚举（USB 抖动、r8152 复位）是同一结果：网卡回来了，但不在网桥里，要重启才恢复。
  这块网卡是全宿主唯一的上行（另见 `power-tune-pve1.yaml` 里为它关掉的 USB autosuspend）。

## 修复

`pve-network.yaml` 装一个模板单元 `pve-uplink-attach@<网卡>.service`：`WantedBy=` + `BindsTo=` 该网卡的
systemd device 单元，网卡每出现一次就跑一次，只做 `ip link set master <网桥> up`。网桥从
`/etc/network/interfaces` 现读，开机时排在 `networking.service` 之后（网卡已在网桥里就什么也不做）。

☠️ 不用 `ifup` / `ifreload -a`：`vmbr0` 的第二地址 `10.10.10.1` 和 `MASQUERADE` 规则都是 `post-up` 钩子加的，
重跑会重复追加 iptables 规则。

## 验证

- 触发：在 pve 上用 dummy 网卡给同一模板单元起实例。网卡出现时实例启动，删掉后停止，再出现又启动一次。
- 挂接：用脚本副本加临时 interfaces 文件，把 dummy 网卡挂上测试网桥，`master` 正确；再跑一遍是空操作。
- ⚠️ **还没用真网卡做过**：在真网卡上解绑再重绑 r8152 驱动，auto mode 分类器判为破坏性操作，拦了下来。
  这一步要人在 pve 旁边自己跑（会断网 5–10 秒，脚本自带兜底）：

  ```bash
  # pve 上，root。断网期间 SSH 可能掉线，结果看 /root/uplink-hotplug-test.log
  systemd-run --unit=uplink-hotplug-test --collect sh -c '
    IF=enx00e04c6803c7; L=/root/uplink-hotplug-test.log
    m() { basename "$(readlink /sys/class/net/$IF/master 2>/dev/null)" 2>/dev/null; }
    echo 2-1:1.0 > /sys/bus/usb/drivers/r8152/unbind; sleep 3
    echo 2-1:1.0 > /sys/bus/usb/drivers/r8152/bind
    ok=0; for i in $(seq 1 30); do [ "$(m)" = vmbr0 ] && { ok=1; echo "auto-attached after ${i}s" > $L; break; }; sleep 1; done
    [ $ok = 1 ] || { echo "FALLBACK manual attach" > $L; ip link set $IF master vmbr0; ip link set $IF up; }
    journalctl -u pve-uplink-attach@$IF --since -2min --no-pager >> $L'
  ```

  日志第一行是 `auto-attached after Ns` 就说明通过。

## 顺带：`/etc/hosts` 里的 `.3`

pve 早年走 Wi-Fi、静态 `192.168.50.3`，改走 USB 网卡加 `vmbr0`（`.4`）后，`/etc/hosts` 没跟着改，`hostname -i`
一直解析到 `.3`。`pvebanner` 按它生成控制台欢迎语，这次差点被当成「换了 IP」去改仓库。单节点、没建集群，
`/etc/pve/.members` 里没有 ip 字段，所以改它不用重启 `pve-cluster`。现在由同一个 playbook 管。

## 教训

- **配置落盘不等于热插拔可用**：`auto` 和 `bridge-ports` 读起来像「网卡在就挂」，实际只在开机那一刻生效一次。
- **控制台欢迎语不是网卡地址**：判断 IP 有没有变，看 `ip -br addr` 或路由器设备表，别看 `/etc/issue`。
