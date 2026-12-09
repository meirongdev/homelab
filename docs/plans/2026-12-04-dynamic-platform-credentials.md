# 平台凭据动态化：夜备 SSH key 与 Vault token、ArgoCD 纳管 token 及其余长期凭据

> 日期: 2026-12-04
> 状态: 🚧 阶段 A–C 已于 2026-12-04 切换，待跨过期边界复验（见下表）；F 已转入 [K3s 身份与权限](2026-12-07-k8s-identity-and-access.md)（人员 OIDC 12-08 上线）；D、E、G 未开始，G 里 multica-agent 那一行已由该方案做完（ROADMAP #26）
> 结论: apps-pg 之外，还有几把高权限、永不过期的平台凭据。按「先收权限，再缩寿命」的顺序处理：
> ① 夜备的 SSH key 实际上能登 106 的 root shell，先改成非 root、只许 sftp、chroot 的专用用户；
> ② 夜备拍 Vault 快照用的 periodic token 改为每次用 SA 登录；
> ③ oracle 上 ArgoCD 持有的 homelab cluster-admin token，改由 Vault Kubernetes secrets 引擎每 24h 签发；
> ④ 再把夜备 SSH 换成 Vault 签的短期证书。人员 kubectl、k3s 入网 token 等其余项按前提排在后面。
> 关联: [动态数据库凭据](../decisions/vault-dynamic-db-credentials.md) ·
> [Vault 人员访问](../decisions/vault-human-access-oidc.md) ·
> [Vault 去 root 的 plan](2026-12-02-vault-oidc-and-dynamic-db-creds.md)（ROADMAP #23）

## 1. 现状（2026-12-04 实测）

| 凭据 | 存放 / 物化到 | 权限 | 寿命 | 问题 |
|---|---|---|---|---|
| 夜备 SSH 私钥（`secret/homelab/restic` → `ssh_private_key_b64`） | **两个集群**的 `backup` ns | 106 的 **root shell**：`/root/.ssh/authorized_keys` 里 `restic-backup@homelab` 那行没有任何选项，sshd 是 `prohibit-password` | 永久 | oracle 被拿下 = 106 root：`zfs destroy` 掉 restic 数据集连同 sanoid 快照，控制 worker VM，读全部 `/storage` |
| 夜备 Vault token（同一路径的 `vault_token`） | homelab `backup` ns | `sys/storage/raft/snapshot` 读 | period 720h，每晚 renew-self，等于永不过期 | orphan token，#23 吊销 root 不会连带吊销它；之后它是全库唯一的长期机器 token |
| ArgoCD 纳管 homelab 的 `bearerToken`（`secret/homelab/argocd-homelab-cluster`） | oracle `argocd` ns | homelab **cluster-admin** | 旧式 SA token Secret，不过期 | 见下面的攻击链 |
| 人员 kubeconfig（两个 context） | 本机 | `system:masters` 客户端证书 | k3s 自动续期 | 吊销不了，只能轮换 CA（12-08 起人员另有 OIDC context，见阶段 F） |
| k3s worker 入网 token | 控制面 `/var/lib/rancher/k3s/server/node-token` | 能以 **server** 身份加入集群 | 永久 | `just join-worker` 把它拼进 shell 任务，进了 worker 上 `/bin/sh -c` 的 argv（Tetragon → Loki）；安装脚本还把它写进 worker 的 `k3s-agent.service.env` |
| trends 的 GitHub PAT、OCI Terraform 的 API 私钥、multica-agent 只读 SA token、Proxmox `root@pam` 口令、apps-pg 超管口令 | 各处 | 中低 | 长期 | 见阶段 G |

**攻击链**（阶段 C 优先的原因）：oracle 被拿下 → 用 `argocd-manager` token 拿到 homelab cluster-admin →
读 `vault/vault-auto-unseal`（auto-unseal 只用一把 key 就能解封，说明门限是 1）→ `vault operator generate-root`
→ Vault 全部密钥。token 不过期，所以这条链在 oracle 失陷之后一直有效。

