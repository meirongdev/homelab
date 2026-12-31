# 把 oracle 根树里的一个目录拆成独立 ArgoCD App

> Last updated: 2026-12-31
> **触发条件**：`cloud/oracle/manifests/` 里还归根树 `oracle-k3s` 的某个目录要改由自己的 App 同步，或把一组工作负载从一个 App 交接给另一个。
> 不是故障处置，**要有人盯着**，不要随手合并触发。全新的服务不用走这里：直接建目录 + App
> （[add-service.md](add-service.md)），`namespace.yaml` 登记进根树即可（`litellm/`、`egress-proxy/` 就是这样）。
> **成功判定**：新 App `Synced/Healthy`；`oracle-k3s` 不再拥有该组工作负载；全部 ns 仍在；`kubectl get pod -A` 无新增重启。
> **回滚**：见文末，每一步都可单独回退，不触碰任何 PVC。

2026-09-08 用这套手法拆出了 `oracle-rss`、`oracle-personal-services`、`oracle-monitoring`、`oracle-uptime-kuma`、`oracle-zitadel` 五组，
pod 零重启；下文以 `oracle-rss` 为例。现在哪个目录归哪个 App 见
[cloud/oracle/manifests/README.md](../../cloud/oracle/manifests/README.md)。

## 为什么要拆

- 根树是一个 App：**任一文件坏掉，里面所有东西的同步一起停**（渲染失败是 App 级的，不是对象级的）。
- 根树的 `kustomization.yaml` 是一份**显式登记清单**，新文件漏登记就静默不生效
  （[manifests-directory-per-app](../decisions/manifests-directory-per-app.md)）。

## ☠️ 拆之前必须理解的机制

ArgoCD 按 **tracking 注解**（v3.x 是 `argocd.argoproj.io/tracking-id`）判断一个对象归谁管。
`prune` 只删「带我的 tracking-id、但已经不在我的渲染结果里」的对象。于是：

**如果一个文件从旧树里删掉、同时出现在新 App 的目录里，而旧 App 先同步**，
它看到的就是「我的对象没了」→ **prune**。新 App 随后会把它建回来。

对不同对象，这个瞬间的代价差别极大：

| 对象 | 被 prune 再重建的后果 |
|---|---|
| Deployment / Service / HTTPRoute | 几十秒不可用，无数据损失 |
| PersistentVolumeClaim | 带 `Prune=false` 的不会被删；动手前逐个核对该组的 PVC 都带着 |
| **Namespace** | ☠️ **级联删光该 ns 下的一切**，`Prune=false` 拦不住（被 prune 的是 ns）。2026-08-03 真这样删过一次（[复盘](../records/2026-08-03-namespace-prune-cascade.md)）|

**所以本 runbook 的第一条纪律是：`namespace.yaml` 一律不动。**全部 Namespace 留在
`oracle-k3s` App 里，新 App 只接管工作负载，并且 `CreateNamespace=false`。
这样最坏情况退化成「某个无状态服务几十秒不可用」，级联删除这条路直接不存在。

## 拆分边界

`base/` 与全部 `namespace.yaml` **留在 `oracle-k3s`**（网关、cloudflared、ClusterSecretStore、
CoreDNS 扩展、PriorityClass —— 它们是集群级地基，且 `base/` 里就内嵌着两个 Namespace）。

拆之前逐条核对这一组：

- **路由在不在本目录**：`rss-system/` 的 HTTPRoute 与 ReferenceGrant 在 `base/gateway.yaml`，仍归 `oracle-k3s`，拆分不影响对外路由。
- **`namespace.yaml` 声明的是哪个 ns**：`uptime-kuma/namespace.yaml` 声明的是 **`personal-services`**，不是同名 ns。
- **目录源里有没有 `namespace.yaml`**：有就要 `directory.exclude: namespace.yaml`。
- **有没有 `configMapGenerator`**：有就必须留 kustomize，见下。

☠️ **`monitoring/` 那组不能改成目录源**：otel-collector 的配置走 `configMapGenerator`
（名字带内容哈希 → 配置一变 DaemonSet 自动滚动）。改成目录源就退回「ConfigMap 变了
pod 根本不重启」，那正是 2026-08-02 踩过的坑。它的新 App 要指向一个**新建的
`monitoring/kustomization.yaml`**，把 generator 一起搬过去。

## 执行

每组**独立走一遍**下面五步（第 2 与第 4 步是同一个 prune 窗口的两端，连着拆多组时
可以只开一次）。要拆多组时先拿最小、无状态、无 PVC 的一组练手，身份面（ZITADEL）放最后。

### 1. 建新 App，但**先不动旧树**

```bash
# 在仓库根；写 argocd/applications/oracle-rss.yaml：
#   project: oracle-k3s
#   destination.server: https://kubernetes.default.svc
#   source.path: cloud/oracle/manifests/rss-system
#   source.directory.exclude: namespace.yaml
#   syncOptions: CreateNamespace=false + ServerSideApply=true
git add argocd/applications/oracle-rss.yaml && git commit && git push
```

此刻两个 App 渲染出**完全相同**的对象集合，短暂共管。ArgoCD 会在资源树上标 shared，
这是预期的，不是故障。

**判据（必须全部满足才继续）**：

