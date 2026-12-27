# 凭据地图 — 每把钥匙在哪、谁能拿、怎么拿

> Last updated: 2026-12-28
> Status: 生效事实
>
> 回答三件事：做某件事要哪把凭据、它的真相源在哪、**你这个执行端能不能拿**。凭据的值永远不进 git。
> 登录机制的细节在 [identity.md](identity.md)（Vault、kubectl、agent 身份），TF state 在
> [terraform-state.md](terraform-state.md)；本页只做索引和规矩，不重复那两处。

## 1. 执行端：同一个 context 名，权限因机器而异

| 执行端 | kubectl | Vault | provider token | 改集群的路 |
|---|---|---|---|---|
| **M5 上的人员会话**（含在 M5 上跑的 agent 会话） | OIDC context `k3s-homelab-oidc` / `oracle-k3s-oidc`；过渡期还有 admin 证书的 `k3s-homelab` / `oracle-k3s` | 用户自己 `just vault login` 拿的 8h token（`~/.vault-token`），过期就没了 | 都在这台的 gitignored 文件里（[§3.2](#32-基础设施-provider)） | `git push`、manual-helm、`just tf` |
| **Studio 登录用户**（agent 主机的全权限 profile） | 同名的 `k3s-homelab` / `oracle-k3s`，背后是只读服务用户 `svc-agent-studio`（M2 的 `svc-agent-m2` 随机器下线退役，ZITADEL 侧待清理） | 无 | 无 | 改 Git、开 PR |
| **Studio 受限用户 `multica`**（接 Telegram / 告警 webhook） | 只有 homelab：`svc-agent-triage` | 无 | 无 | 无 |
| **家人的 Air**（herdr `air`） | 无 | 无 | 无 | 无 |
| **CI**（GitHub Actions） | 无 | 无 | 只有 `GITHUB_TOKEN` | 无；terraform 只用 `init -backend=false` 做 validate |

- 只读身份（`k8s-viewer`）能看 pod、日志、CRD、RBAC，能经 `services/proxy` 查 homelab 的 Prometheus；
  **看不到 Secret，不能 exec、port-forward、写**。三档权限见 [identity.md](identity.md#kubernetes-apikubectl)。
- 在 Studio 等 agent 主机上撞到 `Forbidden`，说明你是只读身份。这是设计如此，不是故障。
- M5 上的 agent 会话继承人的权限（含过渡期的 admin 证书），§2 的规矩在这里同样适用；admin 证书退场见 [ROADMAP](../ROADMAP.md) #29。
- 上表是规定的权限边界。本机上找得到表外的凭据，不等于可以用，见 §2 第 2 条。

## 2. agent 的规矩（所有执行端）

1. **拿不到就停，交给人。**只读、没有 Vault token 都是设计如此。要改集群就改 Git；要 Vault，请用户在自己的终端跑
   `just vault login`（Claude Code 里是 `! just vault login`），别在后台替用户弹登录页（CLI 只等 2 分钟）。
   写 Vault KV、`terraform apply` 这类改线上状态的命令，同样请用户自己跑或明确授权。
2. **不找替代凭据。**本机上即便找得到别的凭据（其他 kubeconfig、token、密钥文件、集群里的 Secret 等），
   也不许拿来绕过分配给你的身份。只读身份的边界就靠这一条。
3. ☠️ **break-glass 只能由人发起**：`vault operator generate-root`、读 unseal key、节点上的 `sudo k3s kubectl`。
   agent 的 token 过期不算「OIDC 用不了」。M5 上的 `--as=sudo:admin` 是人的提权动作，agent 要用先问。
   流程见 [vault-break-glass](../runbooks/vault-break-glass.md)。
4. **密钥不落到看得见的地方**：不进命令行参数（节点上的 argv 会经 Tetragon 进 Loki，见
   [tetragon-runtime-detection.md](tetragon-runtime-detection.md)），不回显。读单个字段用
   `vault kv get -field=<键> <路径>` 赋给变量，别 `kubectl get secret … | base64 -d`；判断变量在不在只写
   `${VAR:+set}`（`${VAR:-…}` 在变量存在时会展开出密钥本身）。

## 3. 凭据清单

### 3.1 身份与登录

| 凭据 | 真相源 / 存放 | 怎么拿 | 谁能拿 |
|---|---|---|---|
| Vault 人员 token | Vault `oidc/`（ZITADEL 项目 `Vault`） | `just vault login`（默认 `admin`，可写 `operator`）；回调打不开用 `just vault login-token`；8h（[identity.md](identity.md#vault)） | 人 |
| Vault root | 没有常驻 token；unseal key 有三处副本 | [vault-break-glass](../runbooks/vault-break-glass.md) | 只有人 |
| kubectl（人，OIDC） | ZITADEL 项目 `Kubernetes` | `just ansible oidc-kubeconfig` + `just oracle oidc-kubeconfig`，提权 `--as=sudo:admin` | 人 |
| kubectl（admin 证书，过渡期） | 节点上的 `k3s.yaml` | `cd k8s/ansible && just fetch-kubeconfig`、`cd cloud/oracle && just fetch-kubeconfig` | 只在 M5；退场见 #29 |
| kubectl（agent 只读） | Vault `secret/homelab/k8s-agent/<名>` | 建：`./zitadel/scripts/configure-k8s-agent.sh`；下发：`cd macbook/ansible && just k8s-agent-access`（受限用户用 `just multica-studio`） | 由人下发到 agent 主机 |
| 节点 SSH | `~/.ssh/vgio`（人员的 key，全舰队共用） | 从旧机器拷（[dev-machine-bootstrap](../guides/dev-machine-bootstrap.md)） | 人 |
| GitHub | 人员的 `gh` 登录 | — | 人；给 agent 用的 GitHub App 还没建（#29） |
| Web UI（Grafana、ArgoCD、Miniflux、Vault UI） | ZITADEL SSO | 浏览器登录；ArgoCD 本地 `admin` 已关，break-glass 走 kubectl | 人 |

### 3.2 基础设施 provider

这几枚的值都在 **M5 本地的 gitignored 文件里，没有进 Vault**（ZITADEL 那份除外），新 clone 里没有；M5 丢了就去各家控制台重建；
Tailscale 那枚按 [12-04 方案](../plans/2026-12-04-dynamic-platform-credentials.md) 阶段 G 要进 Vault，还没做。
只有 M5 上的人员会话用得到，agent 主机上不该有。`.env` 一律 `chmod 600`。

| 凭据 | 用在 | 存放 | 丢了怎么重建 |
|---|---|---|---|
| Cloudflare API token（Zone 级，两个 root 共用一枚） | `cloudflare/terraform`、`cloud/oracle/cloudflare` | 两个目录的 `.env`（`CLOUDFLARE_API_TOKEN`）与 `terraform.tfvars` | 控制台建 token，权限见 [cloudflare/terraform/README.md](../../cloudflare/terraform/README.md#api-token-permissions)。要判断某项权限在不在，只能行为探测：拿写动词打一个不存在的资源，404 是有，403 是没有 |
| Tailscale OAuth client | `tailscale/terraform`（ACL、DNS、预授权 key） | `tailscale/terraform/.env` | 控制台 Settings → OAuth clients：只需 policy file、DNS 写权限（入网 key 已不由 Terraform 托管，auth keys 权限与 tag 不再需要） |
| Proxmox pve 的 `root@pam` 口令 | `proxmox/terraform` | `proxmox/terraform/terraform.tfvars` | 就是 pve 的 root 口令；改用 API token 的三步写在 `proxmox/terraform/provider.tf` 文件头（ROADMAP #16 ①） |
| Proxmox 106 的 API token | `proxmox/terraform-storage` | `proxmox/terraform-storage/terraform.tfvars` | 值查不回，只能新建，命令在同目录的 `terraform.tfvars.example` |
| OCI API 签名私钥 | `cloud/oracle/terraform` | `~/.oci/` 下的私钥 + tfvars 的 `fingerprint` | OCI 控制台 → Profile → API Keys 新增；改用会话 token 的打算见 12-04 方案阶段 G |
| Aiven API key（个人账号） | `aiven/terraform` | `aiven/terraform/.env` | Aiven 控制台的个人 token。☠️ 别用 `~/.config/aiven/`，那是公司账号（[aiven/README.md](../../aiven/README.md)） |
| ZITADEL 服务用户 PAT、SMTP、GitHub IdP | `zitadel/scripts/*.sh` | 真相源 Vault `secret/homelab/zitadel-terraform`，本地 `zitadel/.env` | 从 Vault 取回写进 `.env`；PAT 重建用 `zitadel/scripts/bootstrap-service-user.sh` |
| TF state（R2） | 全部 terraform root | Vault `secret/homelab/terraform-r2` | `just tf …` 自动现取；Vault 不在时见 [terraform-state.md](terraform-state.md#break-glassvault-不可用) |
| `vps-1` / DGX 出口代理凭据（`dgx-dl` / `mbpm5` 与 Reality 密钥对/UUID） | `cloud/vps-1/ansible`（`just egress-proxy`）与 DGX `/etc/sing-box/config.json` | `.private/vps-1-egress-proxy.yaml`（`0600`，gitignored） | 重新生成随机口令或 Reality 密钥对写回该文件，在仓库根重跑 `just vps-ansible egress-proxy "$(pwd)/.private/vps-1-egress-proxy.yaml"`，并同步更新两台 DGX 的 `/etc/sing-box/config.json`（[egress-proxy.md](egress-proxy.md)） |
| `oracle-k3s` 日本出口代理凭据（Reality 私钥/UUID/`short_id`） | `oracle-egress-proxy`（ESO 渲染）与 DGX `/etc/sing-box/config.json` | 服务端真相源 Vault `secret/oracle-k3s/egress-proxy`；客户端公开参数在 `.private/oracle-egress-proxy.yaml`（`0600`，gitignored） | 重新生成 Reality 密钥对经 stdin 写入 Vault；ESO 每小时才拉取一次，要立即生效就给 ExternalSecret 打 `force-sync` 注解（`kubectl --context oracle-k3s -n egress-proxy annotate externalsecret sing-box-config force-sync="$(date +%s)" --overwrite`），Reloader 随后重建 Pod；同步更新本地文件与两台 DGX 的 `/etc/sing-box/config.json`（[ADR](../decisions/oracle-egress-proxy-inbound-443.md)） |

### 3.3 集群里的机器凭据

由 ESO / Vault 物化，人不手抄，agent 不碰。

| 凭据 | 真相源 | 说明 |
|---|---|---|
| 应用密钥 | Vault KV `secret/homelab/<app>`、`secret/oracle-k3s/<service>` → ESO | 读单个字段用 `vault kv get -field=…`；写由人执行（`put` 整份覆盖，`patch` 保留别的键） |
| apps-pg 的库凭据 | Vault `database/` 动态签发 | [vault-dynamic-db-credentials](../decisions/vault-dynamic-db-credentials.md)；泄漏处置见 [db-credential-leak](../runbooks/db-credential-leak.md) |
| Cloudflare tunnel token | Vault `secret/homelab/cloudflare`、`secret/oracle-k3s/cloudflare` → ESO → cloudflared | 控制台建隧道时生成，cloudflared 唯一的凭据（[networking-ingress.md](networking-ingress.md#隧道的来历控制台建仓库只管周边)） |
| external-dns 的 Zone token | Vault `secret/homelab/external-dns` | 来历见 [external-dns ADR](../decisions/external-dns-adoption.md) |
| 夜备（restic 口令、SFTP key） | Vault `secret/homelab/restic` | [storage.md](storage.md) |
| Vault unseal key | 本机 `k8s/helm/values/vault-keys.json`（可能是空的）+ `vault` ns 的两个 Secret | 只用于解封与 break-glass |
| k3s 入网 token | 控制面节点上的 `/var/lib/rancher/k3s/server/node-token` | 改法见 12-04 方案阶段 E |

## 4. 查可观测数据要什么

- **Prometheus**（homelab）：只读身份就够：
  `kubectl --context k3s-homelab get --raw '/api/v1/namespaces/monitoring/services/kube-prometheus-stack-prometheus:9090/proxy/api/v1/query?query=up'`。
  `just helm netpol-audit` 也是这么查的。
- **Loki**（oracle）：人工查询用 port-forward（[observability-multicluster.md](observability-multicluster.md)），
  要 cluster-admin：`monitoring` 是平台 ns，operator 这一档不绑。只读 agent 不查 Loki，要日志请人查。
- **Vault 审计**：`kubectl --context k3s-homelab -n vault logs vault-0`，只读身份能看。
- **Grafana**：ZITADEL SSO，人用。

## 5. 换机、丢失与轮换

- 换机要带的文件见 [dev-machine-bootstrap.md](../guides/dev-machine-bootstrap.md) §5。
- 暂不轮换的凭据（Cloudflare token 等）及原因见 12-04 方案 §10。
- 泄漏处置：数据库凭据走 [db-credential-leak](../runbooks/db-credential-leak.md)；其余按「控制台吊销 → 新建 →
  更新本页列出的存放处」。
