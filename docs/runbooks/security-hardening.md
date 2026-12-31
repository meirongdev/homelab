# Security Hardening Runbook — 集群内部安全组件

> Last updated: 2026-12-31
>
> **触发条件**：部署/验证/回滚集群内部安全组件（PSA / kube-bench / Trivy / Kyverno / 节点加固 / Hubble）。
> **成功判定**：各层验证步骤通过（每 Phase 内嵌验证命令与冒烟/巡检判据）。
> **回滚**：见 § 回滚（组件卸载与恢复路径）。

## Overview

集群**内部**安全组件的部署、验证与回滚（逐层现状见 [security.md §1](../reference/security.md)）：

| 层 | 组件 | 部署方式 | 集群 | 常驻开销 |
|----|------|----------|------|----------|
| Pod 安全基线 | Pod Security Admission (内置) | 清单内 ns 走 ArgoCD（CI H5 强制）+ 清单外 ns 走 `just harden-psa`（两集群各一份） | 双 | 零 |
| 准入策略 | Kyverno（2 Deny + 2 Audit） | ArgoCD Helm App | homelab | 低（webhook + 24h 后台扫描） |
| 供应链/CVE | Trivy Operator | ArgoCD Helm App（两集群各一个） | 双 | 低（控并发扫描 + DB 缓存） |
| 节点基线 | k3s `protect-kernel-defaults` + sysctl | ansible（需重启） | homelab | 零 |
| CIS 巡检 | kube-bench CronJob（每周） | ArgoCD plain-manifest | homelab | 极低（周期一次） |
| 网络可见性 | Hubble | 随 Cilium（manual-helm） | 双 | 低 |

**硬约束**：homelab 控制面 = 5600H 笔记本（内存紧、2.8GHz 封顶控温，重启需 `just homelab-recover`）。故全部选型 fail-open、控 CPU。
worker `k8s-worker-106` 只有 2c/4G，资源与安全组件的判断仍以控制面为准。

不在本文：定向 CNP 与 Tailscale ACL 见 [security.md §8](../reference/security.md)，API 审计日志与 Secret 静态加密见同文 §7，
运行时检测见 [tetragon-runtime-detection.md](../reference/tetragon-runtime-detection.md)。

---

## ⚠️ 升级或重装前：核对 Helm chart 版本

先确认要 pin 的 chart 版本在仓库里真的存在，再改 `targetRevision`：

```bash
cd k8s/helm && just add-repos        # 确保 helm repo 已添加
helm search repo aqua/trivy-operator --versions | head    # → argocd/applications/trivy-operator.yaml、trivy-operator-oracle.yaml
helm search repo kyverno/kyverno     --versions | head    # → argocd/applications/kyverno.yaml
```

kube-bench 镜像 tag（`k8s/helm/manifests/kube-bench/kube-bench.yaml`）与 k3s 基准名同理：见该层下方说明。

---

## 部署顺序（低风险高价值先行）

> 大部分经 `git push` → ArgoCD 3 分钟自动同步。下面没写 `--context` 的配方都以 `k3s-homelab` 为目标，oracle 的单独标出。

### 0. 前置：AppProject 放行 Helm 仓库

新增 chart 来源要先进 `sourceRepos`：homelab 侧组件在 `argocd/projects/homelab.yaml`，oracle 侧在
`argocd/projects/oracle-k3s.yaml`。两个 project 文件由 `projects` App 托管，`git push` 即生效，不用手工 apply
（[决策](../decisions/argocd-project-per-cluster.md)）。

### 1. PSA Pod 安全基线（最先，最低风险）

```bash
cd k8s/helm     && just harden-psa && just psa-check   # homelab：清单外 ns 打标签 + 漂移哨兵
cd cloud/oracle && just harden-psa && just psa-check   # oracle：同上（各自的列表与 ctx）
git push                                               # 清单内的 ns：标签随 ArgoCD 同步
```

