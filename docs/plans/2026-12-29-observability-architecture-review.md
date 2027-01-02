# 可观测性架构重评：从需求出发，按一手资料逐项定

> 日期: 2026-12-29
> 状态: 📐 只有设计（本文只做评估，不改任何配置；逐项待拍板，见 §7）
> 结论: 告警核心留在 homelab（P1）。不换 Prometheus，不换 Loki。OTel 网关只在做 ⑤ 或 ⑥ 时加。改进集中在六处：
>       ① 观测系统自监控（oracle 采集器、Loki 的自身指标与丢弃告警）；
>       ② SLO 窗口不超过指标保留期；
>       ③ oracle 的指标改由 Prometheus agent 转发，带磁盘 WAL；
>       ④ 采集器升级，并在源头减量；
>       ⑤ 审计类日志在集群外另存一份，放进带保留锁的对象存储；
>       ⑥ 管道层加第二道脱敏。
>       Tempo 在观测期内没有收到任何写入，建议下线。
> 方法: 需求只从实测与已定原则推出（§1–§2）。每个决策点都对照官方文档，出处见 §9，正文用 `[S#]` 引用。
>       查不到出处的标「未核实」，由实测外推的标「推断」。不计迁移成本，但资源与可靠性的适配照算。
> 关联: [observability-multicluster.md](../reference/observability-multicluster.md) ·
>       [observability-alerting-slo.md](../reference/observability-alerting-slo.md) ·
>       [dead-mans-switch.md](../reference/dead-mans-switch.md) ·
>       [otel-2026-alignment](../decisions/otel-2026-alignment.md) ·
>       [slo-availability-targets](../decisions/slo-availability-targets.md)

## 1. 需求

| # | 需求 | 从哪来 |
|---|---|---|
| R1 | 任一故障域（家里 / oracle）整体失效，要在分钟级通知到人，通知路径不能依赖失效的那一侧 | [dead-mans-switch.md](../reference/dead-mans-switch.md) 的设计目标；家里在观测期内重启过，oracle 有过重启循环的事故记录 |
| R2 | 新组件要放得进现有内存余量，并留出余量；判断余量看 available，不看 `kubectl top` | 全局硬约束；§2 实测 |
| R3 | 常驻组件的 CPU 越低越好。homelab 控制面靠降频控温 | 全局硬约束、[homelab-host-power-thermal.md](../reference/homelab-host-power-thermal.md)；§2 里采集器是监控栈最大的 CPU 消耗 |
| R4 | 完整的 Prometheus 抓取语义：k8s SD、metric_relabel、`up`、staleness、带认证的 job。现有规则大量依赖 PromQL 精确语义 | oracle 采集器的 15 个抓取 job；`absent()` 类规则、Sloth 规则 |
| R5 | 日志按流分级保留：应用日志短，Hubble 中等，审计类至少 90 天 | `cloud/oracle/values/loki.yaml` 的 `retention_stream`；CIS 8.10 [S40] |
| R6 | 审计记录要另有一份副本，与被审计系统物理分离，且集群凭据删改不了 | NIST SP 800-53 AU-9、AU-9(2)、AU-11 [S39] |
| R7 | 密钥不进遥测：源头和管道各拦一道 | 全局红线「密钥绝不进命令行参数」 |
| R8 | SLO 窗口内的数据必须全部在指标保留期内 | Sloth 30 天规则；§2 实测保留期约 14 天 |
| R9 | 每个采集 / 存储组件的健康与丢数都能告警，能做端到端的尽量做端到端 | Prometheus 元监控 [S2]；OTel 内部遥测 [S51]；Loki 元监控 [S22] |
| R10 | 运维面要小：不用 Renovate、镜像手动升级，组件越少越好，升级要有固定节奏 | 已定原则（不用 Renovate；GitOps） |
| R11 | 追踪只在有埋点服务时才需要 | §2 实测：没有任何 span 写入 |

## 2. 实测基线（2026-12-29 读数，会过期，只用于本文的判断）

数据来源：homelab Prometheus、oracle kubelet stats、Loki 与 Tempo 的 API（只读）。

| 项 | 读数 | 窗口 |
|---|---|---|
| 内存最低可用 | homelab 控制面约 4.3 GiB；worker 约 1.6 GiB；oracle node0 约 1.4 GiB（allocatable 约 8.7 GiB）；vps-1 带污点，不承载业务 | 7 天 `min_over_time(MemAvailable)` |
| 监控栈工作集 | homelab `monitoring` 约 1.7 GiB：Prometheus 约 1.0 GiB（7 天峰值约 1.5 GiB），Grafana 约 0.36 GiB，AM 约 0.06 GiB。oracle `monitoring` 约 0.66 GiB：Loki 约 0.29 GiB，采集器约 0.23 GiB，Tempo 约 0.07 GiB | 当前值 |
| CPU 均值 | homelab 采集器每个约 0.10 核，oracle 采集器约 0.09 核，Prometheus 约 0.085 核，Loki 约 0.01 核，Tempo 约 0.002 核 | 7 天 |
| 指标规模 | head 约 12.3 万序列：homelab 约 77%，oracle-k3s 约 18%，DGX / Mac / vps-1 合计约 5%。写入约 4.4k 样本/秒；oracle 每轮抓约 10.4 万样本，metric_relabel 后留约 2.1 万（apiserver 与 cadvisor 被丢掉大部分） | 当前值 |
| 指标存储 | 最老样本约 14.4 天；TSDB 块约 6.6 GiB，合约 1.3 字节/样本；控制面根盘可用约 78 GiB | 当前值 |
| 日志量 | 原始量约每天 1.05 GiB。oracle Tetragon 占约 44%，其中 exec 与 exit 事件各约一半；Vault 审计约每天 0.1 GiB；Loki 自身日志约每天 0.09 GiB；apiserver 审计约每天 27 MB（两集群合计，见 `loki.yaml` 注释） | 1 天 |
| 追踪 | Tempo 自 12-20 起没有 `tempo_distributor_spans_received_total` 序列；7 天搜索为空，没有任何资源标签；homelab 采集器从没处理过 span；仓库里没有应用配置 OTLP traces 端点 | 9 天 |
| 可靠性 | pve、storage-106 两台宿主和控制面、worker 两台 VM 各重启 2 次，oracle node0 0 次；节点指标覆盖率都在 0.9999 以上。跨站链路另有多个时段短时中断或变慢，两边采集器日志在同一批时段都有导出重试或超时（见 D3） | 13 天；链路一项读自采集器日志，约 9 天 |
| 告警 | `TargetDown` 累计 firing 约 3000 分钟，九成来自 Mac 舰队的 target（笔记本睡眠、OMLX 重启等，逐条原因未查）；Telegram 投递 0 失败 | 13 天 |
| 自监控 | Prometheus 里只有 homelab 采集器的 `otelcol_*`。oracle 采集器、Loki、Tempo 的自身指标都没被抓。没有任何规则用到采集器、Loki 丢弃或 remote-write 相关指标 | 当前值 |

