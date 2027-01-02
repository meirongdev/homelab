# 日志管线：节点上的 Fluent Bit → oracle 上的 OTel 网关 → Loki / Tempo

> 日期: 2026-12-29
> 状态: ✅ 已实施（2026-12-29 起分步上线，2027-01-02 收尾；原定的脱敏与审计归档没有做，归回[可观测性重评](../plans/2026-12-29-observability-architecture-review.md)的 D7 / D10）
> 关联：[reference/observability-multicluster.md](../reference/observability-multicluster.md)（现状与排障）·
> [otel-2026-alignment](otel-2026-alignment.md)（此前的采集器选型）·
> [reference/tailscale-network.md](../reference/tailscale-network.md)（跨集群端口）

## Context

- 此前两个集群各跑一个 OTel Collector DaemonSet，两台 PVE 宿主各跑一个 otelcol，都直写 Loki / Tempo：
  homelab 与宿主经 Tailscale 打 node0 的 NodePort（Loki 31080、Tempo 31317），oracle 在集群内直写。
- 采集配置是三份各自维护的拷贝：homelab 的 Helm values、oracle 的 ConfigMap、PVE 宿主的 Ansible 模板，改一处要手工同步另外两处。
  要加的脱敏、审计归档照这个形态得在三份配置里各写一遍，归档令牌要放四处（两个集群各一个 Secret，加两台宿主）。
- 2026-12-20 定过「不统一成 Fluent Bit」。12-29 用户说明 homelab 的目的是演练生产里的做法，选型优先主流、能搬到生产的形态，
  并定下走网关；节点采集随后定为逐台换成 Fluent Bit。

## 选项

| 选项 | 结论 | 理由 |
|------|------|------|
| **网关：oracle 上一个 OTel Collector（deployment 模式）** | ✅ | 节点 agent 加中心 gateway 是 OpenTelemetry 官方两种部署模式里多集群的常见形态（官方参考实现 Akbank、Elastic EDOT 都是这样）。脱敏、过滤、归档的规则与凭据只放一处；换后端或双写只改网关；缓冲、重试、丢数监控集中在一处 |
| 不加网关，各采集端直写（原状） | ❌ | 规则与凭据分散在三份配置、四个地方 |
| **节点日志：Fluent Bit** | ✅ | 云厂商托管 Kubernetes 的日志采集多是 Fluent Bit（GKE、EKS 的 CloudWatch 插件、Azure 的 ama-logs），Google Ops Agent 就是 Fluent Bit 收日志、OTel Collector 收指标与追踪。Fluent Bit 有 OTLP 输出，OTel 的 groupbyattrs 把「从 Fluent Bit 这类扁平格式里提取 resource」列为用途之一，两边都支持这种接法 |
| 节点日志继续用 OTel Collector | ❌ | 能用，但不是生产里最主流的形态；用户 12-29 定换 |
| Fluent Operator | ❌ | 长处是多个团队各用 CRD 管自己那份配置。这里配置只在 Git 里改、由 ArgoCD 下发，多一个常驻 operator 和一组要手动升级的 CRD 换不来什么，node0 的内存又最紧 |
| 老的 `fluent-bit` chart | ❌ | 上游已标为被 `fluent-bit-collector`（DaemonSet）与 `fluent-bit-aggregator` 取代；它生成 classic 配置，classic 格式官方定在 2026 年底弃用，而把日志整理成 OTel 结构要用的 processor 只有 YAML 配置支持 |
| PVE 宿主加 Fluent Bit 官方 apt 源 | ❌ | 宿主打补丁跑的是 dist-upgrade，加了源就会被顺手升级，版本不再归 Git 管 |

## Decision

```
homelab 两台节点的 Fluent Bit ──Tailscale，NodePort 31318──┐
pve、storage-106 宿主的 Fluent Bit ─────────────────────────┤
oracle 两台节点的 Fluent Bit ───集群内 4318────────────────┼─→ OTel 网关 ──→ Loki（经 loki-gateway）
oracle otel-collector（集群内应用的 OTLP）────────────────┘              └──→ Tempo
指标不经网关：oracle otel-collector ──远程写──→ homelab Prometheus（D3 另议）
```