**范围外但同源**：unseal key 和 Vault 在同一个集群的 K8s Secret 里，这让 #23「吊销 root」的收益打了折扣：
任何 homelab cluster-admin 都能重新生成 root。unseal 方式本身不在本 plan 里改。

## 2. 阶段总览

| 阶段 | 内容 | 依赖 | 状态 |
|---|---|---|---|
| A | 106 上的夜备改用非 root、只许 sftp、chroot 的 `restic` 用户 | — | 已切换，root 那行 key 已删；⏳ 12-05 三条夜备、01-01 恢复演练 |
| B | 夜备的 Vault 快照 token 改为每次用 SA 登录（15 分钟） | — | 已切换，旧 periodic token 已吊销，KV 的 `vault_token` 已删；⏳ 12-05 夜备 |
| C | ArgoCD 纳管 homelab 的 token 改由 Vault Kubernetes secrets 引擎签发（24h） | — | 已切换，旧 token Secret 已删（实测 401）；⏳ 12-05 05:40Z 后复验 |
| D | 夜备 SSH 改用 Vault SSH CA 签的短期证书 | A、B | 📐 |
| E | k3s worker 入网改用短期引导 token，token 不进 argv | 下次重装 worker | 📐 |
| F | 人员 kubectl 改走 ZITADEL OIDC | 先立 ADR | 已转入 [K3s 身份与权限](2026-12-07-k8s-identity-and-access.md)：两集群 apiserver 12-08 接 OIDC，剩 M5 去掉 admin 证书 |
| G | 零散项（GitHub App、OCI 会话 token 等） | 各自 | 📐 |

## 3. 阶段 A：106 上的夜备改用非 root、只许 sftp 的专用用户

它不算动态化，但决定了泄漏的后果，所以排第一。换成非 root 用户后，即便 key 泄漏、仓库被删，
也能从 sanoid 快照找回（`mrstorage` 递归快照，hourly 24 / daily 14 / weekly 4 / monthly 3，
`restic` 用户没有 `zfs` 权限，删不掉快照）。

### 设计

- 用户 `restic`：系统用户，shell `/usr/sbin/nologin`，不建 home。公钥放 `/etc/ssh/authorized_keys/restic`
  （root 所有，带 `restrict`），用户自己改不了。
- **chroot 为什么要绕一道 bind mount**：sshd 要求 `ChrootDirectory` 路径的每一级都归 root、且组和其他用户不可写。
  `/storage` 是 `nobody:nogroup 777`（NFS 共享根），不满足，所以不能直接 chroot 到 `/storage/restic`。
  做法是建 `/srv/restic`（root 0755）作 chroot，再用 systemd mount 单元把 `/storage/restic` bind 到
  `/srv/restic/repo`（`Requires=` / `After=zfs-mount.service`）。仓库地址变成 `sftp:restic@<106>:/repo`。
  - 不 chroot 不行：`/storage` 下 family-photos、obsidian、vzdump 等目录对其他用户可读，key 泄漏就等于这些全部可读。
  - ZFS 没挂上时，bind 过去的是根盘上的空目录，restic 打不开 `config` 会直接报错，不会悄悄把备份写到根盘。
- sshd drop-in `/etc/ssh/sshd_config.d/10-restic-sftp.conf`：`Match User restic` 里设 `ChrootDirectory`、
  `ForceCommand internal-sftp`、`AuthorizedKeysFile`，并关掉 TTY 与全部转发。
- 仓库属主：`chown -R restic:restic /storage/restic`（数据集根目录也改，它在 chroot 里只是 `/repo`）。
- IaC：`proxmox/ansible/playbooks/restic-sftp-user.yaml`，配方 `cd proxmox/ansible && just restic-sftp-user`。<!-- just-ok: 阶段 A 新增 -->

### 步骤

1. 跑 playbook。root 那行 key 先留着，新旧两条路并存。
2. 在集群里起一个一次性 pod，用现有私钥以 `restic` 登录：`sftp` 拿不到 shell、`restic snapshots` 成功
   （它会建锁、删锁，等于验证了写权限）。
