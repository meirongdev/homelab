# Vault break-glass：用 unseal key 临时生成 root token

> **触发条件**：需要 Vault 的管理权限，但人员登录（ZITADEL OIDC）用不了：ZITADEL 或 oracle 挂了、
> `oidc/` 挂载配置坏了、`vault-admin` policy 被改坏；或者计划内必须用 root 做的事
> （吊销全部 root token 之前最后一次核对）。Vault 本身**必须是已解封**的：封着的话先解封，见文末。
> **成功判定**：`vault token lookup` 显示 `policies [root]`；事做完后该 token 已吊销
> （`vault token lookup` 报 `permission denied` / `bad token`）。
> **回滚**：本流程只新增一枚临时 token。中途放弃就 `vault operator generate-root -cancel`；
> 已经生成的 token 用 `vault token revoke -self` 作废。
> **执行者**：只能是人。agent（任何执行端）不得发起，也不得为此读 unseal key 所在的文件或 Secret；
> agent 的 token 过期不是触发条件，请用户自己 `just vault login`（[凭据地图](../reference/credentials.md)）。
>
> Last updated: 2026-12-13
> Status: 生效 SOP（⚠️ 尚未实际演练，演练记录见文末）

日常不需要 root：人员走 `just vault login`（[identity.md](../reference/identity.md)），
机器身份各有自己的认证方式。root token 在 2026-12-09 观察期之后会全部吊销
（[plan](../plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md)），此后**这是唯一**拿 root 的路。

## unseal key 在哪

本 Vault 是 1 份 key、门限 1（`k8s/helm/justfile` 的 `vault-init`），所以一个人、一把 key 就够。三处副本：

| 位置 | 说明 |
|---|---|
| `k8s/helm/vault-keys.json` | 本机文件（gitignored，`just vault-unseal` / `vault-backup-keys` 读写的就是它），可能是空的；`unseal_keys_b64[0]`。`values/` 下那个同名 0 字节文件是旧的，不用管 |
| `vault/vault-backup-keys`（homelab Secret） | `vault-keys.json` 的完整副本（`just vault-backup-keys` 写入） |
| `vault/vault-auto-unseal`（homelab Secret） | postStart 自动解封用的那份 |

⚠️ 这也意味着：能读 `vault` ns 里 Secret 的人（homelab 的 cluster-admin，包括 oracle 上的 ArgoCD）
都能走这条路。Vault 的权限分级以此为上限（[ADR](../decisions/vault-human-access-oidc.md)）。

## 步骤

本机执行。key、OTP、encoded token 都用 `read -rs` 读进变量，不进 shell 历史、不回显。

```bash
export VAULT_ADDR=https://vault.meirong.dev
vault operator generate-root -status                      # Started: false 才能开始；true 说明有人做到一半

# 1. 开始：Vault 返回 nonce 与 OTP。OTP 只在这里出现一次，记进变量
INIT="$(vault operator generate-root -init -format=json)"
NONCE="$(jq -r .nonce <<<"$INIT")"; OTP="$(jq -r .otp <<<"$INIT")"; unset INIT

# 2. 交 unseal key（门限 1，交一次就完成）
read -rs -p 'unseal key: ' KEY; echo
ENC="$(vault operator generate-root -nonce="$NONCE" -format=json "$KEY" | jq -r '.encoded_token // .encoded_root_token')"; unset KEY

# 3. 用 OTP 解出 root token
VAULT_TOKEN="$(vault operator generate-root -decode="$ENC" -otp="$OTP" -format=json | jq -r .token)"
export VAULT_TOKEN; unset ENC OTP NONCE
vault token lookup -format=json | jq -c '.data | {policies, display_name, creation_time}'   # 期望 ["root"]

# 4. 做完要做的事，然后立刻作废
vault token revoke -self && unset VAULT_TOKEN
```

做完之后：