- **网关**：chart `open-telemetry/opentelemetry-collector`，镜像与 oracle 的 otel-collector 同一个多架构 digest。
  - 只开 OTLP/HTTP（4318，集群外经 NodePort 31318）：Fluent Bit 的 opentelemetry 输出默认就是 HTTP。
  - 对 Loki 按未压缩字节切批，每批 ≤1MiB，Loki 的 gRPC 接收上限与突发上限调到 16MiB / 16MB。单次推送超过任一道，
    每次都是 503 / 429，重试永远不会成功；在无限重试下这一批会一直占着发送，整条管线停住。
    进了 Loki 会比 OTLP 大：没进索引标签的 resource 属性被复制到每一行上。
  - 对 Loki 不限重试，队列落盘在 emptyDir；满了再回压给采集端，由采集端的落盘缓冲接着兜。
  - `groupbyattrs/fluent-bit` 把 Fluent Bit 以日志属性发来的、要成为 Loki 索引标签的那几个键提到 resource 上。
  - 网关和采集端自己的日志不进 Loki：它们报错时正是这条链断的时候，收进来只会在同一条链上打转。
- **Fluent Bit 5.2.2**：k8s 节点用官方 `fluent-bit-collector` chart（每个集群一个 ArgoCD App，oracle 上两个 release：
  vps-1 那份没有 RBAC，按「root 可能被拿走」设防；node0 那份带只读 RBAC，补 `k8s.deployment.name`）；
  PVE 宿主只下载官方的 .deb，版本与 sha256 钉在剧本里。
- **标签与原来逐个一致**：审计流的 90 天保留期按 `service_name` 选，Loki 规则、Grafana 面板、`hubble-flowlog.py` 也按标签查，
  名字差一点就会悄悄退回默认保留期或查不到。homelab 的工作负载与 `service.*` 由一段 lua 照 k8sattributes 的规则算出来。
  不带镜像名、由镜像推出的版本这类没人用、而 Fluent Bit 又拿不准的元数据。
- **入口收口**：Loki、Tempo 的写入只放网关；集群外只剩查询口（Loki 31080、Tempo 31320），只给 k8s-node 上的 Grafana 与运维终端，
  Tempo 的写入口 31317 删掉。
- **homelab 不设接收应用 OTLP 的入口**：换采集端之前 7 天，两集群节点采集器的 OTLP 接收端没收到过任何数据；
  oracle 的 otel-collector 留着这个入口。

## Consequences

- 以后加脱敏、归档、换后端或双写，只改网关一处。
- 常驻内存在 homelab 节点与 PVE 宿主上实测都比原来的 otel-collector / otelcol 小一个数量级。
- 网关放在内存最紧的 node0，是所有日志的必经一环：它停了，各采集端的数据先堆在自己的落盘缓冲里，满了才丢。
  网关的队列在 emptyDir 里，滚动更新换 pod 时没发完的会丢，积压期间别改网关配置。
- Fluent Bit 的缓冲满了是按先进先出丢最早的 chunk，不是暂停读取，所以另有 `FluentBitDroppedLogs` / `FluentBitBufferFilling` /
  `FluentBitOutputStalled` 三条告警。
- 多了一份要自己维护的规则：lua 照 k8sattributes v0.156.0 的源码写，上游改了算法不会自动跟上。
- homelab 的应用要上追踪，得先加入口。
- 改采集配置要注意的几件事（轮转、首次启动从哪读、对账方法、新发送方的上线顺序）写在
  [observability-multicluster.md](../reference/observability-multicluster.md#fluent-bit-配置的约定与坑)。
- 没做：网关上的脱敏与审计归档（原第 6 步）。归档放 R2 还是 OCI、锁定期多长、归档哪些流，都等拍板，跟着重评方案的 D7 / D10 走。
