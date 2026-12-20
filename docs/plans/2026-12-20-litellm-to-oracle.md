# LiteLLM 迁到 oracle（node0）并升到 v1.114.2

> 日期: 2026-12-20
> 状态: 🚧 用户 12-20 允许停机，改走快路径：一次推送同时建 oracle 新实例并让 homelab 老实例停用；入口先由 homelab 的 TCP 转发接住
> 结论: 网关从 homelab 搬到 oracle 的 node0，同时从 1.108.26 直升 v1.114.2（跟上上游近期的安全修复）。
>       停机窗口内一次性复制除 SpendLogs 外的全部表，老库原样保留作回退；SpendLogs 不迁、新库只留 14 天。
>       homelab 里的 `litellm.litellm.svc`、公网路由 llm.meirong.dev、NodePort 31400 一个都不改，靠 `litellm-forwarder`（nginx stream）转到 node0:31400。
> 关联: [litellm-gateway.md](../reference/litellm-gateway.md) · [跨集群搬家 SOP](../runbooks/stateful-service-cross-cluster-migration.md) ·
>       [tailscale-network.md](../reference/tailscale-network.md) · [litellm-upstreams.md](../reference/litellm-upstreams.md)

## 1. 为什么搬、为什么这样搬

- **直连 DGX**：node0 到 DGX / Studio / M2 实测是 Tailscale 直连，homelab 的 k8s-node 到 DGX 只走 DERP 中继。
  中继上传慢，DGX 的读体时限又会掐断大请求（12-19 的 `incomplete request body`）。网关搬到有直连的一侧，是根治而不是调参。
  延迟本身没有改善（两边都是跨境链路），收益是不再占中继带宽、不再因中继抖动出 400。
- **跟上上游安全修复**：上游近期连续发布了安全修复（以 BerriAI/litellm 的 GitHub Security Advisories 为准），新版本都已包含。
- **直升最新而不是 LTS**：用户 12-20 决定直接上最新稳定版。代价是跨了 6 个小版本，且 1.103 → 1.108 之间改过一次 key 白名单语义，
  没有做新旧本地对比——所以用蓝绿兜底，而不是靠预先测试。
- **代价**：oracle 单节点内存 requests 已接近上限，装下网关后余量很薄（见 §6）。这是已知取舍，不是疏漏。

## 2. 落点

| 东西 | 位置 |
|---|---|
| 工作负载 + ConfigMap + 密钥 + 出口策略 | `cloud/oracle/manifests/litellm/`，独立 ArgoCD App `oracle-litellm` |
| Namespace | 留在 oracle 根树（`litellm/namespace.yaml`），业务 App 用 `directory.exclude` 排除 |
| 数据库 | oracle 的 CNPG `apps-pg` 里新增 `litellm` 库（`databases/litellm-tenant.yaml`），Vault 动态凭据 |
| 夜备 | `backup/overlays/oracle` 的逐库 `pg_dump` 加了 litellm（漏了会静默不备份） |
| 搜索工具后端 | SearXNG 仍在 homelab，经 ClusterMesh 全局 Service 解析同一个名字 |
| 回调源码 | 三个 `.py` 在 `cloud/oracle/manifests/litellm/`，ConfigMap 登记到 `check-embedded-scripts.py`（2026-12-20 老实例退役后只剩 oracle 一份）|
| 管理员 / 外部 key 的 master key | **不换**：oracle 的 ESO 直接读 `homelab/litellm` 等原路径（`eso-oracle.hcl`） |

## 3. 阶段

| # | 内容 | 谁 | 状态 |
|---|---|---|---|
| 1 | 仓库侧清单、ACL 授权与 tests、Vault TF、夜备、检查器登记；`just check` 绿 | 我 | ✅ 未提交 |
| 2a | `just vault login` → 应用 Vault TF（`oracle_pg_roles` / `oracle_db_consumers` / eso-oracle 策略）。⚠️ Vault role 名是 `litellm-oracle`，不能叫 `litellm`（与 homelab 共用挂载，同名会覆盖对方） | 用户 + 我 | ✅ |
| 2b | 应用 ACL（只加授权，不收紧任何现有的）；node0 到 m2 / studio 的端口已实测通、`:22` 仍不通 | 我 | ✅ |
| 2c | 提交并推送 → ArgoCD 建库租户、建 `oracle-litellm` | 用户批准 | ☐ |
| 2d | 一次性超管 SQL（`GRANT litellm TO vault …` 与给 `backup_reader` 的显式 CONNECT，见 `litellm-tenant.yaml` 头注释） | 我 | ☐ |
| 3 | 复制除 SpendLogs 外的全部表到 oracle 库 → 新实例起来 → 用测试 key 验收（§5） | 我 | ☐ |
| 4 | 一次推送：老实例停用 + 转发上线 + oracle 新实例建出 → 复制数据 → GRANT → 新实例起来 → 验收 | 我 | ☐ |
| 5 | 观察至少一个完整夜备周期，再退役老实例与老库（§7） | 我 | ☐ |

