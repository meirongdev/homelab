# oracle 的 firewalld 停了 10 天：开机依赖环，systemd 每次开机随机删掉环上一个服务

> 日期: 2026-11-24 22:28（+08）那次开机起停止；2026-12-04 发现，10:13:43Z 恢复运行
> 影响: oracle 节点的主机防火墙缺位约 10 天，集群功能不受影响。对公网的暴露面没有扩大：OCI Security List
>       （Terraform 管，12-04 plan 无漂移）对公网只放 22/tcp、41641/udp、ICMP。`just oracle verify-node`
>       在此期间一直是绿的。
> 根因: 在 Ubuntu 上，firewalld 与 cloud-init 的网络阶段必然构成开机依赖环。systemd 每次开机删掉环上的一个
>       start job 来打破它，删哪一个每次开机都可能不同；11-24 那次删的是 firewalld。
> 相关: [security.md 第 6 条](../reference/security.md) ·
>       [records/2026-10-01（direct 规则冲掉 Cilium iptables）](2026-10-01-oracle-firewalld-flushes-cilium-iptables.md) ·
>       `cloud/oracle/ansible/playbooks/setup-k3s.yaml` 的 `firewalld-boot` 任务

## 经过

| 时间 | 事件 |
|---|---|
| 2026-08 起 | cloud-init 的 local 阶段每次开机都报错退出（`FileNotFoundError: /run/net-enp0s3.conf`）。网络阶段只在 08-16、08-22、11-24 三次开机里跑过，其余几次开机，它的 start job 都被 systemd 删掉了 |
| 2026-09-01 | 上一次开机。这次删的是 cloud-init，firewalld 正常运行到 11-24 |
| 2026-11-24 22:28（+08） | 重启。systemd 报 `Found ordering cycle on firewalld.service/start`，删掉了 firewalld 的 start job。cloud-init 的网络阶段这次跑了：等 `systemd-networkd-wait-online` 120 秒超时之后才开始，然后照样报错退出 |
| 11-24 至 12-04 | firewalld 一直是 `inactive`，nftables 里没有 `inet firewalld` 表 |
| 2026-12-04 | 评估「现在重新 apply 会不会出问题」时发现，登记为 ROADMAP #27 |
| 2026-12-04 10:13Z | 停用 cloud-init 并启动 firewalld。启动前挂了一个 10 分钟后自动 stop 的保险，验证通过后撤掉 |

## 环是怎么构成的

- `firewalld.service` 写着 `Before=network-pre.target`，即防火墙要先于网络起来。但它是 `Type=dbus`，又写了
  `After=dbus.service polkit.service`，加上默认依赖（隐含 `After=basic.target sysinit.target`），只能排在
  basic.target 之后。
- Ubuntu 打包的 `cloud-init.service`（网络阶段）写着 `After=systemd-networkd-wait-online.service`、`Before=sysinit.target`。
  也就是说，在 sysinit.target 之前就要等网络就绪。
- `systemd-networkd` 排在 `network-pre.target` 之后。

于是形成环：firewalld → sysinit.target → cloud-init.service → networkd-wait-online → networkd →
network-pre.target → firewalld。11-24 日志里报的那条路径经过 polkit（ModemManager 用 `Requires=` 把 polkit 拉进了开机事务），
但去掉 polkit 环依然存在，因为默认依赖本身就把 firewalld 排在 sysinit.target 之后。

systemd 发现环之后，会删掉环上一个非必需的 job，删哪个取决于遍历从哪里开始。cloud-init.log 里网络阶段只出现了
三次，说明多数开机删的是 cloud-init。这正是这个环藏了几个月的原因：被删的一方是本来就在报错的 cloud-init，
看上去和平时没区别。

## 为什么停了 10 天没人发现

- `verify-node` 的 direct 规则检查写的是 `firewall-cmd … 2>/dev/null | grep -c .`。firewalld 不在时命令只往
  stderr 报错，计数为 0，于是报「firewalld 无 direct 配置」✅。这是全检查里唯一碰 firewalld 的一条。
