# Homelab Setup

This project manages a home laboratory environment: infrastructure provisioning on Proxmox, Kubernetes cluster setup using K3s, application deployment via Helm, GitOps with ArgoCD, and secrets management with HashiCorp Vault + External Secrets Operator.

Network note: both clusters now use Cilium for the local data plane and Gateway API ingress, while inter-cluster connectivity still rides on Tailscale. After rebuilding either cluster, re-run `just connect-clustermesh <homelab-ts-ip>:32379 <oracle-ts-ip>:32379` from `k8s/helm/` or `cloud/oracle/` so ClusterMesh refreshes the remote config and CA bundle over the Tailscale NodePort path.

## Documentation Index

- **[Docs Portal](docs/README.md)**: start here — 分层说明、全部入口与**分阶段学习路径**。
- **[Tech Stack](docs/reference/tech-stack.md)**: 技术栈全景 —— 用了哪些技术、各自解决什么问题、为什么是它、配置与版本钉在哪。不熟悉这套栈就从这里开始。
- **[Project Conventions & AI Guide](AGENTS.md)**: 全局 AI 上下文入口（硬约束、路由表与验收纪律）；高频子树另有局部 `AGENTS.md`，组件细节在 [docs/reference/](docs/reference/README.md)。
- **[New machine bootstrap](docs/guides/dev-machine-bootstrap.md)**: 换机器后把本机配到能 clone/改/验这个 repo。
- **[Project Roadmap](docs/ROADMAP.md)**: 还剩什么没做 · 明确不做 · 待重评。
- **[Changelog](docs/CHANGELOG.md)**: 做过什么。

每个顶层目录都有自己的 README，说明它管什么、怎么跑：

| 目录 | 管什么 |
|---|---|
| [proxmox/](proxmox/README.md) | Proxmox VM 预配与宿主机准备 |
| [k8s/](k8s/README.md) | K3s 集群安装与节点配置（应用部署见 [k8s/helm/](k8s/helm/README.md)） |
| [cloud/](cloud/README.md) | 云厂商基础设施（[Oracle Cloud](cloud/oracle/README.md) 的 oracle-k3s，外加一台公网 VPS [vps-1](cloud/vps-1/README.md)） |
| [argocd/](argocd/README.md) | GitOps 控制面：Application / AppProject（**控制面在 oracle-k3s**） |
| [cloudflare/](cloudflare/README.md) | 对外接入：DNS + Tunnel + WAF |
| [tailscale/](tailscale/README.md) | 跨集群网络：ACL + DNS |
| [zitadel/](zitadel/README.md) | 身份 / SSO（`auth.meirong.dev`） |
| [vault/](vault/terraform/README.md) | Vault 认证方式、policy、audit 与动态数据库引擎 Terraform |
| [backup/](backup/README.md) | restic 夜备（双集群 → 106） |
| [macbook/](macbook/README.md) | Mac 舰队（M3 / Studio / M5 / Air）的 Ansible 配置 |
| [images/](images/README.md) | 自建容器镜像（Dockerfile 源） |
| [security/](docs/reference/security.md) | 双集群 Tetragon 策略与五台宿主安全监控共用配置（`security/tetragon/`、`security/host/`） |
| [scripts/](scripts/README.md) | CI 与本地检查器（`just check` / `just check-render`）+ 节点巡检与运维脚本 |

## 本地检查

```bash
just              # 看全部配方（根 justfile 用 mod 引入全部子 justfile）
just check        # 跑 CI 同款的全部本地检查
just check-render # 渲染全部 ArgoCD App 并过 schema（要联网，约 2 分钟）
git config core.hooksPath .githooks   # 一次性：让 just check 在 push 前自动跑
```

## Quick Start Summary

1. **Infrastructure**: `cd proxmox/terraform && just init && just plan && just apply`
   （terraform 的 state 在 R2，凭据平时从 Vault 取；从零搭建时 Vault 还不存在，先按
   [break-glass](docs/reference/terraform-state.md) export 三个 R2 变量）
2. **Kubernetes**: `cd k8s/ansible && just setup-tailscale && just setup-k8s && just fetch-kubeconfig`，然后装 CNI：
   `cd k8s/helm && just deploy-cilium && just deploy-gateway-api-crds`（没有 CNI 节点一直 `NotReady`）
3. **Secrets**: `cd k8s/helm && just deploy-vault && just vault-init && just vault-unseal && just deploy-eso`
   （⚠️ `vault-0` 要挂 `vault-auto-unseal` Secret，首次搭建时它不存在、pod 起不来，得先建一个占位的，初始化后再跑
   `just vault-backup-keys && just vault-setup-auto-unseal`；这段顺序没实测过）
4. **GitOps**: `cd k8s/helm && just deploy-argocd`（装控制面到 **oracle-k3s**）然后
   `just deploy-argocd-apps`（注册 Application，**是单独一步**）— 之后 ArgoCD 自动部署
   Git 里全部纳管应用，包括 LGTM/otel/external-dns（改 `k8s/helm/values/`、`cloud/oracle/values/` 或
   `argocd/applications/` + `git push` 生效）
5. **External Access**: `cd cloudflare/terraform && just init && just plan && just apply`

重建已有的 homelab（带数据恢复）别照这几步，看 [homelab-rebuild.md](docs/runbooks/homelab-rebuild.md)。

---
For AI assistant context this project uses a **tiered `AGENTS.md` layout** + unified **`.agents/skills/`** (details in [agent-tooling.md](docs/reference/agent-tooling.md)):

| File | Symlinked from | Role |
|---|---|---|
| `AGENTS.md` | `CLAUDE.md`, `.gemini.md`, `.github/copilot-instructions.md` | 全局常驻入口：跨全仓硬约束、路由表与验收纪律（R8 预算强制，刻意不写死具体数值） |
| `{k8s,cloud/oracle,vault,macbook,docs}/AGENTS.md` | — | 按目录作用域加载的局部上下文（各有独立 R8 字节预算） |
| `.agents/skills/<name>/SKILL.md` | `.claude/skills/<name>` | 跨 agent 技能入口薄壳（流程真相源一律在 `docs/`） |

