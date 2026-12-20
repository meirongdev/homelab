# Ubuntu 发行版升级：原地升级加升级前快照，不重建节点

> 日期: 2026-12-13
> 状态: ✅ 已实施（三台 k3s 节点 24.04 → 26.04，2026-12-13）
>
> 取代 2026-10-02 那份 26.04 方案的结论（「禁止原地 `do-release-upgrade`，在 PVE 实验 VM 沙盒验证后按快照滚动重建」），
> 该方案已删；执行流程见 [os-release-upgrade.md](../runbooks/os-release-upgrade.md)。

## Context

原方案反对原地升级的理由有四条：Cilium eBPF 在新内核上挂死、Tetragon 探针不兼容、升级器禁掉第三方源让机器与
IaC 失步、本地数据不可逆。到 2026-12-13：

- 前两条是**内核**的风险，原地还是重建都绕不开。26.04 那一代的 7.0 内核已在 `k8s-node` 与 oracle 上跑了几周，
  Cilium 与 Tetragon 都正常。
- 第三条可以由剧本收敛：升级后按新 codename 重跑 tailscale role 的源配置。
- 第四条恰恰是重建的问题更大：`k8s-node` 上有 Vault raft、apps-pg、Prometheus 等全部控制面 PVC，重建等于整体搬家。
- 原方案的沙盒做不了：pve 可用内存只剩几百 MB，106 也只剩两三 GB。

## Decision

- 原地 `do-release-upgrade`，一次一台，由剧本执行（`just ansible os-release-upgrade` / `just oracle-ansible os-release-upgrade`）。
- 升级前必须有回滚点：VM 在宿主上先关机再打快照（干净关机后的盘，Vault raft 与 Postgres 不用做崩溃恢复）；
  oracle 打启动卷全量备份，写在 Terraform 里，剧本查不到就拒绝。
- 沙盒换成拿 worker 试水：有快照兜底，影响面只是钉在它上面的服务。

## Consequences

- 停机短、数据不动：worker 只停它上面的服务，oracle 与 `k8s-node` 只在重启时整停几分钟。
- 升级器每一代行为都不同，这次撞上的四个坑（SSH 与 sudo 中途断开、解释器路径变了、第三方源被迁或被禁、
  AppArmor 默认值让容器收不到信号）都是试水和验收现场发现的。所以剧本的验收要覆盖到 dmesg 和 apt 这一层，
  不能只看 pod 就绪：AppArmor 那个问题 pod 全绿。
- 节点上会留着历代的手工残留，原地升级把它们一起带过来，有的在新版本上才炸（oracle 的 fail2ban nginx jail）。
  验收里的「无失败 unit」就是为了逼出这类问题。但它只覆盖到核对那一刻：logrotate 这类每日才跑一次的 unit，
  升级当天看不到，12-20 收尾时才发现它从升级后第一次轮转起天天失败，所以收尾要把这项核对再做一遍。
- 重建路径（cloud image、Terraform 的镜像变量）要单独换：2026-12-13 已换成 26.04 镜像。
