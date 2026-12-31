# oracle node0 把 kine 的 SQLite 库锁在内存里：压缩不再等启动盘

> 日期: 2026-12-31
> 状态: ✅ 2026-12-31 已在 node0 生效（整个 state.db 锁住并常驻内存，k3s 没有重启）
> 关联：[oracle-node0-zram-swap](oracle-node0-zram-swap.md) · [k8s-qos-resource-management.md](../reference/k8s-qos-resource-management.md) ·
> 剧本 `cloud/oracle/ansible/playbooks/setup-k3s.yaml` 的 `kine-db-lock` 段（`just oracle apply-kine-db-lock`）

## Context

node0 上的 k3s 用 kine + SQLite 存集群状态（`/var/lib/rancher/k3s/server/db/state.db`，单节点 k3s 的默认做法）。
kine 每 5 分钟压缩一次：删掉早于「当前版本号减 1000」、已被取代或已删除的旧行，每 1000 个版本号一批，每批一个事务，
事务限时 5 秒。超时后提交失败，kine 直接 `logrus.Fatalf`，**整个 k3s 进程退出**（apiserver、调度器、控制器、kubelet
都在这一个进程里），systemd 几秒后把它拉起。容器不受影响，靠租约选主的控制器（cnpg、cilium-operator 等）会跟着重启一轮。

- **代码**：k3s v1.36.6+k3s1 用的 kine v0.16.5，`pkg/logstructured/sqllog/sql.go` 的 `compact()` 以 `t.MustCommit()` 收尾，
  `pkg/drivers/generic/tx.go` 里它一出错就 `Fatalf`。上游有人报过同一现象（kine#790），维护者答复 `Must*` 致命是有意的设计，
  issue 已关闭；kine 的主干至今没改这一步，k3s 1.36 / 1.37 的最新版也没有暴露压缩时限或批大小的参数。
- **现场**：12-13 以来 node0 上 k3s 自己的每一次重启，前一行都是这条 fatal
  （`Transaction commit failed: sql: transaction has already been committed or rolled back`），再往前是一条超过 5 秒的
  `Slow SQL: DELETE FROM kine AS kv …`。12-29 那次「内存挤压之后 k3s 被重启」，最后一步也是它。
  没到 5 秒的慢压缩（一两秒到三秒多）几乎每天都有。
- **慢在哪**：被删的旧行里有大对象时（Helm 发布 Secret、Trivy 报告），SQLite 要沿着溢出页链一页一页读出下一页的页号
  才能释放它们，读是串行的，索引也要逐条改。这些页不在页缓存里，就得一页一页从网络启动盘上读回来。
  kine 的每一行除了值还存着更新前的旧值：Trivy 每次重扫都改写报告，旧行里就是两份大对象。
- **实证（2026-12-31）**：`deploy-argocd` 第一次带上 `--history-max 3`，一次删掉一串旧发布 Secret，下一轮压缩超过 5 秒，
  k3s 退出。重启时 kine 的 startup VACUUM 把整个库读进了页缓存，同一批压缩重试不到一秒；之后分批删旧的 Trivy 报告，
  库一直在页缓存里，每批的压缩都在一秒以内。出事时内存并不紧（内存 PSI 接近 0，可用内存也充裕）：页缓存平时的周转
  就足以把库里很久没碰过的部分挤出去，不一定要等到内存挤压。
- homelab 的 k3s 也是 kine + SQLite，库在本地 SSD 上，没出现过超过 1 秒的语句，不在本决定范围内。

## 选项

| 选项 | 结论 | 理由 |
|---|---|---|
| **A. 把库锁在内存里（`vmtouch -l`）** | ✅ 采纳 | 只针对那一个文件，代价就是它的大小；锁住的页不会被回收，内存挤压时也还在 |
| B. 定时把库读一遍，不锁 | ❌ 否决 | 两次读之间照样会被挤掉，而内存挤压正是压缩最容易超时的时候。只在 manual-helm 升级前兜底时用（见 Decision） |
| C. 给 `k3s.service` 设 `MemoryMin=` / `MemoryLow=` | ❌ 否决 | 保护的是整个 k3s.service（Go 堆、containerd-shim 和它们碰过的页缓存，比这个库大得多），还要连同 `system.slice` 一起设才生效；为一个文件护住这么大一块，内存紧时压力全落到 pod 上 |
| D. 调大压缩时限、减小批大小 | ❌ 做不到 | k3s 没有暴露 kine 的这两个参数 |
| E. 升级 k3s | ❌ 没用 | kine 主干里压缩仍以 `MustCommit` 收尾 |
| F. 换成内嵌 etcd | ⏸ 暂不 | 更接近生产做法，但 etcd 对磁盘 fsync 延迟敏感，这块网络启动盘要先测；etcd 也有自己的压缩和碎片整理要管。需要时另立 ADR |

## Decision

- `kine-db-lock.service`：`vmtouch -l` 在前台挂着，把 `state.db` 整个 mlock 住；排在 `k3s.service` 之后起，被杀掉 30 秒后再锁。
  只给 `CAP_IPC_LOCK`，其余用 systemd 的沙箱选项收紧。库超过 1GiB 就不锁（`-m 1G`），交给告警报出来、重新评估。