⚠️ **库租户要在夜备窗口（03:30）之前建出来**：夜备脚本已加 `pg_dump -d litellm`，库不存在时那一晚的备份会在这一行失败
（`set -eu` 故意如此，宁可响也不静默漏备）。推送时间选在能当天跟着做完 2d 的时候。

## 4. 入口：先转发，域名后迁（✅ 2026-12-20 域名已迁到 oracle，见本节末）

快路径（已选）：homelab 的 `litellm` ns 里放 `litellm-forwarder`（`litellm-forwarder.yaml`，nginx `stream`，标签 `app: litellm`、端口 4000），转发到 node0:31400。
所以 `litellm.litellm.svc:4000`、NodePort 31400、公网 `llm.meirong.dev`（homelab 的 HTTPRoute → `litellm` Service）全都不用动，
消费方的 NetworkPolicy 也不用改（它们按「litellm ns 的 app=litellm pod」写）。出口策略里只加了 node0 的 `/32`。

后续（想让公网入口也离开 homelab 时再做，顺序不能反；**2026-12-20 用户批准并已执行，做法与结果见本节末**）：`llm.meirong.dev` 的 DNS 由 external-dns 按 HTTPRoute 自动建，
两个集群各有一份，同时存在两条路由会建出重复 CNAME（SOP §6 的老坑）。1. 先删 homelab 的 `route-litellm.yaml`，并删 Cloudflare 上的
`llm` CNAME 与所有者 TXT `cname-llm`；2. 再在 oracle 加 HTTPRoute（`oracle-gateway` / `kube-system` / 80）。
做完之后 oracle 的 calibre-metadata 改成集群内 `litellm.litellm.svc:4000`，去掉 ACL 里 node0 → k8s-node:31400，
并删掉 `litellm-forwarder`（或只留给集群内消费方）。

**执行记录（2026-12-20，已逐项回读确认）**：①Git 同批：删 `k8s/helm/manifests/gateway/route-litellm.yaml`（只含一个 HTTPRoute）、加 oracle 的
`cloud/oracle/manifests/litellm/route-litellm.yaml`、`litellm-availability` SLO 从 homelab 那组搬到 oracle 那组（指标带 `_total` 与
`cluster="oracle-k3s"`）——☠️ 不搬的话它按家里网关的 Envoy 指标算，路由一走就只剩 `OR on() vector(1)` 的兜底，永远显示 100% 且不会告警。
②两个 external-dns 都是 `upsert-only`，撤路由**不会**自动删记录：同步后手工删了 Cloudflare 上的 `llm` CNAME 与 `cname-llm` TXT（删前再读一次，恰好这两条且 TXT owner=homelab-externaldns 才删）。③oracle 的 external-dns 约 1 分钟后建出新 CNAME 与 owner=oracle-externaldns 的 TXT；CNAME 目标核对为 oracle 的隧道（不是旧的）。
停机窗口从旧路由撤掉到新记录生效，约 2–3 分钟（未精确计时，用户已允许停机）。
④回读：公网 `https://llm.meirong.dev` 验收脚本 13/13 通过（含白名单回归：内部 key 200、外部 key 403、无 key 401）；SLO 告警规则只剩 oracle 组、SLI 有序列；家里 `litellm` ns 只剩转发器、没有重新长出路由。
**决定（2026-12-20，用户）：消费方不再经过 homelab；集群内调用走内部域名，homelab 侧用 ClusterMesh 全局 Service。** 做法：
- oracle 的 `litellm` Service 加 `service.cilium.io/global: "true"` + `shared: "true"`；homelab 的同名 Service（`litellm.yaml`）加 `global` +
  `shared: "false"` + `affinity: "remote"`。于是 homelab 里写 `litellm.litellm.svc:4000` 的工作负载（jobs-sg 的 enrich、open-notebook、openmaic、xiaogpt、
  exam-website、music-bot）**一行清单都不用改**，Cilium 把它负载到 oracle 的 litellm pod。先例：searxng（方向相反）、apps-pg-vault。
