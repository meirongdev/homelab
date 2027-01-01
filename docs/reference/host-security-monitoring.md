# 宿主层安全监控：补丁状态 · auditd · Lynis · Trivy rootfs

> Last updated: 2027-01-01
> Status: 生效事实
> Scope: 六台 Linux 宿主（两台 PVE + 三台 k8s 节点 + vps-1）的补丁状态、关键文件审计、加固基线与 OS 包 CVE 指标，
> 以及它们的告警与运维入口。为什么这么选见 [decisions/host-security-monitoring.md](../decisions/host-security-monitoring.md)；
> 逐层状态总表在 [security.md](security.md)（R6）。

集群里的安全组件只看容器和 k8s 对象，本页管宿主自身。全部复用现有链路：指标走各宿主 node_exporter 的 textfile 目录
→ Prometheus，审计日志走 OTel → Loki，告警都进同一个 Alertmanager → Telegram。

## 1. 覆盖范围

| 宿主 | `cluster` / `instance` | 补丁方式 | 安全更新期限 | 采集器 | 审计日志怎么进 Loki |
|------|------------------------|----------|--------------|--------|---------------------|
| pve-1（`pve`） | homelab / `192.168.50.4:9100` | manual | 14 天 | apt · lynis · trivy | 宿主进程 `fluent-bit-host-audit` |
| storage-106（`storage`） | homelab / `192.168.50.106:9100` | manual | 14 天 | apt · lynis · trivy | 宿主进程 `fluent-bit-host-audit` |
| k8s-node | homelab / `10.10.10.10:9100` | auto | 2 天 | apt · lynis | homelab 的 Fluent Bit DaemonSet |
| k8s-worker-106 | homelab / `192.168.50.107:9100` | auto | 2 天 | apt · lynis | homelab 的 Fluent Bit DaemonSet |
| oracle node0 | oracle-k3s / `10.0.0.26:9100` | auto | 2 天 | apt · lynis | oracle OTel DaemonSet |
| vps-1 | vps-1 / `100.127.205.116:9100` | auto | 2 天 | apt · lynis | oracle 的 Fluent Bit DaemonSet |

- **auto** = unattended-upgrades 每天自动装安全更新，超期说明自动补丁坏了；内核更新要重启才生效，重启走
  `just ansible os-patch`（k8s 节点）、`just vps-ansible os-patch`（vps-1，会断 DGX 的主用出口一两分钟）。**manual** = 两台 PVE 不自动装，补丁走 `just proxmox-ansible install-updates`
  的维护窗口（重启 pve = homelab 控制面停机）。
