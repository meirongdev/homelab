# ArgoCD 控制面运行在 oracle-k3s

> Last updated: 2026-12-31
> Status: 生效事实 + SOP
> **触发条件**：重装/升级 ArgoCD、集群凭据过期、要把控制面搬去另一个集群、或 `argocd.meirong.dev` 要跟着换集群。
> **成功判定**：`just argocd-status`（在 `k8s/helm/`）列出的 App **全部** Synced/Healthy，
> 且数量与 `ls argocd/applications/*.yaml | wc -l` 一致，`argocd.meirong.dev` 可登录。
> **回滚**：升级出问题就把 `argocd_chart_version` 改回旧值再跑 `just deploy-argocd`；搬控制面见「回滚到 homelab 控制面」。

## 现状（一句话）

**ArgoCD 装在 oracle-k3s，经 Tailscale 纳管 homelab。** homelab 上没有 ArgoCD（`argocd` namespace 与 CRD 都已删除）。

| 项 | 值 |
|---|---|
| 控制面所在 | `oracle-k3s` / ns `argocd`，chart `argo/argo-cd`，版本钉在 `k8s/helm/justfile` 的 `argocd_chart_version`（manual-helm，不自管） |
| 部署命令 | `cd k8s/helm && just deploy-argocd`（`argocd_ctx := "oracle-k3s"`） |
| values | `values/argocd.yaml` + `values/argocd-oracle.yaml`（后者是 oracle 增量：`crds.install/keep`、`global.priorityClassName: critical`） |
| 被纳管的外部集群 | homelab `https://100.94.186.7:6443`（Tailscale） |
| 集群凭据 | ESO 经 `VaultDynamicSecret` 每 8h 领一枚 Vault 现签的 24h token（`kubernetes-homelab/creds/argocd-manager`），CA 取 KV `secret/homelab/argocd-homelab-cluster`，见 `cloud/oracle/manifests/argocd/homelab-cluster-external-secret.yaml` |
| 入口 | `argocd.meirong.dev` → oracle 隧道 → `oracle-gateway` → `argocd-server:80` |

### ☠️ 最容易踩的一条

`destination.server: https://kubernetes.default.svc` 的意思是**「ArgoCD 自己所在的集群」**，
不是「homelab」。控制面搬家之后同一个字符串的所指跟着变。所以：

- homelab 的负载**必须**写 `https://100.94.186.7:6443`
- oracle 自己的负载写 `https://kubernetes.default.svc`
- `root` 与 `projects` 跟着控制面走，保持 in-cluster

再搬控制面时，destination 还没重写就对新控制面 `kubectl apply -f argocd/applications/`，
会把另一个集群的整套负载**部署到新控制面所在的集群上**。
`just deploy-argocd` 因此**不含** Application 注册，那一步单独放在 `just deploy-argocd-apps`。

---

## 日常操作

```bash
cd k8s/helm
just argocd-status        # 全部 App 的 Sync/Health（条数对 argocd/applications/ 的文件数）
just argocd-sync          # 触发全量 refresh
just deploy-argocd        # 重装/升级 chart（幂等）
```

登录只走 ZITADEL SSO：本地 `admin` 账号 2026-12-07 起关闭（`k8s/helm/values/argocd.yaml` 的 `admin.enabled`），
SSO 坏了时 break-glass 用 kubectl，临时开回本地 admin 的命令写在那条注释里。

改配置仍然是 `git push` → 3 分钟轮询。`root` App 自管 Application 对象，
新增 App 只需往 `argocd/applications/` 放文件。

### bootstrap 依赖（不进 GitOps，重建时要手工应用）

homelab 侧的 `kube-system/argocd-manager` SA + ClusterRoleBinding(cluster-admin)，以及让 Vault 能给这个 SA
签 token 的 Role/RoleBinding，都在 `argocd/bootstrap/homelab-argocd-manager.yaml`。刻意不进 GitOps：
否则 ArgoCD 要靠自己创建它纳管 homelab 所需的凭据，成环。

token 自 2026-12-04 起不再存进 Vault KV：Vault 的 Kubernetes secrets 引擎（`kubernetes-homelab/`）现签 24h 的绑定 token，
oracle 的 ESO 每 8h 经 `VaultDynamicSecret` 领一枚（[方案](../plans/2026-12-04-dynamic-platform-credentials.md) 阶段 C）。
KV `secret/homelab/argocd-homelab-cluster` 只剩 `caData`（homelab 集群 CA，不是密钥）。重建：

```bash
# 1. homelab 侧身份与 Vault 的签发权限
kubectl --context k3s-homelab apply -f argocd/bootstrap/homelab-argocd-manager.yaml

# 2. 引擎与 oracle 侧的登录 role 在 vault/terraform/kubernetes-secrets.tf，Vault 重建后照常 plan / apply
just vault plan && just vault apply

# 3. 集群 CA 重建过才需要：写回 caData
export VAULT_ADDR=https://vault.meirong.dev
just vault login operator
kubectl --context k3s-homelab get configmap -n kube-system kube-root-ca.crt -o jsonpath='{.data.ca\.crt}' | base64 \
  | tr -d '\n' | jq -Rs '{caData: .}' | vault kv put secret/homelab/argocd-homelab-cluster -

# 4. 让 ESO 立刻领新 token（否则最多等 8h）
kubectl --context oracle-k3s -n argocd annotate externalsecret homelab-cluster force-sync="$(date +%s)" --overwrite
```

