# 准入管控：PSA + Kyverno + 资源护栏

> Last updated: 2026-12-31
> Status: 生效事实
> Scope: 纵深防御第 4、5 层（Pod Security Admission、Kyverno、原生准入策略）与 LimitRange / ResourceQuota 护栏的生效事实。
> 逐层状态总表在 [security.md](security.md)（R6）。
> 部署/验证/回滚见 [../runbooks/security-hardening.md](../runbooks/security-hardening.md)。

## 1. Pod Security Admission（基线地板，永远在线）

- 内置准入，零运行时开销，Kyverno 宕了也生效。只在 Pod 创建/更新时评估、**不杀已运行 Pod**：翻标签当下总是「看着没事」，代价到下一次 Pod 重建才兑现。
- **下发按「ns 是谁建的」分两条路**：

  | ns 由谁创建 | 谁打标签 | 兜底 |
  |---|---|---|
  | 仓库清单（`*/namespace.yaml`） | ArgoCD | CI 的 H5：漏写等级直接失败 |
  | Helm chart / k3s 自建（`kube-system`、`external-secrets`、`cnpg-system`、`trivy-system`、`default`…） | `just harden-psa`（列表在 `k8s/helm/justfile`、`cloud/oracle/justfile`） | `just psa-check`：有 Pod 无标签 → 非零退出 |

  ☠️ 别给第二类补 Namespace 清单：等于把 ns 交给 ArgoCD prune（[2026-08-03 级联删除](../records/2026-08-03-namespace-prune-cascade.md)的成因）。代价是命令式标签不随 ns 重建复活，由 `psa-check` 兜底。⚠️ 一个 ns 只能有一个写者：清单管的 ns（如 `kube-bench`）不得再进 `psa_*` 列表。

- **等级矩阵**（最近一次对 live 核对：2026-12-29，两集群逐 ns 全量比对）：

  | enforce | namespace |
  |---------|-----------|
  | `baseline` | default, vault, personal-services, cloudflare, external-secrets, kyverno, external-dns, opencost, media, litellm, databases（homelab；官方 postgres 镜像先以 root 建/chown 数据目录再 gosu 降权，restricted 会挡住）；argocd, cloudflare, external-dns, homepage, personal-services, rss-system, opencost, litellm, default, external-secrets, cnpg-system（oracle） |
  | `restricted` | jobs-sg, garage, reloader（homelab）；databases（CNPG `apps-pg`）, zitadel（SSO + 身份库 zitadel-pg）, reloader（oracle） |
  | `privileged`（显式豁免, warn/audit 仍记 baseline） | kube-system, monitoring, trivy-system, tetragon, kube-bench, backup（homelab）；kube-system, monitoring, trivy-system, tetragon, backup, egress-proxy（oracle；egress-proxy 是因为 PSA 的 baseline 不许 `hostPort`） |

  只剩 `cilium-secrets` / `kube-node-lease` / `kube-public` 无标签：它们不跑 Pod，`psa-check` 据此放行（判据是「有没有 Pod」，不维护会漂的白名单）。
  一处不对称值得记着：oracle 的 `argocd` / `opencost` 是 `enforce=baseline` 而 `warn=restricted`（比 enforce 高一档的预演，warn 只记事件不阻断），对账时别当成标签写错。