```bash
kubectl --context oracle-k3s -n argocd get app oracle-rss \
  -o jsonpath='{.status.sync.status} {.status.health.status}{"\n"}'   # 期望 Synced Healthy
kubectl --context oracle-k3s -n rss-system get pod                     # 无新增重启
```

### 2. 临时关掉 `oracle-k3s` 的 prune

☠️ **别指望新 App 自己同步一次就把对象抢过来**。ArgoCD **不会**把已被别的 App 拥有的对象让出去：新 App 只会挂
`SharedResourceWarning: Deployment/miniflux is part of applications argocd/oracle-rss and oracle-k3s` 并**永久 OutOfSync**。
判据：对象的 `generation` 全程不变，说明是新 App 在拒绝接管，不是「还没同步」，手动 Sync 多少次都不会翻。

所以交接只可能发生在「旧 App 不再渲染这些对象」的那一刻，也就是第 3 步。
而那一刻若 prune 开着，旧 App 看到的是「我的对象没了」→ **先删除**，
再由新 App 重建：无状态对象也会有几十秒到几分钟不可用（两个 App 的轮询不同步）。

```bash
# 把 argocd/applications/oracle-k3s.yaml 的 automated.prune 改成 false，push
git commit && git push
# 确认已生效（root App 同步后）
kubectl --context oracle-k3s -n argocd get app oracle-k3s \
  -o jsonpath='{.spec.syncPolicy.automated}{"\n"}'      # 期望 {"prune":false,"selfHeal":true}
```

关掉之后第 3 步变成**零停机**：旧 App 只是不再管这些对象，对象原地不动，
新 App 接管注解，pod 的名字、重启数、age 都不变。

⚠️ `prune: false` 期间旧 App 的误删护栏是关着的，窗口越短越好；
拆完立刻改回 `true`（第 5 步）。⚠️ 别顺手连 `selfHeal` 一起关，没必要。

### 3. 从旧树摘掉

```bash
# 编辑 cloud/oracle/manifests/kustomization.yaml，删掉该组的工作负载那几行
# ☠️ **保留 `<组>/namespace.yaml` 那一行**
just check          # kustomize build 仍要通过
just check-render   # 两个 App 都要渲染成功；oracle-k3s 的 objects 数应下降
git commit && git push
```

⏱ **交接不是一瞬间的**（实测从 push 到稳定约 1.5 分钟）：
旧 App 要先轮询到新 revision，两个 App 各自 sync 一轮，`tracking-id` 会**分批**翻转。中途两个 App 都短暂 `OutOfSync`，是预期。
判据是**全部**对象都翻完 + 两个 App 都回到 `Synced`：

```bash
for t in deploy/miniflux svc/miniflux ...; do
  kubectl --context oracle-k3s -n <ns> get $t \
    -o jsonpath='{.metadata.annotations.argocd\.argoproj\.io/tracking-id}{"\n"}'
done | cut -d: -f1 | sort | uniq -c      # 期望全是新 App 名
```

**判据**：

```bash
kubectl --context oracle-k3s -n argocd get app oracle-k3s oracle-rss   # 两个都 Synced/Healthy
kubectl --context oracle-k3s get ns rss-system                          # ⚠️ ns 必须还在
kubectl --context oracle-k3s -n rss-system get pod                      # 无重启、无 Terminating
curl -sS -o /dev/null -w '%{http_code}\n' https://rss.meirong.dev       # 有对外路由的组才查
```

### 4. 恢复 `oracle-k3s` 的 prune

```bash
# 把 automated.prune 改回 true，push，确认生效
kubectl --context oracle-k3s -n argocd get app oracle-k3s \
  -o jsonpath='{.spec.syncPolicy.automated.prune}{"\n"}'    # 期望 true
```

⚠️ 连着拆多组时可以只开一次窗口（关一次、拆几组、再开回来），但**每组仍各自一个
commit**，这样任一组出问题可以单独 revert；窗口期内旧 App 的误删护栏是关着的。

### 5. 更新文档

- [cloud/oracle/manifests/README.md](../../cloud/oracle/manifests/README.md) 的所有权对照表，以及 [cloud/oracle/AGENTS.md](../../cloud/oracle/AGENTS.md) §2 的目录名单
- [reference/argocd-app-patterns.md](../reference/argocd-app-patterns.md) 的 Application 清单
- `argocd/projects/oracle-k3s.yaml` 的 `sourceRepos` 不用改（同一个仓库）

## 回滚

任何一步出问题，回滚都不触碰 PVC：

| 卡在哪 | 回滚 |
|---|---|
| 第 1-2 步 | `git revert` 掉新 App 的 commit。旧树从未改动，对象仍由 `oracle-k3s` 管 |
| 第 3 步后发现问题 | `git revert` 那个 commit，把条目加回 `kustomization.yaml`。两个 App 回到共管状态，再决定往哪边收 |
| 对象被误 prune 了 | 不用回滚，让新 App 同步即可重建（内容一模一样）。⚠️ 若被删的是 **ns**，停下来照 [namespace-prune-cascade 复盘](../records/2026-08-03-namespace-prune-cascade.md) 从 restic 恢复 —— 但按本 runbook 的纪律 ns 不该被动到 |

## 别给 `oracle-k3s` 改名

它现在只管集群级地基和全部 Namespace，名字已经不贴切，但**改 Application 名 = ArgoCD 删旧建新**（tracking 变更），
对一个管着全部 Namespace 的 App 来说风险远大于收益。
