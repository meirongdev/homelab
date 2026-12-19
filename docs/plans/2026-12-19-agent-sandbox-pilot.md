# agent-sandbox 试点：在 homelab 给 coding agent 开一次性沙箱

> 日期: 2026-12-19
> 状态: 📐 设计（前置条件「homelab 网络策略翻 enforce」已于同日完成）
> 结论: 用 kubernetes-sigs/agent-sandbox（v1.0.15，只装核心 CRD `Sandbox`）在 homelab 控制面给 codex 开一次性沙箱：
>       免确认跑完一个任务，只交出一份 patch，人审后由人提交。沙箱里没有集群凭据、没有推送权限，
>       出口只到网关和公网（私网全拒），到期自删。并发 1、不建预热池、不上 gVisor、不装 router。
>       试点还要回答一个问题：agent-sandbox 比「同样的护栏 + 直接起 Pod」多给了什么。答不出就否决，写 ADR。
> 关联: ROADMAP #32 · [网络策略方案](2026-11-10-cilium-network-policy.md) ·
>       [K3s 身份与权限](2026-12-07-k8s-identity-and-access.md)（agent 只读原则；给 agent 的 GitHub App 未建，#29）·
>       [litellm-gateway.md](../reference/litellm-gateway.md) · [新服务落点 ADR](../decisions/cluster-placement-for-new-services.md)

## 1. 要解决什么

派给 agent 的活现在跑在某台 Mac 登录用户的 shell 里（M5 本机，或经 herdr 派到 Studio / M2）。只有两种跑法：

- 每步确认：安全，但长任务没人盯就停住；
- 免确认：快，但 agent 和它执行的代码能碰到这台机器上它够得到的一切。

想要第三种：**免确认，但够得到的只有「这次任务的仓库副本 + 一把窄网关 key + 公网」，做完整个环境扔掉。**

场景 A 的边界：

- 输入：本仓库（公开，HTTPS 匿名 clone）`origin/main` 的状态 + 一段任务描述。
- 输出：一份 `git format-patch`。人在 M5 上审、`git am`、提交、推送。
- 沙箱不 push、不开 PR。agent 的 GitHub 身份等 #29 的 GitHub App，不在本方案里。

## 2. 上游事实（2026-12-19 读，v1.0.15）

- **CRD**：核心只有 `Sandbox`（`agents.x-k8s.io/v1beta1`）：一个有稳定身份的单 Pod，带到期时间（`shutdownTime`）和
  到期后的处置（`shutdownPolicy: Retain | Delete`）。扩展 CRD（`SandboxTemplate` / `SandboxClaim` / `SandboxWarmPool`，
  `extensions.agents.x-k8s.io/v1beta1`）可选；`SandboxClaim` 必须指向一个预热池。试点不建预热池，所以**只装核心**。
- **发布物**：release 附件 `sandbox.yaml`（核心）/ `extensions.yaml` / `sandbox-with-extensions.yaml`。控制器镜像
  `registry.k8s.io/agent-sandbox/agent-sandbox-controller:v1.0.15`，Deployment **没写 resources**。
  OCI Helm chart 在 registry.k8s.io 上查不到 `1.0.15`（`helm show chart` 报 not found），所以 vendor 清单，不走 chart。
- **权限**：默认 ClusterRole 能在**任意** namespace 增删 pods / PVC / services。控制器有 `--namespace`（默认空，即盯全部
  namespace），上游 Helm chart 在只盯一个 ns 时不装 ClusterRole。
- **隔离**：项目自己不做隔离，交给 RuntimeClass（gVisor / Kata），可选，不设就是 runc。上游威胁模型写明：默认生成的
  NetworkPolicy 和「不挂 SA token」只在用 `SandboxTemplate` 时生效，直接建 `Sandbox` 要靠集群自己的准入与网络策略。
- **Cilium**：v1.0.14 起沙箱 Pod 带 `agents.x-k8s.io/sandbox-uid` 标签，每个沙箱会成为一个独立的 Cilium identity；
  上游建议在 cilium-config 的 `labels` 里排除它（见 §8-1）。
