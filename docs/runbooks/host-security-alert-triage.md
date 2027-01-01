# 宿主层安全告警的处置

> Last updated: 2027-01-01
> Status: 生效 SOP
> 触发条件：Telegram 收到宿主层安全监控的告警（共 13 条）：Prometheus 的 `host-patching`、`host-exposure`、`host-collectors` 三组（标签 `component: host`），或 Loki ruler 的 `host-audit` 组（`component: audit`）。每条的触发条件见 [reference §5](../reference/host-security-monitoring.md#5-告警)。
> 成功判定：Telegram 收到对应的 `✅ RESOLVED`；在那之前，用 [§5](#5-验证) 的查询确认指标或心跳已回到正常。
> 回滚：排查步骤全部只读。会改宿主的处置都走现成配方，回滚跟着各自的文档：补丁与重启见 [os-patching.md §5](os-patching.md#5-回滚回到旧内核)；`host-security` 剧本幂等，改坏了 `git revert` 后重跑；静音到期自动失效。

本文只讲收到告警后怎么查、怎么处理、怎么确认。各宿主装了什么、每个指标的含义见
[reference/host-security-monitoring.md](../reference/host-security-monitoring.md)，为什么这么选见 [ADR](../decisions/host-security-monitoring.md)。

## 0. 先定位，再定先后

告警里的 `instance`（Prometheus 三组）或 `service_instance_id`（Loki 那组）对应哪台宿主，见 reference 的
[§1](../reference/host-security-monitoring.md#1-覆盖范围) 与[日志进 Loki](../reference/host-security-monitoring.md#日志进-loki)。上到宿主：

```bash
ssh -i ~/.ssh/vgio root@192.168.50.4        # pve
ssh -i ~/.ssh/vgio root@192.168.50.106      # storage-106
ssh -i ~/.ssh/vgio ubuntu@100.94.186.7      # k8s-node
ssh -i ~/.ssh/vgio ubuntu@192.168.50.107    # k8s-worker-106（提示符里的主机名是 k3s-exp）
ssh -i ~/.ssh/vgio ubuntu@100.107.166.37    # oracle node0
ssh -i ~/.ssh/vgio root@100.127.205.116     # vps-1
```

下文标「宿主上」的命令都在这里跑。两台 PVE 和 vps-1 以 root 登录，命令前的 `sudo` 去掉（`pve` 上没装 sudo）。

- **几条一起响时先看 `host-collectors`**：采集器坏了，补丁和暴露面两组的数据就是旧的，它们「没响」也不可信。
- **trivy 只在 `pve`、`storage-106` 上跑**：`HostFixableCriticalVulnerability`、`HostOSEndOfLife` 只会来自这两台。

## 1. 采集器（`host-collectors`）

每个采集器是一个 oneshot 服务加一个 timer：`host-<采集器>-textfile.service` / `.timer`，`<采集器>` 是 `apt`、`lynis`、`trivy`，
也就是告警里的 `collector` 标签。修好后在宿主上手动跑一次确认（apt 几秒；trivy 与 Lynis 要久一些，Lynis 十分钟以上），读回应为 1：

```bash
sudo systemctl start host-<采集器>-textfile.service
grep collector_success /var/lib/node_exporter/textfile/host_<采集器>.prom
```

### `HostSecurityCollectorMissing`：没部署

这台宿主有 node_exporter，却从没跑过 `host-security` 剧本，多见于新建、重建的节点。在仓库根目录跑对应的剧本
（可先加 `--check --diff` 预演，见 [reference §2](../reference/host-security-monitoring.md#2-部署)）：

```bash
just proxmox-ansible host-security <pve-1|storage>
just ansible host-security <k8s-node|k8s-worker-106>
just oracle-ansible host-security
just vps-ansible host-security          # 先跑过 just vps-ansible node-exporter 与 host-hygiene（去掉 audit=0，要重启）
```

新加入的宿主还要加进 `HostAuditLogMissing`：那条规则逐台写死了主机（`cloud/oracle/manifests/monitoring/loki-rules.yaml`
的 `host-audit` 组），不加的话它的审计日志断了也不会报。

### `HostSecurityCollectorIncomplete`：少了某个采集器

宿主上看缺的是哪个：

```bash
ls -l /var/lib/node_exporter/textfile/host_*.prom
systemctl list-timers 'host-*-textfile.timer'
```

timer 都在、只是没有 `.prom`：手动跑一次那个采集器，按下一节看它为什么没产出。timer 也不在：剧本没跑完，重跑一遍。

### `HostSecurityCollectorFailing`：上次没跑通

宿主上看日志，脚本的报错以 `host-<采集器>-textfile:` 开头：

```bash
journalctl -u host-<采集器>-textfile.service -n 50
```

| 采集器 | 常见原因 | 处理 |
|--------|----------|------|
| apt | `apt-get -s dist-upgrade` 本身报错（依赖坏了、dpkg 被打断）；或 `unparsable Inst line`（apt 的输出格式变了） | 前者要动包，放进维护窗口处理（[os-patching.md](os-patching.md)），别在宿主上手敲 apt；后者改 `security/host/files/host-apt-textfile` 的解析，再重跑剧本 |
| trivy | 日志里有 `oom-kill`：被 cgroup 内存上限杀掉；下不来漏洞库（默认 `mirror.gcr.io`，失败回落 `ghcr.io`）；`trivy did not detect the OS`：发行版标识文件变了 | 内存：调 `proxmox/ansible/playbooks/host-security.yaml` 的 `host_trivy_memory_max`，重跑剧本；下不来库：查宿主的出网 |
| lynis | Lynis 退出码非 0、超时，或报告里没有 `hardening_index` | 看 `sudo tail -50 /var/lib/host-security/lynis.log` |

- ⚠️ trivy 日志末尾的 `memory peak` 含漏洞库的页缓存，常年就等于上限，不能拿它判断内存够不够；判据只看有没有 `oom-kill`。
- trivy 与 Lynis 失败时沿用上次成功的计数、只把 `success` 置 0：漏洞与加固类告警不会因此静默，但数据在变旧。

### `HostSecurityCollectorStale`：很久没跑

timer 被停、宿主关机很久、脚本在写文件之前就崩了。node_exporter 会一直拿旧文件应答，指标「看起来还在」。宿主上：

```bash
systemctl list-timers 'host-*-textfile.timer'
journalctl -u host-<采集器>-textfile.service -n 30
```

timer 不在或没启用：重跑剧本（它会把 timer 全部启用并启动）。宿主刚开机：timer 会自己补跑错过的那次，过一会儿再看。

## 2. 补丁（`host-patching`）

先分清补丁方式：`k8s-node`、`k8s-worker-106`、oracle node0 是 auto（unattended-upgrades 每天自动装安全更新）；
两台 PVE 是 manual（只在维护窗口装）。宿主上看待装的包（只模拟，不改东西）：

```bash
apt-get -s dist-upgrade | grep '^Inst'
apt-get -s dist-upgrade | grep '^Inst' | grep -i security   # 只看安全更新
```

☠️ 补丁一律走配方，不在宿主上手敲 `apt upgrade`。配方默认只预检；`apply-no-reboot` 只装不重启；`apply` 会重启
（k8s 节点先 drain，PVE 先停客户机）。顺序、停机面和回滚见 [os-patching.md](os-patching.md)。

### `HostSecurityUpdatesOverdue`：安全更新超期没装

- **auto 的宿主**：unattended-upgrades 没在装。宿主上看：
  ```bash
  sudo tail -50 /var/log/unattended-upgrades/unattended-upgrades.log
  systemctl list-timers apt-daily-upgrade.timer
  ```
  查明原因后补装：`just ansible os-patch`（预检）→ `just ansible os-patch apply-no-reboot`；oracle 换成 `just oracle-ansible os-patch`，vps-1 换成 `just vps-ansible os-patch`。
- **PVE**：维护窗口没跑。`just proxmox-ansible install-updates`（预检）→ `just proxmox-ansible install-updates apply-no-reboot`。
- 装上的有新内核，重启另排维护窗口（见下面 `HostRebootPendingTooLong`）。

### `HostPatchWindowOverdue`：有更新挂了 35 天

月度维护窗口没跑，按 [os-patching.md §3](os-patching.md#3-顺序) 的顺序跑一轮。PVE 的内核和 pve 包没有单独的安全频道，
它们的安全修复只有这条兜着，别因为 `HostSecurityUpdatesOverdue` 没响就往后拖。

### `HostRebootPendingTooLong`：装了新内核 30 天没重启

宿主上确认：`/var/run/reboot-required` 在，或 `/boot` 里同系列最新的内核比 `uname -r` 新。重启走维护窗口
（[os-patching.md §3](os-patching.md#3-顺序)，停机面见 [§4](os-patching.md#4-停机面)）：重启 `pve` 是 homelab 控制面停机，
重启 oracle node0 是整个 oracle-k3s 停机，`storage-106` 会带着 worker 一起停，重启 vps-1 会断 DGX 的主用出口，先约好时间。暂时排不上，就按 [§6](#6-暂时处理不了静音) 静音到约定的那天。

### `HostAptListsStale`：包列表 3 天没刷新

列表陈旧时「0 个待装」不可信，上面三条可能已经静默。宿主上：

```bash
systemctl list-timers apt-daily.timer pve-daily-update.timer   # Ubuntu 用前者，PVE 用后者
sudo apt-get update                                             # 只刷新列表，看报错出在哪个源
```

按报错修源（认证失败、签名过期、网络不通）。PVE 的软件源见 [proxmox-host-upgrade.md](proxmox-host-upgrade.md)。

## 3. 暴露面（`host-exposure`）

### `HostFixableCriticalVulnerability`：有修复版本的 CRITICAL 漏洞

1. 宿主上列出来（用 python3：`storage-106` 没装 jq）：
   ```bash
   python3 - <<'EOF'
   import json
   report = json.load(open("/var/lib/host-security/trivy-rootfs.json"))
   for result in report.get("Results") or []:
       for v in result.get("Vulnerabilities") or []:
           if v.get("Severity") == "CRITICAL" and v.get("FixedVersion"):
               print(v["VulnerabilityID"], v["PkgName"], v["InstalledVersion"], "->", v["FixedVersion"])
   EOF
   ```
2. 看源里有没有修复版本：`apt-cache policy <包名>`，Candidate 不低于 FixedVersion 就能装。
3. 能装：`just proxmox-ansible install-updates`（预检）→ `just proxmox-ansible install-updates apply-no-reboot`；涉及内核的再排重启（§2）。
4. 源里还没有：这条没有豁免机制，修复进源之前会一直响。按 §6 静音，注释里写复查日期。
5. 确认：宿主上 `sudo systemctl start host-trivy-textfile.service`，再
   `grep 'cve_severity="CRITICAL",fixable="true"' /var/lib/node_exporter/textfile/host_trivy.prom`，应为 0。

### `HostOSEndOfLife`：发行版停止安全支持

不是马上能修的事，要排一次发行版升级：PVE 照 [proxmox-host-upgrade.md](proxmox-host-upgrade.md)
（k8s 节点与 node0 目前不跑 trivy，收不到这条；它们换发行版见 [os-release-upgrade.md](os-release-upgrade.md)）。
近期排不上就记进 [ROADMAP](../ROADMAP.md)，再按 §6 静音到那时。

### `HostHardeningRegressed`：Lynis 加固指数一周内掉了 5 分以上

1. 宿主上看当前的 warning 与 suggestion：
   ```bash
   sudo grep -E '^(warning|suggestion)\[\]=' /var/lib/host-security/lynis-report.dat
   ```
2. Lynis 只留最新一份报告，没有上周的可比。找「改了什么」看三处：
   - Prometheus 里 `host_lynis_warnings`、`host_lynis_suggestions` 是哪个涨了；
   - 这一周动过的宿主剧本：仓库根目录 `git log --since=8.days.ago -- security/ proxmox/ansible k8s/ansible cloud/oracle/ansible`；
   - 这一周审计日志里 `sshd`、`pam`、`sudoers`、`systemd-units` 几类写入（Loki 按天查，见 §4）。
3. 有人把加固改回去了：改回来，能走剧本的走剧本。是有意的变化（新装了服务、改了配置）：接受新分数。告警比的是
   8 天内的最高分，旧的高分滑出窗口后自己恢复，可以先静音到那时。
4. 改完想立刻确认：宿主上 `sudo systemctl start host-lynis-textfile.service`（十分钟以上），再
   `grep hardening_index /var/lib/node_exporter/textfile/host_lynis.prom`。

## 4. 审计日志（Loki 的 `host-audit`）

LogQL 在 Grafana Explore → Loki 里跑，时间范围收在事件前后、别超过 1 天：oracle 上的 Loki 内存小，大范围查询会被拒或打爆。
命令行查法见 [observability-multicluster.md](../reference/observability-multicluster.md)。

### `HostAuditLogMissing`：心跳 2 小时没进 Loki

链路：auditd 写 `audit.log` → `host-audit-heartbeat.timer` 每 30 分钟写一条心跳 → 读日志的一方（oracle 节点是集群里的
OTel DaemonSet，homelab 两台 k8s 节点与 vps-1 是 Fluent Bit，PVE 是宿主上的 `fluent-bit-host-audit`）→ homelab 与 PVE 经 Tailscale、vps-1 经集群内网
发到 oracle 的 OTel 网关 → Loki。逐段查：

1. **auditd 在写吗**（宿主上）：
   ```bash
   sudo systemctl start host-audit-heartbeat.service   # 现在就写一条
   sudo grep -c host-audit-heartbeat /var/log/audit/audit.log
   sudo auditctl -s
   ```
   计数是 0：看 `systemctl status auditd`。vps-1 上报 `Cannot open netlink audit socket`：`cat /proc/cmdline` 里又有 `audit=0` 了，
   跑 `just vps-ansible host-hygiene -e host_hygiene_reboot=true`（会重启）。`sudo auditctl -l` 里没有规则：重跑这台的 `host-security` 剧本。
2. **谁在读**：
   - k8s 节点：找到该节点上的采集器 pod，看它读 `/var/log/audit` 有没有报错：
     ```bash
     kubectl --context k3s-homelab -n monitoring get pods -l app.kubernetes.io/instance=fluent-bit --field-selector spec.nodeName=k8s-node   # 或 k8s-worker-106
     kubectl --context oracle-k3s -n monitoring get pods -l app=otel-collector --field-selector spec.nodeName=oracle-k3s
     kubectl --context oracle-k3s -n monitoring get pods -l app.kubernetes.io/instance=fluent-bit-oracle --field-selector spec.nodeName=vps-1
     kubectl --context <对应集群> -n monitoring logs <pod> | grep -iE 'host-audit|/var/log/audit'
     ```
     接收器在 `k8s/helm/values/opentelemetry-collector.yaml` 与 `cloud/oracle/manifests/monitoring/otel-collector-config.yaml` 的 `filelog/host-audit`；
     Fluent Bit 的是两份 `fluent-bit.yaml`（`k8s/helm/values/`、`cloud/oracle/values/`）里的 `host-audit` 输入。
   - PVE：宿主上 `systemctl status fluent-bit-host-audit`、`journalctl -u fluent-bit-host-audit -n 30`
     （配置模板 `security/host/templates/fluent-bit-host-audit.yaml.j2`，`/opt/fluent-bit/bin/fluent-bit --config=… --dry-run` 校验）。
3. **链路**：同时有 `OtelGatewayDown`、`OtelExporter*` 告警，或别的日志也一起断了，按
   [observability-multicluster.md 的「Loki 收不到日志」](../reference/observability-multicluster.md#loki-收不到日志)查。
   PVE 上测到网关通不通：`timeout 3 bash -c '</dev/tcp/100.107.166.37/31318' && echo ok`。PVE 的发送队列落盘、
   重试不设上限，链路恢复后积压会自己补发，不用重启。

### `HostAuditSensitiveFileChanged`：关键文件被写

告警标签：`service_instance_id`（哪台）、`key`（哪类文件）、`exe`（哪个程序写的）、`who`（登录时的用户；`unset`
表示不是从登录会话来的，比如服务、cron、cloud-init）。

1. **先对合法来源**，对上了就到此为止：
   - 有人在那个时间跑了剧本：`exe` 是 python3，`who` 是剧本登录用的账号（PVE 是 root，其余是 ubuntu）。
   - 包升级：`exe` 是 dpkg 或 apt，时间对得上维护窗口或 unattended-upgrades。
   - 重启后的 cloud-init：`who` 是 `unset`，时间在开机后不久，改的是 `sshd_config.d` 或 `authorized_keys`。
2. **对不上就看完整记录**。先按告警里的 `key` 找到那次写入：
   ```logql
   {service_name="host-audit", service_instance_id="<宿主>"} |= "key=\"<key>\""
   ```
   同一事件的几行（SYSCALL、PATH、CWD、PROCTITLE）共用一个 `msg=audit(<时间戳>:<序号>)`。按它再查一次，PATH 行的 `name=` 就是被改的文件：
   ```logql
   {service_name="host-audit", service_instance_id="<宿主>"} |= "msg=audit(<时间戳>:<序号>)"
   ```
   再看这个用户同一时段登录、sudo 做了什么（`USER_LOGIN` 的 `addr=` 是来源地址）：
   ```logql
   {service_name="host-audit", service_instance_id="<宿主>"} |~ "type=(USER_LOGIN|USER_CMD|USER_START)"
   ```
   ⚠️ PROCTITLE 是写文件那个进程的完整命令行（十六进制），解码后可能带口令，别贴进聊天或仓库。
3. **仍然解释不了，按安全事件处理**：先把相关日志导出存进本地 `.private/`（不进仓库）；再核对被改文件的现状
   （多了哪把 key、`sudoers.d` 里多了什么）；删掉来路不明的 key 或账号，轮换这台宿主上可能暴露的凭据
   （数据库凭据见 [db-credential-leak.md](db-credential-leak.md)）。复盘写进 [records/](../records/README.md)，明细只留在 `.private/`。

## 5. 验证

Prometheus 三组看 `ALERTS`（也可以在 Grafana Explore → Prometheus 里查）：

```bash
kubectl --context k3s-homelab -n monitoring port-forward svc/kube-prometheus-stack-prometheus 19090:9090 >/dev/null 2>&1 &
curl -s -G http://localhost:19090/api/v1/query --data-urlencode 'query=ALERTS{alertstate="firing", component="host"}' \
  | jq -r '.data.result[].metric | "\(.alertname) \(.instance) \(.collector // "")"'
```

常用的读回：`host_security_collector_success`、`host_apt_security_upgrades_pending`、`host_reboot_required`、
`host_trivy_vulnerabilities{cve_severity="CRITICAL", fixable="true"}`、`host_lynis_hardening_index`。

`host-audit` 组由 Loki ruler 发出，不在 Prometheus 的 `ALERTS` 里，看 Alertmanager：

```bash
kubectl --context k3s-homelab -n monitoring port-forward svc/kube-prometheus-stack-alertmanager 9093:9093 >/dev/null 2>&1 &
curl -s http://localhost:9093/api/v2/alerts \
  | jq -r '.[] | select(.labels.component == "host" or .labels.component == "audit") | "\(.labels.alertname) \(.labels.instance // .labels.service_instance_id)"'
```

某台最近一次心跳（`pve` 换成要查的 `service_instance_id`）：

```bash
kubectl --context oracle-k3s -n monitoring port-forward svc/loki 33100:3100 >/dev/null 2>&1 &
curl -s -G http://localhost:33100/loki/api/v1/query_range \
  --data-urlencode 'query={service_name="host-audit", service_instance_id="pve"} |= "text=host-audit-heartbeat"' \
  --data-urlencode "start=$(( $(date +%s) - 3*3600 ))000000000" --data-urlencode limit=1 \
  | jq -r '.data.result[].values[][0] | tonumber / 1e9 | floor | todate'
```

用完停掉后台的 port-forward（`jobs` 看编号，`kill %<编号>`）。原因修掉后 Telegram 会收到 `✅ RESOLVED`；
查出了不显然的根因，写进 [records/](../records/README.md)。

## 6. 暂时处理不了：静音

重启要等维护窗口、修复版本还没进源、接受了新的 Lynis 分数，这类情况在 Alertmanager 建静音：设结束时间，按 `alertname`
加 `instance`（Loki 那组是 `service_instance_id`）匹配，注释写清原因与复查日期。

```bash
kubectl --context k3s-homelab -n monitoring port-forward svc/kube-prometheus-stack-alertmanager 9093:9093
# 浏览器打开 http://localhost:9093/#/silences/new
```

到期自动失效。`host-collectors` 那组尽量别静音：它们是另外两组能不能信的前提。

## 7. 交给 agent 时的边界

- 只读的排查可以直接做：§0–§5 的查询、读日志、`--check --diff` 预演。
- 先问用户再做：重启 `pve`、`storage-106`、oracle node0；装包、改源（一律走配方）；删 key 或账号、轮换凭据；建静音。
- 安全事件的明细（被改文件的内容、来源地址等）只写进 `.private/`，不进仓库。
- 查 Loki 的时间范围不超过 1 天；审计记录里的命令行别原样贴出来。