- ⚠️ `trivy-system` 两集群都是 `privileged`，别照 dry-run 的干净结果降档：node-collector 是挂 `/var/lib/etcd` 等 hostPath 的周期 Job，dry-run 时不在场；降档的症状是合规扫描静默停更。
- ⚠️ `zitadel-pg` 在 `zitadel` ns（`cloud/oracle/manifests/zitadel/zitadel-pg-cluster.yaml`），不在 `databases`；`databases` 只承载 `apps-pg`。
- ☠️ `zitadel` ns 的 restricted 依赖 [`zitadel.yaml`](../../cloud/oracle/manifests/zitadel/zitadel.yaml) `valuesContent` 里的 `securityContext`/`podSecurityContext`（chart 默认缺 `allowPrivilegeEscalation:false` / `capabilities.drop[ALL]` / `seccompProfile`）。删了运行中 Pod 无异样，下次 helm upgrade 时 `zitadel-init`/`zitadel-setup` Job 被拒，升级卡在 DB 迁移中途。收紧任何 ns 都先补 securityContext 并复核，再翻 enforce（H5 由来见 [manifest-safety-checks.md](manifest-safety-checks.md)）。
- **收紧前先用 dry-run 问准入自己**，PSA 会列出现存违规 Pod；它只看当下存在的 Pod，周期 Job 不在场时干净不等于安全：

  ```bash
  kubectl --context oracle-k3s label ns <ns> \
      pod-security.kubernetes.io/enforce=restricted --overwrite --dry-run=server
  ```
- 不做全局 `restricted`（monitoring 的 grafana 跑 root），按 ns 逐个上。

## 2. Kyverno（策略即代码，homelab）

- 各 controller `replicas:1`、`backgroundScanInterval:24h`、**所有策略 `failurePolicy:Ignore`（fail-open）**：fail-closed 时 Kyverno 起不来全集群就无法调度，与恢复路径冲突。
- ☠️ 代价要说全：admission-controller 单副本、无反亲和、`priorityClassName:bulk`（内存压力下主动可驱逐），叠加 `failurePolicy:Ignore` 后，**`validationActions:[Deny]` 的实际语义是「该 controller 存活期间强制」**——重启/升级/被驱逐的窗口里新建 Pod 一律放行，且没有任何「这段时间没校验」的信号。机制级地板只有 PSA（§1）。
- **4 条 ValidatingPolicy**（`policies.kyverno.io/v1`，CEL；最近对 live 核对：2026-12-29）：

  | 策略 | Action | 说明 |
  |------|--------|------|
  | disallow-latest-tag | **Deny** | digest-aware，只拦 `:latest` |
  | require-requests-limits | **Deny** | kube-system 整 ns 排除。⚠️ 没有 LimitRange 的 ns（§3）里，任何不声明 resources 的 Pod 都会被拒 |
  | restrict-image-registries | Audit（长期） | 它校验的是镜像串写法，不是来源可信度：违规几乎都是省略了 `docker.io/` 前缀的可信镜像，余下的是白名单没列的 `reg.kyverno.io`（只在 kyverno ns，不受准入管控，只污染后台报告）与 `mirror.gcr.io`。所以长期保持 Audit；要收紧供应链，应新增一条要求 digest 固定的规则，而不是放宽或提升本条 |
  | require-probes | Audit | 失败大头是 Job/CronJob（合理无 probe）+ 基础设施，Enforce 会误伤批处理 |

- **Audit→Deny 的分母是「本 webhook 真正 gate 的 ns」，不是 `polr` 原始计数**：原始计数同时混入了被排除的 `kube-system`/`kyverno`、0 副本历史 ReplicaSet 与一次性 Job，直接看既虚高又可能指向错误的 ns。正确做法是按规则聚合后剔除非 gate ns，剩下的归零才提 Deny（`require-requests-limits` 就是这样提的）。Deny 只作用于新建 Pod。
- ⚠️ **豁免通道当前是关的**：admission-controller 带 `--enablePolicyException=false`，而 PolicyException 的 CRD（`kyverno.io/v2` 与 `policies.kyverno.io/v1`）都 served —— 今天创建例外对象会被静默收下、不生效。现有 2 条 Deny 都零违规，不挡路；要给改不动的上游 chart（jellyfin/navidrome 这类）提 Deny，得先实测例外 API 真的生效、在 chart 里怎么打开（v1.20 起 legacy 的 `kyverno.io` PolicyException 随 legacy 执行一起移除，只有 `policies.kyverno.io/v1` 那套有意义）。
- 系统 ns（CNI/控制面绝不 gate）：准入侧由 configmap 的 webhook namespaceSelector 排除 kube-system/kyverno，两条 Deny 策略另在自己的 `namespaceSelector` 里显式写了 kube-system/kube-public/kube-node-lease/kyverno，这样后台扫描也一致。ValidatingPolicy 不回填服务端默认字段，App 不再需要 `ignoreDifferences`。
- **新写策略一律 `policies.kyverno.io/v1`，别再加 ClusterPolicy**：Kyverno v1.20 已删掉 legacy 的执行路径，chart 3.10 在集群里还有 legacy 策略时拒绝升级。写与改策略时记两点：
  ① ⚠️ `objectSelector` 只在 webhook 层生效，**后台扫描不认**，要排除某类对象必须再写 `matchConditions`（`require-probes` 排除 Job Pod 就栽过，多出一批恒定误报）；
  ② 换策略用**并跑 + 按资源逐条对比两个 source 的 PolicyReport**，不看 READY。
