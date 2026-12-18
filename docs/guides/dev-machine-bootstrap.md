# 新机器开发环境 bootstrap（配到能改 homelab repo）

> Last updated: 2026-12-18
> 面向「换了一台 Mac，要把本机环境配到能 clone、改、验证这个 repo」的流程。
> 排障/恢复类走 [runbooks/](../runbooks/README.md)；AI 助手上下文见仓库根 [AGENTS.md](../../AGENTS.md)（各子树另有局部 `AGENTS.md`，细节按域在 [reference/](../reference/README.md)）。

## 1. 前置：账号与密钥

- **SSH key**：所有节点（homelab/oracle/pve/106/DGX）共用 `~/.ssh/vgio`。没有就把
  现有机器的 `~/.ssh/vgio` + `~/.ssh/vgio.pub` 拷过来，权限 `600`/`644`。
- **GitHub**：`meirongdev` 账号、能 push `homelab` repo 的 key（⚠️ 这是**公开仓库**，所以下面的 gitleaks 必须装）。
- **Tailscale**：加入 tailnet（设备归属 `meirongdev@`），否则跨集群路由/裸机抓取不通。
- **Cloudflare / Tailscale / OCI / Proxmox / Aiven** 账号（按需，改对应 terraform 时才要；各自的凭据见
  [credentials.md](../reference/credentials.md)）。

## 2. 工具链

