# Multi-Cluster Observability Architecture

> Last updated: 2027-01-02
> Status: 生效事实
>
> 遥测的**采集与汇聚侧**：三条管线怎么跨集群流动、应用怎么接日志/追踪、坏了怎么查。
> 消费侧（告警路由、看板组织约定、SLI/SLO）见
> [observability-alerting-slo.md](observability-alerting-slo.md)。

## Overview

⚠️ 遥测不是单向的，排查时别默认所有信号往同一个方向走：

- **日志 / 追踪**汇聚在 oracle-k3s（Loki/Tempo）：两集群的采集器都先发给 oracle 上的 OTel 网关（homelab 跨 Tailscale），由网关写入
  （2026-12-30 起，PVE 宿主的审计日志也经网关，见 [OTel 网关](#otel-网关oracle)）。
- **指标**汇聚在 homelab（Prometheus/Alertmanager）：oracle 经 `prometheusremotewrite` 跨 Tailscale 写入。
- **Grafana** 留在 homelab 贴着 Prometheus，经 NodePort 跨 Tailscale 查 oracle 的 Loki/Tempo。
- **外部主机**：dgx-spark ×2、macbook、mac-studio 只有指标，由 homelab Prometheus 经 Tailscale 拉取。vps-1 也这样拉：
  它虽是 oracle-k3s 的 edge 节点，但两个采集 DaemonSet（otel-collector、node-exporter）不上去。它的日志（宿主审计、系统 pod、hubble）
  由 Fluent Bit（2027-01-01）经集群内网发给 OTel 网关，见 [下文](#edge-节点vps-1的日志)。

Loki/Tempo 放 oracle：homelab 是内存与磁盘吃紧的笔记本 VM，而 Loki/Tempo 是纯「写入-存储」组件，
不像 Prometheus 要贴着抓取目标，是 LGTM 里唯一能安全切出去的子集。附带收益：homelab 整机故障时
故障前的日志与追踪还在。

```
homelab (100.94.186.7)                       oracle-k3s (100.107.166.37)
  fluent-bit  --logs--> :31318 ---> otel-gateway --> Loki / Tempo
  Grafana  --query-->  :31080 (Loki) / :31320 (Tempo)
  Prometheus :31090  <------- PRW ---------  otel-collector (prometheus/* receivers)
                                              otel-collector (otlp) --> otel-gateway --> Loki / Tempo
                                              fluent-bit (node0, vps-1) --> otel-gateway
```

⚠️ Loki gateway（:80 → 31080）一个口兼做写入与查询，Tempo 的写入（4317/gRPC）与查询（3200/HTTP → 31320）是两个端口。
2027-01-02 起写入只有集群内的 OTel 网关：Tempo 的写入 NodePort 31317 已删，31080 在入口白名单里只放 Grafana 与运维终端。

## Cluster Label Strategy

所有指标都带 `cluster` 标签，多集群看板与告警按它切分：

| 来源 | 机制 | Label |
|------|------|-------|
| homelab（集群内抓取） | Prometheus `scrapeClasses` 默认类的 relabeling | `cluster=homelab` |
| homelab 宿主（pve、storage-106） | `additionalScrapeConfigs`，逐 target 写 | `cluster=homelab` |
| oracle-k3s（全部指标） | OTel `resource` processor + `prometheusremotewrite` `external_labels` | `cluster=oracle-k3s` |
| dgx-spark（2× GB10 裸机） | `additionalScrapeConfigs`（Tailscale 拉取） | `cluster=dgx-spark` |
| macbook / mac-studio / vps-1 | 同上 | `cluster=macbook` / `cluster=mac-studio` / `cluster=vps-1` |

- 默认类是 `default: true`，对所有 ServiceMonitor 自动生效，新组件不用自己补 `relabelings`（判据：chart 自带的
  kube-state-metrics ServiceMonitor 没有任何 relabeling，指标照样带 `cluster="homelab"`）。
- ⚠️ `additionalScrapeConfigs` 原样注入，scrapeClasses 不作用于它们，`cluster` / `nodename` 必须逐 target 写。
- ⚠️ Prometheus `externalLabels` 只作用于 remote_write/federation，本地查询看不到，靠它给 homelab 打 `cluster` 无效。
- ⚠️ `cluster` 表示「谁报的这个指标」，不是集群成员：pve 与 storage-106 承载 homelab 的节点 VM，
  也标 `cluster=homelab`；vps-1 是 oracle-k3s 的节点，宿主指标却标 `cluster=vps-1`。
  按 cluster 数节点、算节点内存时要钉 `job="node-exporter"`。

## Log Pipeline

### oracle-k3s → OTel 网关 → Loki（集群内）

2027-01-01 起 oracle 两台节点的日志都由 Fluent Bit 收：同一个 ArgoCD App `fluent-bit-oracle` 装两个 release，
node0（K8s 节点名 `oracle-k3s`）是 `fluent-bit-node0`（values `cloud/oracle/values/fluent-bit-node0.yaml`），
vps-1 见下一节。node0 收容器日志、hubble 两份、apiserver 审计与宿主 auditd：

1. namespace / pod / uid / 容器 / 重启次数取自 `/var/log/pods` 的文件路径，`k8s.node.name` 来自环境变量
2. 只有 node0 这份有只读 pods / namespaces 的 RBAC：kubernetes processor 取 pod 对象，一段 lua 照 k8sattributes 的规则补
   `k8s.deployment.name`（oracle 的流一直有这个标签，以前由 otel-collector 的 k8sattributes 补），用完就删掉 pod 对象
3. 出口处打 `cluster` / `k8s.cluster.name: oracle-k3s`，发到 OTel 网关 `http://otel-gateway.monitoring.svc.cluster.local:4318`
   （缓冲落盘、不限重试）；网关的 `groupbyattrs/fluent-bit` 把会成为 Loki 索引标签的属性提到 resource 上，由网关写 Loki，见 [OTel 网关](#otel-网关oracle)

标签与结构化元数据与 otel-collector 发的逐个相同（少一个没人用的 `observed_timestamp`）。
`otel-collector`（`cloud/oracle/manifests/monitoring/otel-collector-config.yaml`）不再读节点文件，留着抓指标（见 [Metrics Pipeline](#metrics-pipeline)）、
收 OTLP（现在没有调用方）。node0 那份 Fluent Bit 的自身指标也由它抓（job `fluent-bit`、`cluster=oracle-k3s`），
`FluentBit*` 告警两集群共用；vps-1 那份不开指标入口，由 `HostAuditLogMissing` 的心跳兜底。

### edge 节点（vps-1）的日志

`otel-collector` 不上 edge 节点。vps-1 的日志由 Fluent Bit 收（ArgoCD `fluent-bit-oracle`，values `cloud/oracle/values/fluent-bit.yaml`，2027-01-01），
是 oracle 上第一台用 Fluent Bit 的节点（[ADR](../decisions/log-pipeline-otel-gateway-fluent-bit.md)）：宿主 auditd 日志、本节点 pod 日志与 hubble 流量日志。
没有 RBAC、不挂 ServiceAccount token，所以不用 kubernetes processor：namespace / pod / uid / 容器 / 重启次数全取自 `/var/log/pods` 的文件路径，
`k8s.node.name` 由环境变量补。每条记录的字段作为 OTLP 日志属性发到同一个 OTel 网关，网关的 `groupbyattrs/fluent-bit` 把会成为
Loki 索引标签的那些提到 resource 上，Loki 里的标签与结构化元数据与 `otel-collector` 发的逐个相同（少一个没人用的 `observed_timestamp`）。
经集群内网（Cilium 隧道）发送，网关入口按 pod 身份放行，Tailscale ACL 不用改。整条链由 `HostAuditLogMissing` 的 vps-1 心跳把关。

### homelab 的节点日志（Fluent Bit）

2027-01-01 起 homelab 两台节点（`k8s-node`、`k8s-worker-106`）的日志由 Fluent Bit 收（ArgoCD `fluent-bit`，values
`k8s/helm/values/fluent-bit.yaml`，按主机名 `In`），经 Tailscale 发到 node0 的 NodePort 31318。新节点要进 Fluent Bit 的 `In` 名单，
不进就没人收它的日志。原来的 otel-collector 同日让出这两台，它的 ArgoCD App 2027-01-02 退役（要找回：revert 退役提交，
回来的是 0 个 pod 的状态，再 revert 让出节点的那两个提交）。
收的是容器日志、hubble 两份、apiserver 审计（只在 k8s-node 上有）与宿主 auditd，标签与 otel-collector 发的相同。
homelab 的流比 oracle 多出工作负载与 `service_*` 标签（k8sattributes 给的），Fluent Bit 这边由 kubernetes processor 取 pod 对象、
一段 lua 照 k8sattributes 的规则算，`service_name` 同样是「注解 → `app.kubernetes.io/instance` → `name` → 工作负载名」，
所以两种节点上同一个应用的流标签相同。结构化元数据不带镜像名 / tag、由镜像推出的 `service_version`、`k8s_pod_start_time`、
`k8s_cluster_uid`（没人用；要看跑的是哪个镜像查 Prometheus 的 `kube_pod_container_info`）。
发不出去、丢了、缓冲过半由 `FluentBitOutputStalled` / `FluentBitDroppedLogs` / `FluentBitBufferFilling` 报
（`k8s/helm/manifests/monitoring/alerts/otel-pipeline-alerts.yaml`）；它的缓冲满了是丢最早的，不是暂停读取。

### Fluent Bit 配置的约定与坑

三份 values（`k8s/helm/values/fluent-bit.yaml`、`cloud/oracle/values/fluent-bit.yaml`、`cloud/oracle/values/fluent-bit-node0.yaml`）
与 PVE 的模板（`security/host/templates/fluent-bit-host-audit.yaml.j2`）用同一套路径解析、审计时间解析与输出，改一处要同步另外几处。
为什么是 Fluent Bit 加网关见 [ADR](../decisions/log-pipeline-otel-gateway-fluent-bit.md)。

- **首次在一台上启动从哪读**：已有的文件一律从末尾读（`read_from_head: false`），不然会把盘上旧日志整份重发；
  启动之后新出现的文件（新 pod、轮转出的新文件）从头读（`read_newly_discovered_files_from_head` 默认开）。
  读取位置与发送缓冲落在宿主目录（k8s 节点是 `/var/fluent-bit/data`），pod 重建从记下的位置接着读。
- **tail 路径不能匹配轮转出的文件**：只写正在写的那个文件，配 `rotate_wait: 30`（见[审计日志](#审计日志两集群--loki)）。
  代价是 Fluent Bit 停着时发生轮转，停机到轮转之间写进旧文件的行收不到。
- **kubernetes processor 的 `buffer_size: 0`**：默认 32k 装不下带 managedFields 的 pod 对象，cilium agent 这类就拿不到元数据
  （日志里是 `cannot increase buffer`）。
- **审计目录要 `DirectoryOrCreate`**：目录不存在时 tail 每次扫描（10 秒）报一条 `read error`；匹配不到文件则不报。
- **审计事件时间从记录里解析**（`msg=audit(…)`、`requestReceivedTimestamp`），不用读到的时刻：断线后补发的事件时间才对。
- **Fluent Bit 不收自己的日志**（自激），排查看 `kubectl logs`。
- **新增集群内的发送方，先推网关的入口白名单**：白名单（`oracle-monitoring` App）比发送方的 App 晚同步时，发送方被静默丢包，
  缓冲落盘、之后补发不丢，但丢包判定会灌进 hubble-verdicts、触发 `CiliumPolicyDrops`（2027-01-01 node0 上线时灌了约 4 分钟）。
- **对账别按来源数行**：同一流里时间戳与内容都相同的行，Loki 有时只留一份、有时两份都留，换采集端重叠期间按来源分别数行证明不了完整。
  拿一个封闭时间窗里宿主文件的行数对两边的并集，或对 `fluentbit_input_records_total`。
- **换采集端要在对方队列为空时切**：otel-collector 改 exporter 名字会撂下旧名字的落盘队列，里面没发完的不会再发（队列按名字存）。

### OTel 网关（oracle）

2026-12-29 起的汇聚层：采集端把日志、追踪发给它，由它写 Loki（经 `loki-gateway`）和 Tempo；指标不经过它。
全部节点与两台 PVE 宿主的 Fluent Bit、oracle otel-collector 收的应用 OTLP 都经它写入（集群外的经 Tailscale），取舍见 [ADR](../decisions/log-pipeline-otel-gateway-fluent-bit.md)。

- Helm chart `open-telemetry/opentelemetry-collector`、`mode: deployment`、contrib 镜像（与 oracle 采集器同一 digest），
  values `cloud/oracle/values/otel-gateway.yaml`，ArgoCD `otel-gateway` App。只开 OTLP/HTTP `:4318` 与自身指标 `:8888`；
  集群外的采集端经 NodePort 31318（`otel-gateway-external`，`cloud/oracle/manifests/monitoring/monitoring-external.yaml`）进来。
- 只汇聚、不改内容：resource 属性原样透传，Loki 标签与采集端直写时一样。
- 发给 Loki 时按未压缩字节切批，每批 ≤1MiB。☠️ Loki 对单次推送有两道上限：gRPC 接收上限与突发上限（`cloud/oracle/values/loki.yaml`
  文件头，2026-12-29 调到 16MiB / 16MB），超了每次都 503 / 429，重试没用。Loki 内部格式比 OTLP 大：没进索引标签的 resource 属性被复制到每一行上。
  写入速率仍是默认的 4MB/s：采集端断线后回放积压会被限速，网关照样重试，只是排空变慢；调不调高看实际情况。
- 对 Loki 不限重试，队列落盘在 emptyDir（1GiB）：Loki 重启或限流时数据留在队列里，满了再回压给采集端。
  滚动更新换 pod 时，旧队列里没发完的会丢，积压期间别改网关配置。
- 自监控：oracle 采集器的 `prometheus/otel-gateway` 按 pod 抓取，远程写回 homelab；告警在 `k8s/helm/manifests/monitoring/alerts/otel-pipeline-alerts.yaml`，
  Fluent Bit 另有一组。⚠️ 远程写过来的计数器名带 `_total`（直抓的不带，规则两种都认）。网关和采集端自己的日志不进 Loki。
- 入口白名单 `otel-gateway-ingress`（`cloud/oracle/manifests/monitoring/network-policy.yaml`）。

```bash
kubectl --context oracle-k3s -n monitoring get pod -l app=otel-gateway
kubectl --context oracle-k3s -n monitoring logs deploy/otel-gateway --tail=50
```

采集链丢没丢数据，在 Grafana Explore → Prometheus 查：`sum by (cluster, job, exporter) ({__name__=~"otelcol_exporter_send_failed_log_records(_total)?"})`。

### Cilium 流量日志（两集群 → Loki，2026-11-15 起）

`hubble observe` 只能看 agent 环形缓冲里的几分钟（实测 40 秒到 4 分钟），夜间和每周的作业永远看不到。
所以让 agent 把选中的流量写成节点上的 JSON 行，再由上面两条日志管道顺路送进 Loki：

```
Cilium agent（hubble 动态导出器）→ /var/run/cilium/hubble/{flows,verdicts}.log
  → 节点上 Fluent Bit 的 hubble-* 输入（各加 service.name）→ OTel 网关 → Loki，保留 30 天
```

| 流 | 内容 | 用途 |
|----|------|------|
| `{service_name="hubble-flows"}` | 新建连接：TCP 首个 SYN、UDP 首包；排除 kubelet 探针（源是 host）、DNS、cilium-health、SNAT 后的重复记录 | 调用图：`just helm netpol-callgraph [7d] [cluster]` |
| `{service_name="hubble-verdicts"}` | 所有 DROPPED / AUDIT，不套上面的排除规则 | 网络策略取证：`just helm netpol-verdicts [24h] [cluster]` |

- 过滤规则和字段掩码的唯一真相源是两份 Cilium values 的 `hubble.export.dynamic`（`k8s/cilium/values.yaml`、
  `cloud/oracle/values/cilium.yaml`），两份除 oracle 多排除 loki-gateway → loki 外必须一致。
  改它是 manual-helm（`deploy-cilium` + `connect-clustermesh`）；之后 agent 约 60 秒内自动重载，不重启。
- 只留十来个字段，不带 pod labels。非 pod 端靠 identity 号区分：1 host · 2/9 world · 4 health ·
  6 remote-node · 7 kube-apiserver · 8 ingress · ≥16777216 是 CIDR 身份（按 IP 看）。
- ⚠️ 公网目标只有 IP 没有域名：没开 DNS 代理，Hubble 看不到 DNS 应答。
- ⚠️ 调用图的「次数」是观测次数：跨节点连接被源、目的两个节点各记一次，只当量级看。
- ⚠️ 文件在 tmpfs（`/var/run`）：每个导出器 10MB × 3 份轮转，每节点最多占 60MB 内存。
- 自检：节点上 `ls -la /var/run/cilium/hubble/` 有两个 `.log` 且在长；Loki 里
  `{service_name="hubble-flows"}` 有新行。都没有就先看 agent 日志里的 `exporter` 报错。

### 审计日志（两集群 → Loki）

节点上的两份审计文件由同一个 Fluent Bit 读走，各一路 tail 输入，三份 values（`k8s/helm/values/fluent-bit.yaml`、
`cloud/oracle/values/fluent-bit.yaml`、`cloud/oracle/values/fluent-bit-node0.yaml`）要同步改。
只读正在写的那个文件、不带轮转出的旧文件：路径匹配到旧文件的话，Fluent Bit 放掉它之后会当新文件整份重读。

| 流 | 来源 |
|----|------|
| `{service_name="kube-apiserver-audit"}` | apiserver 审计，`/var/log/kubernetes/audit/audit.log`，每行一条 JSON，查询时 `\| json` |
| `{service_name="host-audit", service_instance_id="<节点名>"}` | 宿主 auditd，`/var/log/audit/audit.log`。两台 PVE 不是 K8s 节点，由宿主上单独的 Fluent Bit 送（`security/host/`，2027-01-01 前是 otelcol） |

两条都有 Loki 规则告警，见 [observability-alerting-slo.md](observability-alerting-slo.md)。

### 保留期

默认 7 天，`hubble-flows` / `hubble-verdicts` 30 天，两条审计流 90 天。真相源是 `cloud/oracle/values/loki.yaml`
的 `retention_period` 与 `retention_stream`。

### Loki 标签

Loki 3.x 原生收 OTLP（`/otlp/v1/logs`），把 OTel resource attributes 提升为 stream label。
常用的索引标签（全集现查 `/loki/api/v1/labels`，命令见[常用命令](#常用命令)）：

| Label | 来源 | 示例 |
|-------|------|------|
| `cluster` | resource processor（与 Prometheus 侧一致） | `homelab` / `oracle-k3s` |
| `k8s_namespace_name` | container operator + k8sattributes | `personal-services` |
| `k8s_pod_name` | 同上 | `calibre-web-569cc4444d-rfw67` |
| `k8s_container_name` | 同上；同 pod 多容器各成一路 | `calibre-web` / `permission-fixer` |
| `k8s_deployment_name` | k8sattributes（换成 Fluent Bit 的 homelab 节点由 lua 照同样规则算）；其余工作负载是同名规律的 `k8s_statefulset_name` / `k8s_daemonset_name` / `k8s_cronjob_name` / `k8s_job_name` | `calibre-web` |
| `service_name` | OTel resource attr（SDK 上报的服务；Cilium 流量日志与审计日志由 filelog 写死） | `calibre-web` / `hubble-flows` |
| `service_instance_id` | 只对 `host-audit` 有意义：节点名 | `k8s-node` |

`k8s.node.name`、`log.iostream` 等在 structured metadata 里，不是索引标签，用管道过滤：
`{k8s_namespace_name="x"} | log_iostream="stderr"`。

☠️ **管道里的标签正则不一定整串匹配**（Loki 3.6：`pkg/logql/log/filter.go` 的 `simplifyConcat` 不区分标签和行）。
`| x=~"…"` / `| x!~"…"` 的正则只要能拆成「`.*` + 一个字面量（+ 一组多选）」，就被换成**包含**匹配，两头的锚点都丢：
`binary=~".*/sh"` 命中 `/usr/share/grafana/bin/grafana`，`.*/(sh|bash)` 命中 `/usr/bin/sha1sum`，`foo.*` 也命中 `xfoo`。
`!~` 的排除项同样被放大，结果是漏报。`{…}` 流选择器走索引匹配，不受影响；纯字面量（`"/bin/sh"`）按整串相等比较。
本意是整串匹配时补上另一头的锚：`.*X` 写成 `.*X$`，`X.*` 写成 `^X.*`。简化器不认识 `^`、`$`，整条会回退到
`^(?:…)$` 锚定的正则。本意就是「包含」的写成 `.*X.*`。

Fluent Bit 的读取位置记在宿主目录，重启后从记下的位置续读；首次在一台上启动只读新写的行（见 [Fluent Bit 配置的约定与坑](#fluent-bit-配置的约定与坑)）。

## 应用日志接入模式

新服务接日志前先对一遍这四种，多数是模式 A、零配置。

### 模式 A：标准 stdout/stderr（推荐）

应用写 stdout/stderr，容器运行时落到 `/var/log/pods/<namespace>_<pod>/<container>/*.log`，filelog 自动采集。
查询：`{k8s_namespace_name="personal-services", k8s_container_name="it-tools"}`

### 模式 B：文件日志 + log-exporter sidecar

☠️ 这个模式的失败是静默的，不验证等于没加：tail 的文件在镜像里不存在时，`tail -F` + `2>/dev/null` 永久无输出，
无告警无报错。当前没有在用的实例，唯一用过的 calibre-web 就是因此删掉的。

只给日志只写容器内文件、不写 stdout 的应用用。⚠️ 别按镜像血统预设：linuxserver.io 系列（含 Calibre-Web）
如今输出 stdout。先看 `kubectl logs` 有没有东西，有就用模式 A。做法是同 Pod 加一个 `busybox` sidecar，
共享应用的 volume，`tail -F` 到自己的 stdout：

```yaml
- name: log-exporter
  image: busybox
  command: ["sh", "-c", "tail -F /path/to/app.log 2>/dev/null"]
  resources:
    requests: {cpu: 1m, memory: 8Mi}
    limits: {memory: 16Mi}
  volumeMounts:
    - name: <shared-volume-name>
      mountPath: /path/to/log/dir
      readOnly: true
```

```bash
# 加之前：主容器 stdout 确实是空的？（不空就用模式 A）
kubectl --context <ctx> logs -n <ns> <pod> -c <app-container> --tail=20
# 找实际日志路径（会随上游版本变，别照抄常量）
kubectl --context <ctx> exec -n <ns> <pod> -c <app-container> -- find / -name "*.log" 2>/dev/null | grep -v proc
# 加完必做：sidecar 自己有输出吗？空 = tail 的路径不对，不是「还没有日志」
kubectl --context <ctx> logs -n <ns> <pod> -c log-exporter --tail=5
```

再到 Grafana Explore → Loki 查 `{k8s_namespace_name="<ns>", k8s_container_name="log-exporter"}`，无数据 = 没接上。

### 模式 C：OTel SDK 直推（结构化日志 / 追踪）

自研服务在代码里集成 OTel SDK，经 OTLP 直推本集群 collector，带 traceID/spanID，Grafana 里能
Loki ↔ Tempo 联动。要改代码或 Dockerfile，适合新服务。环境变量模板见 [Traces Pipeline](#traces-pipeline)。

SDK：Go `go.opentelemetry.io/otel`（`otlptracegrpc`、`otelhttp`）· Java (Spring Boot) `opentelemetry-javaagent.jar`
（零代码，`ENV JAVA_TOOL_OPTIONS="-javaagent:/otel/opentelemetry-javaagent.jar"`）· Node.js `@opentelemetry/sdk-node`
（`@opentelemetry/auto-instrumentations-node`）· Rust `opentelemetry-otlp`（`tracing-opentelemetry`、`tonic`）。

### 模式 D：已有 Prometheus exporter 的应用

指标走抓取，日志照模式 A/B 走 filelog，两者并行，无需特殊配置。

## Metrics Pipeline

### oracle-k3s → homelab Prometheus（OTel 推送）

collector（同一份 `otel-collector-config.yaml`）抓本集群的 exporter，经 `resource`（打 `cluster: oracle-k3s`）
→ `batch` → `prometheusremotewrite` 跨 Tailscale 推到 `http://100.94.186.7:31090/api/v1/write`，不需要 prometheus-agent。

| Receiver | Target | Interval | 备注 |
|----------|--------|----------|------|
| `prometheus/node-exporter` | `10.0.0.26:9100`（hostNetwork） | 15s | |
| `prometheus/kube-state-metrics` | `kube-state-metrics.monitoring.svc:8080` | 30s | |
| `prometheus/cloudflared` | `cloudflared-metrics.cloudflare.svc:2000` | 30s | |
| `prometheus/external-secrets` | `external-secrets-metrics.external-secrets.svc:8080` | 30s | |
| `prometheus/external-dns` | `external-dns.external-dns.svc:7979` | 30s | |
| `prometheus/cilium-envoy` | `cilium-envoy.kube-system.svc:9964` | 30s | keep 正则只留 RED SLI 指标 |
| `prometheus/opencost` | `opencost.opencost.svc:9003` | 60s | `honor_labels: true` |
| `prometheus/cadvisor` | `10.0.0.26:10250/metrics/cadvisor` | 60s | https + SA token，见下 |
| `prometheus/clustermesh` | `clustermesh-apiserver-metrics.kube-system.svc:9964` | 60s | 只 keep `cilium_kvstoremesh_remote_cluster*` |
| `prometheus/trivy-operator` | `trivy-operator.trivy-system.svc:8080` | 60s | |
| `prometheus/readlist` | `readlist.personal-services.svc:8080` | 300s | 数据一天才变一次 |
| `prometheus/tetragon` | `tetragon.tetragon.svc:2112` | 60s | 只 keep 告警用的三个指标 + `build_info`；静态打 `node=oracle-k3s` 与 homelab 的 ServiceMonitor 对齐 |
| `prometheus/hubble` | `hubble-metrics.kube-system.svc:9965` | 60s | 只 keep `hubble_drop_total` / `hubble_policy_verdicts_total`；消费者是 `alerts/cilium-policy-alerts.yaml` 与 `just helm netpol-audit` |
| `prometheus/argocd` | pod 发现：`argocd` ns 里 application-controller 的 `metrics`(8082) 端口 | 60s | 只 keep `argocd_app_info` / `argocd_cluster_connection_status`；ArgoCD 是 manual-helm，不开 chart 的 metrics Service |
| `prometheus/apiserver` | `kubernetes.default.svc:443/metrics` | 60s | https + SA token + 投射 CA 真校验；只 keep `apiserver_request_total` / `…_terminations_total` / sli 直方图的 `le=1`、`+Inf` 两个桶（该端点几万行，留下约 3%）；2026-12-30 起另留 k3s 自身的内存（`process_resident_memory_bytes`、`go_gc_heap_{live,goal}_bytes`、`go_gc_gomemlimit_bytes`、GC 占的 CPU，两个计数器到 Prometheus 里被 otel 改名为 `go_cpu_classes_gc_cpu_seconds_total` / `go_cpu_classes_cpu_seconds_total`）、`apiserver_resource_objects` 和 kine 的 `kine_sql_time_seconds`（留 `le=1.024` 起的四个桶与 `+Inf`，12-31 前只留 `1.024`），新增的序列远少于原有三族；2026-12-31 起再留 `process_start_time_seconds`、`process_cpu_seconds_total`、`apiserver_storage_size_bytes`，给 k3s 重启、kine 慢语句、node0 库锁的告警用（[ADR](../decisions/oracle-node0-kine-db-mlock.md)）。k3s 所有组件在一个进程里，这就是 node0 上 k3s-server 的内存曲线（[ADR](../decisions/oracle-node0-zram-swap.md)）；homelab 那边按名丢，这几族本来就有；ClusterRole 需 `nonResourceURLs: ["/metrics"]`；job 名 `apiserver` 与 homelab 一致，使 chart 的 `KubeAPIInstanceUnreachable` 自动覆盖 oracle。成本见表下 |

`prometheus/cadvisor` 直连 kubelet：

- ClusterRole 必须含 `nodes/metrics`，只给 `nodes` 会 403（kubelet 自己做 SubjectAccessReview，`kubectl auth can-i` 在这里会误报 yes）。
- `insecure_skip_verify: true`：k3s kubelet 服务证书自签，且 SAN 不含节点 IP。
- keep 正则只留少数容器指标（清单与各自的消费者写在配置里正则旁的注释），并 drop `container=""` 的 Pod 级汇总。
- 不够给 OpenCost 当 Prometheus 数据源（缺 `container_fs_*` / `container_network_*`），见 [cost-and-rightsizing.md](cost-and-rightsizing.md)。

`prometheus/apiserver` 的成本（2026-11-22 滚动前后同口径对比）：collector 的 CPU 与 CFS 节流没有变化，RSS 均值多了几十 Mi
（151 → 197Mi），30 分钟与 9 小时的均值持平，没有随时间增长，离 768Mi limit 很远。

- ⚠️ 对照不干净：旧 pod 已跑数天、新 pod 刚起，RSS 增量不能严格归因给这条抓取，只能说量级吻合（每分钟解析几万行再丢掉 97%）。
  要精确归因就临时去掉这条 receiver 重滚一次，取同样窗口再比。
- 量这条抓取留下多少序列，看该 job 的 `scrape_samples_post_metric_relabeling`；Prometheus 的 head series 总数随其它序列波动，不能拿来做差。

### homelab Prometheus（集群内抓取）

kube-prometheus-stack 原生抓取，`scrapeClasses` 默认类打 `cluster: homelab`。采集面按消费者裁剪过
（`values/kube-prometheus-stack.yaml` 末尾 `kubelet` / `kubeApiServer` 的 `serviceMonitor.metricRelabelings`）：

- ☠️ k3s 的 apiserver 与 kubelet 是同一个进程，kubelet 的 `/metrics` 吐出整个进程的 registry，全套
  `apiserver_*` / `etcd_*` 会被抓两遍。所以 kubelet 侧整族 drop `(apiserver|etcd)_.*`，apiserver 侧另 drop 7 族
  无 rule、无面板引用的 histogram；保留 `apiserver_request_sli_duration_seconds_bucket`（`kube-apiserver-histogram.rules`
  两条 recording rule 在用）。
- ⚠️ 两个 key 的 chart 默认 `metricRelabelings` 不是空的，list 是整体覆盖，所以默认值原样抄进来再追加
  （当前抄自 chart 87.6.0），升 chart 时要重新比对。
- ⚠️ 面板查的是 recording rule 输出（`cluster_quantile:...`），不受影响；但原始 bucket 已无法 ad-hoc 查询。

判据、被否决的选项、验证方法与前后数值见 [decisions/prometheus-series-reduction.md](../decisions/prometheus-series-reduction.md)。

`additionalScrapeConfigs`（`100.x` 地址都经 Tailscale）：

| Job | Target | Labels / 备注 |
|-----|--------|---------------|
| `node-exporter-metal-nodes` | `192.168.50.106:9100`（storage-106）· `192.168.50.4:9100`（pve） | `cluster=homelab`；pve 的 `nodename` 是 `proxmox-pve` |
| `node-exporter-dgx-spark` | `100.97.87.120:9100` / `100.67.164.92:9100` | `cluster=dgx-spark` |
| `node-exporter-macbook` | `100.97.3.5:9100`（M3） | `cluster=macbook` / `nodename=mbp-m3-pro`；`metric_relabel_configs` 把 `omlx_*` 改名 `omlx_alltime_*` |
| `node-exporter-mac-studio` | `100.98.220.75:9100` | `cluster=mac-studio` / `nodename=mac-studio`；YAML 锚点共用同一条改名规则 |
| `node-exporter-vps-1` | `100.127.205.116:9100`，30s | `cluster=vps-1` / `nodename=vps-1`；`node_uname_info` 自带的系统主机名被改名为 `exported_nodename`。消费它的规则：`MetalNodeFilesystemLow/Critical` 与 `alerts/egress-proxy-alerts.yaml`，抓不到由 `TargetDown` 报 |
| `macmon` | 每台 Mac 的 `:9090` | 同上；`metric_relabel_configs` 丢掉坏读数（见下） |
| `omlx-status` / `omlx-models` | 每台 Mac 的 `:8000` 一个 target，relabel 进 `?target=`，实际抓 `json-exporter.monitoring.svc:7979/probe` | 同上，`instance` = Mac 的 URL |
| `smartctl-storage-106` / `smartctl-proxmox-pve` / `smartctl-dgx-spark` | `:9633`，120s | `nodename` 与 node-exporter job 对齐 |
| `cf-analytics-exporter` | `cf-analytics-exporter.monitoring.svc:9901`，60s | `cluster=homelab`；指标含义见 [public-traffic-analysis.md](public-traffic-analysis.md) |
| `dgx-inference` | DGX 推理引擎 `/metrics`；target、端口、引擎以 values 里该 job 的注释为准 | `cluster=dgx-spark`。☠️ 端口与指标前缀随上游换栈而变（现在是 TensorFold 的 `tensorfold:*`，之前是 `vllm:*`），过期不报错，只是 target 掉线、规则恒空；告警/面板对新旧前缀取 `or` 并集。job 名刻意中性，换引擎不用改 |

改抓取 / relabel（`values/kube-prometheus-stack.yaml`）只能经 GitOps 生效，push 前在本机验证：从 values 里取出**真实的 job 块**，
起一个一次性 Prometheus 去抓一份**事先抓下来**的 `/metrics`，再比 `/api/v1/label/__name__/values`。两个坑都会产出
「规则什么也没匹配」一样的空结果：① Docker Desktop 的 VM 到不了 Tailscale 的 `100.64/10`，先经 ssh 把 `/metrics` 抓回本机、
目标写 `host.docker.internal:<port>`；② Prometheus 3.x 拒收 `application/octet-stream`（`python3 -m http.server` 发的就是它），
只在测试配置里加 `fallback_scrape_protocol: PrometheusText0.0.4`。target 健康状态第一次抓取前是 `unknown`，要轮询到 `up`。

### 外部主机（metrics-only）

- **vps-1**（公网 VPS，兼 oracle-k3s 的 edge 节点）：Ubuntu 自带的 `prometheus-node-exporter`，**只监听 Tailscale 地址**，部署与验收见
  [cloud/vps-1/README.md](../../cloud/vps-1/README.md)（`just vps-ansible node-exporter`）。ACL 放行 k8s-node / worker → `:9100`
  （[tailscale-network.md](tailscale-network.md) 的 grant 表）。判断「这台机是不是被超卖」看 `node_cpu_seconds_total{mode="steal"}`
  与 `node_pressure_cpu_waiting_seconds_total`：两者长期为 0 就是没抢。⚠️ 补丁重启后 node_exporter 要等 tailscaled 给出地址才绑得上
  （unit 里 `Restart=always`），`just vps-ansible verify` 会核它能抓。

- **dgx-spark**（2× GB10）：node_exporter 在 `nv-dgx-spark` 仓库用 `make node-exporter-deploy` 部署（docker
  `--net=host --pid=host`）。看板「DGX Spark / Node Exporter」。DGX 是共享进来的节点，不归本仓 Tailnet ACL 管（策略在对方 tailnet）。
- **macbook**（M3 Pro 笔记本）：node_exporter 是预编译 `darwin-arm64` 二进制 `~/.local/bin/node_exporter`
  （不走 Homebrew，剧本从 GitHub 下载并校验 sha256），LaunchAgent `com.prometheus.node_exporter.plist`
  拉起，只听 Tailscale 地址与回环的 `:9100`，无 sudo。SSH `ssh -i ~/.ssh/vgio matthew@100.97.3.5`。⚠️ 它无头常开（`pmset disablesleep`），
  `TargetDown` 响了就是真故障，别当睡眠抖动 silence；`omlx-*` 挂而 `node-exporter-macbook` 活 = Mac 在、OMLX 不在
  （排查见 [omlx-inference-metrics.md](omlx-inference-metrics.md) 陷阱第 4 条）。
- **mac-studio**（M5 Max / 128G 台式机）：链路与 macbook 相同。SSH `ssh -i ~/.ssh/vgio matstudio@100.98.220.75`
  （⚠️ 用户名是 `matstudio`）。`just power` 给它加了 `pmset autorestart 1`（断电恢复后自己开机），所以它在
  `NodeRebooted` 覆盖面里，macbook 不在。看板与 macbook 共用（「Mac / Node Exporter」「Mac OMLX 推理」，顶部选机器）。
- 各台 Mac 同一套 Ansible `macbook/ansible/`，配方带主机名只跑那台（如 `cd macbook/ansible && just node-exporter mac-studio`），
  GUI-only 步骤在其 README。
  - 功耗/温度/风扇来自 macmon（`cd macbook/ansible && just macmon`，LaunchAgent `:9090`，无 sudo）→ job `macmon`
    →「Mac / Node Exporter」的「🌡️ 功耗 / 温度」行；Darwin 版 node_exporter 没有温度/功耗指标。
    整机功耗是 SMC `PSTR`（SoC 侧，不是墙插功率）。☠️ 哪些读数可信因机器而异，新机先压测一次：
    Studio 的 CPU/内存/ANE 功耗恒为 0（满载也是 0，是读不到），所以抓取时对所有 Mac 一起丢，面板只拆「整机 / GPU / 其余」；
    macbook（M3 Pro）的 CPU 功耗其实是真的，也被这条一起丢了。macbook 的 GPU 温度只在 GPU 醒着时才有（空闲时系列消失，
    不是故障），看它的 CPU 温度。口径与压测数字见 `macbook/ansible/playbooks/macmon.yaml` 文件头。
  - OMLX 推理计数器经 node_exporter 的 textfile collector 吐出，抓取时改名 `omlx_alltime_*`。部署要跑两个配方，
    少一个不报错、指标静默不出现，见 [omlx-inference-metrics.md](omlx-inference-metrics.md)（唯一真相源）。
  - ☠️ 再加一台 Mac 要改五处，漏哪处都不报错：inventory（`macbook/ansible/inventory.yaml`）· Tailscale ACL 的别名与 grant
    （`tailscale/terraform/main.tf`，先 `just apply`，否则上线即抓取超时）· 新的
    `node-exporter-<mac>` job 挂上 `*omlx_alltime_rename` · `omlx-*` 两个 job 各加一个 target ·
    「Mac / Node Exporter」面板里写死的 job 正则（常开的台式机另把 job 加进 `NodeRebooted`）。功耗/温度再加两处：
    inventory 的 `macmon` 组 + `macmon` job 的一个 target（先在那台上压测一次，看哪些读数是坏的）。
- **SMART 磁盘健康**：Linux 裸机跑 `smartctl_exporter`（`:9633`）。storage-106 + pve（amd64）走
  `cd proxmox/ansible && just node-exporter`（同一 playbook 装 node_exporter + smartctl_exporter）；DGX ×2（arm64）在
  `nv-dgx-spark` 仓库跑 `make smartctl-exporter-deploy`，不是容器（`quay.io/...` 镜像只有 amd64，`linux-arm64`
  二进制在控制机下载后 SSH 分发）。macbook 无 SMART（Apple Silicon 内置 NVMe 不暴露标准属性）。看板在 Grafana
  `Hardware` 文件夹。
  - ⚠️ 指标名（v0.14.0）写错，面板静默空白：磁盘温度是 `smartctl_device_temperature{temperature_type="current"}`
    （NVMe+SATA 统一），不是 `smartctl_device_temperature_celsius`。SSD 磨损：NVMe 用 `100 - smartctl_device_percentage_used`；
    SATA 用 `smartctl_device_attribute{attribute_value_type="value", attribute_name=~"Media_Wearout_Indicator|Wear_Leveling_Count|SSD_Life_Left|Percent_Lifetime_Remain"}`
    （`"value"` = 归一化，100 = 新），旧名 `smartctl_attr_normalized_value` 已不存在。

## Traces Pipeline

oracle 的 collector 开 OTLP receiver（gRPC `:4317` / HTTP `:4318`），应用发给 ClusterIP
`otel-collector.monitoring.svc`，collector 打 `cluster` 后经 OTel 网关（`otlp_http/gateway`）转给 `tempo.monitoring.svc.cluster.local:4317`。
管道：`otlp → memory_limiter → resource → batch → otlp_http/gateway`。
⚠️ homelab 没有接应用 OTLP 的入口：节点日志 2027-01-01 换成 Fluent Bit（它不开 OTLP 输入），兼收 OTLP 的 otel-collector
2027-01-02 退役（换之前两集群节点采集器的 OTLP 接收端 7 天没收到过任何数据）。homelab 的应用要上追踪，先加入口。

采样在应用 SDK 侧做 head sampling（`parentbased_traceidratio`，0.1）。`cluster` 由 collector 统一打，应用不用设。
接入模板：

```yaml
env:
  - name: OTEL_SERVICE_NAME
    value: "<service-name>"
  - name: OTEL_EXPORTER_OTLP_ENDPOINT
    value: "http://otel-collector.monitoring.svc.cluster.local:4318"   # 只在 oracle-k3s 有；gRPC 用 :4317
  - name: OTEL_EXPORTER_OTLP_PROTOCOL
    value: "http/protobuf"
  - name: OTEL_TRACES_SAMPLER
    value: "parentbased_traceidratio"
  - name: OTEL_TRACES_SAMPLER_ARG
    value: "0.1"
  - name: OTEL_RESOURCE_ATTRIBUTES
    value: "deployment.environment=prod,service.namespace=<namespace>"
```

Grafana 的 Tempo 数据源是 `http://100.107.166.37:31320`（oracle `tempo-query-external`），已配 tracesToLogs
（按 traceID 过滤）、tracesToMetrics、nodeGraph、serviceMap。

## 跨集群 NodePort

| 集群 | Service | NodePort | 用途 |
|------|---------|----------|------|
| homelab | `prometheus-otlp-external` | 31090 | 收 oracle collector 的 remote_write |
| oracle-k3s | `otel-gateway-external` | 31318 | 收 homelab 节点与 PVE 宿主的日志（OTLP/HTTP，2026-12-30 起） |
| oracle-k3s | `loki-gateway-external` | 31080 | Grafana 日志查询口（写入只放 OTel 网关，2027-01-02 起） |
| oracle-k3s | `tempo-query-external` | 31320 | Grafana 追踪查询口（3200/HTTP） |

清单：`k8s/helm/manifests/monitoring/monitoring-external.yaml`（homelab）·
`cloud/oracle/manifests/monitoring/monitoring-external.yaml`（oracle）。

- ⚠️ homelab 侧已没有 Loki/Tempo 的 NodePort，别在 `k3s-homelab` 里找。
- oracle 的三个口在入口白名单后面（`cloud/oracle/manifests/monitoring/network-policy.yaml`），新的发送方或查询方要先加进去。
- oracle 的 kube-state-metrics NodePort（31082）不再用于跨集群抓取：collector 在集群内经 ClusterIP 抓。

## Grafana Dashboards

- 4 个 Loki 看板（`k8s/helm/manifests/monitoring/dashboards/grafana-dashboards.yaml`），都有 `cluster` 下拉：
  `k8s-logs-overview` · `k8s-logs-pod` · `k8s-logs-errors` · `k8s-logs-search`。变量 `cluster` =
  `label_values(cluster)`，multi + includeAll，`allValue: ".+"`；LogQL 一律 `{cluster=~"${cluster}", ...}`。
- 多集群资源总览（`uid: k8s-multicluster-overview`，`dashboards/multicluster-overview-dashboard.yaml`）：节点、Pod、
  工作负载健康与容器用量对 limit，变量 `cluster` / `namespace` / `phase`。「📦 容器资源使用」行有两张按容器取 TOP10
  的面板，红线对齐告警：CPU 节流率 25%（`ContainerCPUThrottlingSustained`）、内存 RSS / Limit 80%（`ContainerMemoryNearLimit`）。
  - ⚠️ RSS 面板与左边的 working_set 面板口径不同，并排就是为了看差别：working_set 含页缓存，对 mmap/文件重的负载
    显著偏高（[records/2026-08-30-memory-alert-page-cache-false-alarm.md](../records/2026-08-30-memory-alert-page-cache-false-alarm.md)）。
  - ⚠️ 没设 CPU limit 的容器在节流面板里整个缺席：cAdvisor 只为有 quota 的容器吐 `container_cpu_cfs_*`，是无数据，不是节流为 0。
- 没有 Cloudflare 隧道看板，隧道能看到什么见 [cloudflare-tunnel-observability.md](cloudflare-tunnel-observability.md)；
  入口层 RED 指标来自 Cilium Envoy（[observability-alerting-slo.md](observability-alerting-slo.md)）。
- 看板加载：Grafana 的 `grafana-sc-dashboard` sidecar watch `monitoring` ns 里带 `grafana_dashboard: "1"` label 的
  ConfigMap，增改即热重载、删除即移除，`data` 的 key 必须以 `.json` 结尾。这些 ConfigMap 由 ArgoCD
  `monitoring-dashboards` App 管理。

### ☠️ chart 内置 mixin 看板选 `oracle-k3s` 恒为空（已知、刻意，不是故障）

kube-prometheus-stack 自带的 Compute Resources / Namespace(Pods) / Pod / Node 看板（开了
`sidecar.dashboards.multicluster.global.enabled`，所以有 `$cluster` 下拉）查的是
`node_namespace_pod_container:*` 这类录制规则，规则选择器写死 `{image!="", job="kubelet", metrics_path="/metrics/cadvisor"}`。
oracle 的容器指标经 OTel 进来，是 `job="kubelet-cadvisor"` 且没有 `metrics_path`，永远匹配不上；往 keep 正则加指标也没用。

- ⚠️ 别靠改 job 名去「修」：`kubelet-cadvisor` 是 `values/kube-prometheus-stack.yaml` 里 disable `KubeletDown`、自建版本
  硬写 `cluster="homelab"` 的前提（设计说明在那里）；而且 mixin 还依赖一大批没进 keep 正则的 `container_network_*` /
  `container_fs_*`，改了也只有 CPU/内存有数，半残比明确的空更难排查。
- oracle 的容器视图看自建的多集群资源总览（查原始 `container_*` 指标 + `cluster=~"$cluster"`），或在 Explore 直接查。

## Troubleshooting

### 常用命令

```bash
# 采集端状态与日志
kubectl --context oracle-k3s  -n monitoring get ds otel-collector     # oracle 的指标与集群内 OTLP
kubectl --context oracle-k3s  -n monitoring get ds fluent-bit            # Fluent Bit（oracle 的 vps-1）
kubectl --context oracle-k3s  -n monitoring get ds fluent-bit-node0      # Fluent Bit（oracle 的 node0）
kubectl --context k3s-homelab -n monitoring get ds fluent-bit            # Fluent Bit（homelab 的两台节点）
kubectl --context k3s-homelab -n monitoring logs daemonset/fluent-bit -f
kubectl --context oracle-k3s  -n monitoring logs daemonset/otel-collector -f
```

LogQL（Grafana Explore → Loki）：某 ns 全部日志、按容器名过滤（同 pod 的 sidecar 是独立一路）、错误聚合：

```logql
{k8s_namespace_name="personal-services"}
{k8s_namespace_name="personal-services", k8s_container_name="permission-fixer"}
{k8s_namespace_name=~".+"} |~ "(?i)(error|exception|fatal|panic)"
```

命令行查 Loki：它在 oracle，镜像里没有 shell，`kubectl exec` 会失败；把 stderr 吞掉时空输出看起来就像「没数据」。走 port-forward：

```bash
kubectl --context oracle-k3s -n monitoring port-forward svc/loki 33100:3100 >/dev/null 2>&1 &
curl -s --retry 15 --retry-delay 1 --retry-connrefused http://localhost:33100/loki/api/v1/labels
```

大范围查询要按天切开。oracle 上的 Loki 是 512Mi 的单实例，被多天的 Tetragon 整段扫描打到 OOMKill 过，
所以设了 `max_query_bytes_read: 1GB`（`cloud/oracle/values/loki.yaml`）：Loki 按索引统计预估读取量，超了就在执行前拒掉，
报 `the query would read too many bytes`。Tetragon 的流量最大，7 天以上整段扫描一定会被拒。
先看一个选择器一段时间有多大：`curl -s -G localhost:33100/loki/api/v1/index/stats --data-urlencode 'query={k8s_namespace_name="tetragon"}' --data-urlencode "start=$(( $(date +%s) - 86400 ))000000000"`。

### 日志在 Loki 里是 `unknown_service`、没有 namespace/pod 标签

Fluent Bit 发来的字段是日志属性，要由网关的 `groupbyattrs/fluent-bit` 提到 resource 上才成为 Loki 的索引标签。

- 查：`{service_name="unknown_service"}` 的行在结构化元数据里有没有 `k8s_namespace_name` / `k8s_pod_name`，有就是这个原因。
- 修：对照 `cloud/oracle/values/otel-gateway.yaml` 里 `groupbyattrs/fluent-bit` 的键表（新加的标签要两边一起加）。

### Loki 收不到日志

Loki 在 oracle，两集群的发送方都可能出问题：

1. 在 homelab 节点上测连通性：写入口 `curl http://100.107.166.37:31318/v1/logs`（OTel 网关，两台都能连），
   查询口 `curl http://100.107.166.37:31080/`（只在 k8s-node 上测：31080 只对 Grafana 所在的这台和运维终端开），返回 HTTP 状态码而不是超时即通。
2. oracle 侧 NodePort 在不在：`kubectl --context oracle-k3s -n monitoring get svc loki-gateway-external`。
3. 发送方：各节点上的 Fluent Bit（`kubectl --context <k3s-homelab 或 oracle-k3s> -n monitoring logs daemonset/fluent-bit | grep -E 'error|warn'`，
   oracle 的 node0 是 `daemonset/fluent-bit-node0`；对照 `FluentBit*` 告警）。`connection timeout` 多半是网络策略静默丢包：
   新加的发送方要同时在自己的出口策略和网关的入口策略里（两者常在不同的 ArgoCD App，同步有先后，先到的那几分钟会超时重试）。
4. 换了发送方（新机器、新 Tailscale 地址）：它在不在 oracle 的入口白名单里（`cloud/oracle/manifests/monitoring/network-policy.yaml`）。

### Prometheus 里没有 oracle 指标

oracle 的指标是推过来的，查 collector：

1. `kubectl --context oracle-k3s -n monitoring logs daemonset/otel-collector --tail=30`；`Failed to scrape Prometheus endpoint` = pod 内够不着那个 target。
2. Grafana Explore → Prometheus：`count by (cluster, job) ({cluster="oracle-k3s"})`
3. Tailscale 连通：`kubectl --context oracle-k3s run tailnet-check --rm -i --restart=Never --image=busybox:1.36 -- wget -qO- -T 10 http://100.94.186.7:31090/api/v1/status/runtimeinfo`
   （⚠️ 别 exec 进 otel-collector 跑：contrib 镜像是 distroless，没有 wget 也没有 sh，加了 `2>/dev/null` 就只剩空输出，像是网不通）

### homelab 指标缺 `cluster` 标签

确认 `k8s/helm/values/kube-prometheus-stack.yaml` 的 `prometheusSpec.scrapeClasses` 有默认类且其 `relabelings` 打
`cluster: homelab`；`additionalScrapeConfigs` 的 job 要逐 target 写。见 [Cluster Label Strategy](#cluster-label-strategy)。

### otel-collector 配置改了不生效

正常情况下不会发生，不用手动 rollout restart。oracle collector 的配置由 `cloud/oracle/manifests/` 下 kustomize 的
`configMapGenerator` 生成：ConfigMap 名带内容哈希，并自动重写 DaemonSet 的 volume 引用，内容一变 DaemonSet
就滚动，改 `otel-collector-config.yaml` 后 push 即可。

☠️ 这份配置必须留在 `configMapGenerator` 里。改回普通 ConfigMap 资源，「ConfigMap 变了 pod 不重启」的静默失败
立刻回来，而 ArgoCD 照样 Synced/Healthy。经过见
[records/2026-08-02-oracle-otel-config-not-reloaded.md](../records/2026-08-02-oracle-otel-config-not-reloaded.md)。

```bash
# 怀疑没生效时核对：ConfigMap 名应带哈希后缀，且 DaemonSet 引用的就是它
kubectl --context oracle-k3s -n monitoring get cm | grep otel-collector-config
kubectl --context oracle-k3s -n monitoring get ds otel-collector \
  -o jsonpath='{.spec.template.spec.volumes[?(@.name=="config")].configMap.name}{"\n"}'
```

## 历史决策与 Tradeoff

| 决策 | 选择 | 原因 |
|------|------|------|
| 采集层 | OTel Collector DaemonSet；2027-01-01 起节点日志换成 Fluent Bit | 取代 Promtail；logs/metrics/traces 统一 OTel 语义。换 Fluent Bit、加网关的理由见 [ADR](../decisions/log-pipeline-otel-gateway-fluent-bit.md) |
| 日志传输 | OTLP HTTP → Loki `/otlp` | `loki` exporter 在 contrib v0.145.0 已移除；OTLP 是 Loki 3.x 原生协议 |
| 追踪传输 | OTLP gRPC → Tempo :4317 | gRPC 双向流更适合 trace；2026-12-30 起采集端用 OTLP/HTTP 发给 OTel 网关，由网关用 gRPC 写 Tempo |
| 文件日志 | log-exporter sidecar，当前无实例 | 前提「linuxserver.io 镜像不写 stdout」已不成立，模式保留备用 |
| 看板管理 | ConfigMap + ArgoCD | 不依赖 Grafana DB，重建集群无损 |
| 标签 | OTel 语义标签 | 与 Grafana Labs 官方看板兼容，无需自定义映射 |
| 内存保护 | `memory_limiter` | 防 collector OOM，背压式流控；限值见两侧配置 |

collector 选型见 [decisions/otel-2026-alignment.md](../decisions/otel-2026-alignment.md)。

## 相关文件索引

- 节点日志（Fluent Bit）：`k8s/helm/values/fluent-bit.yaml`（homelab）· `cloud/oracle/values/fluent-bit-node0.yaml`（node0）·
  `cloud/oracle/values/fluent-bit.yaml`（vps-1）· `argocd/applications/fluent-bit.yaml`、`fluent-bit-oracle.yaml` · 网络策略在两侧 `manifests/fluent-bit/`
- oracle collector（指标与 OTLP）：`cloud/oracle/manifests/monitoring/otel-collector-config.yaml`（管道）· `otel-collector.yaml`（RBAC/DS）
- OTel 网关：`cloud/oracle/values/otel-gateway.yaml` · `argocd/applications/otel-gateway.yaml`（chart 版本）· 告警 `k8s/helm/manifests/monitoring/alerts/otel-pipeline-alerts.yaml`
- Prometheus 抓取与 Grafana 数据源：`k8s/helm/values/kube-prometheus-stack.yaml`
- Loki / Tempo：`cloud/oracle/values/loki.yaml`（promtail 已关）· `cloud/oracle/values/tempo.yaml`
- 跨集群 NodePort：两侧的 `monitoring-external.yaml`（见上表）
- 看板：`k8s/helm/manifests/monitoring/dashboards/` · `argocd/applications/monitoring-dashboards.yaml`