## 3. 决策点

### D1 告警核心放在哪

**候选**
- **P1** 集中在 homelab（现状）。Prometheus、Alertmanager、Grafana 都在 homelab；oracle 的指标转发进来；死人开关的接收方在 oracle。
- **P2** 集中在 oracle。三件套搬到 oracle node0，homelab 的指标转发过去。
- **P3** 每个集群自治。两边各跑一个 Prometheus 评估本集群的规则，Alertmanager 两个节点跨集群组 HA。

**证据**
- Prometheus 的定位是「出故障时还能依赖的系统」：每个 server 独立运行，不依赖网络存储或远端服务 [S1]。
- 元监控：要有告警保证 Prometheus、Alertmanager 等监控设施本身在工作。端到端黑盒测试比逐跳告警好。外部黑盒监控能在内部系统完全失效时兜底 [S2]。
- Watchdog 是常燃告警，它停了要由外部系统报警 [S3]。
- Alertmanager HA [S4]、[S5]：
  - Prometheus 必须直连全部 AM，不能经负载均衡；
  - gossip 没有仲裁，N 个实例能容忍 N−1 个故障；
  - 网络分区时宁可重复通知，也不漏发；
  - 集群通信要 TCP 和 UDP 都通。
- 从问题发生到通知到人，这条关键路径要保持简单，团队里人人看得懂 [S6]。

**和实测的契合度**
- **P2 不可行。**
  - 三件套工作集约 1.4 GiB，和 oracle node0 的 7 天最低可用相当，没有余量。
  - 约 3/4 的序列和全部集群外主机都要跨 WAN 回传。
  - 除非先把负载挪出 oracle，或者扩容。
- **P3 放得下，但代价不小。**
  - oracle 本地的 Prometheus 只需承载约 2.2 万条序列。按 homelab 每序列的内存外推约 0.2–0.3 GiB，加 AM 约 0.06 GiB（推断）。
  - 收益：家里停机时，oracle 的规则照常评估并直发 Telegram。
  - 代价：两套 Prometheus/AM 的规则要拆分、要分别升级；gossip 要跨 Tailscale；「谁报谁缺席」的跨集群规则要两边各写一份。
- **P1 契合。**
  - 评估贴着约 3/4 的序列和全部集群外主机。
  - 单个故障域整体失效已有覆盖：家里挂了，oracle 的 Uptime Kuma 收不到心跳；oracle 挂了，homelab 报 `OracleTelemetryAbsent`。
  - 13 天里家里每台机器重启 2 次，停机都很短。P3 买到的「家里停机期间 oracle 照常告警」，价值有限。
  - 比整机重启更常见的是跨站链路的短时抖动（D3）。有了 D3 的缓冲，抖动只会让 oracle 指标晚到几分钟，不会丢。
  - 已知盲区（接收方与发送方一起挂）记在 [dead-mans-switch.md](../reference/dead-mans-switch.md)。

**推荐**：P1，另加两条。
1. oracle 侧的指标转发带磁盘缓冲（D3）。家里两小时以内的停机，不丢 oracle 的数据。
2. 可选：Watchdog 同时发一份给两个故障域之外的第三方心跳服务，补上「两边一起挂」的盲区 [S2]、[S3]。

**置信度**：中。P3 的内存是外推值；如果家里停机变得频繁，P3 的价值会上升。

**决定前要测**：如果考虑 P3，在 oracle 跑一个不对外的影子 Prometheus 7 天，用同一份 oracle 抓取配置、不做 remote write，看峰值工作集。第三方心跳服务的条款与免费额度也要看。

### D2 Prometheus 还是 VictoriaMetrics

**证据**
- VictoriaMetrics 官方 FAQ 说多数情况下能替代 Prometheus（抓取、vmalert 规则、Grafana 查询），也明说 MetricsQL 不与 PromQL 100% 兼容 [S7]。
- vmalert 把告警状态放在内存里。重启后要同时配 `-remoteWrite.url` 和 `-remoteRead.url`，从 `ALERTS_FOR_STATE` 恢复，而且恢复有失败条件 [S8]。
- 资源方面，VictoriaMetrics 宣称比 Prometheus 少用至多 7 倍的内存和磁盘 [S9]。这是厂商自述，没找到独立复现。
- Prometheus 本地存储是单机的，磁盘或节点故障时不保证持久；平均每样本 1–2 字节；`retention.size` 建议不超过分配磁盘的 80–85% [S10]。

**和实测的契合度**
- 在 P1 下，Prometheus 在 homelab 控制面，内存不是瓶颈：工作集约 1.0 GiB，峰值约 1.5 GiB，而最低可用约 4.3 GiB。CPU 也不是大头。磁盘约 1.3 字节/样本，余量充足。
- 规则依赖 PromQL 的精确语义（`absent`、子查询、Sloth 生成的规则、kube-prometheus 自带规则）。MetricsQL 的语义差异会静默改变告警行为。
- VictoriaMetrics 的主要收益（内存、磁盘）在 P1 下用不上。

**推荐**：保留 Prometheus。**置信度**：高。

**何时重评**：选了 P2 / P3，且 oracle 上放不下 Prometheus 的时候。届时让 VictoriaMetrics 单机吃同一路 remote write 做影子实例，按实测内存再定。

### D3 oracle 的指标怎么进 homelab

**候选**

| 代号 | 做法 |
|---|---|
| (a) | 现状。OTel Collector（contrib）用 prometheus receiver 抓取，`prometheusremotewrite` 推到 homelab，发送队列只在内存 |
| (a′) | 同 (a)，打开 PRW exporter 的 `wal` |
| (b) | oracle 跑 Prometheus agent 模式，remote write 到 homelab |
| (c) | homelab Prometheus 跨 Tailscale 直接拉 oracle 的 target（同 DGX / Mac 的做法） |
| (d) | oracle 跑完整 Prometheus，homelab 用联邦拉取 [S56] |
| (e) | vmagent |
| (f) | Grafana Alloy 的 prometheus 组件 |

