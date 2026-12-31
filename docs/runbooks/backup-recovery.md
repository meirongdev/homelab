# Backup & Recovery Runbook

> Last updated: 2026-12-31
> 设计: [../reference/storage.md](../reference/storage.md) · [../decisions/restic-serverless-backup.md](../decisions/restic-serverless-backup.md)
>
> **触发条件**：备份/恢复运维（含月度恢复演练）、或数据丢失/损坏后需要从 restic 恢复。
> **成功判定**：恢复后数据可用（按 § 恢复逐类验证）；演练则全部判据通过（判据清单以 `restore-drill-script.yaml` 为准，见「演练失败怎么办」）。
> **回滚**：豁免：本文本身就是恢复类操作，恢复到哪个快照由你选的快照决定，无额外回滚路径。

## Status

- 双集群每夜备份 → 106 ZFS 上的单一加密仓库 `881fb124bf`。**月度恢复演练已自动化**：`restic-restore-drill`
  每月 1 日 04:00 CST 真恢复一遍并跑判据（覆盖范围与不覆盖什么见
  [reference/storage.md](../reference/storage.md#月度恢复演练2026-08-13-上线)）。
- ⚠️ **离站副本仍待做**：只有 106 这一份（raidz1 + sanoid 保护），屋内灾难即全损
  （[方案](../plans/2026-08-03-offsite-backup.md)）。
- ☠️ **是三个 CronJob、三个 restic `--host`，不是两个**（漏掉第二个 = 恢复 worker 上的数据时
  在错的 host 里找快照）：

  | Job | 集群/节点 | 时刻 (CST) | `--host` | 清单 |
  |---|---|---|---|---|
  | `restic-backup` | homelab 控制面（钉 `node-role.kubernetes.io/control-plane`） | 03:00 | `homelab` | `backup/overlays/homelab`（ArgoCD `backup` App） |
  | `restic-backup-worker` | homelab worker `k8s-worker-106`（钉 hostname） | 02:00 | `homelab-worker` | 同上，`worker-{cronjob,backup-script}.yaml`；**只 forget 不 prune** |
  | `restic-backup` | oracle-k3s | 03:30 | `oracle-k3s` | `backup/overlays/oracle`（随 `oracle-k3s` App） |

  worker 单独一份，是因为控制面那份读的是**它自己那台**的 hostPath，worker 上的 PVC 对它完全不可见。
- 手动触发：`just helm backup-run`（homelab 控制面，仓库根）/
  `kubectl --context k3s-homelab -n backup create job --from=cronjob/restic-backup-worker <name>`（worker）/
  `kubectl --context oracle-k3s -n backup create job --from=cronjob/restic-backup <name>`。
- 查快照：在 106 上以 root，`read -rs RESTIC_PASSWORD; export RESTIC_PASSWORD`（值是 Vault
  `secret/homelab/restic` 的 `repo_password`），再 `restic -r /storage/restic snapshots`。

## 备份了什么、怎么保证一致

无 server 的 restic：每个 Job 直接 `restic backup` 到同一个加密仓库。为什么不是 Kopia →
[ADR](../decisions/restic-serverless-backup.md)；保留策略、凭据、接入地址与仓库用户 →
[storage.md](../reference/storage.md#备份restic)。人在 106 上以 root 操作时直接用本地路径 `/storage/restic`。

「快照里的位置」是恢复时要找的路径；`pvc/` 指 `/work/pvc/<PV 目录名>/`。

| `--host` | 数据 | 机制 | 快照里的位置 |
|---|---|---|---|
| `homelab` | Vault | raft snapshot（HTTP API，Job 用自己的 ServiceAccount 现登录，拍完吊销 token） | `/work/vault.snap` |
| `homelab` | `apps-pg` 的 `multica` / `nakama` / `blogstats` / `exam` / `openmaic` | 逐库 `pg_dump -Fc`，Vault 动态凭据 | `/work/<库>.dump` |
| `homelab` | Open Notebook 的 SurrealDB | HTTP `GET /export` 逻辑导出（rocksdb 被活进程持有，热拷不一致） | `/work/open-notebook.surql` |
| `homelab` | sqlite 与小 json：open-notebook checkpoints、jobs-sg | hostPath 原样拷贝，连 `-wal` / `-journal` 一起带走 | `pvc/` |
| `homelab` | jobs-sg 的 `raw/` 归档、multica 上传件、OpenMAIC 素材原件、Garage | 整目录（Garage 先触发一致的元数据快照，热的 `meta/db.sqlite*` 不带） | `/localpath/<PV 目录名>/…` |
| `homelab-worker` | 该节点上全部 PVC 里的 sqlite 与小 json（jellyfin、navidrome、music-bot、xiaogpt；媒体本体不备） | 不按名单，整个 `/localpath` 扫 | `pvc/` |
| `oracle-k3s` | `apps-pg` 的 `miniflux` / `litellm`、`zitadel-pg` 的 `zitadel` | 逐库 `pg_dump`，纯 SQL，不带属主与授权 | `/work/<库>.sql` |
| `oracle-k3s` | sqlite 与小 json：uptime-kuma、timeslot、calibre-web 配置、trends、readlist | hostPath 原样拷贝 | `pvc/` |
| `oracle-k3s` | Calibre 书库 | 整目录 | `/localpath/<PV 目录名>/…` |

- ⚠️ **很多段失败只 warn，不中断夜备**（homelab 的全部 `pg_dump`、SurrealDB、Garage 快照、几个整目录）：
  Job 绿灯不等于都备到了，靠 `restic ls` 里有没有对应文件判。
- 原样拷贝的 sqlite 在恢复后首次打开时由 WAL / journal 自恢复，所以伴随文件要一起放回去。
  走 hostPath 是因为 local-path 卷是 RWO、被应用占用，旁路 Pod 挂不上。
- ⚠️ 2026-08-06 前 oracle 那份是 `pg_dumpall` 出 `pg_all.sql`，**恢复更早的快照时找的是那个文件名**。
- ⚠️ 仓库 dataset 的配额不是为了省空间，是给「仓库无限膨胀」划一条会响的线：配额就是它在 node-exporter 里的
  size，去掉配额，`MetalNodeFilesystemLow/Critical` 对它永远不会响。告警响了、池子还很空时，处置是抬配额：
  改 `proxmox/ansible/storage-playbook.yaml` 的 `zfs_dataset_quotas`，再
  `cd proxmox/ansible && ansible-playbook storage-playbook.yaml --tags quota`。

## 恢复（restore）

```bash
# 列快照（在 106 上以 root 执行；集群里的 Job 用的是 sftp:restic@<106>:/repo）
restic -r /storage/restic snapshots

# 恢复到临时目录（⚠️ --host 有三个值，worker 上的数据在 homelab-worker 里）
restic -r /storage/restic restore latest --target /tmp/restore --host <homelab|homelab-worker|oracle-k3s>
# 只要一部分就加 --include，例如 --include /work（不带书库与 Garage 数据块，快得多）
```

恢复出来的文件在 `/tmp/restore` 加上表里的路径下面，例如 `/tmp/restore/work/vault.snap`。

| 数据 | 怎么放回去 |
|---|---|
| Vault | 新 Vault init + unseal 后 `vault operator raft snapshot restore -force <…>/vault.snap`，再用**旧** unseal key 解封（在哪见 [vault-break-glass.md](vault-break-glass.md)） |
| homelab 的 `<库>.dump` | 自定义格式，用 `pg_restore -d <库>`，**不能用 `psql`** |
| oracle 的 `<库>.sql` | 纯 SQL，用 `psql -d <库> -f <库>.sql`。文件里没有属主与授权 |
| sqlite | 停应用 → 连同 `-wal` / `-shm` / `-journal` 替换 PVC 里的文件 → `sqlite3 <db> "PRAGMA integrity_check"` |
| Garage | 要先把最新的元数据快照拷成 `db.sqlite`，步骤见 [garage-s3.md](garage-s3.md) |
| SurrealDB（open-notebook） | 新库起来后从集群内 POST 回去，命令见下 |

⚠️ 用 Vault 动态凭据的租户库，属主是 NOLOGIN 的组：用实例的超级用户恢复，再核对表属主是租户那个组，
不是超级用户，否则应用的动态用户会没有权限。

```bash
# 口令不进 argv（Tetragon 会把命令行送进 Loki）：先放进环境变量，再由 curl 自己读
export SURREAL_PW="$(vault kv get -field=surreal-password secret/homelab/open-notebook)"
curl -sSf --variable %SURREAL_PW --expand-user "root:{{SURREAL_PW}}" \
     -H "Surreal-NS: open_notebook" -H "Surreal-DB: open_notebook" \
     --data-binary @/tmp/restore/work/open-notebook.surql \
     http://open-notebook-surrealdb.personal-services.svc:8000/import
```

## 演练失败怎么办（RestoreDrillFailed）

告警说的是「备份跑了，但恢复出来的数据过不了检查」：夜备的绿灯对此完全无感。

```bash
# 1) 先看是哪条判据（每条都对应一种具体坏法）
kubectl --context k3s-homelab -n backup logs job/<drill-job> | grep -E 'DRILL-FAIL|drill-ok'

# 2) 手动补跑一次（名字必须以 restic-restore-drill 开头，否则告警正则匹配不到）
kubectl --context k3s-homelab -n backup create job \
  --from=cronjob/restic-restore-drill restic-restore-drill-manual-$(date +%m%d)
```

判据 → 含义对照：

| 判据报错 | 说明 | 下一步 |
|---|---|---|
| `快照 … 早于 …（夜备已停？）` | 仓库里没有新快照：**夜备其实已经坏了**，与能否恢复无关 | 查 `BackupNotRunning` / 夜备 Job 日志 |
| `vault.snap 里没有 state.bin` | raft 快照截断/损坏（文件非空也不算数） | 查夜备当晚是否撞 `activeDeadlineSeconds`、日志里 Vault 登录与拍快照那几行有没有报错 |
| `jobs.db integrity_check = …` / `没有任何表` | sqlite 热拷贝撞上写事务，或恢复出空库 | 用更早的快照恢复；查 jobs-sg 是否在 03:00 窗口有写者 |
| `<db>.sql 没有 pg_dump 收尾标记` | dump 是半截的（**大小看着完全正常**） | 查 oracle 侧夜备是否超时/连接中断 |
| `open-notebook.surql 缺失或为空` / `疑似截断` | SurrealDB 那段当晚只打了 warn | 查夜备日志里的 `[warn]` 与 Vault 的 open-notebook 口令 |
| `Garage 元数据快照 …` | Garage 停了、快照没拍成，或掉出备份 | 见 [garage-s3.md](garage-s3.md) |
| `raw 归档 gzip 校验失败` | **不可再生数据**损坏（MCF 下架职位拿不回来） | 立刻用更早快照核对，别覆盖现有归档 |
| `restic ls 执行失败` | 演练自身受阻（多半仓库锁），**不等于数据坏了** | 见下方锁处置，别照着删数据 |

### 仓库锁卡住（restic：repository is already locked）

☠️ restic 的陈旧锁判定靠 **hostname + PID**，而 K8s 里每个 Job 的 Pod hostname 都不同：
**跨 Pod 泄漏的锁在 30 分钟内清不掉**，`restic unlock`（只删陈旧锁）无效。
泄漏来自被 `activeDeadlineSeconds` 杀掉的运行，或管道被提前关闭的 restic（`… | head`）。

```bash
# 先确认没有任何备份/prune 在跑（否则会删掉活锁、打断正在写的备份）
kubectl --context k3s-homelab -n backup get jobs
kubectl --context oracle-k3s   -n backup get jobs
# 确认无活动后，在一个临时 Pod 里（凭据同夜备）：
restic unlock --remove-all
```

## 保护层次（互补）
1. **ZFS raidz1**（106）— 容 1 盘。
2. **sanoid 快照**（106，含 restic dataset）— 秒级回滚，防误删/损坏/勒索。
3. **restic → 106 仓库** — 护迁到 local-path 的关键数据（无自带冗余）。
4. **离站（待做）** — 抗屋内灾难（106 磁盘全损/失窃/火灾）。

## 相关文档
- 离站备份（未做）: [../plans/2026-08-03-offsite-backup.md](../plans/2026-08-03-offsite-backup.md)
- 106 的 ARC / sanoid: `proxmox/ansible`（`storage-playbook.yaml`）
