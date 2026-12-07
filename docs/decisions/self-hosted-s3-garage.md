# 自建 S3：homelab 上跑 Garage 单节点，安全网是 restic

> 日期: 2026-12-07
> 状态: ✅ 已实施（homelab，ns `garage`；首个消费方是 exam-website 的试卷资料）
> 关联：[runbooks/garage-s3.md](../runbooks/garage-s3.md)（引导、备份核查、恢复）·
> [reference/storage.md](../reference/storage.md)（PVC 清单与备份归属）·
> [cluster-placement-for-new-services.md](cluster-placement-for-new-services.md)

## Context

exam-website（私有仓库，KET 练习站）后续要上传试卷扫描、裁图和听力音频。它的存储层只有一个
53 行的接口（`src/storage/assets.ts`，读写删三个函数），现在写本地目录；设计文档设想的是
Longhorn/NFS 的 RWX 卷加 2 副本，而 homelab 可写卷只有 `local-path`（RWO），读写 NFS 已于 2026-07-11 退役。

当时的约束：

- 数据量小（18 套卷的页图和裁图约 100MB，音频还没进来），上传低频，只有管理员写。
- 版权素材：学生只能经应用鉴权读取，S3 端点不能上公网，直连 / 预签名 URL 没有用处。
- homelab 控制面是会发热的 5600H 笔记本，内存余量有限；oracle 只剩约 2.6GB 可用。
- 离站备份仍未做（ROADMAP #1）：任何自建存储和 restic 仓库都在同一屋檐下。

讨论里我先提的是「先用 PVC，需要时再换」：存储接口很小，以后换的成本低，Garage 单节点的耐久性
本来也和直接用 PVC 一样。用户 2026-12-07 拍板：上 Garage 单节点，把备份做好。理由是把应用和节点
本地盘解耦（以后应用可以多副本、可以漂移），Mac 上的导入脚本也能经 port-forward 直接写 S3，
不必往 local-path 卷里 `kubectl cp`。

## Decision

**Garage v2.6.0 单节点**，homelab，ns `garage`，只有 ClusterIP，清单在
[`k8s/helm/manifests/garage/`](../../k8s/helm/manifests/garage/)。

| 取舍 | 选择 | 为什么 |
|---|---|---|
| 软件 | Garage | Rust 单静态二进制、内存小、官方多架构镜像（含 arm64，留着迁 oracle 的出口）。AGPLv3，自用无碍 |
| 元数据引擎 | `sqlite`（不用默认的 LMDB） | 官方文档：LMDB 非正常关机后容易损坏，靠别的节点重建；单节点没有别的节点。LMDB 也不跨架构 |
| 耐久开关 | `metadata_fsync`、`data_fsync` 都开 | 单副本丢块没有第二份；写慢一点对这个量级无所谓 |
| 压缩 | `compression_level = "none"` | PNG / MP3 本来就压不动，白烧热笔记本的 CPU |
| 落点 | 钉 `k8s-node` | 控制面那份夜备只扫自己节点的 local-path；worker 内存已用满 |
| 暴露 | 不建 HTTPRoute | 版权素材必须经应用鉴权，S3 不上公网 |
| 备份 | 夜备先调 `CreateMetadataSnapshot` 拍一致快照，再整目录进 restic（排除热的 `db.sqlite*`）；另开 6h 自动快照兜底；月度演练恢复快照并判 `integrity_check` 与新鲜度 | 元数据库被活进程持有，热拷不一致；先快照后拷块，保证备份里的块覆盖快照引用的块 |

### 鉴权面与管理 UI

Garage 的鉴权全是它自己的，**不接 ZITADEL**。所有端口都只在 ClusterIP 后面：

| 入口 | 鉴权 | 谁在用 |
|---|---|---|
| S3 API `:3900` | SigV4 访问密钥（`garage key create`），权限只到桶级 read / write / owner；匿名请求一律 403 | 应用（目前只有 exam-website 一把 key） |
| 管理 API `:3903/v2/*` | `Authorization: Bearer`。可以是配置里的 `admin_token`（scope `*`、永不过期），也可以是 `garage admin-token create` 发的附加 token（能限 `--scope`、设 `--expires-in`，存在 Garage 元数据里） | 夜备用 `admin_token` 调 `CreateMetadataSnapshot` |
| 管理 UI `:3903/ui/`（`/` 会 302 过去） | v2.6.0 内置的「Garage Web Admin」：登录时输管理 API token，前端自己带 Bearer 头调 `/v2/*`。**不支持 OIDC / SSO**（前端里没有任何 OIDC 逻辑） | 只经 port-forward，见下 |
| 指标 `:3903/metrics` | `metrics_token`（scope `Metrics`） | 还没有抓取，先占位，免得以后接指标时裸奔 |
| `:3903/health` | 无 | 就绪探针 |
| RPC `:3901` | `rpc_secret` | 只绑 `127.0.0.1`，不出 Pod |