**token 泄漏**：`vault lease revoke` 吊销不了已签出的 token。删掉 SA 再重建，已签出的全部作废（绑定 token 校验
SA 的 UID），然后照上面第 1、4 步。命令也写在 bootstrap 文件头。

homelab k3s 的 apiserver 证书 SAN **已含** `100.94.186.7`（实测确认），故 `caData` 可正常校验，
不需要 `insecure`。若日后重建节点导致 SAN 丢失，症状是 ArgoCD 报 x509 而非超时。

---

## 域名切换（`argocd.meirong.dev` 在两个集群之间搬）

⚠️ **只加 HTTPRoute 不会把域名切过来，而且会制造重复 CNAME。**

两个集群各跑一个 external-dns，都是 `--policy=upsert-only`（永不删记录），
owner TXT 分别是 `homelab-externaldns` / `oracle-externaldns`。一旦目标集群出现同名
HTTPRoute，它的 external-dns 因为「看不到自己拥有的同名记录」会把它当作需要**新建**，
去 Cloudflare 建一条重复 CNAME。

⚠️ owner TXT 不与域名同名，而是带记录类型前缀：`argocd.meirong.dev` 的是 **`cname-argocd.meirong.dev`**。
查 `argocd.meirong.dev` 的 TXT 永远是空的，不能当作「删干净了」。

正确顺序：

```bash
# 1. 先摘掉源集群的路由文件（oracle：cloud/oracle/manifests/argocd/route-argocd.yaml 及 kustomization.yaml 里那一行；
#    homelab：k8s/helm/manifests/gateway/），提交并推送，等对应 App 同步完，确认 HTTPRoute 已消失
kubectl --context <源集群> get httproute -A | grep argocd

# 2. 手工删 Cloudflare 上的两条记录（upsert-only 不会自己删）：argocd.meirong.dev 的 CNAME、cname-argocd.meirong.dev 的 TXT
dig +short TXT cname-argocd.meirong.dev @1.1.1.1   # 应为空

# 3. 再把路由加进目标集群的清单，提交并推送

# 4. 验证（1-2 分钟后）
dig +short TXT cname-argocd.meirong.dev @1.1.1.1   # owner 应变成目标集群的 txtOwnerId
curl -sI https://argocd.meirong.dev | head -1
```

ZITADEL 侧**不需要改**：回调地址仍是 `https://argocd.meirong.dev/auth/callback`，
域名没变，只是背后换了集群。

---

## 回滚到 homelab 控制面

2026-08-02 迁移的旧控制面已经删除，没有可以直接切回去的东西；真要搬回 homelab 等于重装一次：

1. 停掉 oracle 的 controller，避免两边同时调谐：
   `kubectl --context oracle-k3s -n argocd scale sts argocd-application-controller --replicas=0`。
2. 重写 `argocd/applications/` 的 destination：两类 server 对调（homelab 变成 in-cluster，oracle 变成外部集群），两个 AppProject 的
   destination 白名单同改。☠️ 这一步没做完不能注册 Application（原因见「最容易踩的一条」）。
3. 反过来准备集群凭据：oracle 侧建 `argocd-manager`，Vault 加对应的 Kubernetes secrets 引擎；现有这套只覆盖 homelab。
4. 改 `argocd_ctx`，跑 `just deploy-argocd`，核对 destination 后再跑 `just deploy-argocd-apps`。
5. 按「域名切换」把 `argocd.meirong.dev` 切过去，最后按下一节退役 oracle 上的旧控制面。

oracle 只是暂时不可用时不要走这条路：已部署的负载不依赖 ArgoCD 运行，只是停止同步；oracle 重建见 [oracle-k3s-rebuild.md](oracle-k3s-rebuild.md)。

---

## ☠️ 退役一个旧控制面的地雷：Application 的 finalizer

**直接 `kubectl delete ns argocd` 或 `helm uninstall` 会删掉它纳管的一切。**

Application 带 `finalizers: [resources-finalizer.argocd.argoproj.io]`，语义就是**级联删除该 App 管理的全部资源**，
包括 Vault、Prometheus 和各应用。先把旧控制面的 controller 缩到 0 也不够：对象会卡在删除中，controller 一恢复就继续级联。

正确做法是**先摘 finalizer 再删**（`<旧>` 是旧控制面所在的 context，☠️ 看清楚再敲，别对着正在用的控制面跑）：

```bash
# 1. 摘掉所有 Application 的 finalizer（此后删除不再级联；幂等）
kubectl --context <旧> get application -n argocd -o name \
  | xargs -I{} kubectl --context <旧> patch {} -n argocd \
      --type=merge -p '{"metadata":{"finalizers":null}}'

# 2. 确认已摘干净（应无输出）
kubectl --context <旧> get application -n argocd \
  -o jsonpath='{range .items[*]}{.metadata.name}{" "}{.metadata.finalizers}{"\n"}{end}' | grep -v ' $'

# 3. 删 Application 与 AppProject（此时只删对象本身；AppProject 同样带 finalizer）
kubectl --context <旧> delete application -n argocd --all
kubectl --context <旧> delete appproject -n argocd --all

# 4. 卸载 chart 并删 ns（CRD 有 crds.keep，要单独删）
helm uninstall argocd -n argocd --kube-context <旧>
kubectl --context <旧> delete ns argocd
```

**做完第 1 步之前不要执行任何删除。**

---

## 相关

- 应用（而非控制面）的搬家：[stateful-service-cross-cluster-migration.md](stateful-service-cross-cluster-migration.md)
- Application 写法约定：[../reference/argocd-app-patterns.md](../reference/argocd-app-patterns.md)