3. 改四份脚本的 ssh `User` 与 `RESTIC_REPOSITORY`：homelab 夜备、worker 夜备、恢复演练、oracle 夜备。push，等 ArgoCD 同步。
4. 手动触发一次 homelab 夜备 Job 跑完全程（顺带验收阶段 B）。
5. 从 `/root/.ssh/authorized_keys` 删掉 `restic-backup@homelab`，由 playbook 做，保持幂等。
6. 当晚三条夜备成功；下一次恢复演练（每月 1 日）成功。

### 验收与回滚

- `sshd -T -C user=restic,…` 显示 chroot 与 `forcecommand internal-sftp`；`-C user=root` 不受影响；
  `ssh restic@106` 拿不到 shell；`BackupJobFailed` / `BackupNotRunning` 不响。
- 回滚：四份脚本改回 `root@…:/storage/restic`，把 key 加回 root 的 `authorized_keys`。仓库属主不用改回，root 照样能读写。

## 4. 阶段 B：夜备的 Vault 快照 token 改为每次登录

- homelab `backup` ns 新建 SA `restic-backup`（`automountServiceAccountToken: false`），只在 homelab overlay 的
  CronJob 上用，挂一个 projected token（audience `vault`，600s）。
- Vault：`kubernetes/` 挂载加 role `backup-snapshot`，绑定这个 SA、audience `vault`，policy 仍是 `backup`，
  `token_ttl` = `token_max_ttl` = 900s。快照是脚本第 1 步，15 分钟足够。
- 脚本：登录 → 拍快照 → `revoke-self`。登录请求体写进文件，再用 `curl --data @文件` 发出，JWT 不进 argv；
  `printf` 是 shell 内建命令，不产生进程。
- 没有租约，不受「登录 token TTL ≥ 凭据 TTL」的约束（[事故](../records/2026-12-02-vault-dynamic-creds-revoked-by-token-ttl.md)）。
- 切换后清理：`restic-backup` ExternalSecret 去掉 `VAULT_TOKEN`；KV 删 `vault_token`；按 accessor 吊销旧的 periodic token；
  `policies/backup.hcl` 去掉 `renew-self`。
- 验收：手动触发的 Job 拿到非空的 `vault.snap`；旧 token `lookup` 报错；audit 里快照请求的 `display_name`
  是 `kubernetes-backup-restic-backup`。

## 5. 阶段 C：ArgoCD 纳管 homelab 的 token 改由 Vault 签发

### 设计

- Vault 开 Kubernetes secrets 引擎，挂在 `kubernetes-homelab/`。Vault 本身跑在 homelab，用自己 pod 的 SA 调 TokenRequest。
- **模式选「给现成 SA 签 token」**（role 的 `service_account_name = argocd-manager`），
  不选「每个租约新建 SA 并绑定 cluster-admin」：
  - 后者要给 Vault 建 SA、建 ClusterRoleBinding、bind cluster-admin 的权限。Vault 一旦被拿下，就能造任意多个 cluster-admin 身份。
  - 前者 Vault 只需要对这一个 SA 的 `serviceaccounts/token` 有 `create`。
  - 代价：`vault lease revoke` 吊销不了已经签出的 token。紧急处置改为**删掉 SA 再重建**：绑定型 token 校验 SA 的 UID，
    重建后已签出的 token 全部作废，ESO 下次刷新会拿到新的。
- **TTL 24h，ESO 每 8h 刷新**：能扛 16h 的 Vault 宕机。超过之后的后果只是 ArgoCD 停止同步 homelab，
  `ArgoCDClusterUnreachable` 会响，已在跑的负载不受影响。所以这里的 TTL 可以比数据库凭据的 7 天短得多。
- bootstrap RBAC 不进 GitOps，原因同 `argocd-manager`：ArgoCD 不能靠自己去建它纳管 homelab 所需的凭据。
  落成 `argocd/bootstrap/homelab-argocd-manager.yaml`（SA、ClusterRoleBinding、Vault 签 token 用的 Role/RoleBinding），
  用 `kubectl apply` 手工应用。此前这三件套不在 git 里，runbook 只写了 `<上述三件套>`。