- 为什么不走 Cloudflare：enrich 非流式、30 天内有请求 >300s（最长 1267s），Cloudflare 免费档 100s 无响应就回 524，且 `Python-urllib` 这类默认 UA 会被 1010；
  集群内本来也不用出去再绕回来。
- ☠️ `policy-default-local-cluster=true`：CNP 里 `toEndpoints` 不写集群标签就只匹配**本集群**的 pod，对 oracle 的后端不生效、被静默丢包（客户端超时）。
  所以 homelab 有出口默认拒绝的三处（personal-services 的 open-notebook-egress / openmaic-egress、jobs-sg 的 jobs-sg-egress）都加了带
  `io.cilium.k8s.policy.cluster: oracle-k3s` 的规则；其余 ns 只有「拒私网段」的 guard，远端 pod 的身份不是 CIDR，不受影响。对端 oracle 的入口白名单
  （§7.6 第二批）要放行 `io.cilium.k8s.policy.cluster: homelab` 的 personal-services / jobs-sg / media（已写在 `netpol-wave2` 分支）。
- oracle 内的 calibre-metadata 直接写同一个名字（本地 Service）；它用 urllib，走公网会被 1010。出口白名单是 litellm ns 的 `app=litellm:4000`。
- ⚠️ 新依赖：mesh 断了 homelab 的消费方就失去网关（`affinity: remote` 的本地兜底只在远端一个 backend 都没有时生效，隧道断了 Cilium 仍保留最后一次同步的
  远端 backend）。所以 `clustermesh-alerts.yaml` 里三条「mesh 坏了」的规则升成 critical（先例：2026-08 的 dgx-proxy）。
- 通道已实测（读状态）：k8s-node、k8s-worker-106 到 oracle 的 ClusterMesh `1/1 remote clusters ready`、node 与 endpoint 健康 1/1；ACL 已有两节点到
  node0 `10.0.0.26` 的 udp 8472。litellm 只会落在 node0（vps-1 带污点、litellm 不容忍；vps-1 对 homelab 不通）。

**已做（2026-12-20，用户定「都放到 oracle，清掉 homelab 的残余」）**：homelab 的 `litellm` ns 只剩 Namespace 与一个无 selector 的全局影子 Service。
删了：老 Deployment 与 `litellm-config`、nginx 转发器、NodePort 31400、五个 ExternalSecret + 动态凭据的 SA/Role/VaultDynamicSecret、三个 hook ConfigMap、
`guard-private-egress`；三处消费方出口策略里「本集群 litellm pod」那条；homelab apps-pg 入口放行里 litellm 那条。三个 `.py` 用 `git mv` 到 oracle 目录，
检查器登记只剩 oracle 一份。运维入口换成 oracle node0 的 NodePort `100.107.166.37:31400`（`litellm-external` 保留）。
☠️ **清理时踩到的坑（已修）**：Service 从「有 selector」改成「无 selector」后，k8s 不会清掉原来的 `Endpoints/litellm` 与 EndpointSlice——里面还留着已删转发器的 IP。
Cilium 把它当本地 backend，与 oracle 的 backend 并存，新连接约一半落进黑洞（消费方报错或超时）。修法是**连源头一起删**：先删 `Endpoints/litellm`，再删两个 EndpointSlice
（只删切片会被镜像控制器从 Endpoints 重建回来）。以后把有 selector 的 Service 改成影子，同一次操作里要手工清这三个对象；验收要「同一请求连打 8 次」，打一两次会漏掉。
⚠️ 回退不再是「把 replicas 改回 1」：老清单只在 git 历史里，回退要 revert 清理提交、去掉 homelab Service 的 global 注解、并恢复老库的入口放行。

**仍待办**（都要用户在场或要等时间）：
- 老库：homelab apps-pg 的 `litellm` 库与角色、Vault `database/roles/litellm`（`vault/terraform/database.tf`，要 `just vault login`）、备份脚本 2c) 的 `pg_dump litellm`、
  `backup/overlays/homelab/external-secret.yaml` 的 `LITELLM_DB_PASSWORD`、`databases/externalsecret.yaml` 的 `LITELLM_PASSWORD`、`apps-pg.yaml` initdb 里的 `litellm` 租户行
  （CNPG 的 bootstrap 改动要先确认不会触发重建）。**等跨过 12-22 01:51（+8）的凭据边界、确认 mesh 路径稳定后再删，库一删就没有回头路**（夜备最多还留 7 份日快照）。