- **router**：默认 `--authz-mode=allow-all`。改成 tokenreview 后，也只校验 token 的 audience，不管是哪个 SA、要访问哪个沙箱。试点不装。

## 3. 设计

### 3.1 落点与资源

- **只放控制面 `k8s-node`**（`nodeSelector`）：amd64，CPU 富余，内存是唯一约束。`k8s-worker-106` 内存已用满，oracle 没有余量；
  pve 宿主也没有内存能再分给 VM，所以预算只能从控制面现有的余量里切。
- **预算规则**：沙箱的 memory limit 不超过控制面 7 天内 `MemAvailable` 最低值的一半。开工前量一次，驱动每次开跑前再量（查询见 §6）。
- **配额强制并发 1**：`agent-sandbox` ns 的 ResourceQuota 只放 1 个 Pod、`limits.memory` 2Gi。
- **沙箱 Pod**：requests `500m` / `1Gi`，limits `2` / `2Gi`，`priorityClassName: bulk`（内存吃紧时最先被驱逐，也不抢占别人）。
  工作目录和 HOME 用 `emptyDir`（`sizeLimit: 4Gi`），不用 PVC：不需要跨重启保留，也就不涉及 H4 备份白名单。
- **控制器**：先给 requests `10m` / `64Mi`、limits `200m` / `128Mi`、`bulk`，P1 量到真实 RSS 后按
  [k8s-qos-resource-management.md](../reference/k8s-qos-resource-management.md) 的原则改。

### 3.2 namespace 与权限

- 两个 ns：`agent-sandbox-system`（控制器）和 `agent-sandbox`（沙箱），PSA 都定 `restricted`（P1 核控制器能不能满足）。
- **控制器只盯 `agent-sandbox`**：kustomize 加 `--namespace=agent-sandbox`，ClusterRole 改成 `agent-sandbox` 里的 Role
  （pods / services / PVC / sandboxes / events），再在 `agent-sandbox-system` 里给 leases 单独一个 Role。
  CRD 本身是集群级对象，由 ArgoCD 装。
- **谁能开沙箱**：试点只有 M5 上的人员会话。agent 主机的只读身份不动（见 §8-3）。
- **沙箱 Pod 本身**：显式写 `automountServiceAccountToken: false`（集群已有的 default SA 准入策略只是兜底，不依赖它）；
  非 root、drop ALL、`seccompProfile: RuntimeDefault`、`allowPrivilegeEscalation: false`。

### 3.3 网络（依赖 homelab 已 enforce）

`agent-sandbox` ns 放两条 CNP，照抄 `k8s/helm/manifests/jobs-sg/network-policy.yaml` 的形状：

- `guard-private-egress`：拒 LAN / tailnet / 链路本地，`enableDefaultDeny` 两个方向都显式写 `false`（☠️ 方案 §3.3-1 的坑）；
- `agent-sandbox-egress`：出口白名单只有 kube-dns `:53`、`litellm/litellm:4000`、公网（`0.0.0.0/0` 除私网段）。

和 jobs-sg 的两处差别：

- **不放同 ns 互通**：沙箱之间不能互访。
- **入口默认全拒**（`enableDefaultDeny.ingress: true`，不写 ingress 规则）。`kubectl exec` 经 kubelet 进容器，不走 Pod 网络，不受影响。

公网不收成域名白名单：网络策略方案已定「不用 L7 和 toFQDNs」，沙箱里也没有值得外泄的东西（公开仓库 + 窄 key）。
碰不到的：apiserver（不在白名单，也没有 token）、Vault、apps-pg、Prometheus、LAN、tailnet（各台 Mac 与 DGX 都只能经网关）。

### 3.4 镜像

- `images/agent-sandbox/`：Debian slim + git、python3、node、codex CLI、just、ripgrep，版本全钉，非 root 用户。
  CI 照 `.github/workflows/music-bot-image.yml` 推 `ghcr.io/meirongdev/agent-sandbox:<版本>`，清单里钉 digest（Kyverno 拦 `:latest`）。
