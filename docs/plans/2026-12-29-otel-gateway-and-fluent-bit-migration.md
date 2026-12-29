# 日志管线改走 OTel 网关，节点采集再逐台换成 Fluent Bit

> 日期: 2026-12-29
> 状态: 🚧 第 1–4 步 12-29～12-30 已上线并验收：两集群的采集器与两台 PVE 宿主的日志、追踪都经网关写 Loki / Tempo；
>       第 5 步（Fluent Bit）与第 6 步（脱敏、归档）待拍板，第 7 步收尾等观察期
> 目标: 两个集群和两台 PVE 宿主的日志、追踪先汇到 oracle 上的 OTel 网关，再由它统一写 Loki / Tempo；
>       网关稳定后，把各节点的采集端逐台换成 Fluent Bit，最后在网关上加脱敏与审计归档。
>       指标不走网关，仍是 oracle 的 otel-collector 远程写到 homelab（以后按重评方案的 D3 改 Prometheus agent）。
> 关联: [可观测性架构重评](2026-12-29-observability-architecture-review.md)（D5 网关、D7 归档、D10 脱敏）·
>       [observability-multicluster.md](../reference/observability-multicluster.md)（现状）·
>       [otel-2026-alignment.md](../decisions/otel-2026-alignment.md)（采集器选型）

## 1. 为什么这样做

homelab 的目的是演练生产里的做法（2026-12-29 用户说明），选型优先选主流、能搬到生产的形态。同日用户定下走网关。

- **网关**：OpenTelemetry 官方文档的两种部署模式里，节点 agent + 中心 gateway 是多集群的常见形态；官方参考实现（Akbank）、
  Elastic EDOT 都是这样。在这里它换来几件事：脱敏、过滤、归档的规则只写一份，不用在 homelab 的 Helm values、oracle 的清单、
  宿主的 Ansible 模板里各写一遍；归档凭据只放网关一处；换后端或双写只改网关；缓冲、重试、丢数监控都集中在一处。
- **Fluent Bit 管节点日志**：云厂商托管的 Kubernetes 日志采集多是 Fluent Bit（GKE、EKS 的 CloudWatch 插件、Azure 的 ama-logs），
  Google Ops Agent 是 Fluent Bit 收日志、OTel Collector 收指标和追踪。Fluent Bit 有 OTLP 输出，OTel 的 groupbyattrs 处理器
  把「从 Fluent Bit 这类扁平格式里提取 resource」列为用途之一，所以 Fluent Bit 接网关是两边都支持的接法。
- **代价**：多一个组件、多一跳，网关放在内存最紧的 oracle node0 上；网关停了，各采集端的数据先堆在自己的发送队列里，满了才丢。
  所以网关上线前先补齐采集链的自监控（第 1 步），再逐段切流量。

## 2. 目标形态

```
homelab                                    oracle-k3s（node0）
  节点采集端 ×2 ──OTLP/HTTP，落盘队列──→   OTel 网关（Deployment）──→ Loki（经 loki-gateway）
  （先是 otel-collector，后换 Fluent Bit）      │  以后：脱敏、审计流另写一份到 R2 锁定桶 └──→ Tempo
pve / storage-106 宿主采集端 ───────────→      │
                                           本集群采集端 ──集群内──→ ┘
指标：oracle otel-collector ──远程写──→ homelab Prometheus（不经网关）
```

## 3. 步骤

每一步单独提交、单独推送，验收过了再进下一步。