- Trivy 只在两台 PVE 上跑：Trivy 0.72 处理 Ubuntu 26.04 的包列表内存失控（[ADR](../decisions/host-security-monitoring.md#trivy-只扫包库只在-pve)）。
- vps-1（2027-01-01 加入）：node_exporter 是 Ubuntu 包，textfile 目录由 `just vps-ansible node-exporter` 指到
  `/var/lib/node_exporter/textfile`，`cluster` 标签由抓取配置给成 `vps-1`。服务商镜像的内核参数带 `audit=0`（auditd 起不来），
  由 `just vps-ansible host-hygiene` 从 GRUB 里去掉，重启后生效。审计日志由 oracle 的 Fluent Bit（ArgoCD `fluent-bit-oracle`）读，
  经集群内网发到 OTel 网关，`service_instance_id` 是 `vps-1`。
- 不在范围内：DGX Spark 两台、Mac 舰队。`HostSecurityCollectorMissing` 只看 `cluster=~"homelab|oracle-k3s|vps-1"`。

## 2. 部署

共用任务在 `security/host/`（`tasks/main.yaml` 采集器 + auditd，`tasks/audit-shipper.yaml` PVE 的日志转发），
四棵 ansible 树各有一个 `host-security.yaml` 剧本传入集群名、补丁方式和资源上限：

```bash
just proxmox-ansible host-security     # 两台 PVE（含 fluent-bit-host-audit）
just ansible host-security             # homelab 两个 k8s 节点；单台：just ansible host-security k8s-worker-106
just oracle-ansible host-security      # oracle node0
just vps-ansible host-security         # vps-1（先跑过 just vps-ansible node-exporter 与 host-hygiene）
just proxmox-ansible host-security pve-1 --check --diff   # 只看差异不写；四个配方都能加，前两个要先写 limit
```

剧本逐台（`serial: 1`）执行，最后跑一次采集器并读回 `.prom` 断言 `success 1`，还断言 auditd 的规则与 fail-open 开关真在内核里、心跳进了 `audit.log`。apt 每次都跑；Lynis（一次十分钟以上）和 trivy 只在脚本变了或还没有成功结果时跑，所以首次部署一台要十几分钟，之后重跑一两分钟。
`--check` 预演时照样读回内核里的 auditd 规则核对，规则文件有待改动时跳过（预演不会真加载）；采集器不跑、心跳不写，这两项不核；换 trivy / otelcol 版本时，解压和换软链也跳过；第一次部署的宿主上 unit 文件还不存在，启用 timer 与写心跳也跳过。
⚠️ 剧本只管宿主一侧。集群一侧（OTel 的 `filelog/host-audit`、Loki 的 90 天保留、PrometheusRule、Loki ruler 规则）走 GitOps，
push 之后才生效。

## 3. 采集器与指标

三个采集器都是 `oneshot` 服务 + timer，`CPUWeight=idle`、`IOSchedulingClass=idle`、`CPUQuota=50%`、有 `MemoryMax`；
写文件是原子替换，明细报告留在 `/var/lib/host-security/`（0700，root）。
让路靠 `CPUWeight=idle`：同一 slice 里按 cgroup 权重分 CPU，`Nice` 只排同一个 cgroup 里的进程，挡不住采集器和 k3s 平分 CPU。
`IOSchedulingClass` 只在带调度器的盘（mq-deadline / BFQ）上生效。lynis 包自带的每日 `lynis.timer` 由剧本停用（与每周的采集器重复，且不限资源）。

| 采集器 | 周期（UTC） | 输出 | 指标 |
|--------|-------------|------|------|
| `host-apt-textfile` | 每小时 | `host_apt.prom` | `host_apt_upgrades_pending` · `host_apt_security_upgrades_pending` · 两者的 `*_pending_since_timestamp_seconds`（最早一个待装包的首次出现时间，没有待装时为 0）· `host_reboot_required` 及其 `_since_timestamp_seconds` · `host_apt_lists_updated_timestamp_seconds` · `host_patch_sla_seconds` · `host_patch_mode_info{mode}` |
| `host-trivy-textfile` | 每天 05:00 + 随机 1h | `host_trivy.prom` | `host_trivy_vulnerabilities{cve_severity,fixable}`（按 CVE+包去重）· `host_trivy_os_info{family,name}` · `host_trivy_os_eosl` · `host_trivy_db_updated_timestamp_seconds` · `host_trivy_scan_duration_seconds` |
| `host-lynis-textfile` | 每周三 20:30（北京时间周四 04:30）+ 随机 1h | `host_lynis.prom` | `host_lynis_hardening_index` · `host_lynis_warnings` · `host_lynis_suggestions` |

每个采集器另写三条健康指标：`host_security_collector_success{collector}`、`host_security_collector_last_run_timestamp_seconds{collector}`、
`host_security_collector_interval_seconds{collector}`；ansible 另写 `host_security_collectors_expected`（本机应有几个）。

- **待装时间按包记**（`/var/lib/host-security/apt-state.json`）：同一个包一直没装上，首次出现时间不变；装上后从状态里删掉。
- **重启判定**：同一 flavour 下最新的 `/boot/vmlinuz-*` 不是正在跑的内核，或 `/var/run/reboot-required` 存在。
- **包列表时间**看 `/var/lib/apt/lists/partial` 的 mtime：普通列表文件的 mtime 是服务器的 Last-Modified，不代表本机刷新过。
- **Trivy 只扫包库**：每次把发行版标识文件和 `/var/lib/dpkg/status` 拷进 `/var/lib/host-security/trivy-pkgdb/` 再扫，扫完删掉。
  扫 `/` 会遍历整个文件系统；没认出发行版时 Trivy 照样 exit 0、报 0 个漏洞，脚本把这种情况判为失败。
- **漏洞与 Lynis 的计数失败时沿用上次成功的值**，只把 `success` 置 0。明细只在宿主上：CVE 在 `/var/lib/host-security/trivy-rootfs.json`，
  Lynis 在 `/var/lib/host-security/lynis-report.dat`（都是 0600，要 root 读），怎么列见
  [runbooks/host-security-alert-triage.md §3](../runbooks/host-security-alert-triage.md#3-暴露面host-exposure)。

## 4. auditd

规则文件 `/etc/audit/rules.d/zz-homelab.rules`（模板 `security/host/templates/zz-homelab.rules.j2`，监视清单在 `security/host/vars.yaml`）：

| `key` | 监视 |
|-------|------|
| `identity` | `/etc/passwd` · `/etc/shadow` · `/etc/group` · `/etc/gshadow` · `/etc/security/opasswd` |
| `sudoers` | `/etc/sudoers` · `/etc/sudoers.d` |
| `sshd` | `/etc/ssh/sshd_config` · `/etc/ssh/sshd_config.d` |
| `ssh-keys` | `/root/.ssh` · `/home/ubuntu/.ssh` |
| `pam` · `cron` · `systemd-units` · `audit-config` | `/etc/pam.d` · crontab 与 cron 目录 · `/etc/systemd/system` · `/etc/audit` |
| `k3s-config` | `/etc/rancher/k3s`（k8s 节点与 vps-1） |
| `egress-proxy` · `firewall` | `/etc/sing-box` · `/etc/ufw`（只在 vps-1） |
| `kernel-modules` | `init_module` / `finit_module` / `delete_module` 系统调用 |

- 只记写入与属性变更（`-p wa`），**不记 execve**：命令行里的口令会跟着进 Loki。登录与 sudo 的 `USER_LOGIN` / `USER_CMD` 由 PAM 产生，不需要规则。
- **fail-open**：`-f 1`、`--backlog_wait_time 0`、不设 `-e 2`。剧本读回 `auditctl -s` 断言两项都生效。
  ⚠️ 文件名必须排在发行版的 `audit.rules` 之后：augenrules 按文件名自然排序拼接、后写的生效，而 `audit.rules` 写着 `--backlog_wait_time 60000`；
  叫 `99-*.rules` 会排在它前面（数字在字母前）。
- auditd 的 unit 拒绝手动 stop / restart（`RefuseManualStop`）：改 `auditd.conf` 后发 HUP（`systemctl kill --signal=HUP auditd`），
  改规则用 `augenrules --load`。
- `log_group = adm`，`/var/log/audit` 0750、`audit.log` 0640；磁盘满时保持发行版默认的 SUSPEND（停记，不停机）。
- **心跳**：`host-audit-heartbeat.timer` 每 30 分钟 `auditctl -m host-audit-heartbeat`，写一条 `type=USER` 记录。
  `HostAuditLogMissing` 只认它：systemd 的 `SERVICE_START` 在 Ubuntu 26.04 上一条都没有，监视的文件又可能几周不被写。

### 日志进 Loki

- 流：`{service_name="host-audit", service_instance_id="<宿主>"}`，`service_instance_id` 取值 `pve` / `storage` / `k8s-node` / `k8s-worker-106` / `oracle-k3s`。
  k8s 节点取的是 K8s 节点名（OTel 的 `K8S_NODE_NAME`），PVE 取主机名；oracle 节点的主机名是 node0，但流里是 `oracle-k3s`。
- k8s 节点与 vps-1：集群里 Fluent Bit DaemonSet 的 `host-audit` 输入以只读 hostPath 读 `/var/log/audit/audit.log`
  （`k8s/helm/values/fluent-bit.yaml`、`cloud/oracle/values/fluent-bit.yaml`）；oracle 的 node0 暂时还是 OTel DaemonSet 的
  `filelog/host-audit`（`cloud/oracle/manifests/monitoring/otel-collector-config.yaml`）。
- PVE：`fluent-bit-host-audit.service`（官方 .deb 的 `/opt/fluent-bit/bin/fluent-bit`，钉版本与 sha256、不加 apt 源；
  `adm` 组身份，`MemoryMax=128M`、`CPUQuota=20%`），配置 `/etc/fluent-bit-host-audit/fluent-bit.yaml`（模板
  `security/host/templates/fluent-bit-host-audit.yaml.j2`），读位置与发送缓冲落盘在 `/var/lib/fluent-bit-host-audit/`。
  2027-01-01 起替换原来的 `otelcol-host-audit`。发给 oracle 的 OTel 网关（NodePort 31318，经 Tailscale），由网关写 Loki；
  缓冲落盘、不限重试次数，网关或链路断一阵子不丢，缓冲满了（256MiB）丢最早的。
- Fluent Bit 只读正在写的 `audit.log`，不匹配轮转出的 `audit.log.N`（匹配了会在每次轮转后整份重读，见迁移方案 §6）：
  改名后的旧文件由它跟着读完；它停着的时候发生轮转，停机到轮转之间写进旧文件的行收不到。
- 保留 90 天，与 apiserver 审计共用 `cloud/oracle/values/loki.yaml` 里的同一条 `retention_stream`。
- 命令行查询的方式见 [observability-multicluster.md](observability-multicluster.md)，例：
  `{service_name="host-audit"} |= "type=SYSCALL" |~ "key=\"(identity|sudoers|sshd|ssh-keys)\""`。

## 5. 告警

Prometheus（`k8s/helm/manifests/monitoring/alerts/host-security-alerts.yaml`，单测 `scripts/alert-rule-tests/host-security-alerts.test.yaml`）：

| 组 | 告警 | 条件 |
|----|------|------|
| host-patching | `HostSecurityUpdatesOverdue` | 安全更新待装时间超过本机期限（auto 2 天 / manual 14 天） |
| | `HostPatchWindowOverdue` | 任意更新待装超过 35 天 |
| | `HostRebootPendingTooLong` | 待重启超过 30 天 |
| | `HostAptListsStale` | 包列表 3 天没刷新（之后的待装数都不可信），持续 1h |
| host-exposure | `HostFixableCriticalVulnerability` | 有修复版本的 CRITICAL CVE，持续 26h |
| | `HostOSEndOfLife` | Trivy 判定发行版 EOL |
| | `HostHardeningRegressed` | Lynis 指数比 8 天内最高值低 5 分以上 |
| host-collectors | `HostSecurityCollectorMissing` | 有 node_exporter、没有 expected 文件（没部署），持续 2h |
| | `HostSecurityCollectorIncomplete` | 导出的采集器少于 expected，持续 2h |
| | `HostSecurityCollectorFailing` | `success == 0`，持续 1h |
| | `HostSecurityCollectorStale` | 上次运行距今超过 1.5 个周期 + 2h |

Loki ruler（`cloud/oracle/manifests/monitoring/loki-rules.yaml` 的 `host-audit` 组）：

| 告警 | 条件 |
|------|------|
| `HostAuditLogMissing` | 任一宿主 2h 内没有一条心跳（`text=host-audit-heartbeat`），持续 10m |
| `HostAuditSensitiveFileChanged` | `identity` / `sudoers` / `sshd` / `ssh-keys` 四类文件被写，按宿主、key、`exe`、操作人（`AUID`）分组 |

全部 `severity: warning`，`component: host`（Loki 那组是 `audit`）。收到告警后怎么查、怎么处理见
[runbooks/host-security-alert-triage.md](../runbooks/host-security-alert-triage.md)。

## 6. 已知坑

- **promtool 序列记法在 YAML 里会变成十六进制**：`values: 0x200` 被 PyYAML 读成整数 512。`scripts/test-alert-rules.py`
  用只认十进制整数的 loader 读测试文件；自己写脚本处理测试 YAML 时同样要防。
- **Trivy 扫 `/` 或扫 Ubuntu 26.04**：内存超过 2GB 被 cgroup 杀掉（日志里是 `oom-kill`），见 ADR。改 `host_trivy_enabled` 前先在一台上单独量。
- **剧本里关掉 trivy 会拆干净**：timer、脚本、`/usr/local/lib/trivy`、GB 级的 `/var/cache/trivy`（漏洞库） 和 `host_trivy.prom` 一起删。
