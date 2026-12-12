# pve 的 USB 上行网卡卡在 USB 协议错误，不掉线也不重新枚举，宿主开着却离网 14 分钟

> 日期: 2026-12-12 23:28–23:47（+08）
> 影响: homelab 控制面所在的 `pve` 整机离网约 14 分钟（23:28:55 → 23:43 人工重启），公网服务先 502 后 530；
>       Alertmanager 与它同一条上行，期间只有 oracle 的 Uptime Kuma 发出了 Telegram 告警（站点 530 + 死人开关断心跳）。
>       控制面一直在跑、只是连不上 worker，5 分钟后把 worker 上的 pod 标为驱逐，恢复时这些服务多重启了一次。
> 根因: 唯一上行 USB 网卡（RTL8153B，r8152）从 23:28:55 起持续 `Tx status -71`（`-EPROTO`，USB 链路层协议错误），
>       包发不出去；网卡没断开、没重新枚举、载波也没掉，12-07 加的「网卡出现即挂回网桥」单元不会触发，宿主又没有带外通道。
> 结果: `pve-network.yaml` 加看门狗：网关连续约 2 分钟不通且内核在报 r8152 错误时做 USB 复位；新告警
>       `PveUplinkWatchdogReset`。重启后冒出的 vault-0 入口链误报在 `TetragonAppSpawnedShell` 里精确放行。

## 经过

| 时间（+08） | 事件 |
|---|---|
| 23:28:49 | k8s-node 发往 Loki 的最后一条日志。之前一切正常（Vault、Garage、multica 都在处理请求），没有报错、没有 OOM |
| 23:28:55 | 内核第一条 `r8152 2-1:1.0 enx00e04c6803c7: Tx status -71`。之前 30 秒 pve 上没有任何别的内核或服务日志：没有 USB 复位、没有断开、没有温度事件 |
| 23:29:11 | worker-106 上的客户端报 `http2: client connection lost`，随后 `dial tcp 10.10.10.10:6443: connect: no route to host` |
| 23:29:58 | oracle Uptime Kuma：homelab 8 个站点先 502、十几秒内全部 530；23:30:47 Alertmanager Watchdog 推送断 → Telegram |
| ~23:35 | 控制面连不上 worker 超过 5 分钟，把 worker 上的 pod 标为驱逐并建了替身。替身一直起不来；恢复后旧 pod 才被删，替身在 worker 上启动（media、opencost、cf-analytics-exporter 等因此多重启一次） |
| ~23:40 | 排查：Tailscale 上 `pve`、`k8s-node` 同时离线；从同一 LAN 的 106 ping `.4` 不通、ARP `FAILED`；路由器、106、oracle 都正常，排除全屋断电断网 |
| 23:43:02 | 人工重启 pve |
| 23:44:19 | 开机，网卡开机即在、正常进 `vmbr0` |
| 23:46:59 | 两节点 Ready、pod 全部 Running、Vault 自动解封 |
| ~23:47 | 公网站点、Watchdog 心跳恢复；ClusterMesh 两侧 `1/1 remote clusters ready` |

上一次启动里这条错误一共记了 1680 行（另有大量被 `net_ratelimit` 折叠），12-07 那次开机之后五天里一条都没有。

## 为什么不会自己好

- r8152 驱动对 `-EPROTO` 只是重试，不复位设备；设备没断开，就不会有重新枚举，`pve-uplink-attach@` 挂在
  「网卡出现」上，看不到这种「网卡还在、发不出包」的状态。
- pve 没有第二条通路：板载 Wi-Fi 不用，也没有 IPMI 之类的带外管理，远程什么都做不了。
- 宿主本身活着：重启后 `journalctl -b -1 -k` 一眼就能看到这 14 分钟的错误。持久化 journal 是这次唯一的证据来源。

`-EPROTO` 是 xHCI 与网卡之间的 USB 链路层错误（CRC、位填充、握手超时这一类），软件层面分不出是线、口、网卡本身、
供电还是干扰。可能有关但没验证的：内核参数里的 `pcie_aspm.policy=powersupersave` 也作用在 xHCI 控制器上（它是 PCIe 设备）；
网卡插在 APU 自带控制器的 USB 3 口（5000M）上。

## 修复

`proxmox/ansible/playbooks/pve-network.yaml` 第 3 节，`cd proxmox/ansible && just pve-network`：

- `pve-uplink-watchdog@<网卡>.timer` 每 30s 跑一次。动手要两条同时成立：网关（从 `/etc/network/interfaces` 读）
  连续 4 次 ping 不通，且最近 5 分钟内核在报这块网卡的 r8152 错误。只有网关不通（路由器重启、网线拔了）不动网卡。