- `check-node-drift`（`setup-k3s.yaml --check`）只管规则、不管服务状态。规则都在 permanent 配置里，离线也查得到，
  所以无漂移。
- 没有任何告警盯着主机防火墙在不在运行。

## 最初的判断错在哪

刚发现时，ROADMAP #27 写的是「11-10 那次开机还正常，是期间的包更新引入的」，这是错的。依据是
`journalctl --list-boots` 里上一次开机的 FIRST ENTRY 为 11-10，在那段日志里也搜不到 cycle 报错。
实际上那次开机发生在 09-01，开机早期的日志已经被 journald 按容量清掉了：FIRST ENTRY 是「还留着的最早一条」，
不一定是开机时间。cloud-init.log 里每次开机都有的 `running 'init-local'` 才给出了真实的开机时间。

## 修复

- **停用 cloud-init**：建 `/etc/cloud/cloud-init.disabled`。ds-identify 在读缓存之前就检查这个文件，
  下次开机 generator 就不会再把 cloud-init.target 挂进 multi-user.target。选这一边，是因为本机首启早已完成，
  cloud-init 之后每次开机都只会报错退出，停掉没有功能损失。从 firewalld 这边解则要整份覆盖它的 vendor unit
  （drop-in 删不掉 `Before=` / `After=`），还得让防火墙排到联网之后。新建实例不受影响：playbook 在首启之后才跑。
- **固化进 playbook**：`setup-k3s.yaml` 的 `firewalld-boot` 任务建这个文件，并要求 firewalld `enabled` + `started`。
  它再停掉的话，`check-node-drift` 会报 changed。
- **`verify-node` 加两条检查**：firewalld 在运行、cloud-init 已停用。firewalld 不在时，direct 计数改为数 `direct.xml`。
- **启动时的保险**：先用 `systemd-run --on-active=10min … systemctl stop firewalld.service` 挂一个自动停止，
  验证完再 `systemctl stop firewalld-deadman.timer`。现在没有 direct 配置，start / stop 都不会碰 Cilium 的 iptables。

## 验证

- **复现**：在节点上写一个 `Wants=multi-user.target cloud-init.target` 的探针 target，`systemd-analyze verify`
  报 `Found ordering cycle on cloud-init.service/start`，这次删的是 cloud-init，可见删哪个确实因次而异。
  直接 verify `default.target` 复现不出来：verify 不认 generator 挂上的 `.wants` 链接。
- **修复后**：在隔离的 run 目录里跑 ds-identify，返回 2（`disabled by marker file`）；它在 `/run` 里的缓存要到
  下次开机才失效，所以当场 `daemon-reload` 看不出变化。去掉 cloud-init 之后的开机事务（graphical + multi-user
  + firewalld）`systemd-analyze verify` 无环。
- **启动前后对照**：Cilium 的 iptables 规则 44 条不变；fail2ban 的 nft 表还在；Tailscale 7 个 peer 在线；
  ArgoCD 42 个 App Synced/Healthy，启动后有 23 个完成了 reconcile（两个目标集群都有）；ESO 20/20 Ready；
  启动后那一轮 Cilium cluster health 两侧都是 3/3；三个经 oracle 隧道的公网入口返回 200；homelab Prometheus
  没有 down 的 target；`verify-node` 29 项全过。
- ⚠️ **还没跨过真正的边界**：这是开机顺序的修复，最终验收是下一次重启之后 `verify-node` 全绿，并且
  `journalctl -b | grep -i 'ordering cycle'` 为空。

## 教训

- 开机依赖环不会让开机失败，只会让某个服务「这次没起来」，而且每次开机丢的可能不是同一个。只要
  `journalctl -b` 里出现 `ordering cycle`，就是有一个 job 被删了，这一次没出事不代表下一次不出事。
- 断言「X 不存在」的检查（这里是 direct 规则数 = 0），要先断言能观测到 X 的那个东西在运行，
  否则命令一报错，「不存在」就自动成立了。
- 判断「上一次开机是正常的」之前，先确认那段日志真的从开机开始。