**管理 UI 暂不对外开放**（用户 2026-12-07 决定）：

- UI 和管理 API 同源，开放 UI 就等于把整套管理 API（发 key、删桶、改 layout）放上公网，只靠一个 bearer token
  挡着。公网上只靠应用自带口令的管理面已经有 Nakama 控制台和 Timeslot `/admin/`
  （[security.md §11](../reference/security.md#11-已知缺口与路线图) 第 7、10 条），不再添一个。
- 要接 ZITADEL，只能在前面加 [per-app oauth2-proxy](../reference/identity.md#无法直连-oidc-的应用per-app-oauth2-proxy)。
  这条路目前没有实例、也没有模板。所有运维又都能用 `kubectl exec deploy/garage -- /garage …` 完成，UI 只是图方便，
  为它新起一套不值得。
- 要用时：port-forward 加一个一小时后失效的临时 token，步骤见
  [runbook](../runbooks/garage-s3.md#打开管理-ui只经-port-forward)。

什么时候重新评估：UI 要常用，或者要给管理员以外的人用。到时先上 per-app oauth2-proxy（只放行指定用户），
UI 用单独发的、限 scope、带过期的 token，不用 `admin_token`。不采用「proxy 替浏览器代填 token」：proxy 得常驻一个
全权 token，过了 SSO 就是全权，而且它和前端自带的 Authorization 头谁覆盖谁没有验证过。

### 否决的选项

| 选项 | 否决理由 |
|---|---|
| MinIO | 社区版 2025-10 停发预编译二进制和镜像，2025-12 进入维护模式，另有报道说 2026 年已归档（各来源日期不一）。新部署没有理由选它 |
| SeaweedFS | 功能更全（versioning、IAM、管理 UI），但 master / volume / filer / s3 多组件，在两个吃紧的集群上运维更重；这些功能当前没有消费方要 <!-- terminology-ok: master 是 SeaweedFS 自己的组件名，不是指控制面 --> |
| RustFS | 查到的资料里还是 alpha，计划中的 GA 时间已过且无法确认，不适合放唯一一份数据 |
| Ceph / Rook | 这两台机器扛不住 |
| Cloudflare R2 | 能用，但要把整库版权扫描件交给第三方云；用户要自建 |
| 只用 PVC（我最初的建议） | 最简单，耐久性与 Garage 单节点相同；但应用被钉在一个节点、不能多副本，Mac 导入只能走 `kubectl cp`。用户选了 Garage |

## Consequences

- **没有对象版本控制**（Garage 只有 stub），也没有 bucket policy / 对象 ACL，权限只到桶级
  read / write / owner。误删误覆盖的唯一后悔药是 restic，恢复粒度是「整目录恢复到临时位置再把对象读出来」。
- **RPO**：卷丢失 → 上一次夜备（≤24h）；卷还在但元数据库坏 → 卷里自带的快照（≤6h）。快照之后写入的对象会丢。
- **单点**：`k8s-node` 宕机或重装期间 S3 不可用；Garage 是 `bulk` 优先级，内存吃紧时先被驱逐。
- **屋内灾难全损**：restic 仓库在 106，与 Garage 同屋。离站备份（ROADMAP #1）落地前，这一点和其它数据一样。
- **小对象内联在元数据库里**（本地实测），所以元数据快照不只是索引，丢了它连小文件本体都没了。
- **管理面只靠 token 挡**：`garage` ns 没有网络策略（全局也还在 audit，ROADMAP #24），集群内任何 Pod 都连得上
  `garage.garage.svc:3903`。全权的 `admin_token` 同时存在 `garage` 和 `backup` 两个 ns 的 Secret 里。夜备其实只需要
  `CreateMetadataSnapshot`，换成限 scope 的附加 token 能收窄权限，但还没做：附加 token 只存在 Garage 元数据里，要另外写回
  Vault 才能经 ESO 下发。
- **实测过的东西**（2026-12-07，本地容器、线上同一镜像 digest）：配置可解析；uid 1000 + 只读根文件系统 +
  丢光 capability 能跑；`CreateMetadataSnapshot` 同步返回；快照布局是 `snapshots/<时间戳>/db.sqlite`
  （官方恢复文档写成单文件，与实际不符）；夜备那一行 restic 命令原样跑能排除热库、保留快照；演练判据原样跑能判出
  空文件 / 损坏 / 无表 / 陈旧 / 缺失；从 restic 恢复后起新实例，节点 ID、layout、key、大小对象全部读回一致；
  写入中途 `SIGKILL`，确认写入的对象全部完好、被打断的不留半截。
- 以后要 versioning 或更细的权限，重评 SeaweedFS；要多节点冗余，Garage 本身支持，加节点改 `replication_factor`。