- WAL 不锁：kine 每轮压缩后都做一次完整检查点（`PRAGMA wal_checkpoint(FULL)`），压缩要读的旧行早已写回 `state.db`，
  WAL 里在用的部分都是刚写的。
- 库文件只在 SQLite 的空闲页用完时才变长，长出来的部分不在锁里：`kine-db-lock-refresh.timer` 每天重锁一次，
  另在开机 30 分钟时锁一次（2026-12-31 补）：整机重启时锁上在 startup VACUUM 之后，那时没有空闲页，开机那一阵的写入
  让库马上长一截（当晚补丁重启实测：锁时 46 MiB，3 分钟后库 57 MiB）。
  k3s 重启时的 startup VACUUM 是原地改写再截短，锁住的还是同一批页，不用跟着重启。
- `just oracle deploy-cilium` / `just oracle install-eso` 在 `helm upgrade` 之前把库读一遍，锁没在跑时靠这一步兜底。
  要在之前：Helm 存新版本记录时就剪掉超出 `--history-max` 的旧版本，那是升级的第一步，几分钟后的压缩就来回收它们。
- 盯住它：`just oracle verify-node` 查服务在不在、锁住的长度够不够、每天重锁的 timer 在不在。告警四条，阈值来自 node0
  12-23 到 12-31 的 kine 慢语句日志：
  - `OracleNode0KineDBNotLocked`：整机锁住的内存比 kine 库里在用的还少，持续 30 分钟。
  - `K3sServerRestarted`（两个集群）：k3s 的启动时刻 15 分钟内变过。kine 的退出几秒就被拉起，原有的告警都看不见。
  - `KineCompactionSlow`（两个集群）：压缩事务里的语句慢于 2 秒，离退出线只差一倍多。这几天里它出现在 12-24 那次退出前
    一个半小时和 12-28 上午；锁住以后应当一条都不再有。
  - `KineDatastoreStalled`（两个集群）：任何语句慢于 8 秒，整个库卡住了。这几天里只出现在三段整机出事的时候；
    零星的 2–4 秒写入（等启动盘 fsync，锁库省不掉）够不着这条线，不单独报。

## Consequences

- node0 上有一块和 `state.db` 一样大的页缓存不能被回收：`/proc/meminfo` 的 `Mlocked`、kubelet 眼里的 working set 都多出这一块，
  `MemAvailable` 和 kubelet 的驱逐余量相应少了这一块。内存最紧时它挤占的是别的页缓存，这是有意的：保住的是整个控制面。
- vmtouch 被 OOM killer 杀掉时锁随之释放（锁住的页按 RSS 算在它头上），30 秒后再锁。
- 锁没在跑：`OracleNode0KineDBNotLocked` 报。库长出了锁住的范围（只锁了一部分）：告警看不出来，由开机 30 分钟与每天的重锁兜住，
  `verify-node` 按库文件的大小查。
- oracle 的采集器为这几条多留了几族指标（k3s 的启动时刻与 CPU、kine 库的大小、kine 耗时直方图里 1.024 秒起的几个桶），
  新增的序列很少。
- kine「压缩超时就退出」的设计没变，只是压缩不再等盘：CPU 被长时间抢走、或者一次删掉的大对象远多于平时，压缩仍可能超时，
  所以批量删大对象照样要分批，每批之后看一眼 k3s 日志里 `COMPACT deleted … in` 的耗时。

## 出处

- kine v0.16.5：`pkg/logstructured/sqllog/sql.go`（`compact()`、`compactIter()`）、`pkg/drivers/generic/tx.go`（`MustCommit()`）、
  `pkg/drivers/sqlite/sqlite.go`（表结构里的 `value` / `old_value`、startup VACUUM）、`pkg/drivers/sqlite/sqlite_cgo.go`（压缩后的检查点）。
- k3s v1.36.6+k3s1：`go.mod`（钉 kine v0.16.5）、`pkg/cli/cmds/server.go`（datastore 相关参数只有 endpoint、证书与 `kine-tls`）。
- [k3s-io/kine#790](https://github.com/k3s-io/kine/issues/790)：同一现象的上游报告与维护者答复。
- [SQLite Database File Format](https://www.sqlite.org/fileformat2.html)「Cell Payload Overflow Pages」：溢出页是单向链表，每页开头 4 字节是下一页的页号。
- [SQLite VACUUM](https://www.sqlite.org/lang_vacuum.html)：先拷进临时库，再经 WAL 把原文件改写一遍。
- vmtouch v1.3.1 `vmtouch.c`：锁定模式下 mlock 之后 `select()` 一直挂着；`-q` 连 warning 一起吞掉。
- Helm v4.3.3 `pkg/action/upgrade.go`（`performUpgrade` 先 `Releases.Create`，再 apply 与等待）、`pkg/storage/storage.go`
  （`Create` 里按 MaxHistory 先 `removeLeastRecent`）。
- [systemd.resource-control](https://www.freedesktop.org/software/systemd/man/latest/systemd.resource-control.html) `MemoryMin=`：保护要在所有上级 slice 上都设才生效。
