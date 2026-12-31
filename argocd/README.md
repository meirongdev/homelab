# ArgoCD — GitOps 控制面

整个 homelab + oracle-k3s 的部署都归 ArgoCD 管：charts + values + manifests 全部进 Git，
`git push` → ArgoCD 3 分钟轮询自动同步。**不要**手动 `kubectl apply` 覆盖已纳管资源（会被下次同步拉回）。

## 目录

```
argocd/
├── applications/   # 每个 Application 一个 YAML。root.yaml 是 App-of-Apps，
│                   #   watch 本目录（`recurse: false`，只认本层 *.yaml，
│                   #   子目录不生效），所以改任一 *.yaml + push 即生效。
│                   #   （kube-prometheus-stack / otel / external-dns / backup /
│                   #     personal-services / vault-eso / gateway / tetragon / …）
├── projects/       # AppProject，每集群一个（homelab.yaml / oracle-k3s.yaml），各只允许
│                   #   一条 destination；由 applications/projects.yaml 那个 App 托管，push 即生效。
│                   #   root / projects 两个元 App 挂内置 `default`（CI 规则 H2 强制）。
├── bootstrap/      # homelab 侧的 `argocd-manager` SA / RBAC（oracle 纳管 homelab 的活凭据，不进 GitOps）
└── install/        # 旧的安装期 patch，已由 k8s/helm/values/argocd.yaml 取代，没有东西引用它
```

## 快速上手

- 安装控制面: `cd k8s/helm && just deploy-argocd`（幂等；装 chart + bootstrap 两个 AppProject，**不含** Application 注册）
- 注册 Application: `just deploy-argocd-apps`（只在全新装的 ArgoCD 上跑一次；日常改 `applications/*.yaml` 后 push 即可）
- 登录: 只走 ZITADEL SSO，本地 `admin` 账号 2026-12-07 起关闭；SSO 坏了用 kubectl（见 `k8s/helm/values/argocd.yaml` 里 `admin.enabled` 的注释）
- 加服务: 走 skill `.agents/skills/add-service/SKILL.md`（SOP 见 [docs/runbooks/add-service.md](../docs/runbooks/add-service.md)，homelab 局部约束见 [k8s/AGENTS.md](../k8s/AGENTS.md)）

## ☠️ destination 语义（最容易踩的一条）

**2026-08-02 起控制面在 oracle-k3s**，所以 Application 里的
`destination.server: https://kubernetes.default.svc` 指的是 **oracle**；
homelab 负载必须显式写 `https://100.94.186.7:6443`。写错再跑
`just deploy-argocd-apps` 会把整套 homelab 负载装到 oracle 上。
两道网（2026-09-02 起）：AppProject 按集群拆分，`homelab` project 只允许 homelab 那条 destination，
写错时 ArgoCD 服务端直接拒绝；CI 的 H2 规则（`scripts/check-manifests.py`）再校验 `path` /
`project` 与 `destination` 同集群。取舍见 [decisions/argocd-project-per-cluster.md](../docs/decisions/argocd-project-per-cluster.md)。

## 详见

- 架构事实: [docs/reference/argocd-app-patterns.md](../docs/reference/argocd-app-patterns.md)
- 控制面迁移/重装 SOP: [docs/runbooks/argocd-control-plane-on-oracle.md](../docs/runbooks/argocd-control-plane-on-oracle.md)
- 主机: `argocd.meirong.dev`（**oracle-k3s 集群**，经 Tailscale 纳管 homelab）