- audit 里会留下 `sys/generate-root/*` 和这枚 token 的全部请求（`display_name: root`），这就是这次 break-glass 的记录。
- 如果起因是 OIDC 坏了：修好它（配置在 `vault/terraform/oidc.tf`，`just vault plan` / `just vault apply`），
  再用 `just vault login` 验证，别留着 root 继续干活。

## Vault 是封着的

不属于 break-glass，但常和它一起出现：postStart 的自动解封没生效时，在 homelab 上手工解封
（读 `k8s/helm/vault-keys.json`，本机那份是空的就先从 `vault-backup-keys` 恢复）。key 经 stdin 进 pod，
别改成 `kubectl exec … vault operator unseal <key>`：Tetragon 会把 argv 送进 Loki。

```bash
cd k8s/helm && just vault-unseal
```

## 轮换 unseal key（rekey）

> **触发条件**：key 可能外泄（出现在日志、聊天记录、不该有它的机器上），或计划内轮换。
> **成功判定**：脚本打印 `✅ 新 unseal key 已生效` 和 `✅ vault-0 挂载的 key 文件已是新值`；随后删 vault-0，
> 约 30s 后 `vault status` 为 `Sealed false`（postStart 用新 key 自动解封）。
> **回滚**：脚本自带。新 key 要经校验才生效，校验完成前旧 key 一直有效；这之前任何一步失败，EXIT trap 都会把两处
> Secret 与本机文件还原成旧 key 并取消这一轮。
> **执行者**：同上，只能是人（脚本要读 unseal key 所在的 Secret）。

```bash
just vault login                         # vault-admin；Vault 2.x 的 rekey 端点不带 token 一律 403
cd k8s/helm && just vault-rekey
kubectl --context k3s-homelab -n vault delete pod vault-0
# 约 30s 后，Sealed 应为 false
kubectl --context k3s-homelab -n vault exec vault-0 -c vault -- vault status | grep Sealed
```

脚本（`scripts/vault-rekey.sh`，文件头有完整说明）做的事：

- 前置检查：运行中的 vault-0 已是经文件解封的 postStart（不是就先 `just deploy-vault` 再删 pod，否则下次重启会把新 key
  写进 argv）、Vault 已解封、token 有效、没有进行中的 rekey、两处 Secret 与本机文件里的 key 一致。
- 经 `kubectl port-forward` 直连 vault-0，不走 `vault.meirong.dev`：那条路经 Cloudflare，TLS 在边缘终止。
- `require_verification`：新 key 先写进 `vault-auto-unseal`、`vault-backup-keys` 和本机文件，再拿从 Secret 读回的那份去
  `/sys/rekey/verify`，通过后才生效。旧 key 在落盘前另存一份到仓库外的临时文件（0600），成功或还原后删除；
  只有校验结果不明时才保留，脚本会说明怎么判断哪把有效。
- key 与 token 全程不进任何进程的 argv（token 经 curl `--variable`，key 经环境变量、stdin、`--from-file=…=/dev/stdin`）。
- 写 Secret 用 `kubectl apply --server-side`，写前先删 `last-applied-configuration` 注解：客户端 `kubectl apply`
  会把整份 data 另存进这个注解。`just vault-backup-keys`、`just vault-setup-auto-unseal` 同样用 server-side apply。
- ☠️ Vault 2.x 取消 rekey **必须带 nonce**：`vault operator rekey -cancel -nonce=<nonce>`。不带回 400，那一轮原样挂着。
- 2026-12-13 在本地 `hashicorp/vault:2.0.2` + kubectl 替身上端到端测过 20 项：正常轮换、写 Secret 时注入失败后还原、
  还原后再轮换、旧 postStart 时拒绝执行；采样 argv 约 7000 行，没出现过 key 或 token。
- 别处若还有离线副本（密码管理器等），一并换掉。

## 演练记录

| 日期 | 谁 | 结果 |
|---|---|---|
| — | — | ⏳ 未演练。吊销 root（plan 阶段 2 第 7 步）之前必须完整走一遍 |