- oracle：`argocd` ns 加 SA `vault-argocd-homelab`、`VaultDynamicSecret`（POST `kubernetes-homelab/creds/argocd-manager`，
  `kubernetes_namespace: kube-system`），`homelab-cluster` ExternalSecret 改由生成器出 token，`caData` 仍取 KV。
- Vault：policy `argocd-homelab-cluster`（只能 update 那一条 creds 路径），加 jwt-oracle role。
  `token_ttl` 给 25h：「现成 SA」模式下吊销租约是空操作，本来不受 12-02 那个坑影响，
  仍按「≥ 凭据 TTL」配置，免得以后换模式时踩中。

### 步骤

1. `kubectl --context k3s-homelab apply -f argocd/bootstrap/homelab-argocd-manager.yaml`（SA 与 CRB 已存在，apply 只新增 Role/RoleBinding）。
2. `just vault plan` → `just vault apply`。
3. 本机先领一枚验证：`vault write kubernetes-homelab/creds/argocd-manager kubernetes_namespace=kube-system`，
   确认 Vault 签得出来（token 不打印）。
4. 提交 oracle 侧清单，等 ArgoCD 同步（它改的是自己的集群凭据：新 Secret 有效之前，旧的仍在）。
5. 确认 homelab 集群连接 `Successful`，有 homelab App 完成 sync。
6. 删 homelab 的 `kube-system/argocd-manager-token`，旧的不过期 token 立即失效；KV 删 `bearerToken`。

### 验收

- token 的 `exp` 是签发后 24h（只解出 payload 里的 `exp`，不打印 token）。
- ☠️ **跨过第一个 24h 边界再验一次**：最初那枚已经过期，ArgoCD 仍连得上 homelab、能 sync，
  才能证明 controller 换上了刷新后的 token。切换当下的绿灯只证明「领得到」。

## 6. 阶段 D：夜备 SSH 改用 Vault SSH CA 签的短期证书

- Vault 开 `ssh-client-signer/` 引擎，role `restic`：`allowed_users = restic`，TTL 2h（≥ homelab 夜备的
  `activeDeadlineSeconds` 7200；证书过期不会断开已建立的会话，但 restic 中途重连时要能用），不给任何 extension（没有 pty，没有转发）。
- 106：`TrustedUserCAKeys` 指向 Vault 的 CA 公钥，`restic` 用户配 `AuthorizedPrincipalsFile`，只认 principal `restic`；去掉静态公钥。
- Job：每次现生成一对 ed25519 → 用 SA 登录 Vault（homelab 走 `kubernetes/`，与阶段 B 同一次登录；
  oracle 走 `jwt-oracle`）→ `ssh-client-signer/sign/restic` → 证书写到 `id_ed25519-cert.pub`。
- 新增的依赖：oracle 夜备从此依赖 Vault 在线（homelab 夜备第 1 步本来就要 Vault）。
  恢复时 Vault 可能也不在，runbook 要写明在 106 上以 root 用本地路径 `restic -r /storage/restic` 恢复。
- 清理：KV 删 `ssh_private_key_b64`，两个集群的 ExternalSecret 去掉 `SSH_KEY_B64`。
- 时效验收：证书签出 2h 后，用同一张证书再连应该被拒。

## 7. 阶段 E：k3s worker 入网改用引导 token

- `just join-worker` 改用 `k3s token create --ttl 1h` 发 agent 专用的引导 token；playbook 用任务级 `environment:`
  传 `K3S_TOKEN`，不再拼进 shell 文本。
- **先验证再改**（下次重装 worker 时，或在实验 VM 上）：引导 token 过期后，`systemctl restart k3s-agent`
  和整机重启都能回到 Ready。不通过就只做 argv 那一半。
- 待评估：`k3s token rotate` 换掉现有的 server token（它在过去入网时进过 argv）。