| # | 改什么 | 验收 | 回退 |
|---|---|---|---|
| 1 | 部署网关（ArgoCD `otel-gateway`，values `cloud/oracle/values/otel-gateway.yaml`），先不接流量。入口白名单加网关；oracle 采集器开始抓自己和网关的自身指标；新增告警 `otel-pipeline-alerts.yaml` | 网关 pod Ready；homelab Prometheus 里有 `up{job="otel-gateway"}` 且为 1（同时证明采集器 → 网关这条入口策略是通的）；新告警不在 firing | revert 这一提交 |
| 2 | oracle 的 otel-collector 把日志、追踪改发网关（`otel-gateway.monitoring.svc:4318`），发送队列改落盘 | 网关 `sent` 计数与采集器 `sent` 计数同步增长；Loki 里 `{cluster="oracle-k3s"}` 各流照常进新行、标签不变；`OtelExporter*` 不响 | revert；入口白名单里采集器直连 Loki / Tempo 的旧条目在第 7 步之前不删，就是为了这里 |
| 3 | homelab 采集端改发网关：网关加 NodePort（31318），入口白名单加 `k8s-node`、`k8s-worker-106` 的 tailnet /32，Tailscale ACL 的 grant A/B 加端口并补 test（`tailscale/terraform`，要人跑 apply） | 同第 2 步，看 `{cluster="homelab"}`；审计流的保留期归类不变（按 `service_name` 选） | values 改回 31080 / 31317 |
| 4 | pve、storage-106 的宿主采集端改发网关（`security/host/` 模板，跑 host-security 剧本），ACL grant I 加端口 | `{service_name="host-audit", service_instance_id=~"pve\|storage"}` 照常进新行，审计心跳告警不响 | 模板改回 31080，重跑剧本 |
| 5 | Fluent Bit 逐台替换节点采集端：先在 `k8s-worker-106` 只读试跑（输出丢弃，看镜像能否在只到 x86-64-v2 的 J4105 上跑、CPU 与内存比 otel-collector 如何、字段长什么样）；再切这一台（该节点不再跑 otel-collector），依次 `k8s-node`、oracle node0、两台宿主 | 每切一台：Loki 标签逐个对照（`cluster`、`service_name`、`service_instance_id`、`k8s_namespace_name`、`k8s_container_name` 等）；保留期归类、Loki 规则、Grafana 面板、`hubble-flowlog.py` 都照常；观察几天再切下一台 | 该节点改回 otel-collector |
| 6 | 网关上加脱敏（transform / redaction）与审计归档（awss3 → R2 锁定桶，Terraform 管桶与锁规则，令牌经 Vault → ESO 只给网关） | 脱敏规则用样例日志验；归档桶里有对象、锁规则生效 | 去掉对应处理器 / exporter |
| 7 | 收尾：删 Loki 的写入口用法（31080 仍留给 Grafana 查询）与 Tempo 的写入 NodePort 31317、删入口白名单与 ACL 里的旧条目；结论回写 reference / decisions，删本方案 | 旧端口无流量（hubble-flows 里没有新连接） | — |

第 5、6 步各有要先拍板的事：Fluent Bit 的部署方式（官方 Helm chart）与版本；归档放 R2 还是 OCI、锁定期、哪些流（重评方案 §7 第 3 条）。

## 4. 网关配置的取舍

- **只开 OTLP/HTTP（4318）**：Fluent Bit 的 opentelemetry 输出默认是 HTTP，采集端统一走它；以后给 homelab 和宿主开的也只是这一个端口。
- **按字节攒批，单批不超过 1MiB，Loki 那头的上限调大**：单次推送在 Loki 里有两道上限，gRPC 接收上限（默认 4MiB）与突发上限
  （`ingestion_burst_size_mb`，默认 6MB）。超过任一道，每次都是 503 / 429，重试永远不会成功；在网关的无限重试下，这样一批会一直
  占着发送、整条管线停住（另有 `OtelExporterStalled` 告警兜底）。网关量的是 OTLP 的未压缩字节，进了 Loki 会变大：没进索引标签的
  resource 属性被复制到每一行上（本机实测，照 oracle pod 日志的形状约 1.3 倍）。12-29 第 1 步上线当晚就撞上了：oracle 采集器
  回放积压，一批 5154 条在 Loki 内部是 4.7MB，503 重试 5 分钟后整批丢弃。所以网关切到 1MiB（默认上限下也有好几倍余量），
  Loki 两道上限调到 16MiB / 16MB（写入速率仍是 4MB/s），给还在直连的采集端用。本机经网关推 9000 条到默认上限的 Loki，全部写入。
  用 exporter 的 `sending_queue.batch`（`sizer: bytes`）切批，不用 batch processor（后者只能按条数）。
  请求是 gzip 压缩后发出的，loki-gateway（nginx）的请求体上限 4M 碰不到。
- **对 Loki 无限重试，队列落盘（上限 1GiB，emptyDir）**：Loki 重启或限流时数据留在队列里；队列满了再拒给采集端，由采集端的落盘队列接着兜。
  emptyDir 跟着 pod 走：滚动更新换了 pod，旧队列里没发完的会丢；平时队列接近空，积压期间别改网关配置。要跨 pod 保住再换 StatefulSet + PVC。