**两条下发路径，按「ns 是谁建的」分**（等级矩阵的唯一真相源在
[reference/admission-control.md §1](../reference/admission-control.md)，这里不重复维护清单）：

| ns 由谁创建 | 谁打标签 | 兜底 |
|---|---|---|
| 仓库清单 `*/namespace.yaml` | ArgoCD | CI 的 **H5**（漏写等级直接失败） |
| Helm chart / k3s 自建 | `just harden-psa`（两集群各一份 `psa_*` 列表） | **`just psa-check`**（有 Pod 却无标签 → 非零退出） |

- 一个 ns 只能有一个写者：`kube-bench` 归清单管，故不在 `psa_privileged_ns` 里。
- ⚠️ 命令式标签**不跟着 ns 重建复活**，丢了也没有信号 → ns 被重建过、或新建了 ns，就该跑一次 `harden-psa` + `psa-check`。
- PSA 仅在 Pod **创建/更新**时评估，不杀已运行 Pod。

**验证**：
```bash
just psa-check     # 两集群各跑一次；只剩 cilium-secrets/kube-node-lease/kube-public 无标签属正常（不跑 Pod）
# baseline 拦截冒烟测试（应被拒绝）：
kubectl --context k3s-homelab -n personal-services run psa-test --image=busybox --privileged --rm -it --restart=Never -- true
# 收紧某个 ns 前先问准入：会列出现存违规 Pod（⚠️ 只看当下存在的 Pod，周期性 Job 不在场）
kubectl --context <ctx> label ns <ns> pod-security.kubernetes.io/enforce=restricted --overwrite --dry-run=server
```

### 2. kube-bench CIS 巡检

`git push` 后 ArgoCD 同步 `kube-bench` App。手动触发一次：
```bash
kubectl --context k3s-homelab create job --from=cronjob/kube-bench kube-bench-once -n kube-bench
kubectl --context k3s-homelab logs -n kube-bench job/kube-bench-once | less
```
**k3s 基准/镜像 tag 排错**：若日志报 "unable to find config / benchmark not found"，列出镜像内可用基准目录并改 `manifests/kube-bench/kube-bench.yaml` 的 `--benchmark`：
```bash
kubectl --context k3s-homelab run kb --rm -it --image=docker.io/aquasec/kube-bench:v0.15.6 --command -- ls /opt/kube-bench/cfg/
```
结果经 OTel→Loki，按 `{k8s_namespace_name="kube-bench"}` 查阅（标签是 OTel 风格，写 `namespace=` 查不到）。

### 3. Trivy Operator

核对 chart 版本后 `git push`，ArgoCD 同步 `trivy-operator` 与 `trivy-operator-oracle`（都在 ns `trivy-system`；oracle 的把下面的 context 换成 `oracle-k3s`）。
配置、扫描失败的判读与强制重扫见 [trivy-cve-ops.md](../reference/trivy-cve-ops.md)。
```bash
kubectl --context k3s-homelab get pods -n trivy-system
kubectl --context k3s-homelab get vulnerabilityreports,configauditreports,exposedsecretreports -A
```
- 指标核对（首次扫描后）：`kubectl --context k3s-homelab -n trivy-system port-forward svc/trivy-operator 8080:8080` 然后 `curl -s localhost:8080/metrics | grep trivy_`，确认 `trivy_image_vulnerabilities` / `trivy_image_exposedsecrets` / `trivy_resource_configaudits` 名称与 `manifests/monitoring/alerts/trivy-alerts.yaml` 一致（不同 chart 版本可能微调）。
- 看板：Grafana → `Security` 文件夹 → "Security / Trivy 漏洞概览"。
- 告警：critical CVE / 暴露密钥经 Alertmanager→Telegram。

### 4. Kyverno

核对 chart 版本后 `git push`。两个 App：`kyverno`（安装）+ `kyverno-policies`（策略）。
> `kyverno-policies` 首次同步可能因 ValidatingPolicy CRD 未就绪短暂失败，待 `kyverno` 装好 CRD 后自动重试。

