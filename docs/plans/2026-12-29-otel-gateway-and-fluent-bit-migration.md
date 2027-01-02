# 日志管线改走 OTel 网关，节点采集再逐台换成 Fluent Bit

> 日期: 2026-12-29
> 状态: 🚧 第 1–4 步 12-29～12-30 已上线并验收：两集群的采集器与两台 PVE 宿主的日志、追踪都经网关写 Loki / Tempo；
>       第 5 步（Fluent Bit）12-30 定了部署方式与版本（§5），同日起在 `k8s-worker-106` 只读试跑（输出丢弃，§6）；
>       2027-01-01 起 oracle 的 edge 节点 `vps-1` 用 Fluent Bit 发网关（开 auditd 时顺带，§6 有本机对照），网关加了 groupbyattrs；
>       同日 `k8s-worker-106` 由试跑转为发网关（homelab 的工作负载与 service.* 由 lua 照 k8sattributes 的规则算，§6 有对照），
>       同日控制面 `k8s-node` 也切了（多一份 apiserver 审计，首次启动改为从末尾读，§6），homelab 的 otel-collector 不再调度到
>       任何节点（留作回退），homelab 随之没有接应用 OTLP 的入口（§5：换之前 7 天无人用）；同日两台 PVE 宿主的
>       otelcol-host-audit 换成 Fluent Bit（官方 .deb 钉版本与 sha256，§6）；同日最后一台 oracle node0 也切了
       （单独一个有只读 RBAC 的 release 补 `k8s.deployment.name`，otel-collector 只剩指标与 OTLP，§6），节点采集全部换完；