- ACL：`node0 → k8s-node:31400` 与 `k8s-node, worker → node0:31400` 两条已无监听方，下次 `just tf` 时删（`tailscale/terraform/main.tf`，含 tests 段）。

## 5. 验收清单（阶段 3、4 都要过）

用一把新建的测试 key 和一把现有的内部别名 key，而不是 master key：

- 对话、`json_object`、流式、`/v1/messages`、`/v1/responses`（带 codex 的 `agent_message` 形状）各一次，200；
- **白名单回归**：带别名的内部 key 请求 `studio/main` → 200；外部 key 请求 `studio/main` → 403；无 key → 401；
- 三个回调的启动日志都出现，`requester_ip_address` 记的是 `CF-Connecting-IP` 而不是集群内地址；
- 上游走直连：node0 上 `tailscale ping` 到 DGX 显示 direct，而不是 via DERP；
- 搜索工具：`POST /v1/search/searxng-search` 能经 ClusterMesh 拿到结果；
- 健康检查剔除仍然工作（`order` 降级、`background_health_checks`）；
- **跨过第一个凭据刷新边界再验一次**：数据库动态凭据 48h 刷新、7d 到期，Secret 带 Reloader 标签，换凭据会重启网关。
  最后一次验收必须落在第一次刷新之后（带时效的改动都要跨过第一个过期边界再验一次）。

## 6. 风险与回退

- **内存**：oracle 装下网关后 requests 余量所剩无几。之后在 oracle 加任何东西前先看 `free -m` 的 available；
  真吃紧时的退路是把网关退回 homelab（老实例没删就是现成的）。
- **prisma 迁移不可逆**：新版本启动会改库结构，旧版本不一定能再读。所以新实例连**副本库**，老实例连原库，两边互不影响；
  回退 = 把域名切回去 + 放弃副本，不涉及降级。
- **冻结窗口**：最终复制那一刻 key 变更会丢，所以复制前先停止建 / 改 key（SpendLogs 本来就不迁，丢的只有切换窗口内的少量用量）。
- **蓝绿期间两边各有一份 key 表**：期间任何 `/key/generate`、`/key/update` 只做在老实例上，最终复制再带过去。
- **回退条件**：验收清单任意一项失败，且十分钟内查不出原因 → 回退提交：老 Deployment `replicas` 改回 1、`litellm-forwarder` 去掉（老库没被新实例写过，数据不丢）。
  ⚠️ 全局 Service 生效后回退还要**去掉 homelab `litellm` Service 的 `global` / `shared` / `affinity` 三条注解**（`affinity: remote` 会继续把流量送去 oracle），再放老实例。

## 7. 老实例退役清单（阶段 5）

删清单文件前先 `grep '^kind:' <file>`（Namespace 在文件里会级联删光整个 ns）。homelab 的 `litellm` App 带 `resources-finalizer`，**不能删 App**，只能缩小它的内容。

已做（2026-12-20，见 §4 末）：
- ✅ homelab `k8s/helm/manifests/litellm/` 只剩 `namespace.yaml` 与无 selector 的影子 Service；老 App 保留（缩小）。
- ✅ `check-embedded-scripts.py` 删了 homelab 的四条登记（三个 hook + 路由表），三个 `.py` 已 `git mv` 到 `cloud/oracle/manifests/litellm/`。
- ✅ 现状文档里的 `100.94.186.7:31400` 改成 `100.107.166.37:31400`（oracle node0 的 NodePort）。
- ✅ homelab 三处出口策略只留带 `io.cilium.k8s.policy.cluster: oracle-k3s` 的规则；apps-pg 入口放行里去掉 litellm；`netpol-wave2` 的 `litellm-ingress` 去掉 `100.94.186.7/32`。
- ✅ `music-bot/config.py` 的默认 `LITELLM_BASE_URL` 本来就是 `litellm.litellm.svc`，不用动。

待办：
- homelab 的 `litellm` 库与 Vault 角色等（清单见 §4 末的「仍待办」；homelab 的 ns 里没有 PVC，原先「清 PVC」一条已过时；老库里的历史 SpendLogs 随之消失，这是用户 12-20 同意的）。
- ACL 两条（同上）。
- 稳定结论回写 `reference/` 后**删掉本文件**并从 [README](README.md) 索引移除。