```bash
kubectl --context k3s-homelab get pods -n kyverno
kubectl --context k3s-homelab get validatingpolicies.policies.kyverno.io   # 4 条策略 READY=true
kubectl --context k3s-homelab get polr -A              # 违规报告
```

**Audit → Deny 提升流程**（逐条；分母怎么算、哪条长期保持 Audit，见 [admission-control.md §2](../reference/admission-control.md)）：
1. 读 `kubectl --context k3s-homelab get polr -A` 找出某策略的存量违规；
2. 修违规的工作负载 manifest（git）；
3. 确认该策略在受管控的 ns 里零违规后，把对应 `manifests/kyverno-policies/<策略>.yaml` 的 `spec.validationActions: [Audit]` 改为 `[Deny]`，`git push`。

所有策略 `failurePolicy: Ignore`（fail-open）：Kyverno 宕机不阻断调度，否则控制面重启后的恢复会被它卡住。

### 5. 节点 CIS 内核加固（需重启，放最后）

`k8s/ansible/playbooks/setup-k3s.yaml` 负责：`/etc/sysctl.d/31-k8s-protect-kernel.conf` + config.yaml `protect-kernel-defaults: true`。

```bash
cd k8s/ansible && just setup-k8s     # 幂等：写 sysctl drop-in（立即生效+持久化）+ 写 config.yaml
```
**现有节点不会自动生效**：`protect-kernel-defaults` 仅在 k3s 重启时校验。安排维护窗口：
```bash
ssh ubuntu@100.94.186.7 'sudo sysctl --system && sudo systemctl restart k3s'   # 或整机重启
kubectl --context k3s-homelab get nodes                                        # 确认 Ready
just homelab-recover                                                           # 重启后常规恢复
```
> 顺序保障：sysctl drop-in 先落盘且持久化（systemd-sysctl 每次启动应用），故 k3s 重启时 `protect-kernel-defaults` 检查必过。若误删 drop-in 则 k3s 拒启：重写该文件即可。

### 6. Hubble 流量可见性

确认能回答"谁在跟谁通信"：
```bash
just oracle hubble-ui        # UI 只有 oracle 有；homelab 用 CLI：
kubectl --context k3s-homelab -n kube-system exec ds/cilium -- hubble observe --namespace personal-services
```

---

## 给某个 ns 加默认拒绝

不做集群级默认拒绝（DNS / ClusterMesh / Envoy / 出口链路复杂，单用户场景收益边际低）；按 ns 或按应用逐个加，两集群都在拦截。
完整做法、灰度步骤与已知坑在 [网络策略方案](../plans/2026-11-10-cilium-network-policy.md) §7.4、§7.6，要点：

1. `hubble observe --namespace <ns>` 与 `just helm netpol-callgraph` 看清真实流量；
2. 写 `CiliumNetworkPolicy`：默认拒绝 + 显式放行（DNS 出口、网关 / Envoy 入口、必要的 `toFQDNs` / `toCIDR` 出口，跨集群的另放 ClusterMesh）；
3. 先对选中的 endpoint 开 audit（`just helm netpol-endpoint-audit`），只记不拦，再 push 策略；⚠️ endpoint 级 audit 在 pod 重建后失效；
4. 看 `just helm netpol-audit` 的判决，有未解释的就改策略，干净了再转 enforce；
5. 出事止血：`just helm netpol-brake <context>`，看明细用 `just helm netpol-verdicts`。

## 回滚

- PSA：`kubectl --context <ctx> label ns <ns> pod-security.kubernetes.io/enforce=privileged --overwrite`（或删标签）。
- Kyverno/Trivy/kube-bench：删对应 `argocd/applications/*.yaml` 并 push（ArgoCD prune），或 `kubectl --context oracle-k3s -n argocd delete app <name>`（ArgoCD 在 oracle）。☠️ 目录里若含 `Namespace`，先读根 CLAUDE.md 的级联删除红线。
- 节点加固：config.yaml 去掉 `protect-kernel-defaults: true` 后重启 k3s。