>       2027-01-02 homelab 的 otel-collector App 退役（用户定不等观察期，§6）；
>       第 6 步（脱敏、归档）待拍板；
>       第 7 步收尾等观察期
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
指标：oracle otel-collector ──远程写──→ homelab Prometheus（不经网关；换 Fluent Bit 后它只管指标，等 D3 改 Prometheus agent）
```

## 3. 步骤

每一步单独提交、单独推送，验收过了再进下一步。

| # | 改什么 | 验收 | 回退 |
|---|---|---|---|
| 1 | 部署网关（ArgoCD `otel-gateway`，values `cloud/oracle/values/otel-gateway.yaml`），先不接流量。入口白名单加网关；oracle 采集器开始抓自己和网关的自身指标；新增告警 `otel-pipeline-alerts.yaml` | 网关 pod Ready；homelab Prometheus 里有 `up{job="otel-gateway"}` 且为 1（同时证明采集器 → 网关这条入口策略是通的）；新告警不在 firing | revert 这一提交 |
| 2 | oracle 的 otel-collector 把日志、追踪改发网关（`otel-gateway.monitoring.svc:4318`），发送队列改落盘 | 网关 `sent` 计数与采集器 `sent` 计数同步增长；Loki 里 `{cluster="oracle-k3s"}` 各流照常进新行、标签不变；`OtelExporter*` 不响 | revert；入口白名单里采集器直连 Loki / Tempo 的旧条目在第 7 步之前不删，就是为了这里 |
| 3 | homelab 采集端改发网关：网关加 NodePort（31318），入口白名单加 `k8s-node`、`k8s-worker-106` 的 tailnet /32，Tailscale ACL 的 grant A/B 加端口并补 test（`tailscale/terraform`，要人跑 apply） | 同第 2 步，看 `{cluster="homelab"}`；审计流的保留期归类不变（按 `service_name` 选） | values 改回 31080 / 31317 |
| 4 | pve、storage-106 的宿主采集端改发网关（`security/host/` 模板，跑 host-security 剧本），ACL grant I 加端口 | `{service_name="host-audit", service_instance_id=~"pve\|storage"}` 照常进新行，审计心跳告警不响 | 模板改回 31080，重跑剧本 |
| 5 | Fluent Bit 逐台替换节点采集端（部署方式见 §5）：先在 `k8s-worker-106` 只读试跑（输出丢弃，看镜像能否在只到 x86-64-v2 的 J4105 上跑、CPU 与内存比 otel-collector 如何、字段长什么样、首次启动从哪读）；再切这一台（该节点不再跑 otel-collector），依次 `k8s-node`、两台 PVE 宿主（换掉 otelcol-host-audit）、oracle node0（放最后：只接管日志，otel-collector 留着管指标，最好与 D3 一起做） | 每切一台：Loki 标签逐个对照（`cluster`、`service_name`、`service_instance_id`、`k8s_namespace_name`、`k8s_container_name` 等）；保留期归类、Loki 规则、Grafana 面板、`hubble-flowlog.py` 都照常；观察几天再切下一台 | k8s 节点：revert 改 nodeAffinity 的那个提交（homelab 2027-01-02 起要先 revert App 的退役提交，§6）；宿主：剧本改回 otelcol 重跑 |
| 6 | 网关上加脱敏（transform / redaction）与审计归档（awss3 → R2 锁定桶，Terraform 管桶与锁规则，令牌经 Vault → ESO 只给网关） | 脱敏规则用样例日志验；归档桶里有对象、锁规则生效 | 去掉对应处理器 / exporter |
| 7 | 收尾：删 Loki 的写入口用法（31080 仍留给 Grafana 查询）与 Tempo 的写入 NodePort 31317、删入口白名单与 ACL 里的旧条目；结论回写 reference / decisions，删本方案 | 旧端口无流量（hubble-flows 里没有新连接） | — |

第 5 步的部署方式与版本 12-30 已定（§5），试跑同日开始（ArgoCD `fluent-bit`）。第 6 步还要先拍板：归档放 R2 还是 OCI、锁定期、哪些流（重评方案 §7 第 3 条）。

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

## 5. Fluent Bit 的部署（2026-12-30 定）

**k8s 节点用官方的 `fluent-bit-collector` chart**，ArgoCD 每个集群一个 App、values 各一份；**两台 PVE 宿主用官方的 Debian 13 安装包**，
由 host-security 剧本安装。版本统一用 Fluent Bit 5.2.2（chart 1.2.1）。

- **为什么是这个 chart**：Fluent Bit 文档推荐在 Kubernetes 上用 DaemonSet 加官方 chart，但 [fluent/helm-charts](https://github.com/fluent/helm-charts)
  里原来的 `fluent-bit` chart 已标为被 `fluent-bit-collector`（节点采集，DaemonSet）和 `fluent-bit-aggregator`（汇聚）取代，
  文档的 Kubernetes 页还停在老 chart。更要紧的是配置格式：classic 格式官方定在 2026 年底弃用
  （[classic mode](https://docs.fluentbit.io/manual/administration/configuring-fluent-bit/classic-mode)），把日志整理成 OTel 结构要用的
  processor 只有 YAML 配置支持。老 chart 生成 classic 配置；新 chart 原生 YAML，默认输入已把 Kubernetes 元数据挂成 processor。
- **不用 Fluent Operator**：它的长处是多个团队各用 CRD 管自己那份配置。这里配置只在 Git 里改、由 ArgoCD 下发，多一个常驻的 operator
  和一组要手动升级的 CRD 换不来什么，node0 的内存又最紧。
- **chart 已经提供的**：`/var/log` 只读挂载、根文件系统只读、去掉全部 capability；打开 `storage` 后读取位置和发送缓冲落在宿主目录，
  pod 重建不丢（相当于现在的落盘队列）；能生成 ServiceMonitor；pod 模板带配置的 checksum，改配置就滚动重启，不开热加载 sidecar；
  镜像默认从 ghcr.io 拉，碰不到 Docker Hub 的匿名限流。
- **要自己写的**：
  - 逐台切换靠 Git：两个 DaemonSet 都按主机名写 nodeAffinity（Fluent Bit 用 `In`，otel-collector 用 `NotIn`），切一台一个提交，
    回退就是 revert，不给节点手工打标签。
  - 只接日志：12-30 查过，两个集群节点采集器的 OTLP 接收端近 7 天没收到任何 span 或 OTLP 日志，所以 Fluent Bit 不开 OTLP 输入、不暴露端口。
  - 输入覆盖现在的五路：容器日志、hubble 的两个文件、apiserver 审计、宿主 auditd。`/var/run/cilium/hubble` 要另挂，其余都在 `/var/log` 下。
  - oracle 上的 vps-1（2027-01-01 改）：原定避开它（那时它上面没有要收的日志），开了 auditd 之后它成了 oracle 上第一台用 Fluent Bit 的节点，
    只收日志、没有 RBAC、不用 kubernetes processor（元数据取自 `/var/log/pods` 的文件路径），显式容忍 edge 污点（`cloud/oracle/values/fluent-bit.yaml`）。
  - 网络策略（chart 不带）：出方向放行 apiserver（取 Kubernetes 元数据）、网关（homelab 到 node0:31318，oracle 走集群内 4318）、DNS；
    入方向只放 Prometheus 抓指标；oracle 网关的入口白名单要加上 oracle 本集群 Fluent Bit 的 pod（homelab 的经 NodePort 进来，
    源地址是节点的 tailnet IP，第 3 步已放行）。homelab 的那条随试跑写好了
    （`k8s/helm/manifests/fluent-bit/`，试跑期只放 apiserver 与 DNS），切流量时加网关。
  - 镜像钉 tag@digest；requests / limits 按试跑实测定。
- **试跑时定**：
  - 首次启动从哪读：chart 默认从头读（`read_from_head: true`），切换的那台会把盘上的旧日志重发一遍，逐条对账就对不上；
    改成从尾读又会漏掉切换的那几秒。试跑的做法：读取位置记在宿主目录（`storage.enabled`），试跑期间就一直跟到文件末尾，
    首次启动的那次从头读发生在输出丢弃的时候。切一台分两个提交：先把这台的输出改成网关（两边同时发，短暂重复），
    再让 otel-collector 让出这台；Fluent Bit 从记下的位置接着读，不重发旧日志、也不留缺口。
    从哪读照 otel-collector：容器日志与 hubble 从头读，两份审计从末尾读（首次启动不回灌旧事件）。
  - x86-64-v2：源码里 x86 的 SIMD 只用 SSE2（x86-64 基线就有），官方 Dockerfile 没指定更高的指令集，应能在 J4105 上跑，以实测为准。
- **PVE 宿主**：两台是 PVE 9.3（Debian 13），官方软件源里有 Debian 13 的 5.2.2，与 k8s 侧同版本。不把官方 apt 源加进系统：
  `install-updates` 跑的是 dist-upgrade，加了源就会在打补丁时被顺手升级，版本不再归 Git 管。照 trivy、otelcol 现在的做法，
  把 .deb 的版本和 sha256 写进剧本；systemd 资源限制照搬 otelcol-host-audit（`MemoryMax=128M`、`CPUQuota=20%`、`Nice=10`）。
- **顺序**：`vps-1`、`k8s-worker-106`、`k8s-node`、两台宿主、oracle node0，2027-01-01 全部切完。node0 的 otel-collector 还在抓整个集群的指标、远程写到 homelab，
  Fluent Bit 在那台只接管日志，现在那台同时跑两个采集代理；原想与 D3（指标改 Prometheus agent）一起做，D3 未定，先切日志。宿主上是整个换掉 otelcol。

## 6. 推送前做过的验证（2026-12-29）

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

### 第 5 步试跑前的本机验证（2026-12-30）

用试跑同一个镜像（5.2.2，钉 digest）和 chart 渲染出的配置：

- 原样配置 `--dry-run` 通过。去掉 kubernetes processor（本机没有 apiserver）、输出改成 stdout，照集群里的限制跑
  （只读根文件系统、去掉全部 capability、root）：`/` 与 `/api/v2/health` 都是 200，chart 自带的两个探针能用。
- containerd 切开的 `P` / `F` 两段合成了一条；Fluent Bit 自己的日志被排除；两份审计只读到启动之后追加的行；
  读取位置写进了数据目录。
- 记录长相：容器日志是 `time`、`stream`、`_p`、`log` 四个字段，时间取自 CRI 行首。hubble 与两份审计的记录时间是读到的时刻，
  otel-collector 现在从审计行里解析事件时间（`msg=audit(…)`、`requestReceivedTimestamp`），切审计流之前要补上同样的解析，
  否则断线补发的事件时间不对。字段怎么映射到现在的 Loki 标签，要等输出改成 OTLP 时对着网关逐个核。
- 输入匹配不到文件时不报错，但目录本身不存在时，每次扫描（10 秒）报一条 `read error, check permissions`。
  `/var/log/kubernetes/audit` 在 worker 上本来没有，是 otel-collector 的 hostPath（DirectoryOrCreate）建的；
  otel-collector 让出一台之后目录还在，但新装的节点上就会一直报，所以 values 里照 otel-collector 也用 DirectoryOrCreate 建这个目录。

### 第 5 步试跑（2026-12-30 起，`k8s-worker-106`）

- 能跑：启动日志里 SIMD 只用 SSE2，J4105 上没有崩溃、没有重启。网络策略的三条都通：kubernetes processor 连上了 apiserver
  （经 DNS 解析 `kubernetes.default.svc`），Prometheus 抓得到指标。
- 首次启动把盘上的容器日志与 hubble 流量日志从头读了一遍，一分钟内读完、全部丢弃，没有积压；CPU 峰值远低于 limit。
- 平稳后 CPU 与内存都只有同节点 otel-collector 的零头。这个比较不对等：试跑没有序列化、压缩和发送，切流量后要再量一次再定 requests / limits。
- 发现并修了一处：kubernetes processor 拉 pod 元数据的 HTTP 缓冲默认 32k，API 返回的 pod 对象带 managedFields，
  cilium agent 这类超过它就拿不到元数据（日志里是 `cannot increase buffer`）。改成 `buffer_size: 0`（按需扩）。

### vps-1 上线前的本机对照（2027-01-01）

用同版本的镜像在本机搭：Loki 3.6.8（`otlp_config` 同线上）、网关（chart 渲染出的配置，加了 `groupbyattrs/fluent-bit`）、
otel-collector 作参照（vps-1 若用它时的配置，`cluster` 改名以区分）与 Fluent Bit（chart 渲染出的配置，只读根文件系统、去掉全部 capability、root），
两个采集端读同一批文件：

- pod 日志、宿主审计、hubble 三类流的 Loki 标签、结构化元数据与正文逐条相同；containerd 切开的 `P` / `F` 两段都合成一条；两边都不收自己的日志。
- 审计记录的时间取自事件的 `msg=audit(…)`（写了一小时前的事件，两边的时间戳相同）；容器日志取 CRI 行首时间，到纳秒相同；
  hubble 两边都是读到的时刻（otel-collector 也不解析），差在几十毫秒。
- 唯一的差别：Fluent Bit 发的记录没有 `observed_timestamp` 结构化元数据。仓库里没有规则、面板、脚本用它。
- otel-collector 发的日志经过加了 groupbyattrs 的网关，标签与线上现有的流相同（那几个键在它的 resource 上、不在日志属性里）。
- 同样输入下常驻内存：Fluent Bit 约 12MiB，otel-collector 约 36MiB。

### k8s-worker-106 切换前的本机对照（2027-01-01）

homelab 的 otel-collector 还有 k8sattributes（`extract.metadata` 全集 + `otel_annotations: true`），Loki 标签比 oracle 多出
工作负载（`k8s_deployment_name` 等）与 `service_namespace` / `service_instance_id`，`service_name` 也由它按规则算，不是容器名。
Fluent Bit 这边：kubernetes processor 取 pod 对象（打开 `labels`、`annotations`、`owner_references`），再由一段 lua
照 k8sattributes v0.156.0 的 `extractPodAttributes` 逐条算（读的是它的源码，规则与差别写在 values 的 lua 上方）。

本机用 5.2.2 镜像与 chart 渲染出的配置跑真的 kubernetes processor：经只听本机的 `kubectl proxy` 取 homelab 的真实 pod 对象，
按当时集群里全部 107 个容器的 `/var/log/pods` 路径各写一行，经本机网关（线上同配置）进本机 Loki，再与线上 Loki 里
otel-collector 发的同一批流比：

- 标签：线上 12 小时内有日志的 39 条流（Deployment / DaemonSet / StatefulSet 的 pod）逐个相同；Job 的 pod 另按记录本身对照
  线上 4 天里的 17 条流，`k8s_job_name`、`k8s_cronjob_name` 与 `service_name`（CronJob 名）也都相同。
  带 `app.kubernetes.io/instance` 的 pod（如 external-secrets 的三个组件都叫 `external-secrets`）与 init 容器按同一规则得出。
- 结构化元数据：去掉下面有意不带的几项，键与值都相同。不带的是 `container_image_name`、`container_image_tag`、由镜像推出的
  `service_version`、`k8s_pod_start_time`、`k8s_cluster_uid`、`observed_timestamp`：仓库里没有规则、面板、脚本用它们，
  而 Fluent Bit 拿到的是运行时报的镜像（这次有 55 个容器与 spec 里的写法不同），照抄会是错的值。
- 两份审计的事件时间从记录里解析，到纳秒相同；hubble 与 vps-1 一样。Fluent Bit 与 otel-collector 自己的日志不收。
- 试跑读的是 `/var/log/containers` 下的软链，这次改读 `/var/log/pods`：tail 的 db 默认只按 inode 认文件，本机换路径后只读到新追加的行，
  切过来不会重发盘上的旧日志。
- 发送缓冲满了 Fluent Bit 是按先进先出丢最早的 chunk，不是暂停读取（`src/flb_input_chunk.c`），与 otel-collector 队列满了拒收不同。
  所以加了 `FluentBitDroppedLogs` / `FluentBitBufferFilling` / `FluentBitOutputStalled`（`otel-pipeline-alerts.yaml` 的 fluent-bit 组，
  promtool 单测覆盖正反两面；把 Stalled 的 `unless` 改成 `and` 单测会失败），在线上 Prometheus 上求值无误报。

### k8s-node（2027-01-01）

用户定不等 106 的观察期，直接切。与 106 不同的两处：

- 首次启动从哪读：106 试跑时已有 db，切过来从记下的位置接着读；k8s-node 上没跑过 Fluent Bit，原来容器日志与 hubble 从头读，
  会把盘上已由 otel-collector 发过的旧日志整份重发一遍。改成已有文件一律从末尾读，启动后新出现的文件（新 pod、轮转）
  仍从头读（`read_newly_discovered_files_from_head` 默认 true，`plugins/in_tail/tail.c`）。本机验过：已有文件里的旧行不发，
  启动后追加的行与新文件的行都发。106 有 db 记录，不受影响。两边重叠到 otel-collector 让出，不留缺口。
- apiserver 审计：otel-collector 发的只有 `service.name`、`cluster`、`k8s.cluster.name` 三个 resource 属性（`include_file_name: false`，
  时间取 `requestReceivedTimestamp`），Fluent Bit 这一路相同（解析时间见 106 一节）。Fluent Bit 查 pod 的 GET 走 ServiceAccount，
  审计策略对 ServiceAccount 的 get / list / watch 记 `None`，不会自己往审计里灌。
- 轮转（2027-01-01 切 PVE 前本机复现后改）：两份审计原来照 otel-collector 匹配带轮转文件的路径（`audit.log*`、`audit*.log`）。
  Fluent Bit 跟着改名后的文件读完、过 `rotate_wait` 就放掉并删掉它在 db 里的位置，路径再匹配到它就当新文件从头重读，
  每次轮转整份重发一遍（官方文档 tail「File rotation」写明路径不能匹配轮转出的文件；otel-collector 按文件开头的指纹认文件，
  没有这个问题）。三处（homelab、oracle 的 values 与 PVE 的模板）都改成只匹配正在写的文件、`rotate_wait: 30`，本机验过
  两次轮转、两次重启每行恰好一份。切过来之后三台都还没轮转过，所以线上没发生过。代价是 Fluent Bit 停着的时候发生轮转，
  停机到轮转之间写进旧文件的行收不到。

### 两台 PVE 宿主（2027-01-01）

- 装法：官方 apt 源里 trixie 的 `fluent-bit_5.2.2_amd64.deb`，只下载这一个文件、不加源。校验和逐环核过：`InRelease`
  用官方安装文档给的签名密钥指纹验签 → 其中 `Packages.gz` 的 SHA256 → 该版本 .deb 的 SHA256。包的 postinst 只在升级时
  try-restart 自带的 `fluent-bit.service`，新装不启用；剧本保持它停用，另起 `fluent-bit-host-audit.service`
  （专用用户 + `adm` 组，`MemoryMax=128M`、`CPUQuota=20%`、`Nice=10`，沙箱同原来的 otelcol）。依赖里两台都只缺 `libpq5`，由 apt 从 Debian 源补。
- 配置本机先跑过：`--dry-run` 不写状态目录、配置错了退出码 1；首次启动从末尾读、事件时间从 `msg=audit(…)` 解析到毫秒相同；
  轮转见上一条。字段与原来 otelcol 发的相同（流标签 `cluster`、`service_name`、`service_instance_id`，结构化元数据
  `host_name`），没有 `k8s.cluster.name`，与原来一样。
- 交接在剧本里：先起 Fluent Bit，等 30 秒（otelcol 的 batch 最多攒 10 秒）再停 otelcol，随后删掉它的 unit、二进制、配置、
  队列目录与用户。两台先 `--check --diff` 再实跑（storage 先、pve 后）：两边的流标签不变，交接那一分钟两边各有一部分、
  前后没有空档，交接后手写的心跳经 Fluent Bit 进了 Loki。常驻内存（cgroup）比原来的 otelcol 小一个数量级以上。

### oracle node0（2027-01-01）

- 单独一个 release：oracle 的流带 `k8s_deployment_name`（otel-collector 的 k8sattributes 从 API 补的），只看文件路径得不到；
  vps-1 那个 release 按「root 可能被拿走」不挂 token，同一个 DaemonSet 又没法只在一台上挂，所以 node0 另起 `fluent-bit-node0`
  （`fluent-bit-oracle` App 的第二个 Helm 源，`releaseName` 必写，不然与第一个源撞名），带 chart 自带的只读 pods / namespaces RBAC，
  kubernetes processor 取 pod 对象，lua 只算 Deployment 名（同 homelab 那段的 ReplicaSet 分支）。
- 推送前本机对照：本机的 Fluent Bit 经只听本机的 `kubectl proxy` 取 oracle 的 pod 对象，给 node0 上全部容器的路径各写一行，
  算出的标签与 Loki 里 24 小时内有日志的 node0 流逐个相同。
- 上线（e7e7352c）：网关入口白名单在 `oracle-monitoring` App，比 `fluent-bit-oracle` 晚同步约 3 分钟，这段时间 Fluent Bit 连网关被静默丢包，
  缓冲落盘、恢复后 45 秒内补发完，没丢；但它每个 tag 各自重连，丢包判定把 hubble-verdicts 灌了 4 分钟（每分钟约九千条，
  两个采集端各送一份），`CiliumPolicyDrops` 响了一次。下次新增集群内发送方，先推入口白名单、再推发送方。
- 对照：两边同时发期间，node0 的 pod 流没有一条换了标签，没有时间早于启动的行；两份审计按文件在一个封闭时间窗里逐条对过，
  两边合起来恰好等于文件行数，结构化元数据只少 `observed_timestamp`。同一条 apiserver 审计偶有 1ns 之差（Fluent Bit 解析时间的舍入），不影响查询。
  ⚠️ Loki 对同流、同时间戳、同内容的行会丢掉后到的那份，但不总是（这次有的两份都留着），所以按来源分别数行数证明不了完整，
  要拿文件行数或 `fluentbit_input_records_total` 对。
- 交接：otel-collector 去掉 filelog 与四条日志管道和那几个 hostPath，留着指标与 OTLP；它的 filelog 读取位置
  （`/var/lib/otelcol/receiver_filelog_*`）随后删掉，回退时才不会从切换那一刻接着读、把 Fluent Bit 发过的再发一遍。
  homelab 两台上 otel-collector 留下的同样几个位置文件同日一并删掉（连同改名前的 `otlphttp/loki`、`otlp/tempo` 撂下的旧队列），
  所以回退 homelab 也一样：容器日志与两份审计从末尾读（`start_at: end`），hubble 两路是 `start_at: beginning`，当前文件会整份重发一次。
  node0 这份 Fluent Bit 的自身指标由 otel-collector 抓（job `fluent-bit`），`FluentBit*` 告警两集群共用，按 `cluster` 分。
- Fluent Bit 不收自己的日志（同 homelab）：交接前 node0 上它的日志由 otel-collector 顺带收着，交接后没有了，排查看 `kubectl logs`。

### homelab 的 otel-collector 退役（2027-01-02）

- 用户定不等观察期。删掉 `argocd/applications/otel-collector.yaml` 与它的 values（`k8s/helm/values/opentelemetry-collector.yaml`）；
  root App 剪掉这个 Application，它的 finalizer 连带删掉 homelab 上的七个对象：DaemonSet（已是 0 个 pod）、ConfigMap、Service、
  ServiceAccount、ServiceMonitor、ClusterRole 与 ClusterRoleBinding，没有 Namespace 与 PVC。
- 删前核过：homelab 没有 pod 的环境变量指向 `otel-collector.monitoring.svc` 或 4317 / 4318，也没有网络策略按它的标签选。
  告警规则是按 `job` / `cluster` 泛写的，不用改；它的 ServiceMonitor 一走，`job="otel-collector", cluster="homelab"` 的序列随之停更。
- 推送后约 1 分钟 root App 剪掉它，七个对象都已删除，其余 App 全部 Synced / Healthy。随后删了两台节点上的 `/var/lib/otelcol`
  （hostPath，只剩网关的两个发送队列，没有进程占用），homelab AppProject 也去掉了 OTel 的 chart 源（等 App 删完才改，
  免得它在删之前先报源不被允许）。
- 回退：先 revert 去掉 chart 源的提交，再 revert 退役提交，拿回的是 0 个 pod 的状态，最后 revert 让出节点的两个提交
  （106、k8s-node 各一个）。读取位置与队列都已删，容器日志与两份审计从末尾读，hubble 两路当前文件整份重发一次。

## 7. 风险与待查

- **Fluent Bit 的标签必须与现在逐个一致**：审计流的 90 天保留期按 `service_name` 选，名字差一点就会悄悄退回 7 天；Loki 规则、面板、
  `hubble-flowlog.py` 也按这些标签查。第 5 步每切一台都要对照，网关上用 groupbyattrs 把扁平字段整理成 resource 属性。
- **Loki 的写入限速**：采集端断线后回放积压时会撞上默认的 4MB/s，网关会重试，但积压排空变慢。要不要调高，看第 3 步之后的实际情况。
- **node0 内存挤压**：12-29 23:20 起 node0 突然多占约 2GB 内存，没有 swap，页缓存被挤掉后整机磁盘颠簸约 20 分钟，tailscaled、
  journald 卡死，k3s 被重启（与本方案的部署无关：早于推送 8 分钟）。网关和 Loki 都在 node0 上，这种时候整条链都停，
  靠各采集端的落盘队列撑住；第 3、4 步起所有采集端都不限重试次数。是谁占的内存没查出来（那段指标与系统日志都丢了）。
- **node0 负载叠加时整机卡住**（2026-12-30 15:01–15:17，UTC+8）：每周的 Lynis 审计（host-security 装的
  `host-lynis-textfile.timer`）刚开跑，第 5 步试跑的推送随即触发 ArgoCD 重新渲染（这次还改了 AppProject）。
  15:05 起 k3s 访问 kine（SQLite）的请求超时，节点 NotReady 约两分钟，一批容器被探针判死重启，apps-pg 一度拒绝连接，
  十来分钟后恢复，没有 pod 被驱逐。复盘：Lynis 单独跑的那几次（包括不限资源的发行版每日那份）k3s 日志里一条超时都没有，
  这次前四分钟的 CPU、IO 也和那几次没有两样；垮在 15:03–15:05 可用内存骤降之后（node0 没有 swap，sar 里随即出现大量直接回收和缺页），
  和 12-29 那次内存挤压是同一种死法。ArgoCD controller 只多占了一小部分，其余是谁没查出（k3s 自身不在容器指标里）。
  host-security 剧本随后停用了发行版的每日 `lynis.timer`、采集器改用 `CPUWeight=idle`（原来的 `Nice=19` 挡不住它与 k3s 平分 CPU）、
  每周的 Lynis 挪到北京时间周四 04:30。这只是减负、错开推送。同日 node0 开了 zram，给容器以外的进程（k3s 自身、shim、系统服务）
  一个换出的去处（[ADR](../decisions/oracle-node0-zram-swap.md)）；多占内存的来源仍没查出，收紧 limit 另议。
- **oracle 远程写丢指标点**不在本方案内（重评方案 D3），新告警刻意不报它。
- **Tailscale ACL** 的 apply 要人批准：第 3、4 步的已在 12-30 apply；第 7 步删旧端口时还要再 apply 一次。
