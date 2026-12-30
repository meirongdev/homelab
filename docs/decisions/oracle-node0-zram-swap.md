# oracle node0 开 zram：宿主进程的冷页压缩进内存，不在启动盘上放 swap

> 日期: 2026-12-30
> 状态: ✅ 已生效（2026-12-30 node0 上线）
> 关联：[k8s-qos-resource-management.md](../reference/k8s-qos-resource-management.md) ·
> [cluster-placement-for-new-services](cluster-placement-for-new-services.md) ·
> 剧本 `cloud/oracle/ansible/playbooks/setup-k3s.yaml` 的 `zram-swap` 段（`just oracle apply-zram-swap`）

## Context

`node0` 是 oracle-k3s 的控制面，也跑着几乎全部业务 pod：2 OCPU / 12 GB 的 A1，已经是 Always Free 的上限，内存加不上去；
Always Free 的块存储额度（启动卷与块卷合计）全给了启动卷，也没有空余的盘。原来没有 swap。

2026-12-29 23:20 和 12-30 15:01（均为北京时间）两次整机卡住，过程一样：

1. 某个进程多占了一两 GB 匿名内存；
2. 没有 swap，匿名页再冷也回收不了，内核只能丢页缓存和程序的代码页；
3. 这些页马上又要用，只能从启动卷读回来。启动卷是限速的网络盘（OCI 按容量给 IOPS 和带宽），两次都被读满；
4. k3s 访问 kine（SQLite）超时，节点 NotReady，tailscaled、journald 卡住，一批容器被探针判死重启。
   sar 里是大量直接回收和缺页。

多占的是谁，两次都没查出来（k3s 自身不在容器指标里）。但只要没有 swap，内存一紧就会这样。node0 上的匿名内存分两类：

- **容器里的**：kubelet 是默认的 `NoSwap`，给每个容器写 `memory.swap.max=0`。开了 swap，这部分也不会被换出。
- **容器以外的**：k3s 进程（apiserver、kine、controller-manager、kubelet 都在这一个进程里）、几十个 `containerd-shim`、系统服务。
  其中一大半是不活跃页，这是开 swap 能腾出来的全部空间。

## 选项

| 选项 | 结论 | 理由 |
|---|---|---|
| A. 不开 swap，只收紧 limit、错开负载 | ❌ 不单独用 | 没有 swap 时，冷的匿名页回收不了，压力全落在页缓存上（Chris Down, *In defence of swap*）。两次多占的来源没查清，limit 也管不到 k3s 自身。收紧 limit 仍可另做，和本决定不冲突 |
| B. 在启动卷上放 swap 文件 | ❌ 否决 | K8s 文档：swap 和根文件系统在同一块盘上时，会挤占 kubelet、容器运行时、systemd 的 IO；它还点名 IOPS 受限、有 IO 限速的云主机上性能会明显变差。两次卡死都是这块盘被读满。K8s 文档还要求加密 swap，因为换出去的是进程内存。没有空余额度再挂一块专用盘 |
| C. zswap + 盘上的 swap | ⏸ 暂不 | Chris Down 的默认推荐（"If in doubt, prefer to use zswap"）：内存里的压缩池满了，会把最冷的页写回盘，不会停在满的状态。但它同样要 B 那块盘、同样要加密；要等能换出的量超过压缩池，这个长处才用得上，而这里只有容器以外的进程能换出 |
| **D. zram** | ✅ 采纳 | 内存里的压缩块设备。不碰启动盘，换出的页也不落盘：Chris Down 认可的 zram 用途里有一条就是不让私有数据进持久存储。代价见 Consequences |
| E. 给 Burstable 容器开 `LimitedSwap` | ⏸ 暂不 | 容器的匿名内存占大头，但要改 kubelet 配置、重启 k3s，驱逐阈值也要按 K8s 文档重算（要略低于 `vm.min_free_kbytes`）。先看 D 的效果 |

## Decision

用 `systemd-zram-generator`（systemd 上游的项目，Fedora 33 起默认用它开 zram）在 node0 上建一个 zram swap：

- **大小 `min(ram / 2, 4096)`**（MiB）：zram-generator 的默认公式，也是 Fedora 的取值。这是换进去的页解压后的上限，
  实际占的内存要按压缩率打折。只有容器以外的进程能换出，它们的匿名内存装得下。
- **算法 zstd**：这台内核的 zram 没编进 lz4，默认算法是 lzo-rle。zstd 压得更小，CPU 多花一点；换出量不大，这点 CPU 可以忽略。
- **`vm.swappiness = 100`**：内核文档里，100 表示换出匿名页和读回文件页的代价相同；内存里的交换（zram / zswap）可以设到 100 以上，
  例如 swap 设备比文件系统快一倍时取 133。zram 比这块网络盘快得多，按文档的公式还可以更高。
  先取 100，是因为换出去的大头是 k3s 的 Go 堆，而 GC 每一轮都要扫一遍活对象，换得太狠会反复换入。
  回收时内核会按两边各自读回了多少来调配比例（这台开着 MGLRU），100 是不偏向任何一边的起点。
- **`vm.page-cluster = 0`**：一次只从 swap 读回 1 页。内核文档：值越小，第一次缺页的延迟越低。预读是给磁盘省寻道用的，
  zram 不寻道，预读只会多解压一些用不上的页。