**证据**
- **Prometheus agent 模式** [S11]
  - 抓取逻辑、服务发现和配置都与 Prometheus 相同，关掉了查询、告警和本地存储，换成专用 WAL。
  - 发送成功即删。远端不可达时落盘缓冲，目前上限两小时。
  - 本地不能查询，也不能跑规则。
  - 文档写明可以把数据转发给远端的 Prometheus。
- **remote write** [S12]：远端中断超过两小时后，WAL 会被压缩，没发出去的数据就丢了。开 remote write 的 Prometheus，内存一般多约 25%。
- **接收端** [S13]：Prometheus 的 remote-write 接收不是高效的摄入方式，只建议用在特定的低量场景，不适合用推送替代抓取。
- **OTel 方案**
  - prometheus receiver 仍是 work in progress，有若干限制，稳定度 beta [S14]。
  - PRW exporter 的 `remote_write_queue` 只在内存里，Collector 一重启就丢；要跨重启保住数据，得开 `wal`。PRW 2.0 仍在开发中 [S15]。
  - 实测（oracle 采集器日志，0.156）：在跨站链路抖动的几个时段，PRW exporter 多次报 `Permanent error: context deadline exceeded`，整批丢弃，没有进入重试。同一批时段，homelab 采集器发往 Loki 的日志只是重试，最后都发了出去。exporter 用的是默认的 5s `timeout`，batch processor 按 10000 条攒一批。
- **其他**
  - vmagent 给每个远端单独配磁盘缓冲，没有两小时上限，资源更省（厂商自述）[S7]。
  - Alloy 是 OTel Collector 的发行版，内置 Prometheus 管线 [S16]。

**和实测的契合度**
- R4 要的抓取语义，各个 Prometheus 系实现都有。推到 homelab 的约 2.2 万条序列，不到总量的 1/5，仍属 [S13] 说的低量（推断：文档没给阈值）。
- 现在的缺口是缓冲和重试。内存队列扛不住 Collector 重启，也扛不住长时间断链；从日志看，几秒的超时就会让一整批丢掉（见上）。
- exporter 旁的注释接受「指标断点在下一个抓取周期自愈」。断点确实会自愈，但链路出问题那几分钟的 oracle 指标就没了，而排查链路问题时最想看的正是这段。
- (c) 会让每次链路抖动都变成一批 `TargetDown`，而且没有任何缓冲。
- (d) 付出了 P3 的内存，却拿不到 P3 的收益。

**推荐**：(b) Prometheus agent。
- WAL 只是发送缓冲。主场景是 homelab 不可达而 agent 自己没重启，这时 emptyDir（设 `sizeLimit`）就够。要连 agent 自身重启也扛住，才用 StatefulSet 加小 PVC；那样要按 H4 给它加备份豁免，写明「发送缓冲，不备份」。
- 不在 oracle 装 Operator：Operator 的 `PrometheusAgent` CRD 仍是 `v1alpha1` [S17]。
- 抓取配置几乎可以原样搬过去，因为 OTel prometheus receiver 本来用的就是 Prometheus 的 `scrape_configs` 语法。
- 迁完之后，oracle 的 OTel Collector 只管日志。

**次选**：(a′)。组件数不变。但要先在目标版本上复核 WAL 是否成熟。exporter 配置旁的注释写于 0.156 时期，判断是「experimental，有已知问题」；上游 README 现在已经不这么标了，中间具体改了什么未核实。

**最小改动**（暂不换组件时先做）：调大 PRW exporter 的 `timeout`，再按下面的断链方法复测，看超时还会不会整批丢。

**置信度**：中高。

**决定前要测**
- agent 的工作集和 CPU：与现有路径并跑 3 天，remote write 时带一个额外的外部标签，避免和现有序列冲突。注意它每轮要抓约 10.4 万样本，再丢掉约八成。
- 断开 homelab 写入口 30 分钟，看恢复后是否补齐。

### D4 日志存储：Loki 还是 VictoriaLogs

**证据**
- **Loki**
  - 保留由 compactor 执行，支持按租户、按流分别设定 [S18]。
  - 单体模式适合每天约 20 GB 以内的读写量 [S19]。
  - Grafana Labs 不支持把 filesystem 对象存储用于生产，持久性完全取决于底层文件系统 [S20]。
  - 原生支持 OTLP 摄入 [S21]。
  - 元监控建议用另一套实例来观测 Loki [S22]。
- **VictoriaLogs**
  - 保留期是整实例的：`-retentionPeriod`，或按磁盘用量删最老的天分区，没有按流保留 [S23]。
  - 对象存储和备份工具都还在路线图上 [S24]。
  - 告警要另跑 vmalert（`type: vlogs`）[S25]。
  - 官方 FAQ 称它比 Loki 更省内存和磁盘，全文检索快得多 [S26]。这是厂商自述。

**和实测的契合度**
- 按流保留是硬需求（R5）。VictoriaLogs 要做到，只能拆成多个实例，还得用 vmalert 替代现在在用的 Loki ruler（Tetragon、apiserver 审计、心跳缺席三类告警）。oracle 上的组件和内存都会变多。
- Loki 实测很省（CPU 约 0.01 核，工作集约 0.3 GiB），日志量比单体模式的上限小一个数量级以上。
- filesystem 的持久性问题，对可丢的应用日志可以接受；审计类由 D7 的集群外副本兜底。

**Loki 改用对象存储，不划算**
- OCI Always Free 每月只有 5 万次对象存储 API 请求 [S27]，Loki 的 chunk 刷写、索引上传、压缩和查询很可能超出（推断）。
- R2 的请求额度宽松，但每次刷写和查询都要跨公网。
- 换来的只是应用日志的持久性。

**推荐**：保留 Loki，单体部署，filesystem 存储，按流保留。
- 把 Vault 审计纳入审计类保留，与 apiserver 审计同级。
- 摄入限速与丢弃要进告警（D9），理由与读数只记在本地。

**置信度**：高。

### D5 日志采集，以及要不要网关