- **oracle-k3s 不装 Kyverno**：不值得为它再跑 4 个 controller，那边靠 PSA 加原生准入策略（见下）。待评：把 `disallow-latest-tag` 用原生 VAP 单条装过去，见 [security.md](security.md) §11 第 4 条。

### 原生准入策略（VAP / MAP，两集群）

写在 `k8s/helm/manifests/rbac/admission-policies.yaml` 与 `cloud/oracle/manifests/rbac/admission-policies.yaml`，由 apiserver 自己执行，没有常驻组件：

| 策略 | 动作 | 管什么 |
|---|---|---|
| `cluster-admin-bindings-allowlist`、`rbac-subject-form` | Warn + Audit | cluster-admin 绑定的白名单、RBAC 主体的写法 |
| `no-legacy-sa-token-secret` | Warn + Audit | 不新建永不过期的旧式 SA token Secret |
| `default-sa-token-not-mounted` + MAP `default-sa-no-token-automount` | Warn + Audit / 改写 | default SA 默认不挂 token（[security.md](security.md) §4） |
| `node-registration-allowlist`（仅 oracle） | **Deny** + Audit | 节点注册名单，⚠️ 新增或改名节点先改它（[security.md](security.md) §7） |

Warn + Audit 的命中写进审计日志，查 `{service_name="kube-apiserver-audit"} |= "validation_failure"`。

## 3. 资源护栏：LimitRange + ResourceQuota

- **LimitRange** 给没写资源的容器注入默认值。`namespace-guardrails` 那三个 ns 是 `requests` cpu 25m / mem 64Mi + `limits.memory` 1Gi（宽松，避免 request>limit 被拒；不设 cpu limit，避免节流）；其余几个 ns 的值按各自负载写在自己的清单里。
- 作用：未声明资源的容器不再无界；LimitRanger 先于 Kyverno 注入默认值，新 Pod 自动满足 require-requests-limits。monitoring/kube-system 刻意不加，避免拒绝风险。
- ⚠️ **覆盖是按 ns 逐个铺的，不是全集群**（2026-12-29 对 live 核对）：

  | 集群 | 有 LimitRange 的 ns | 清单 |
  |---|---|---|
  | homelab | default、external-secrets、vault | `k8s/helm/manifests/namespace-guardrails/namespace-guardrails.yaml`（App `namespace-guardrails`） |
  | homelab | jobs-sg、media、personal-services | 各自的应用清单 |
  | oracle | personal-services | 应用清单 |

  其余 ns 的 requests/limits 全靠清单自己写，homelab 上由 §2 的 Deny 拦住。新 ns 要不要加，先看这张表。
- **ResourceQuota 是另一条独立的线**，只限**对象数量**（Job、Pod）、不限 cpu/mem，别和 LimitRange 混为一谈。homelab 的 jobs-sg / media / personal-services 与 oracle 的 personal-services 有，与各自的 LimitRange 同文件；上限和当前用量用 `kubectl --context <ctx> get resourcequota -A` 看。
- 它防的是**节点级稀缺资源**：kubelet 的 pod 上限是硬天花板，一个失控的 CrashLoop Job 刷出几十个 Pod 就能把整节点填满，而 LimitRange 对「数量」完全无感——这正是当初驱逐事故的第二个成因面。