- **kubelet 不动**：仍是 `NoSwap`。`failSwapOn` 本来就是 false（k3s 的默认），剧本开 swap 前会读 kubelet 生效中的配置确认这两项。
  不重启 k3s。

### 刻意偏离上游建议

K8s 文档建议控制面节点不配 swap，理由是控制面上跑的主要是 Guaranteed Pod，换出关键服务会拖慢性能。node0 不是这种节点：
它同时跑着几乎全部业务 pod，一个 Guaranteed Pod 都没有。不开 swap 时，这些关键服务一样会被拖慢，只是改成等启动盘把代码页读回来，
已经卡死过两次。zram 的换入只是解压一次，不读盘。

如果控制面真被拖慢，K8s 文档给的办法是禁止系统服务换出（`memory.swap.max=0`）。node0 上 `containerd-shim` 也在 `k3s.service` 里，
这样禁就把大半效果一起关掉了。所以退路的顺序是：先调低 swappiness，不行再关 zram（见下）。

## Consequences

- **只有宿主进程会被换出**：容器的内存账目、驱逐、OOM 都和以前一样。zram 自己占的内存是内核内存，不记在任何 cgroup 上，
  kubelet 看不到。判断余量仍然看 `free -m` 的 available；zram 实际占多少看 `zramctl`（DATA 是换进去的量，TOTAL 是实际占的内存）。
- **zram 满了不会把旧页挪走**，这是 Chris Down 列出的 zram 主要缺点：满了以后，新的压力又只能落到页缓存上，回到原来的死法。
  为此加了告警 `OracleNode0SwapLow`：剩余 swap 低于 1GiB、持续 15 分钟就报。zram 没建出来时 SwapFree 也是 0，同一条规则也会报。
  `just oracle verify-node` 也会检查 zram0 和 `failSwapOn`。
- **每次开机都会加载 zram 模块**，审计流里会多一条 `kernel-modules` 事件，属于预期内。
- **改大小或算法要重建设备**：设备在用时得先 swapoff，而 swapoff 会把换出去的页全部解压回内存，内存紧的时候这一步本身就危险。
  剧本不自动重建，要显式加 `-e zram_rebuild=true`，前提写在剧本里。
- **回退**：先确认 `free -m` 的 available 大于 `swapon --show` 的 USED，再执行 `sudo swapoff /dev/zram0`，立即生效。
  要永久关掉，删掉剧本里这一段，并在节点上去掉 `/etc/systemd/zram-generator.conf`、`/etc/sysctl.d/99-zram-swap.conf` 和这个包。
- **这不是根治**：多占内存的来源仍没查出来。zram 只是把冷页压缩起来腾出余量；下次再出现内存挤压时，对比 PSI 内存和 `pgmajfault`，
  看是不是比前两次轻。上线当天在节点上看到 `k3s.service` 的匿名内存几分钟内涨了近 1GB 又自己回落，嫌疑最大的是 k3s 自身。
  当时它没有任何时序指标：容器指标里没有它，oracle 采集器抓 apiserver 时也只留了请求类指标。同日已补上
  k3s 自身的内存、Go 堆和 kine 延迟（[observability-multicluster.md](../reference/observability-multicluster.md) 的 `prometheus/apiserver` 一行）。
  当时读到的配置：k3s 用 Go 默认的 GOGC=100、没设内存上限，堆要涨到上一轮活对象的约两倍才回收，和看到的涨落对得上。
  还要往前走的话，可以考虑：
  - 给 k3s 设 `GOMEMLIMIT`：压住这段锯齿，代价是 GC 更频繁、多花 CPU。值要按攒下的活对象峰值定，落地要重启 k3s；
  - E：给 Burstable 容器开 LimitedSwap。到那时能换出的量会大很多，改用 C（zswap + 专用盘）更合适；
  - MGLRU 的 `min_ttl_ms`：内核文档的说法是保住最近 N 毫秒内用过的页，保不住就触发 OOM killer。
    效果是把长时间的颠簸换成一次 OOM kill；开之前要先想清楚它会杀掉哪个容器。

## 出处

- Kubernetes 文档 [Swap memory management](https://kubernetes.io/docs/concepts/cluster-administration/swap-memory-management/)：
  NoSwap 是默认值；控制面节点的建议；swap 与根文件系统同盘的 IO 干扰；加密；`memory.swap.max=0` 这条退路；
  驱逐阈值与 `vm.min_free_kbytes` 的关系。
- Linux 内核文档 [sysctl/vm](https://docs.kernel.org/admin-guide/sysctl/vm.html)（`swappiness`、`page-cluster`）、
  [Multi-Gen LRU](https://docs.kernel.org/admin-guide/mm/multigen_lru.html)（`min_ttl_ms`）。
- Chris Down：[In defence of swap: common misconceptions](https://chrisdown.name/2018/01/02/in-defence-of-swap.html)（2018）、
  [Debunking zswap and zram myths](https://chrisdown.name/2026/03/24/zswap-vs-zram-when-to-use-what.html)（2026）。
- [zram-generator](https://github.com/systemd/zram-generator) 的 README 和 v1.2.1 源码 `src/generator.rs`：
  生成器自己 modprobe；setup 服务 `BindsTo` swap unit。
- Fedora [Changes/SwapOnZRAM](https://fedoraproject.org/wiki/Changes/SwapOnZRAM)（F33）。
