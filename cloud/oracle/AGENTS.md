# cloud/oracle/ — oracle-k3s 集群局部 Agent 上下文

> 适用于修改 `cloud/oracle/` 及部署到 `oracle-k3s` 的负载。全局红线见 [../../AGENTS.md](../../AGENTS.md)。

## 1. 集群定位与硬边界

- `oracle-k3s` 主节点 node0 是 ARM64（2 OCPU / 12GB，单向缩容不可逆），承载公网服务、**ArgoCD 控制面**、Loki/Tempo、ZITADEL。
  另有 **edge agent `vps-1`**（amd64、2 vCPU / 2GB、带污点，约束见 [k3s-agent.yaml](../vps-1/ansible/playbooks/k3s-agent.yaml) 文件头）：
  连 apps-pg 与有状态的负载**绝不能放过去**。☠️ 隔离靠**污点**（节点改不了自己的污点，标签却能改）：新增 DaemonSet **禁写无 key 的 `operator: Exists`**（容忍一切），控制面须显式容忍；新节点名先进 `rbac/admission-policies.yaml` 的 `node-registration-allowlist`，否则注册被拒。
- **架构要求**：任何新镜像必须确认支持 `linux/arm64` 并钉**多架构 index digest**；requests 按实测填，非核心挂 `priorityClassName: bulk`。
- **密钥路径**：Vault 放 `secret/oracle-k3s/<service>`；应用库凭据走 Vault 动态凭据（见 [../../vault/AGENTS.md](../../vault/AGENTS.md)）。
- **values 树**：全部 oracle Helm values 在 `cloud/oracle/values/`（CI H2 强制），manual-helm 例外为 Cilium（`just oracle deploy-cilium`）与 ESO（`just oracle install-eso`）；ArgoCD 本体由 `k8s/helm/justfile` 的 `deploy-argocd` 管理。

## 2. `manifests/` 分拆后的所有权纪律

完整映射见 [manifests/README.md](manifests/README.md)：

- **5 个工作负载目录为目录源 App**（`personal-services/`、`rss-system/`、`uptime-kuma/`、`zitadel/`，外加 kustomize 独立 App `monitoring/`、`calibre-metadata/`）：新增 yaml 放入目录即生效，**不要**再登记到根 `kustomization.yaml`。
- 只有仍归 `oracle-k3s` 根树的目录（`base/`、`databases/`、`homepage/`、`tetragon/`、`opencost/`、`argocd/`）才需登记进根 `kustomization.yaml`；`monitoring/` 必须保留 `kustomization.yaml`（`otel-collector` 靠 `configMapGenerator` 滚动）。
- ☠️ **全部 `namespace.yaml` 留在 `oracle-k3s` App**：5 个目录源 App 用 `directory.exclude: namespace.yaml` 排除。切勿把 `namespace.yaml` 移入业务 App（会触发级联 prune）。

## 3. 网络、IMDS 与节点验证

- ☠️ **IMDS 封禁只写 `169.254.169.254:80`**：同地址 `:53` 是 OCI VCN DNS，整址封掉会立刻打断 CoreDNS 转发。
- 第 9 层网络策略已 enforce（2026-12-20）：被拒看 `just helm netpol-verdicts`，止血 `just helm netpol-brake oracle-k3s`。
- `cloudflared` 必须保留 `--protocol http2`（该节点出向 UDP/QUIC 不通）。
- 升 Cilium 后同步跑 `just oracle deploy-gateway-api-crds` 与 `just oracle connect-clustermesh <homelab-ts>:32379 <oracle-ts>:32379`。
- 节点重启或变更后必跑 `just oracle verify-node`（含 apiserver 认证/审计/静态加密）。