**候选**
- (a) 每个集群一个 OTel Collector DaemonSet，直写 Loki（现状）。
- (b) Fluent Bit DaemonSet，可选经 OTel 网关，再写 Loki。
- (c) OTel agent → oracle 上的 OTel 网关 → Loki 与归档。
- (d) Alloy DaemonSet。

**证据**
- **OTel 部署模式**
  - agent 模式上手直接，应用与 Collector 一一对应；缺点是扩展性有限，部署复杂或还在演进时不够灵活 [S28]。
  - 网关模式的好处是凭据集中管理、策略集中管理（过滤、采样）；坏处是多一个要维护、会故障的组件，级联还会增加延迟和资源开销 [S29]。
- **filelog** [S30]
  - `poll_interval` 默认 200ms。
  - `skip_unmodified_files` 默认关。开了以后，路径与 mtime 都没变的文件不再打开；但只应在「mtime 不变即内容不变」可靠的环境里开。
  - 读取偏移只有配了 storage 扩展才能跨重启保存。
- **filelog 检查点**：v0.164.0 起改用 protobuf。官方基准里，1000 个文件时检查点的 CPU 从约 77 ms/s 降到约 16 ms/s，实际收益因环境而异 [S31]。
- **Fluent Bit**
  - tail 默认用 inotify，文件列表每 60 秒刷新一次 [S32]。
  - `prometheus_scrape` 只有 host、port、metrics_path、scrape_interval 等参数，没有服务发现，也没有 relabel [S33]。
  - 支持文件系统缓冲 [S34]。
- **数据最少化**：只采有观测用途的数据，并定期复查 [S35]。Tetragon 的导出过滤器能按事件类型过滤，`event_set` 里包括 `PROCESS_EXIT` [S36]。

**和实测的契合度**
- **CPU 是重点。**采集器是整个监控栈最大的 CPU 消耗：homelab 每个约 0.10 核，比 Prometheus 本体还高，正好落在 R3 最在意的地方。
  - 已知原因（200ms 轮询，加上每次轮询都写 JSON 检查点）在上游都有对应改动，但升级后能省多少还没测。
  - Fluent Bit 的 inotify 模式可能更省，同样没测。它接不走指标抓取，不过 D3 已把抓取交给 Prometheus agent，这已经不是障碍。
- **网关要不要加，看做不做 D7 / D10。**
  - 采集配置现在是三份各自维护的拷贝：homelab 的 Helm values、oracle 的 ConfigMap、PVE 宿主的 Ansible 模板。没有共享片段，也没有检查比对，改一处要手工同步另外两处。
  - 不经网关的话，归档令牌要放四处（两个集群各一个 Secret，加 pve、storage-106 两台宿主），脱敏规则要在三份配置里各写一遍。经网关，两样都只在一处。
  - 代价：网关得放在内存最紧的 oracle，占用没测；它还会成为日志的必经一环。三份采集配置的发送队列都落盘，网关短时不可用不会丢数据。
- **源头减量空间大。**
  - oracle Tetragon 占日志量 44%，其中约一半是 exit 事件。
  - `loki-rules.yaml` 里的规则只用到 `process_exec` 和 `process_kprobe`，没有规则消费 exit 事件。

> 2026-12-29 用户定：加网关、节点采集换 Fluent Bit，即 (b)；2027-01-02 上线收尾，见 [ADR](../decisions/log-pipeline-otel-gateway-fluent-bit.md)。下面是当时的推荐。

**推荐**：D7、D10 做任何一项，就在 oracle 加网关，即 (c)；两项都不做，保持 (a)。不管加不加，都做三件事：
1. 升级到 ≥ v0.164，开 `skip_unmodified_files`，把 `poll_interval` 调到秒级。容器日志由运行时追加写入，mtime 可靠（推断）。
2. Tetragon 导出在全局丢掉 `PROCESS_EXIT`。取证需不需要 exit 事件，由用户定。
3. 日志降噪：调低 Loki 自身的日志级别（它的日志约每天 0.09 GiB），ArgoCD 次之。

给采集器定一个 CPU 预算，例如升级后 7 天均值降到现值的一半以下。达不到的话，再在 worker 上让 Fluent Bit 和 OTel agent 并跑对比。

**另外两种会用到网关的情形**：采集端明显增多（新集群、成批的集群外主机），或者需要尾部采样。

**置信度**：中。

### D6 追踪

**证据**
- Tempo 官方推荐生产环境用对象存储，本地文件系统后端只用于开发和测试 [S37]、[S38]。
- 上游已经到 v3.x，单体模式不需要 Kafka [S38]；线上还是 2.9.2。

**和实测的契合度**：没有埋点服务（R11），追踪后端就只剩成本：
- 一个工作集约 0.07 GiB 的 pod，一个 PVC；
- 两个 NodePort，一个 Grafana 数据源；
- 落后一个大版本的升级债。

**推荐**
- 下线 Tempo，同时去掉两边采集器的 traces 管道。
- 保留 [observability-multicluster.md](../reference/observability-multicluster.md) 里的接入说明（模式 C）。等第一个埋点服务出现再上，届时按当时的版本单体部署。
- ☠️ 删清单前先 `grep '^kind:'`：Tempo 和 Loki 同在 `monitoring` ns。

**置信度**：「现在没在用」这一点高。要不要为了学习留着，由用户定。

### D7 审计归档与完整性

**需求出处**
- NIST SP 800-53 [S39]：
  - AU-9：保护审计信息，防止未授权访问、修改和删除；
  - AU-9(2)：审计记录放在与被审计系统物理不同的系统或组件上；
  - AU-11：按组织要求的期限保留。
- CIS Controls v8 [S40]：
  - 8.9：尽可能集中采集、集中保留审计日志；
  - 8.10：审计日志至少保留 90 天。
- 仓库已经按 CIS 8.10，把 apiserver 审计和宿主 auditd 在 Loki 里设为 90 天。

**候选**
- **只放 Loki（现状）**：时长满足 8.10；AU-9(2) 要求的物理分离，要靠另一份副本。
- **R2 加 bucket lock**
  - 锁规则在期限内阻止对象被删除或覆盖，优先级高于生命周期规则 [S41]。
  - 锁规则本身可以经控制台或 API 删除 [S41]，但要 Admin 级权限。Object Read & Write 令牌只能读、写、列对象，改不了桶配置 [S42]。
  - Terraform provider 有 `cloudflare_r2_bucket_lock` 资源 [S43]。
  - 免费额度：每月 10 GB-月存储、100 万次写类请求 [S44]。
