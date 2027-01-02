# Homelab Changelog

> Last updated: 2027-01-02
> 已经做完的事，一条一行，按时间倒着找。**这里只回答「做过什么」**——
> 还剩什么没做看 [ROADMAP.md](ROADMAP.md)，现在是什么样看 [reference/](reference/README.md)。
> 按年滚动：每年 1 月 1 日把上一年的整份挪进 `changelog/YYYY.md`。往年：[2026](changelog/2026.md)。
>
> 展开细节看链接：复盘在 `records/`，取舍在 `decisions/`，现状在 `reference/`，
> 当时的执行过程在 `plans/`。

### 2027

| 时间 | 内容 |
|------|------|
| 2027-01-02 | **日志迁移收尾**：Loki、Tempo 的写入只放 OTel 网关，Tempo 的写入口 31317 删掉，31080 只剩 Grafana 与运维终端查询；Tailscale ACL 同步收紧。结论写进 [ADR](decisions/log-pipeline-otel-gateway-fluent-bit.md) 与 [observability-multicluster.md](reference/observability-multicluster.md)，迁移方案删除；脱敏与审计归档归回重评方案的 D7 / D10。 |
| 2027-01-02 | **homelab 的 `otel-collector` App 退役**：节点日志前一天已全部换成 Fluent Bit，它让出了全部节点、0 个 pod；删掉 App 与 values，ArgoCD 连带删掉它的七个对象。homelab 仍没有接应用 OTLP 追踪的入口。见 [ADR](decisions/log-pipeline-otel-gateway-fluent-bit.md)。 |
| 2027-01-01 | **oracle node0 的日志也改由 Fluent Bit 送，节点日志采集全部换完**：单独一个带只读 RBAC 的 release（`fluent-bit-node0`）补 `k8s_deployment_name`，标签与原来逐个相同；`otel-collector` 只剩抓指标与收 OTLP。见 [ADR](decisions/log-pipeline-otel-gateway-fluent-bit.md)。 |
| 2027-01-01 | **两台 PVE 宿主的审计日志改由 Fluent Bit 送**（官方 .deb 钉版本与 sha256，`fluent-bit-host-audit.service`），原来的 `otelcol-host-audit` 已删。顺带修了 Fluent Bit 审计输入在日志轮转后整份重读的问题（只匹配正在写的文件）。见 [ADR](decisions/log-pipeline-otel-gateway-fluent-bit.md)。 |
| 2027-01-01 | **`k8s-node` 的日志也改由 Fluent Bit 送**：含 apiserver 审计，首次启动只读新写的行、不重发旧日志。homelab 的 `otel-collector` 已让出全部节点、留作回退，homelab 暂时没有接应用 OTLP 追踪的入口（之前 7 天无人使用）。见 [ADR](decisions/log-pipeline-otel-gateway-fluent-bit.md)。 |
| 2027-01-01 | **`k8s-worker-106` 的日志改由 Fluent Bit 送**：`otel-collector` 让出这台。homelab 流的工作负载与 `service_*` 标签由 lua 照 k8sattributes 的规则算，与原来逐个相同；不再带镜像名等没人用的元数据。加了 Fluent Bit 的丢弃 / 积压 / 停发告警。见 [ADR](decisions/log-pipeline-otel-gateway-fluent-bit.md)。 |
| 2027-01-01 | **`vps-1` 开 auditd，日志由 Fluent Bit 送进 Loki**：镜像内核参数的 `audit=0` 由 `host-hygiene` 从 GRUB 去掉、重启生效；多监视 k3s、出口代理与防火墙配置。vps-1 是 oracle 上第一台用 Fluent Bit 的节点（`fluent-bit-oracle`，没有 RBAC），网关用 groupbyattrs 对齐 Loki 标签。见 [ADR](decisions/log-pipeline-otel-gateway-fluent-bit.md)。 |
| 2027-01-01 | **`vps-1` 接入宿主层安全监控**：12-17 那轮只上了五台，vps-1 12-19 才重装入网，补丁状态、待重启与 Lynis 一直没人看。现在跑同一份共用任务，只装 apt 与 Lynis 两个采集器：镜像内核带 `audit=0`，auditd 先不装；node_exporter 的 textfile 目录改到与其余五台一致，`HostSecurityCollectorMissing` 把 vps-1 纳入 ([宿主安全监控](reference/host-security-monitoring.md)) |
| 2027-01-01 | **`vps-1` 补丁验收补上出口代理**：sing-box 是 Restart=always，崩溃循环进不了 failed，原来的验收看不见 DGX 的主用出口断了；现在核它在跑、tailnet 入站绑在 Tailscale 地址上。同一次补丁重启后 eth1 又让 `networking.service` 失败（12-27 服务商侧关机再开机把镜像文件写了回来），重跑 host-hygiene 修好 ([os-patching §6](runbooks/os-patching.md#6-执行记录)) |
| 2027-01-01 | **`TetragonAppSpawnedShell` 放行容器入口的 shebang 跳转**：12-31 补丁重启后 apps-pg（postgres 镜像入口是 `bash` 形态）与 calibre-web（s6-overlay 用 `bash <脚本>` 拉起服务，一次启动约 22 条）各响一次。父进程、父参数、子参数三者同时匹配才放行，7 天回放只多排除这两个 pod 的启动 ([运行时检测](reference/tetragon-runtime-detection.md)) |
