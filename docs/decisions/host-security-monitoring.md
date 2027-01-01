# 宿主层安全监控：补丁状态 + auditd + Lynis + Trivy rootfs，不上 Wazuh

> 日期: 2026-12-17
> 状态: ✅ 已实施（五台宿主 2026-12-17 部署；vps-1 2027-01-01 补上补丁状态与 Lynis，auditd 暂不装）
> 关联：[reference/host-security-monitoring.md](../reference/host-security-monitoring.md) ·
> [reference/security.md](../reference/security.md) ·
> [runtime-detection-tetragon-both-clusters](runtime-detection-tetragon-both-clusters.md)

## Context

- 集群里的安全组件（PSA、Kyverno、Trivy Operator、kube-bench、Tetragon、apiserver 审计）都只看**容器和 k8s 对象**。
  五台 Linux 宿主本身（两台 PVE：pve-1、storage-106；三台 Ubuntu 节点：k8s-node、k8s-worker-106、oracle 的 node0）
  的补丁、包漏洞、关键文件改动、加固基线，没有一个进 Prometheus / Loki。
- 硬约束：homelab 控制面是会发热的 5600H 笔记本，五台机器的内存都不宽裕（pve 可用内存常年只有几百 MB），
  所有安全组件 fail-open、控 CPU（[security.md §0](../reference/security.md#0-设计原则硬约束驱动)）。
- 已有现成的落点：每台宿主都有 node_exporter 的 textfile 目录，Prometheus → Alertmanager → Telegram 链路在，
  Loki ruler 在，三台 Ubuntu 节点上已有 OTel DaemonSet 在读宿主文件（apiserver 审计）。

## 选项

| 选项 | 结论 | 理由 |
|------|------|------|
| **Wazuh**（manager + agent） | ❌ | manager 官方下限 4 vCPU / 8GB，加上 indexer（OpenSearch）没有一台装得下；它的告警、存储、看板又是 Prometheus / Loki / Grafana 之外的第二套，和 [Tetragon ADR](runtime-detection-tetragon-both-clusters.md) 拒绝两套并存的理由相同 |
| **宿主 Tetragon**（文件监控） | ❌ | 现有策略全按容器写（`matchNamespaces Pid NotIn host_ns`），导出过滤丢掉宿主事件；PVE 上的进程全是宿主进程，要看宿主文件写入得挂 `security_file_permission` 一类高频 hook，在热笔记本上代价最大 |
| **auditd 文件监视** | ✅ | `-w <path> -p wa` 按 inode 挂监视，只在写那几个文件时产生事件，CPU 可以忽略；CIS 基准查的也正是这几条规则 |
| **OSSEC / AIDE**（完整性基线） | ❌ | 定时全盘哈希，IO 与 CPU 开销集中且报的是「变了」而非「谁改的」；auditd 的 SYSCALL 记录自带 `exe` 和 `auid` |
| **Lynis**（加固基线） | ✅ | 发行版仓库自带、零常驻，周跑一次；输出 hardening index + warning / suggestion 数，正好做趋势指标 |
| **USG**（Ubuntu 的 CIS 基线工具） | ⏸ 延后 | 需要 Ubuntu Pro 订阅，且 26.04 的 CIS 基准尚未确认可用；Lynis 先覆盖五台 |
| **Trivy rootfs**（OS 包 CVE） | ✅（只在 PVE） | 与集群 Trivy Operator 同一版本、同一漏洞库；见下方「Trivy 只扫包库、只在 PVE」 |
| **CrowdSec** | ❌ | 解决的是入站暴力破解，homelab 四台在 NAT 后、sshd 只认 key，oracle 已有 fail2ban |

## Decision

按「先少出漏洞，再看得见，最后看得见这件事本身不静默失效」三层做，全部复用现有的 Prometheus / Loki / Alertmanager：

1. **补丁状态**（`host-apt-textfile`，每小时）：模拟 `apt-get dist-upgrade` 数待装包，按包记首次待装时间。
   三台 Ubuntu 是 `auto`（unattended-upgrades），安全更新待装超过 2 天说明自动补丁坏了；
   两台 PVE 是 `manual`（重启 pve = homelab 控制面停机，补丁走 `just proxmox-ansible install-updates` 的维护窗口），
   期限 14 天。另外两条兜底：任何更新待装超过 35 天（按月维护窗口错过一次以上）、待重启超过 30 天。
2. **关键文件审计**（auditd）：身份文件、sudoers、sshd 配置、SSH 授权密钥、PAM、cron、systemd unit、审计配置自身，
   k8s 节点另加 `/etc/rancher/k3s`；外加内核模块装卸。日志经 OTel 进 Loki（`{service_name="host-audit"}`），
   Loki ruler 对身份 / sudoers / sshd / SSH 密钥四类的写入出告警。
3. **加固基线**（Lynis，每周）和 **OS 包 CVE**（Trivy，每天，两台 PVE）：只出计数指标，明细留宿主本地 0600。
4. **采集器自身的健康**：每个采集器写 `success` / `last_run` / `interval`，ansible 写「这台应有几个」，
   四条告警分别抓没部署、缺一个、跑失败、停更。

### 刻意的取舍

- **auditd 只记写入、不记 execve。** Tetragon 已经因为 argv 进 Loki 而泄露过密钥（[records/2026-10-24](../records/2026-10-24-intrusion-sweep-argv-secrets-in-loki.md)）；
  宿主上的命令行同样会带口令。登录与 sudo 由 PAM 自己产生 `USER_LOGIN` / `USER_CMD` 记录，不需要额外规则。
- **auditd fail-open**：`-f 1`（失败只 printk，不 panic）、`--backlog_wait_time 0`（队列满了丢事件，不阻塞进程）、
  不设 `-e 2`（规则可以不重启改）。部署剧本读回 `auditctl -s` 断言这两个开关真在内核里生效：
  发行版自带的 `audit.rules` 写的是等 60 秒，规则文件排序靠前时会被它盖掉。
- **审计日志留 90 天**（CIS 8.10），与 apiserver 审计共用一条 `retention_stream`。两者都是低频流，Loki 的卷有余量。
- **漏洞计数失败时沿用上次的值。** 计数随失败一起消失的话，「有 CRITICAL」的告警会因为序列没了而静默，
  外观和「已经修好」一样（[trivy-cve-ops.md](../reference/trivy-cve-ops.md) 里 Trivy Operator 吃过同一个亏）；
  失败本身由「采集器失败」告警报。

### Trivy 只扫包库、只在 PVE

2026-12-17 在 k8s-worker-106 上实测（trivy 0.72.0）：

- 直接 `trivy rootfs /`（`--pkg-types os` 也一样）会遍历整个文件系统，匿名内存超过 2GB 被 cgroup 上限杀掉。
  k8s 节点上有 containerd 快照，106 上挂着整个存储池，扫根目录本来就不对。于是改成只扫一个现拷的「包库 rootfs」：
  发行版标识文件 + `/var/lib/dpkg/status`。
- 同样的包库 rootfs，Debian 13（PVE 的 dpkg status）峰值约 220MB、几秒跑完；**Ubuntu 26.04 依旧超过 2GB**，
  交给集群里的 trivy server（client/server 模式）则 server 卡到存活探针超时、被 kubelet 重启。问题出在 Trivy 对这个发行版版本的处理，
  不在扫描范围。
- 所以 Trivy 只在两台 PVE 上跑；三台 Ubuntu 的包漏洞由「安全更新待装超期」覆盖（unattended-upgrades 每天自动装，
  超期即告警）。PVE 自己的包（proxmox-kernel、pve-*、qemu-server 等）不在 Debian 的漏洞数据里（2026-12-17 实测 58 个里只匹配上按 Debian 源码包重编的 proxmox-grub），PVE 内核的修复靠「维护窗口超期」兜。

## Consequences

- 新加的宿主（或重建的宿主）要跑对应树的 `just host-security`，否则 `HostSecurityCollectorMissing` 会响：
  这条告警按「有 node_exporter 但没有 expected 文件」找漏网的机器，范围是 homelab、oracle-k3s 与 vps-1 三个集群标签
  （vps-1 不在 k8s 的抓取里，标签由它单独的抓取 job 给）。
- DGX Spark 两台与两台 Mac 不在范围内（不归本仓库的 ansible 管，或不是 Linux）。
- 重评条件：Trivy 新版本修好 Ubuntu 26.04 的内存问题 → 四台 Ubuntu 打开 `host_trivy_enabled`；
  拿到 Ubuntu Pro → 评估 USG 替换 Ubuntu 上的 Lynis；有宿主上真出过的入侵事件需要命令行级取证 → 重新评估 execve 规则与密钥泄露的代价。
