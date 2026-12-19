# Homelab — 全局 Agent 上下文

> 双集群 homelab（`homelab` + `oracle-k3s`）基础设施即代码。本文件是**全局常驻入口**（`CLAUDE.md`、`.gemini.md`、`.github/copilot-instructions.md` 软链至此，预算 ≤ 8000 B）。
> **只留三类东西**：① 局部上下文与文档路由 ② 跨全仓硬约束 ③ 操作/验收/提交纪律。
> 全景见 [docs/README.md](docs/README.md)，配置落点查 [tech-stack.md §6](docs/reference/tech-stack.md#6-真相源地图配置和版本钉在哪)，命令跑 `just --list`；动手前先看 [ROADMAP.md](docs/ROADMAP.md) 与 [plans/](docs/plans/README.md) 避开在办方案（🚧）。

## 1. 按目录 / 任务先读什么（触发路由）

修改以下子树或执行对应任务前，**必须先读对应局部上下文或文档**：

| 当你在做 / 修改 | 先读 |
|---|---|
| 改 `k8s/`、`argocd/`、homelab 清单/Helm/Cilium | [k8s/AGENTS.md](k8s/AGENTS.md)（含 H1–H6 / E1、加服务要求、worker 路由坑） |
| 改 `cloud/oracle/`、oracle 清单/值/网络/重建 | [cloud/oracle/AGENTS.md](cloud/oracle/AGENTS.md)（含 ARM64、分拆 App 边界、IMDS 陷阱） |
| 改 `vault/`、Vault CLI 登录或应用库动态凭据 | [vault/AGENTS.md](vault/AGENTS.md)（含 OIDC 回调、Terraform/KV 边界、token TTL 红线） |
| 改 `macbook/`（M2 / Studio / M5 / Air Ansible） | [macbook/AGENTS.md](macbook/AGENTS.md) · [docs/reference/mac-fleet.md](docs/reference/mac-fleet.md) |
| 改 `docs/` 或任意 `README.md` | [docs/AGENTS.md](docs/AGENTS.md) · [docs/RULES.md](docs/RULES.md) · [docs/reference/terminology.md](docs/reference/terminology.md) |
| 新增一个集群服务 | [docs/runbooks/add-service.md](docs/runbooks/add-service.md) · [选落点 ADR](docs/decisions/cluster-placement-for-new-services.md) |
| 改 LiteLLM 模型/别名/虚拟 key | [docs/reference/litellm-gateway.md](docs/reference/litellm-gateway.md)（☠️ 虚拟 key 白名单在 Postgres 不在 Git） |
| 改入口/子域名/Tunnel/DNS | [docs/reference/networking-ingress.md](docs/reference/networking-ingress.md) |
| 改 Tailscale / ClusterMesh 跨集群网络 | [docs/reference/tailscale-network.md](docs/reference/tailscale-network.md) |
| 改安全/准入/Tetragon/网络策略/宿主监控 | [docs/reference/security.md](docs/reference/security.md) · [docs/reference/tetragon-runtime-detection.md](docs/reference/tetragon-runtime-detection.md) |
| 改存储/PVC/restic 备份或搬家有状态服务 | [docs/reference/storage.md](docs/reference/storage.md) · [跨集群搬家 SOP](docs/runbooks/stateful-service-cross-cluster-migration.md) |
| 改监控/告警/SLO/成本右尺寸 | [docs/reference/observability-multicluster.md](docs/reference/observability-multicluster.md) · [observability-alerting-slo.md](docs/reference/observability-alerting-slo.md) · [k8s-qos-resource-management.md](docs/reference/k8s-qos-resource-management.md) |
| 查服务清单 / 凭据权限 / TF state | [services.md](docs/reference/services.md) · [credentials.md](docs/reference/credentials.md) · [terraform-state.md](docs/reference/terraform-state.md) |
| 排障或查同类历史事故 | [docs/runbooks/README.md](docs/runbooks/README.md) · [docs/records/README.md](docs/records/README.md) |

## 2. 跨全仓硬约束（违背会静默失效或丢数据）

- **GitOps 控制面在 `oracle-k3s`**：`destination.server: kubernetes.default.svc` 指 **oracle**，homelab 负载必须写 `https://100.94.186.7:6443`。Loki/Tempo 在 oracle，**Prometheus/Grafana/Alertmanager 在 homelab**。
- **日常走 GitOps，不手工 `kubectl apply`**：`git push` → ArgoCD 3 分钟自动同步。⚠️ **manual-helm 四件套例外**（Cilium / Vault / ESO / ArgoCD 本体）：改 values 后必须手动 `helm upgrade`，提交 ≠ 部署。
- **☠️ 删任何清单文件前先 `grep '^kind:' <file>`**：ArgoCD 按目录同步，删含 `Namespace` 的文件会级联删光同 ns 全部数据（PVC 的 `Prune=false` 拦不住）。退役服务时 PVC 不会自动删，需手工清理。
- **☠️ 升 Cilium 必须配套两条命令**：同步跑 `just deploy-gateway-api-crds`（缺 CRD 时旧路由照常 200、新路由静默 503，验收唯一判据是新建 HTTPRoute 拿到 `.status`），且任一侧 `deploy-cilium` 后必跑 `just connect-clustermesh <homelab-ts>:32379 <oracle-ts>:32379`。
- **新子域名只写一条 HTTPRoute**：由 external-dns 自动建 DNS + 隧道通配路由转发，不动 `cloudflare/terraform`。
- **☠️ `stack.meirong.dev` 不归本仓库**：由 `home-stack` 仓部署到 Cloudflare Workers，本仓既不声明也不当游离记录清理（[ADR](docs/decisions/home-stack-repo-boundary.md)）。
- **应用数据只有一个家**：集群内 `apps-pg` + `local-path`（`aiven/` 是外部额外库，不在集群也不在 restic 备份面，往外挪先立 ADR → [aiven/README.md](aiven/README.md)）。**SQLite 绝不上 NFS**；新增有状态 PVC 必须显式加入 restic 三套 CronJob 白名单（H4）。
- **硬件与安全基线**：homelab 控制面是内存紧、靠降频控温的 5600H 笔记本（[实测事实](docs/reference/homelab-host-power-thermal.md)），所有安全组件 **fail-open + 控 CPU**；判断内存余量看 `free -m` 的 available 或 `rssBytes`，不信 `kubectl top node`。第 9 层网络策略 homelab 已 enforce（被拒立即失败，止血 `just helm netpol-brake`），oracle 仍是全局 audit（只记录不拦截，见 ROADMAP #24）。
- **☠️ 密钥与公网 IP 红线**：
  - 不提交密钥（gitleaks 全量扫）与公网 IP（`check-public-ips.py`；文档写 `<ORACLE_PUBLIC_IP>`，第三方 anycast DNS 写 `public-ip-ok: <理由>`）。
  - **密钥绝不进命令行参数**：Tetragon 把进程 argv 送进 Loki。口令走 stdin / 文件 / heredoc，curl 用 `--variable` + `--expand-header`；判空只写 `${VAR:+set}`（`${VAR:-…}` 会展开密钥）。

## 3. 操作、验收与提交纪律

- **工具与约定**：`just` 为任务入口（根 `just <mod> <recipe>` 等价于切子目录执行）；Helm 配置全部写进 `values/*.yaml` 不用 `--set`；全舰队 SSH 用 `~/.ssh/vgio`；Terraform 走 `just tf`（state 在 R2）。
- **kubectl 一律显式带 `--context`**：homelab 为 `k3s-homelab`、oracle 为 `oracle-k3s`。查 ArgoCD 状态：`kubectl --context oracle-k3s -n argocd get applications`。节点地址与命名正典见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) 与 [docs/reference/terminology.md](docs/reference/terminology.md)。
- **凭据与权限边界**（[credentials.md](docs/reference/credentials.md)）：同名 context 权限因机器而异，Studio / M2 上是只读 agent 身份、无 Vault。遇到 `Forbidden` 或缺 token 是设计如此：改 Git 或请用户执行（如 `! just vault login`）。☠️ 严禁拿本机其他凭据绕过分配身份；break-glass 只能由人发起。
- **逐层验收**：`just check`（pre-push 同款；查文档/术语/清单/版本对/公网 IP/内嵌脚本/告警单测/`terraform fmt`/gitleaks）→ CI（另跑 shellcheck、全量渲染）→ ArgoCD 同步到新 revision → 线上实测。☠️ 带时效的改动（token / 租约 / 证书 / 刷新间隔）必须跨过第一个过期边界再验一次。
- **提交规范**：Conventional Commits，正文写为什么，不加 `Co-Authored-By`；未明确要求不 `git push`，不用 `--no-verify` 绕钩子。