- **网关和 otel-collector 的自身日志不进 Loki**：它们的报错正发生在这条链断的时候，收进来只会在同一条链上打转。排查看 `kubectl logs` 和自身指标。
- **组件名用 0.156 的新写法**（`otlp_http`、`otlp_grpc`）；旧名仍能用，现有两份采集配置暂不改。
- **镜像与 oracle 的 otel-collector 同一个多架构 digest**，节点上不用另拉；按受限档收紧（非 root、只读根文件系统、不挂 SA token）。
- **自监控**（`k8s/helm/manifests/monitoring/alerts/otel-pipeline-alerts.yaml`）：网关掉线、导出丢数、入队失败、队列过半、接收端持续拒收，
  homelab 与 oracle 的采集端一起覆盖。坑写在规则文件头：同一个计数器 homelab 直抓不带 `_total`、经远程写带；失败计数生来就带值，
  `increase()` 数不到第一次，另用「新出现的序列」那一支补上。

## 5. 推送前做过的验证（2026-12-29）

- 两份配置（网关的 chart 渲染结果、改过的 oracle 采集器配置）都用现网同一镜像跑过 `validate`。
- 本机用同一镜像 + Loki 3.6.8（与现网同版本）跑网关：把 Loki 限速压低逼出大量 429，灌入数万条、几十 MB 的审计型日志，
  网关按字节切批、重试到全部写入，Loki 里每条流的条数与发出的一致、没有重复，标签按 resource 原样保留。
  另外碰巧验证了 Loki 解析不到时的行为：数据一直留在落盘队列里重试，恢复后自己发完。
- 告警：promtool 单测覆盖两种指标名、新出现的失败序列、远程写空档不误报、网关 target 消失与 oracle 整体断流的区分；
  删掉「新序列」那一支后单测会失败（确认测试抓得住）；表达式在现网 Prometheus 上跑过，没有误报。

### 上线后的验收（2026-12-30）

- 第 2 步：采集器发出、网关收到、网关写出三个累计计数对得上（差额在抓取时差之内）；Loki 里 oracle 各流的标签组合、
  结构化元数据字段与切换前一致；切换时刻前后按 2 秒分桶的行数连续，没有缺口。
- ☠️ 对账用原始累计值，别用 `increase()`：新 pod 的计数器在第一次被抓取时已经有几千，`increase()` 数不到这一段，会少算一成多。
- 第 3 步：k8s-node、k8s-worker-106 到 node0:31318 实测能连；homelab 流的标签组合、审计流与 pod 日志的结构化元数据字段
  与切换前一致；等长窗口里平稳的流条数逐条对得上。
- 第 4 步：host-security 剧本在两台 PVE 宿主上跑完（顺带下发了主线上已提交的几处注释），审计日志重启后照常进 Loki，标签与字段不变。
- 改 exporter 名字时，旧名字的落盘队列里没发完的不会再发（队列按名字存）。这几步切换时队列都是空的，也没查到缺口；
  第 5 步换采集端时同样要在队列为空时切。

## 6. 风险与待查

- **Fluent Bit 的标签必须与现在逐个一致**：审计流的 90 天保留期按 `service_name` 选，名字差一点就会悄悄退回 7 天；Loki 规则、面板、
  `hubble-flowlog.py` 也按这些标签查。第 5 步每切一台都要对照，网关上用 groupbyattrs 把扁平字段整理成 resource 属性。
- **Loki 的写入限速**：采集端断线后回放积压时会撞上默认的 4MB/s，网关会重试，但积压排空变慢。要不要调高，看第 3 步之后的实际情况。
- **node0 内存挤压**：12-29 23:20 起 node0 突然多占约 2GB 内存，没有 swap，页缓存被挤掉后整机磁盘颠簸约 20 分钟，tailscaled、
  journald 卡死，k3s 被重启（与本方案的部署无关：早于推送 8 分钟）。网关和 Loki 都在 node0 上，这种时候整条链都停，
  靠各采集端的落盘队列撑住；第 3、4 步起所有采集端都不限重试次数。是谁占的内存没查出来（那段指标与系统日志都丢了）。
- **oracle 远程写丢指标点**不在本方案内（重评方案 D3），新告警刻意不报它。
- **Tailscale ACL** 的 apply 要人批准：第 3、4 步的已在 12-30 apply；第 7 步删旧端口时还要再 apply 一次。