- **OCI Object Storage 保留规则**
  - 锁定后不可逆，租户管理员和 Oracle 支持都删不掉；锁定前有 14 天强制延迟 [S45]。
  - 但它和 oracle 集群在同一个云账号里，Always Free 每月只有 5 万次 API 请求 [S27]。
- **自托管（例如 106 上的 Garage）**：是否支持对象锁未核实，而且和 homelab 在同一个家里。
- **写入方式**：OTel `awss3exporter` 可配 `endpoint`（兼容 S3），按时间分区，支持 gzip / zstd 压缩；稳定度 alpha [S46]。

**估算**
- 审计类原始量（apiserver、宿主 auditd、Vault）约每天 0.15 GiB。JSON 压缩 5–10 倍（推断）后，每天十几到几十 MB，90 天约 1–3 GB，在 R2 免费额度内。
- 请求数取决于分区和批大小。按分钟分区，每月约十几万次 PUT：超过 OCI 的免费额度，远低于 R2 的（推断）。

**推荐**
- 用一个 R2 专用桶，按前缀设锁规则（≥ 90 天），规则用 Terraform 管。
- 写入走 oracle 上的网关（D5）：只有它持有一把只限这个桶的 Object Read & Write 令牌（Vault → ESO），只对审计类流（apiserver 审计、宿主 auditd、Vault 审计）多写一份。
- Loki 里照常留 90 天供查询。
- Admin 令牌不进集群。生命周期删除（例如一年）由用户定。
- 锁期内谁也删不掉对象。万一有密钥漏进审计流，归档里那份要等锁期过了才能清，所以 D10 的管道脱敏要排在归档 exporter 前面，锁期也别取得比需要的长。
- 副本会离开两个集群，存进用户自己的 Cloudflare 账号（Terraform state 也在 R2）。

**置信度**：中。exporter 是 alpha，压缩比和请求数都是推断。

**决定前要测**
- 按目标配置把一天的审计类流写到测试桶，看对象数和压缩后的体积。
- 用集群令牌故意删一个对象，确认返回 409 `ObjectLockedByBucketPolicy` [S41]。

### D8 SLO 窗口与数据保留

**证据**
- SRE workbook：滚动窗口更贴近用户体验，窗口建议取整周数，四周滚动窗口是不错的通用选择 [S47]。
- 告警推荐用多窗口多燃烧率。低流量服务有几种办法：用合成流量、把几个服务合并计算、降低 SLO，或者拉长窗口 [S48]。
- Sloth 内置 30 天和 28 天两种周期；30 天的比率由 `sum_over_time(...[30d])` 算出 [S49]、[S50]。
- Prometheus 的保留按时间或体积，哪个先到按哪个删 [S10]。

**实测**
- 5 条 SLO 的周期都是 30 天，而 Prometheus 最老的样本只有约 14.4 天，所以 30 天比率实际只覆盖约 14 天。
- 按约 1.3 字节/样本、每秒约 4.4k 样本线性外推：28 天约 13 GiB，35 天约 16 GiB。控制面根盘可用约 78 GiB。
- `retentionSize` 要按 [S10] 留出余量；PVC 申请值也要和实际用量对齐，因为 local-path 不限额。

**推荐**
- SLO 周期改成 28 天（四周，Sloth 内置）。Prometheus 保留时间设为 ≥ 28 天再加余量（例如 35 天），`retentionSize` 同步上调。也可以反过来，把 SLO 周期压到保留期以内。
- 把原则写死：SLO 窗口不超过指标保留期。
- vault、argocd 这类真实流量近乎为零的服务，SLI 改用合成探测，即 [S48] 的第一种办法。

这和 [slo-availability-targets](../decisions/slo-availability-targets.md) 当年「接受窗口缩短」的取舍正好相反，需要用户确认。

**置信度**：高。

### D9 观测系统自监控

**证据**
- Prometheus：要有告警确认 Prometheus、Alertmanager 等监控设施在正常工作；端到端的黑盒测试优于逐跳告警 [S2]。
- OTel [S51]：
  - `otelcol_exporter_queue_size` 和 `otelcol_exporter_queue_capacity` 看队列；
  - `otelcol_exporter_enqueue_failed_*` 看进不了队列的数据；
  - `otelcol_receiver_refused_*`、`otelcol_exporter_send_failed_*` 持续非零，说明可能在丢数。
  - 内部指标默认只在 127.0.0.1:8888 暴露，跨 pod 抓取要显式配 reader。
- Loki：建议用另一套实例观测 Loki，并给出 `loki_discarded_samples_total` 等指标 [S22]。loki-canary 写入后，经 WebSocket 和查询回读，统计缺失的条目 [S52]。
- 仓库现状：已有缺席类告警（`OracleTelemetryAbsent` 等），审计流也有心跳。`HostAuditLogMissing` 判的就是心跳行，本身已是端到端检查。

**推荐**（按顺序）
1. 把 oracle 采集器和 Loki 的自身指标抓进 homelab Prometheus。D3 之后由 Prometheus agent 来抓。Prometheus 在另一个故障域，正好满足 Loki 文档说的「另一套实例」。D3 说的那种整批丢弃，现在只在采集器日志里看得到。
2. 加规则：
   - 采集器队列接近容量；
   - `enqueue_failed` / `send_failed` 持续非零；
   - Loki 丢弃，按 `reason` 分拆，审计类单列；
   - remote-write 接收出错。

   Loki 丢弃这条排第一，理由与读数只记在本地。
3. 推广心跳模式：每个集群的每条日志管道都发一条心跳行，Loki ruler 用 `absent_over_time` 判缺席，比部署 loki-canary 便宜。
4. 死人开关维持现状，第三方心跳是可选项（D1）。

**置信度**：高。

### D10 遥测里的密钥脱敏

**证据**
- OTel：先做数据最少化，再用 redaction、transform、filter 等处理器 [S35]。
- redaction processor [S53]：
  - 按允许清单删属性，按正则遮蔽值；开启后也能作用于日志 body；
  - 日志和指标的稳定度是 alpha；
  - 上线前要用 `summary: debug` 加 debug exporter 对代表性数据验证；
  - 它只是数据保护的其中一层。