## 8. 阶段 F：人员 kubectl 改走 ZITADEL OIDC

已展开为独立方案 [K3s 身份与权限](2026-12-07-k8s-identity-and-access.md)（人员 OIDC、RBAC 模型、agent 身份、审计、准入、break-glass），
这里不再重复。

## 9. 阶段 G：零散项（互不依赖）

| 项 | 做法 | 前提 / 代价 |
|---|---|---|
| trends 的 GitHub PAT | GitHub App + ESO `GithubAccessToken` 生成器，每次领 1h 的 installation token | 你在 GitHub 上建 App；一个 installation 的额度起步约 5000 次/h，现在用多个 PAT 轮询就是为了凑额度，先看实际用量 |
| OCI Terraform 的 API 签名私钥 | `oci session authenticate` 领会话 token（1h，最长可刷新到 24h），provider 配 `auth = "SecurityToken"` | 每次跑 Terraform 前要浏览器登录 |
| multica-agent 只读 kubeconfig 的旧式 SA token | ✅ 12-08 由 [K3s 身份与权限](2026-12-07-k8s-identity-and-access.md) P3 ② 做完：改用 ZITADEL 服务用户 `svc-agent-triage`（换 12h 的 JWT），旧 token 已删 | — |
| Tailscale 入网 key | 现在是 `tailscale/terraform` 里的 3 个 `tailscale_tailnet_key` 资源（一次性、90 天），值存在 state 里，用过一次就成了废资源。改为 `just setup-tailscale` 用时经 Tailscale OAuth client 现签一枚（带 tag、一次性、几分钟过期），Terraform 只留 ACL / DNS。2026-12-04 已先把 key 移出 argv（环境变量 + `--auth-key=file:`） | OAuth client 要有 `auth_keys` 写权限和对应 tag 的所有权；这枚 client secret 本身是长期凭据，放 Vault |
| Proxmox `root@pam` 口令 | 即 ROADMAP #16 ①，不在这里重复 | — |
| apps-pg 超管口令 | Vault static role 定期轮换。ADR 否掉 static role 的理由是应用会遇到认证空窗，超管没有在线使用方，这条理由不成立 | 先确认 Vault 不在时的 break-glass 路径（pod 内本地 socket 登录） |

## 10. 不做

| 凭据 | 原因 |
|---|---|
| Cloudflare 的两把 token | 2026-09-08 决定暂不轮换 |
| Telegram bot、OpenRouter、Google Books、小米账号、OMLX `api_key` | 第三方没有签发 API，只能手工轮换 |
| LiteLLM 虚拟 key | `key_alias` 必须唯一，白名单和 aliases 都在 Postgres 里，自动换 key 会打乱花费统计，还会重演「Synced 但调用全挂」 |
| restic 仓库口令、ZITADEL master key、nakama / multica / open-notebook 的加密与会话密钥 | 数据密钥，换了就丢数据或者全员掉线，不属于凭据 |
| zitadel-pg、SurrealDB | 前者会形成依赖环（[ADR](../decisions/vault-dynamic-db-credentials.md)），后者 Vault 没有插件 |
| 各应用的本地管理员口令 | 方向是有 SSO 的关掉密码登录、留作 break-glass，不是动态化 |
| Tailscale 入网 key、CI | 已经一次性 / 90 天；CI 只用 `GITHUB_TOKEN` |

## 11. 完成后回写（删本 plan 之前）

- `reference/security.md`：第 9 条（ArgoCD 凭据）、夜备凭据、阶段 D 之后的 SSH 证书。
- `reference/storage.md`：夜备目标改为 `restic` 用户 + chroot；`runbooks/backup-recovery.md` 的命令。
- `runbooks/argocd-control-plane-on-oracle.md` 的 bootstrap 段改指 `argocd/bootstrap/`。
- 阶段 C 的模式取舍进 `decisions/`；阶段 F 单独立 ADR。
- 每完成一个阶段在 `CHANGELOG.md` 记一条；全部做完关掉 ROADMAP #26。