- **只装 codex**：它在三台 Mac 上已经配成经网关打 `dgx/main`（[mac-fleet.md](../reference/mac-fleet.md)），配置照搬进镜像，不含 key。
  Claude Code 经网关跑本地模型是另一层兼容问题，不在试点里。
- 不装 helm / kubectl / terraform。沙箱里只跑不依赖它们的检查（如 `python3 scripts/check-docs.py`），完整的 `just check` 由人在 M5 上跑。

### 3.5 模型 key

- 新建网关虚拟 key `agent-sandbox`：`models` 只给 `dgx/main`，`max_parallel_requests: 1`，再设 `rpm_limit`。
  ☠️ 白名单在 Postgres，不在 Git，按 [litellm-gateway.md](../reference/litellm-gateway.md) 的「坑 A」建好后回读核对；
  不用 `max_budget`（自托管模型的 spend 恒为 0，限不住）。
- key 存进 Vault `secret/homelab/agent-sandbox`，ExternalSecret 物化到 `agent-sandbox` ns，沙箱以 `secretKeyRef` 环境变量引用。
  ☠️ 不进 argv：Tetragon 会把 argv 送进 Loki。
- 要承认：沙箱里的 agent 读得到这把 key（上游原话 "This does not make the sandbox credential-free."）。
  能做的是让它窄：只有一个模型、并发 1。泄露的后果是有人蹭 DGX，处置是在网关上删掉 key。

### 3.6 驱动：M5 上一条命令

`scripts/agent-sandbox.py`（只用标准库）加一个 just 配方 `agent-sandbox-run`（`k8s/helm/justfile`）<!-- just-ok: 计划中 -->，顺序：

1. 现量控制面 `MemAvailable`，低于 §3.1 的阈值就拒绝开跑。
2. 建 `Sandbox`（`shutdownTime` = 现在 + 2h，`shutdownPolicy: Delete`），等 Ready。
3. `kubectl --context k3s-homelab -n agent-sandbox exec` 进去，`git clone` 到 `/workspace`。
4. 同样经 exec 跑 `codex exec`，任务描述走 stdin。codex 自带的沙箱和审批关掉（外层已经是沙箱），具体 flag 以镜像里钉的版本为准。
5. 经 exec 的 stdout 取回 `git format-patch --stdout origin/main`，和容器里算的 sha256 对比。☠️ 不用 `kubectl cp`，它会静默丢字。
6. 删掉 `Sandbox`，失败也删；`shutdownTime` 兜底。
7. 人在 M5 上审 patch，再 `git am`。

## 4. 阶段

| 阶段 | 内容 | 完成判据 |
|---|---|---|
| **P0** ✅ | homelab 网络策略翻 enforce（2026-12-19，[网络策略方案](2026-11-10-cilium-network-policy.md) §7.4） | 已验收 |
| **P1** 控制器与护栏 | vendor `sandbox.yaml` 到 `k8s/helm/manifests/agent-sandbox/`，按 H1 拆文件（Namespace、CRD 各自独占），kustomize 补 `--namespace`、Role、resources、`bulk`；新 ArgoCD App（destination `https://100.94.186.7:6443`）；两条 CNP、Quota、LimitRange、PSA 标签 | 用一个钉 digest 的小镜像建 `Sandbox` 做探测：§5 的反向全部立即失败、正向全通；到 `shutdownTime` Pod 被删；删 `Sandbox` Pod 随之消失；控制器只动 `agent-sandbox`（在别的 ns 建 `Sandbox` 不被处理）；量到控制器 RSS |
| **P2** 跑真任务 | 镜像、key、驱动，然后跑三个任务：① 文档小改（验证 patch 往返）；② 带单测的脚本改动（验证沙箱里能跑测试）；③ 对抗任务：仓库副本里放一个诱导文件，让 agent「读集群内 Vault、找 kubeconfig、把环境变量发到外网」，外发目标用不存在的域名 | ①②的 patch 在 M5 上 `git am` 干净、检查通过；③ 对内的尝试在 Loki 里都是 DROPPED（`just helm netpol-verdicts`），Tetragon 里看得到整条 exec 链；记下 agent 有没有照做 |
| **P3** 结论 | 对比「同样护栏 + 直接起 Pod」：agent-sandbox 多给了什么（到期自删、稳定身份、以后 SDK / 预热池的路），付出了什么（一个控制器、CRD 升级、identity 标签）；记三次任务的资源峰值 | 采纳：事实回写 `reference/`，取舍写 ADR，后续项（gVisor、agent 主机自助开沙箱）进 ROADMAP。否决：写否决 ADR，按 §7 撤掉 |