- Tetragon：导出 JSON 时，可用 RE2 正则写 redaction filters，遮蔽进程参数和环境变量里的密钥 [S36]。
- Vault：审计设备默认只写大多数字符串值的 HMAC [S54]。
- K8s 审计：官方示例把 Secret、ConfigMap 记在 Metadata 级 [S55]。

**现状（配置事实）**：源头已有三道。
- Tetragon `redactionFilters`（`security/tetragon/values-common.yaml`）。
- Vault 审计取默认 HMAC（`vault/terraform/audit.tf`）。
- apiserver 审计把 Secret 等资源记在 Metadata 级（`k8s/ansible/files/apiserver/audit-policy.yaml`）。

此外，仓库红线「密钥不进 argv」是最前面的一道。

**推荐**：以源头控制为主，在管道层加第二道。
- 在网关（D5）上配一份 transform（或 redaction）处理器，对日志 body 遮蔽常见的凭据格式，例如 Vault token 前缀、`Bearer` 头、JWT。
- 规则列表进仓库，用 `summary: debug` 验证。
- 上线前后各量一次网关的 CPU 与内存（R2、R3）。

**置信度**：中。日志处理是 alpha，正则对 CPU 的影响没测。

### 附：告警信噪（不在 D1–D10 之内，但在实测里量最大）

- `TargetDown` 的 firing 九成来自 Mac 舰队的 target。Prometheus 文档的原则是告警打在症状上，没事可做的就别通知 [S2]。
- 仓库有意把 `TargetDown` 留作兜底（`prometheus-rules.yaml` 的注释），所以这里不建议关掉它，而是把「预期会离线」写成条件。比如对这几个 job 加更长的 `for`，或者降级。
- 先确认这些 firing 是否真的变成了 Telegram 噪音，再决定。

## 4. 目标架构

按 D7、D10 都做来画；两项都不做时没有网关，采集端直写 Loki。

```
homelab（承载约 3/4 的指标目标）                  oracle-k3s（node0）
  Prometheus（server，保留期 ≥ SLO 窗口）   <── RW ──   Prometheus agent（磁盘 WAL ≤2h）
    ↑ 抓 homelab 与集群外主机                             └ 抓 oracle 全部 target + 采集器 / Loki 自身指标
  Alertmanager ──→ Telegram
  Grafana（查本地 Prometheus 与 oracle Loki）
  OTel agent ×2（只管日志）── OTLP，落盘队列 ──→   OTel 网关（脱敏）──→ Loki 单体（按流保留；ruler ──→ homelab AM）
  PVE 宿主采集器 ×2 ───────── OTLP，落盘队列 ──→     ├ 审计类流 ──→ R2 锁定桶
                                                      └ 也收 oracle 自己的 OTel agent（只管日志）
  Watchdog ──→ oracle Uptime Kuma（死人开关）    〔可选 ──→ 第三方心跳〕
```

| | 保留 | 新增 | 移除 |
|---|---|---|---|
| homelab | Prometheus、Alertmanager、Grafana、Sloth、OTel agent | 自监控规则 | traces 管道 |
| oracle-k3s | Loki（单体）、Uptime Kuma、OTel agent | Prometheus agent（StatefulSet）；OTel 网关（审计归档 exporter、脱敏处理器）| Tempo 及其两个 NodePort；OTel 里的 prometheus receiver 与 PRW exporter |
| 集群外 | — | R2 审计桶与锁规则（Terraform）；〔可选〕第三方心跳 | — |

## 5. 对照现状的差异（按价值 / 代价排序）

| # | 改动 | 价值 | 代价 / 风险 |
|---|---|---|---|
| 1 | D9 自监控：抓 oracle 采集器与 Loki 的指标，加丢数类规则，推广心跳 | 关掉几条现在不会被发现的丢数路径 | 低；几条规则加两个抓取 job |
| 2 | D8 SLO 窗口不超过保留期（28 天周期，保留 35 天） | SLO 数字从「约 14 天」变回名义窗口 | 低；Prometheus 磁盘约翻倍，余量足够 |
| 3 | D3 oracle 指标改走 Prometheus agent | 家里两小时以内的停机不丢 oracle 指标；抓取语义与中心一致 | 中；oracle 多一个组件，内存要实测 |
| 4 | D5 采集器升级与源头减量（`PROCESS_EXIT`、日志级别） | 监控栈最大的 CPU 消耗下降（R3）；日志量下降 | 低到中；skip_unmodified 的前提要验证 |
| 5 | D7 审计归档（R2 加锁） | 满足 AU-9(2)：物理分离，集群凭据删不掉 | 中；exporter 是 alpha；多一把集群凭据；要加网关 |
| 6 | D10 管道层脱敏 | 源头漏网时还有第二道 | 低到中；正则会吃 CPU |
| 7 | D6 下线 Tempo | 少一个闲置组件，少一份升级债 | 低；以后要用再上 |
| 8 | R10 固定升级节奏（下表） | 版本落后不再越拖越久 | 低；需要用户定节奏 |

版本对照（线上读自 `*_build_info` 与 values，上游读自 GitHub releases，均为 2026-12-29）：

| 组件 | 线上 | 上游最新 |
|---|---|---|
| Prometheus | 3.13.0 | 3.17.0 |
| Alertmanager | 0.33.0 | 0.35.1 |
| Loki | 3.6.8 | 3.7.11 |
| Tempo | 2.9.2 | 3.1.2 |
| OTel Collector | 0.156.0 | 0.167.0 |

不变的部分：告警核心的位置（P1）、Prometheus、Loki 单体与 filesystem、OTel 采集器（只管日志）、死人开关链路。

## 6. 和本次对话前几轮结论相比