工具清单与分层边界见 [mac-fleet.md](../reference/mac-fleet.md#4-开发环境边界base--dev--ops)（Ansible 配方入口在 [macbook/ansible/README.md](../../macbook/ansible/README.md)）。手工只做 Ansible 自己跑起来之前的那几步：

```bash
xcode-select --install          # 没有 CLT 时 /usr/bin/python3 只是占位程序，Ansible 的模块跑不起来
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"   # 交互输入 admin 密码
brew install just ansible
```

clone（第 3 节第一条命令）之后，在 `macbook/ansible/inventory.yaml` 里照 `m5` 的写法登记这台机器
（`workstation` 组，`ansible_connection: local`，再加进 `base`/`dev`/`ops` 组），然后装其余全部：

```bash
cd macbook/ansible && just packages m5 && just mise m5 && just ai-clis m5   # m5 换成你登记的主机名
```

下面几条是本仓库为什么离不开它们：

- `just`：repo 的主任务运行器（全部 root 都用它，含 `cloud/oracle/terraform/`——那里 2026-09-06 前是 Makefile）。
- `uv`：`check-manifests.py` 用 `uv run --with pyyaml`。
- `gitleaks`：`just check`（即 pre-push 钩子）的密钥扫描。没装只会打一行警告然后跳过，
  而 CI 的 `secret-scan.yml` 在 push **之后**才跑——公开仓库里那时密钥已经泄露，只能轮换。
- `terraform`：各 root 都用它：`proxmox/terraform`、`proxmox/terraform-storage`
  （106 上的 worker VM，2026-08-15 新增）、`cloudflare/terraform`、`tailscale/terraform`、
  `vault/terraform`、`cloud/oracle/terraform`、`cloud/oracle/cloudflare`、
  `aiven/terraform`（Aiven free-tier PostgreSQL，2026-09-17 新增——唯一不在自己 VPC
  里的一个，见 `aiven/README.md`）。ZITADEL 不走 Terraform（见 `zitadel/README.md`）。清单会漂，以
  `find . -name '*.tf' -not -path '*/.terraform/*' -exec dirname {} \; | sort -u` 为准。
  全部经 `just` 调用（state 在 R2，见 §5）。`just check` 也用它查已跟踪文件的 `terraform fmt`，没装只提示跳过，CI 的 static-checks 仍会查。
- `kubectl`：context 名固定为 `k3s-homelab` 与 `oracle-k3s`。

☠️ **macOS 本地网络授权（TCC）会让 terraform/kubectl 连内网 100% `no route to host`**。
未获授权的**非 Apple 签名**二进制（terraform / kubectl / Homebrew python）访问 LAN 一律
`EHOSTUNREACH`，而 `ping`/`curl`/`ssh`/`nc` 是 Apple 自带故全通：这个差异极具迷惑性，
当年据此误判成「网络正常，是 provider 的锅」。Tailscale 与 loopback 不受限，所以平时无感。
**根治**：系统设置 → 隐私与安全性 → 本地网络，给终端（及 IDE）授权。
不依赖授权的绕法（SSH 隧道 / Tailscale 寻址）已固化进 `proxmox/terraform-storage`。
→ [复盘](../records/2026-08-13-macos-local-network-tcc.md)

## 3. Clone 与接入 kubeconfig

```bash
git clone git@github.com:meirongdev/homelab.git && cd homelab

# homelab（在家庭 LAN 内）：走 pve 跳板
cd k8s/ansible && just fetch-kubeconfig
# 远程（不在 LAN）：改连 Tailscale IP
#   just setup-k8s-remote 只是装集群；fetch 用: ansible-playbook playbooks/fetch-kubeconfig.yaml -e ansible_host=100.94.186.7 -e "ansible_ssh_common_args="

# oracle-k3s：走公网
cd cloud/oracle && just fetch-kubeconfig

# 验证
kubectl --context k3s-homelab get nodes
kubectl --context oracle-k3s get nodes

# 人员 OIDC context（复用上面两个 cluster 条目；kubelogin 来自 macbook/ansible 的 ops 层）
cd "$(git rev-parse --show-toplevel)"
just ansible oidc-kubeconfig && just oracle oidc-kubeconfig
kubectl --context k3s-homelab-oidc auth whoami   # 首次开浏览器登录 ZITADEL，两个集群共用这次登录
```

登录方式、三档权限与 `--as=sudo:admin` 见 [identity.md](../reference/identity.md#kubernetes-apikubectl)。

⚠️ 两个集群的 kubeconfig 都要能拿。缺一个不影响改 repo，但 `just argocd-status` /
`just clustermesh-status` 这类跨集群命令会报错。

## 4. 本地验证（提交前跑 CI 同款检查）

```bash
# 全部本地检查（与 CI 同一批脚本），在仓库根跑
just check

# 单跑某一条 / 看哪几条只能靠人
python3 scripts/check-docs.py --list

# 渲染检查：把 ArgoCD 真正会 apply 的对象渲染出来过 schema。
# 单独一条是因为它要联网拉 16 个 chart、约 2 分钟。需要 kubectl / helm / kubeconform。
just check-render
```

**装上 pre-push 钩子**（clone 后一次性，让 `just check` 在 push 前自动跑）：

```bash
git config core.hooksPath .githooks
```

☠️ 它是 **pre-push 不是 pre-commit**，这不是随手选的：`check-docs.py` 的 STAMP 那条按
「该文件最后一次**内容提交**的日期」判定，而未提交的改动没有提交日期 —— 在工作区里改完
就跑，STAMP 永远不报，一 push 就红（真红过两次）。放 pre-push 时改动已经有 commit 日期，
本地与 CI 的判据才一致。单次跳过用 `git push --no-verify`。

## 5. 需要从旧机器带过来的东西（gitignored，新 clone 没有）

每把凭据的真相源、丢了怎么重建，见 [credentials.md](../reference/credentials.md#32-基础设施-provider)。
要带的文件如下，`.env` 一律 `chmod 600`：

- `cloudflare/terraform/.env` 与 `cloud/oracle/cloudflare/.env`：同一枚 Cloudflare token（justfile `dotenv-load` 注入）。
- `tailscale/terraform/.env`：Tailscale OAuth client。
- OCI API 私钥：`~/.oci/` 下，路径与指纹写在 `cloud/oracle/terraform/terraform.tfvars`。
- `zitadel/.env` 不用拷：从 Vault `secret/homelab/zitadel-terraform` 重建。
- `aiven/terraform/.env`：Aiven **个人账号** API key（同样 `dotenv-load` 注入，
  `just aiven plan` 从根跑也会读到 —— `mod` 会切到该目录再找 `.env`）。☠️ 换机时
  **别顺手拷 `~/.config/aiven/`**：那是**公司**账号的 CLI 凭据，与本仓库无关，
  混用的后果是在公司账号上建资源。→ `aiven/README.md`
- **terraform state 不用拷**：2026-11-09 起全部 root 的 state 在 R2，新机器只要
  `vault` CLI 能读 `secret/homelab/terraform-r2`（`~/.vault-token`），再在每个 root
  跑一次 `just init` 即可。验收：`cd aiven/terraform && just plan` 不报 "1 to add"
  （报了就是没接上远端 state，此时 apply 会去建**第二个**服务）。
  → [terraform-state.md](../reference/terraform-state.md)
  旧机器上的 `terraform.tfstate.pre-r2*.backup` 与 `.tfstate-snapshots/` 是本地历史副本，
  含明文密钥，不必带走。
- 各 terraform root 的 `terraform.tfvars`（含明文密钥，勿提交）：对着
  `terraform.tfvars.example` 重建或直接拷。两份 Proxmox 的 tfvars 里分别是 pve 的 root 口令和 106 的 API token。

## 6. 可选：Vault 操作

需要动 Vault（写 secret、改配置）时，用 ZITADEL 登录：`just vault login operator`
（改认证方式 / policy 要 `role=admin`，见 [identity.md](../reference/identity.md)），token 8h 过期。
解封只在 homelab 上做（`cd k8s/helm && just vault-unseal`）。日常 GitOps 不需要。

## 7. 就绪自查

```bash
cd k8s/helm && just status          # monitoring ns 状态
cd k8s/helm && just argocd-status   # 全部 App 的 Sync/Health（条数对 argocd/applications/ 的文件数）
cd cloud/oracle && just clustermesh-status   # 双集群 connected
```

都绿就说明这台机器能正常改、验、推这个 repo 了。