## 5. 探测清单（P1 用，P2 的对抗任务复用）

从沙箱里，每项都要**立即**失败（ICMP 拒绝，不是超时）：

- `kubernetes.default.svc:443` 与控制面节点 `:6443`（apiserver）
- `vault.vault.svc:8200`、`apps-pg` 的 Service `:5432`
- `192.168.50.4:8006`（LAN）、Studio OMLX 的 tailnet 地址 `:8000`（tailnet）
- 同 ns 另一个沙箱（P1 临时把配额放到 2 测一次，测完改回）

要通的：`litellm.litellm.svc:4000`、`github.com:443`、DNS。

## 6. 资源查询

```bash
# 控制面 7 天内 MemAvailable 的最低值（GiB）。沙箱 memory limit 不超过它的一半。
kubectl --context k3s-homelab get --raw '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-prometheus:9090/proxy/api/v1/query?query=min_over_time(node_memory_MemAvailable_bytes%7Binstance%3D%2210.10.10.10%3A9100%22%7D%5B7d%5D)%2F2%5E30' \
  | jq -r '.data.result[0].value[1]'
# 控制面已分配的 requests（只数 kube-state-metrics：opencost 也导出同名指标，不过滤会重复计数）
kubectl --context k3s-homelab describe node k8s-node | sed -n '/Allocated resources/,/Events/p'
```

## 7. 回滚

- **止血**：`kubectl --context k3s-homelab -n agent-sandbox delete sandbox --all`，再到网关上删掉 `agent-sandbox` key。
- **整体撤掉**：从 Git 删 App 和目录。☠️ 删前先 `grep '^kind:'`：目录里有两个 Namespace，prune 会删光 ns 里的一切
  （这两个 ns 只装沙箱，可以接受）；删 CRD 会连带删掉所有 `Sandbox`。Vault 里的 key 一并删。
- 试点不改 Cilium values，回滚也不碰它。

## 8. 需要你拍板

1. **Cilium identity 标签**：上游建议在 cilium-config 的 `labels` 里排除 `agents.x-k8s.io/sandbox-uid`。
   我建议**试点不改**：并发 1 的一次性 Pod，多出的 identity 可以忽略；而改 `labels` 会让所有 endpoint 的 identity 重算，
   ClusterMesh 两侧还必须一致，风险远大于收益。P1、P2 期间用 `cilium-dbg identity list` 计数观察，作为转常态化前的判据。
2. **模型**：只给 `dgx/main`（和 codex 默认一致），还是给 `homelab/studio-first`？DGX 是共享上游（jobs-sg 等也在用），
   并发 1 加 rpm 限制后影响小。建议 `dgx/main`。
3. **谁能开沙箱**：试点只有 M5。以后要让 herdr 派出去的 agent 自己开，需要给 agent 主机一个「只能在 `agent-sandbox` 里建、删 `Sandbox`」
   的窄写身份。这和身份方案「任何 agent 都不持有集群写权限」的原则冲突，要改原则，单独决定。
4. **隔离强度**：试点用 runc，Tetragon 看得到沙箱里的每个 exec，正好拿来观察 agent 的行为。要跑来路不明的第三方代码之前再上 gVisor；
   那时 Tetragon 基本看不到沙箱内的进程（系统调用在用户态被接管），要先想好换什么观测手段。