- **告警核心放置**。前几轮没比较过。本轮比了 P1、P2、P3：P2 因内存不可行；P3 在内存上放得下（外推），但按「告警链路保持简单」与实测的停机频率，不选。结论仍是 P1，但理由变了。另外更正一个数：前几轮说的「oracle 每轮约 10.4 万样本」是 metric_relabel 之前的抓取量，真正进 homelab 的约 2.1 万。
- **oracle 指标转发**。前几轮只从原理上说内存队列会丢；本轮在 oracle 采集器日志里看到了链路抖动时的整批丢弃（D3）。推荐不变，证据更硬。
- **VictoriaMetrics**。结论不变（不换），理由从「迁移成本」改成了需求：P1 下内存不是瓶颈，规则依赖 PromQL 的精确语义。
- **VictoriaLogs**。前几轮说它是「唯一值得留意」的候选。本轮按需求否掉：它只有整实例保留，满足不了按流保留；还得另起 vmalert 来替代 ruler。
- **Fluent Bit**。前几轮引用 12-20 的决定说「不建议」。本轮不再引用旧决定：它接不走指标抓取，但这点已经不是障碍，因为抓取交给了 Prometheus agent；在日志侧它是正当候选，只是收益没测。所以改成「采集器升级后达不到 CPU 预算，再并跑对比」。
- **网关**。前几轮先说不需要，后来又说有脱敏和归档时值得加。本文初稿定为不加，理由是采集配置已由共享片段统一；同日复核发现这个理由不成立（配置是三份拷贝），改为随 D7 / D10 决定，见 D5。
- **最终方案里的七项**
  - 自监控、Prometheus agent、脱敏、带锁归档、SLO 对齐、Tempo 下线、升级节奏：保留。
  - 「Loki 用对象存储」：撤回，理由见 D4。
  - 「管理界面只走 SSO」：不在本文的架构范围内，不撤回，也不展开。Grafana 已接 ZITADEL OIDC（`k8s/helm/values/kube-prometheus-stack.yaml` 的 `auth.generic_oauth`）；按同一文件的注释，本地管理员登录是有意保留的兜底。要不要改成只走 SSO、兜底改走别的路径，单独拍板。
- **减量清单**。前几轮按负载逐个加 Tetragon 过滤；本轮改成全局丢掉没有规则消费的 `PROCESS_EXIT`，覆盖面更大，要不要做由用户定。ExternalSecret 刷新间隔那一项不属于本文范围，原结论不变。

## 7. 待用户决定

1. D1：接受 P1？要不要加一个两个故障域之外的第三方心跳？这要在外部服务开账号，由用户选服务。
2. D6：Tempo 下线，还是为了学习留着？
3. D7：归档放 R2 还是 OCI？归档哪些流？锁定期取 90 天还是更长？生命周期多久删？
4. D5：Tetragon 的 `PROCESS_EXIT` 是否还有取证价值？（网关那一半已定：12-29 用户定走网关、节点采集换 Fluent Bit，2027-01-02 上线收尾，
   见 [ADR](../decisions/log-pipeline-otel-gateway-fluent-bit.md)；D7 / D10 做的话接在网关上。）
5. D8：SLO 周期 28 天还是 30 天？Prometheus 保留期拉长的磁盘账接受吗？低流量服务改用合成探测作 SLI 吗？
6. R10：监控组件的升级节奏，例如每月一个窗口。
7. 只在重新考虑 P2 / P3 时才需要回答：
   - 这个 OCI 租户是 Always Free 还是 PAYG？两份 Oracle 文档给的 A1 免费额度不同，一处是每月 1500 OCPU 小时，一处是 3000 [S27]、[S57]，要去控制台核对。
   - 愿不愿意把 oracle 上的大户（如 litellm、argocd）挪走，给监控腾内存？

## 8. 未核实与推断

- 推断：oracle 本地 Prometheus 约需 0.2–0.3 GiB。这是按 homelab 每序列内存线性外推的，没有实测。
- 厂商自述，未见独立复现：VictoriaMetrics 内存与磁盘少至多 7 倍 [S9]；VictoriaLogs 更省、更快 [S26]；vmagent 更省 [S7]。
- 未测：Fluent Bit 与升级后的 OTel agent 在本环境的 CPU 对比。Alloy 的资源占用和 OTel 引擎的成熟度也未测。
- 未核实：PRW exporter 的 WAL 在当前版本是否还有已知问题。仓库注释与上游 README 的说法不一致。
- 推断：审计 JSON 压缩 5–10 倍；按分钟分区每月约十几万次 PUT；容器日志的 mtime 可靠。
- 只有日志实测、没核对源码：0.156 的 PRW exporter 把请求超时报成永久错误并整批丢弃。更高版本是否仍是这样，未核实。
- 未核实：Garage 是否支持对象锁。
- 推断：OCI 每月 5 万次免费请求不够 Loki 用作 chunk 存储。
- 据搜索摘要，未逐页核对：OCI Arm 计算文档里「所有租户每月 3000 OCPU 小时」的说法 [S57]。

## 9. 出处