- 动作：先 `usbreset`（端口复位、重新训练链路），20s 后仍不通再 deauthorize/authorize（逻辑拔插、重新枚举，
  由 `pve-uplink-attach@` 挂回网桥）。两次动作至少隔 10 分钟。不重启宿主（用户的选择）。
- 每轮写 node_exporter textfile（`pve_uplink_watchdog_*`）。`PveUplinkWatchdogReset` 按「最近一小时内复位过」判断，
  不用 `increase(resets_total)`：计数器在 `/run` 里开机归零，Prometheus 错过 0→1 那一跳时 increase 是 0。
- 单元设 `LogLevelMax=notice`：平安无事的轮次（每天 2880 次）不写日志，只有事件（notice / warning）进 journal。

## 验证

- 判断逻辑：在 pve 上用 `DRY_RUN=1` 和临时状态目录跑了 6 种情况。网关通、网关不通但内核没报错（不动手）、
  网关不通且内核有错误（用上一次启动 23:28–23:31 的日志当证据，正确解析出 `usbreset 002/002 (2-1)`）、
  10 分钟冷却、恢复后清零，结果全部符合预期。
- 部署后：timer 每 30s 一轮，journal 里没有每轮的启停记录，指标经 node_exporter 导出、`node_textfile_scrape_error 0`。
- ⚠️ **复位动作本身还没在真网卡上跑过**：`usbreset` 和 deauthorize 都会断网几秒，跟 12-07 那次的热插拔测试一样，
  要人在 pve 旁边跑。日志写到 `/root/uplink-watchdog-test.log`，看到 `recovered` 就说明通过：

  ```bash
  # pve 上，root。断网期间 SSH 可能掉线，所以用 systemd-run 放到后台
  systemd-run --unit=uplink-watchdog-test --collect sh -c '
    IF=enx00e04c6803c7; L=/root/uplink-watchdog-test.log
    U=$(readlink -f /sys/class/net/$IF/device/..)
    usbreset "$(printf "%03d/%03d" "$(cat $U/busnum)" "$(cat $U/devnum)")" > $L 2>&1
    for i in $(seq 1 30); do ping -c1 -W1 192.168.50.1 >/dev/null 2>&1 && { echo "recovered after usbreset in ${i}s, bridge=$(basename "$(readlink /sys/class/net/$IF/master)")" >> $L; exit 0; }; done
    echo "FALLBACK: usbreset did not recover, re-enumerating" >> $L
    D=$(basename $U); echo 0 > /sys/bus/usb/devices/$D/authorized; sleep 2; echo 1 > /sys/bus/usb/devices/$D/authorized
    for i in $(seq 1 40); do ping -c1 -W1 192.168.50.1 >/dev/null 2>&1 && { echo "recovered after re-enumeration in ${i}s" >> $L; exit 0; }; sleep 1; done
    echo "NOT recovered: replug the adapter" >> $L'
  ```

## 顺带

- 恢复后 Alertmanager 补发了两类启动瞬态：vault-0 的 `TetragonAppSpawnedShell`（HashiCorp 镜像入口脚本的 shebang 是
  `#!/usr/bin/dumb-init /bin/sh`，Tetragon 把 dumb-init 记成脚本本身，它再拉起 `/bin/sh`；12-07 重启也有同样一条），
  已按「父进程、父参数、子进程参数三者同时匹配」放行，7 天回放只少了这两条；`CiliumPolicyAuditVerdicts`
  的 `reserved:init`（pod 刚起、身份还没解析时的临时身份），10 分钟窗口过后自愈，没动规则。
- 14 条 Trivy CVE 告警掉线前就在报，与本次无关。

## 教训

- **「宿主开着却离网」已经有两种形态**：网卡晚到（12-07，开机时）和网卡卡死不重新枚举（12-12，运行中）。
  前者靠设备事件，后者只能靠主动探测（ping 网关）发现，两套机制缺一不可。
- **判断「主机挂了」还是「网卡挂了」要等它回来再看**：远程能拿到的证据（Tailscale 离线、ARP 失败、日志戛然而止）
  对两者一模一样。重启后第一件事是 `journalctl -b -1 -k`，在那之前别下结论。
- 唯一的硬件级根治是换掉这块 USB 网卡或者换个口，看门狗只是把 14 分钟的人工恢复缩短到 2–3 分钟。
  `PveUplinkWatchdogReset` 一周内反复响，就该动硬件了。