[S1]: https://prometheus.io/docs/introduction/overview/
[S2]: https://prometheus.io/docs/practices/alerting/
[S3]: https://runbooks.prometheus-operator.dev/runbooks/general/watchdog/
[S4]: https://prometheus.io/docs/alerting/latest/high_availability/
[S5]: https://github.com/prometheus/alertmanager/blob/main/README.md
[S6]: https://sre.google/sre-book/monitoring-distributed-systems/
[S7]: https://docs.victoriametrics.com/victoriametrics/faq/
[S8]: https://docs.victoriametrics.com/victoriametrics/vmalert/
[S9]: https://docs.victoriametrics.com/victoriametrics/single-server-victoriametrics/
[S10]: https://prometheus.io/docs/prometheus/latest/storage/
[S11]: https://prometheus.io/docs/prometheus/latest/prometheus_agent/
[S12]: https://prometheus.io/docs/practices/remote_write/
[S13]: https://prometheus.io/docs/prometheus/latest/querying/api/
[S14]: https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/receiver/prometheusreceiver/README.md
[S15]: https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/prometheusremotewriteexporter/README.md
[S16]: https://grafana.com/docs/alloy/latest/introduction/
[S17]: https://prometheus-operator.dev/docs/platform/prometheus-agent/
[S18]: https://grafana.com/docs/loki/latest/operations/storage/retention/
[S19]: https://grafana.com/docs/loki/latest/get-started/deployment-modes/
[S20]: https://grafana.com/docs/loki/latest/operations/storage/filesystem/
[S21]: https://grafana.com/docs/loki/latest/send-data/otel/
[S22]: https://grafana.com/docs/loki/latest/operations/meta-monitoring/
[S23]: https://docs.victoriametrics.com/victorialogs/#retention
[S24]: https://docs.victoriametrics.com/victorialogs/roadmap/
[S25]: https://docs.victoriametrics.com/victorialogs/vmalert/
[S26]: https://docs.victoriametrics.com/victorialogs/faq/
[S27]: https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm
[S28]: https://opentelemetry.io/docs/collector/deployment/agent/
[S29]: https://opentelemetry.io/docs/collector/deployment/gateway/
[S30]: https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/receiver/filelogreceiver/README.md
[S31]: https://opentelemetry.io/blog/2026/filelog-protobuf-checkpoints/
[S32]: https://docs.fluentbit.io/manual/data-pipeline/inputs/tail
[S33]: https://docs.fluentbit.io/manual/data-pipeline/inputs/prometheus-scrape-metrics
[S34]: https://docs.fluentbit.io/manual/administration/buffering-and-storage
[S35]: https://opentelemetry.io/docs/security/handling-sensitive-data/
[S36]: https://tetragon.io/docs/concepts/events/
[S37]: https://grafana.com/docs/tempo/latest/configuration/
[S38]: https://grafana.com/docs/tempo/latest/introduction/architecture/
[S39]: https://github.com/usnistgov/oscal-content/blob/main/nist.gov/SP800-53/rev5/json/NIST_SP-800-53_rev5_catalog.json
[S40]: https://cas.docs.cisecurity.org/en/latest/source/Controls8/
[S41]: https://developers.cloudflare.com/r2/buckets/bucket-locks/
[S42]: https://developers.cloudflare.com/r2/api/tokens/
[S43]: https://github.com/cloudflare/terraform-provider-cloudflare/blob/main/docs/resources/r2_bucket_lock.md
[S44]: https://developers.cloudflare.com/r2/pricing/
[S45]: https://docs.oracle.com/en-us/iaas/Content/Object/Tasks/usingretentionrules.htm
[S46]: https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/exporter/awss3exporter/README.md
[S47]: https://sre.google/workbook/implementing-slos/
[S48]: https://sre.google/workbook/alerting-on-slos/
[S49]: https://sloth.dev/usage/slo-period-windows/
[S50]: https://sloth.dev/introduction/
[S51]: https://opentelemetry.io/docs/collector/internal-telemetry/
[S52]: https://grafana.com/docs/loki/latest/operations/loki-canary/
[S53]: https://github.com/open-telemetry/opentelemetry-collector-contrib/blob/main/processor/redactionprocessor/README.md
[S54]: https://developer.hashicorp.com/vault/docs/audit
[S55]: https://kubernetes.io/docs/tasks/debug/debug-cluster/audit/
[S56]: https://prometheus.io/docs/prometheus/latest/federation/
[S57]: https://docs.oracle.com/en-us/iaas/Content/Compute/References/arm.htm

| # | 来源 | 本文用到的结论 |
|---|---|---|
| [S1] | Prometheus Overview | 每个 server 独立，不依赖网络存储或远端服务 |
| [S2] | Prometheus 告警实践 | 元监控；端到端黑盒优于逐跳；外部兜底；告警打在症状上 |
| [S3] | kube-prometheus Watchdog runbook | 常燃告警停了要由外部系统报警 |
| [S4]–[S5] | Alertmanager HA 与 README | 直连全部 AM、不经负载均衡；容忍 N−1；分区时宁可重复；要 TCP 与 UDP |
| [S6] | SRE book 第 6 章 | 告警关键路径保持简单 |
| [S7]–[S9] | VictoriaMetrics FAQ / vmalert / 单机文档 | 多数情况下可替代；MetricsQL 不完全兼容；vmalert 状态在内存；资源宣称 |
| [S10] | Prometheus storage | 单机不保证持久；1–2 字节/样本；retention.size ≤ 磁盘 80–85% |
| [S11]–[S13] | agent 模式 / remote write 调优 / HTTP API | agent 语义与两小时缓冲；超时丢数；remote-write 接收只适合低量 |
| [S14]–[S15] | OTel prometheus receiver / PRW exporter README | receiver 仍在开发中；PRW 队列只在内存，`wal` 可选 |
| [S16] | Alloy 介绍 | OTel Collector 发行版，内置 Prometheus 管线 |
| [S17] | Prometheus Operator agent 文档 | `PrometheusAgent` 为 v1alpha1 |
| [S18]–[S22] | Loki 保留 / 部署模式 / filesystem / OTLP / 元监控 | 按流保留；单体约 20 GB/天以内；filesystem 不受支持用于生产；另一套实例观测 Loki |
| [S23]–[S26] | VictoriaLogs 保留 / 路线图 / vmalert / FAQ | 只有整实例保留；对象存储未上；告警走 vmalert；厂商对比 |
| [S27]、[S57] | OCI Always Free / Arm 计算 | 对象存储 20 GB 与每月 5 万次请求；A1 免费额度两处说法不同 |
| [S28]–[S29] | OTel agent / gateway 模式 | 两种模式的利弊 |
| [S30]–[S31] | filelog README / protobuf 检查点博客 | 200ms 轮询；skip_unmodified 的前提；v0.164 检查点 CPU 基准 |
| [S32]–[S34] | Fluent Bit tail / prometheus_scrape / 缓冲 | inotify 默认开；抓取无 SD 与 relabel；文件系统缓冲 |
| [S35]–[S36] | OTel 敏感数据 / Tetragon 事件 | 数据最少化；Tetragon 的导出过滤与 redaction filters |
| [S37]–[S38] | Tempo 配置 / 架构 | 生产推荐对象存储；单体不需要 Kafka |
| [S39] | NIST SP 800-53 Rev.5（OSCAL 目录） | AU-9、AU-9(2)、AU-11 原文 |
| [S40] | CIS Controls 评估规范 Control 8 | 8.9 集中；8.10 至少 90 天 |
| [S41]–[S44] | R2 bucket lock / 令牌 / Terraform / 价格 | 锁语义与可删除性；Object 令牌不能改桶配置；TF 资源；免费额度 |
| [S45] | OCI 保留规则 | 锁定后不可逆，有 14 天延迟 |
| [S46] | awss3exporter README | 兼容 S3 的 endpoint、分区、压缩；alpha |
| [S47]–[S50] | SRE workbook 两章 / Sloth 两页 | 四周窗口；多窗口燃烧率；低流量对策；Sloth 周期与 30 天规则 |
| [S51]–[S52] | OTel 内部遥测 / loki-canary | 该盯的采集器指标；默认只监听 127.0.0.1；端到端回读 |
| [S53]–[S55] | redaction processor / Vault 审计 / K8s 审计 | 遮蔽能力与 alpha；HMAC 默认；Secret 记 Metadata 级 |
| [S56] | Prometheus 联邦 | 分层与跨服务联邦 |
