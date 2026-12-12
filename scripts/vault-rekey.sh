#!/usr/bin/env bash
# 轮换 Vault 的 unseal key（1 份、门限 1），带校验。
#
# 用法（k8s/helm 下）：just vault-rekey
#   前提：已 `just vault login`（vault-admin）。Vault 2.x 的 rekey 端点不带 token 一律 403。
# ⚠️ 只能由人执行（同 docs/runbooks/vault-break-glass.md 的执行者约束）：脚本要读 unseal key 所在的 Secret。
#
# 流程：init（require_verification）→ 交旧 key 拿到新 key → 新 key 写进两处 Secret 与本机文件 →
# 从 Secret 读回新 key 去 /sys/rekey/verify。校验完成前旧 key 一直有效；verify 之前任何一步失败，
# EXIT trap 都会把两处 Secret 与本机文件还原成旧 key 并取消 rekey，Vault 回到开始前的状态。
#
# 为什么这么写：
# - key 与 token 都不进任何进程的 argv（Tetragon 把 argv 送进 Loki，本机也有 ps）：token 经 curl 的
#   --variable %VAULT_TOKEN + --expand-header 进请求头；key 经环境变量进 jq、经 stdin 进请求体；
#   Secret 用 --from-file=…=/dev/stdin 写入。
# - 走 kubectl port-forward 直连 vault-0，不走 vault.meirong.dev：那条路经 Cloudflare，TLS 在边缘终止。
# - 前置检查运行中的 vault-0 已换上经文件解封的 postStart，否则下次重启会把新 key 写进 argv。
set -euo pipefail

CTX=${1:-k3s-homelab}
NS=${2:-vault}
KEYS_FILE=${3:-vault-keys.json}   # 本机副本（gitignored）；不存在或为空就不写
PORT=${VAULT_REKEY_PORT:-18200}
ADDR="http://127.0.0.1:$PORT"
MOUNTED=/vault/userconfig/vault-auto-unseal/unseal-key

k() { kubectl --context "$CTX" -n "$NS" "$@"; }
die() { echo "❌ $*" >&2; exit 1; }
sha() { shasum -a 256 | cut -d' ' -f1; }

command -v jq >/dev/null || die "需要 jq"
curl --help all 2>/dev/null | grep -q -- '--variable' || die "需要 curl ≥ 8.3（--variable）"

if [ -z "${VAULT_TOKEN:-}" ]; then
  VAULT_TOKEN=$(cat "$HOME/.vault-token" 2>/dev/null || true)
fi
[ -n "$VAULT_TOKEN" ] || die "没有 Vault token：先 just vault login"
export VAULT_TOKEN

api() {  # api METHOD PATH [curl 参数…]；请求体用 --data @- 从 stdin 读
  local m=$1 p=$2
  shift 2
  curl -sS --fail-with-body -X "$m" --variable %VAULT_TOKEN \
    --expand-header 'X-Vault-Token: {{VAULT_TOKEN}}' -H 'Content-Type: application/json' \
    "$@" "$ADDR/v1/$p"
}
secret_get() { k get secret "$1" -o jsonpath="{.data.${2//./\\.}}" | base64 -d; }
secret_put() {  # secret_put 名字 键 ← stdin
  # 用 server-side apply：客户端 apply 会把整份 data 另存进 last-applied-configuration 注解（key 多一份副本，
  # 只读元数据的地方也看得到）。注解已在时 SSA 也会照样更新它，所以先删（不存在时 annotate 也返回 0）。
  k annotate secret "$1" kubectl.kubernetes.io/last-applied-configuration- >/dev/null
  k create secret generic "$1" --from-file="$2"=/dev/stdin --dry-run=client -o yaml \
    | k apply --server-side --force-conflicts -f - >/dev/null
}

PHASE=pre PF="" OLD_B64="" OLD_JSON="" LOCAL="" STASH="" NONCE=""
cancel() {  # Vault 2.x 取消 rekey 必须带 nonce（不带回 400，状态原样挂着）
  [ -n "$NONCE" ] || return 0
  NONCE="$NONCE" jq -n '{nonce: env.NONCE}' | api DELETE sys/rekey/init --data @- >/dev/null 2>&1 \
    || echo "⚠️ 取消 rekey 失败，手工：VAULT_ADDR=https://vault.meirong.dev vault operator rekey -cancel -nonce=$NONCE" >&2
}
restore() {
  echo "↩️  还原两处 Secret 与本机文件为旧 key，并取消本轮 rekey" >&2
  local ok=1
  printf '%s' "$OLD_B64" | secret_put vault-auto-unseal unseal-key || ok=0
  printf '%s' "$OLD_JSON" | secret_put vault-backup-keys vault-keys.json || ok=0
  if [ -n "$LOCAL" ]; then printf '%s\n' "$LOCAL" > "$KEYS_FILE" || ok=0; fi
  cancel
  if [ "$ok" = 1 ]; then
    rm -f "$STASH"
  else
    echo "☠️ 还原没有全部成功。旧 key（仍有效）在 $STASH，按它手工改回两处 Secret 后再删掉这个文件" >&2
  fi
}
on_exit() {
  local rc=$?
  set +e
  case "$PHASE" in
    initialized) cancel ;;
    persisted) restore ;;
    verifying)
      # verify 请求发出去了但结果不明。还在等校验 = 没完成，还原。
      # 查不到（Vault 2.0.2 实测：完成后和取消后都回 400 no rekey configuration found）就分不清
      # 「已完成」和「Vault 中途重启丢了这轮」，两把都留着交给人判断。
      if api GET sys/rekey/verify 2>/dev/null | jq -e '.started == true' >/dev/null; then
        restore
      else
        echo "☠️ 校验结果不明。新 key 在两处 Secret 与本机文件里，旧 key 在 $STASH。别删这个文件、别重启 vault-0；" >&2
        echo "   再跑一次 just vault-rekey：Secret 里的 key 若已生效，会正常再轮换一次；若没生效，提交时就会报错并自动取消，" >&2
        echo "   那就按 $STASH 把两处 Secret 改回旧 key。" >&2
      fi ;;
  esac
  [ -z "$PF" ] || kill "$PF" 2>/dev/null
  exit "$rc"
}
trap on_exit EXIT

# ── 0. 前置检查 ──
PS=$(k get pod vault-0 -o jsonpath='{.spec.containers[?(@.name=="vault")].lifecycle.postStart.exec.command}')
case "$PS" in
  *"sys/unseal key=@"*) ;;
  *) die "vault-0 还在跑旧的 postStart：先 just deploy-vault，再删 pod 换上新 spec，然后再轮换" ;;
esac

k port-forward pod/vault-0 "$PORT:8200" >/dev/null 2>&1 &
PF=$!
for _ in $(seq 1 40); do curl -s -o /dev/null "$ADDR/v1/sys/health" && break; sleep 0.25; done

api GET sys/seal-status | jq -e '.sealed == false' >/dev/null || die "Vault 是 sealed（或 port-forward 没起来），先解封"
api GET auth/token/lookup-self >/dev/null || die "token 无效或已过期：just vault login"
INPROG=$(api GET sys/rekey/init)
if [ "$(printf '%s' "$INPROG" | jq -r '.started')" != false ]; then
  die "已有一轮 rekey 在进行。确认没人在做之后取消：VAULT_ADDR=https://vault.meirong.dev vault operator rekey -cancel -nonce=$(printf '%s' "$INPROG" | jq -r '.nonce')"
fi

OLD_B64=$(secret_get vault-auto-unseal unseal-key)
OLD_JSON=$(secret_get vault-backup-keys vault-keys.json)
[ -n "$OLD_B64" ] || die "vault-auto-unseal 里没有 unseal-key"
[ "$(printf '%s' "$OLD_JSON" | jq -r '.unseal_keys_b64[0]')" = "$OLD_B64" ] \
  || die "vault-auto-unseal 与 vault-backup-keys 里的 key 不一致，先查清楚再轮换"
if [ -s "$KEYS_FILE" ]; then
  [ "$(jq -r '.unseal_keys_b64[0]' "$KEYS_FILE")" = "$OLD_B64" ] || die "本机 $KEYS_FILE 的 key 与集群里的不一致"
  LOCAL=$(cat "$KEYS_FILE")
fi

# ── 1. init（新 key 要经校验才生效）──
NONCE=$(jq -n '{secret_shares: 1, secret_threshold: 1, require_verification: true}' \
  | api PUT sys/rekey/init --data @- | jq -r '.nonce')
PHASE=initialized
if [ -z "$NONCE" ] || [ "$NONCE" = null ]; then die "rekey init 没返回 nonce"; fi

# ── 2. 交旧 key，拿新 key ──
UPD=$(NONCE="$NONCE" KEY="$OLD_B64" jq -n '{nonce: env.NONCE, key: env.KEY}' | api PUT sys/rekey/update --data @-)
NEW_B64=$(printf '%s' "$UPD" | jq -r '.keys_base64[0]')
NEW_HEX=$(printf '%s' "$UPD" | jq -r '.keys[0]')
VNONCE=$(printf '%s' "$UPD" | jq -r '.verification_nonce')
for v in "$NEW_B64" "$NEW_HEX" "$VNONCE"; do
  if [ -z "$v" ] || [ "$v" = null ]; then die "rekey/update 的响应不完整（已取消本轮）"; fi
done
[ "$NEW_B64" != "$OLD_B64" ] || die "新 key 与旧 key 相同？（已取消本轮）"
NEW_JSON=$(printf '%s' "$OLD_JSON" | B64="$NEW_B64" HEX="$NEW_HEX" jq '.unseal_keys_b64[0] = env.B64 | .unseal_keys_hex[0] = env.HEX')

# ── 3. 先落盘再校验 ──
# 旧 key 先在仓库外留一份（0600）：校验结果不明时它是唯一确定有效的那把，成功或还原后删除
STASH=$(mktemp "${TMPDIR:-/tmp}/vault-keys.pre-rekey.XXXXXX")
printf '%s\n' "$OLD_JSON" > "$STASH"
PHASE=persisted
printf '%s' "$NEW_JSON" | secret_put vault-backup-keys vault-keys.json
printf '%s' "$NEW_B64" | secret_put vault-auto-unseal unseal-key
if [ -n "$LOCAL" ]; then
  (umask 077 && printf '%s\n' "$NEW_JSON" > "$KEYS_FILE.tmp") && mv "$KEYS_FILE.tmp" "$KEYS_FILE"
fi
BACK=$(secret_get vault-auto-unseal unseal-key)
[ "$BACK" = "$NEW_B64" ] || die "vault-auto-unseal 读回的值与新 key 不一致"
[ "$(secret_get vault-backup-keys vault-keys.json | jq -r '.unseal_keys_b64[0]')" = "$NEW_B64" ] \
  || die "vault-backup-keys 读回的值与新 key 不一致"

# ── 4. 用从 Secret 读回的那份校验：通过即新 key 生效、旧 key 作废 ──
PHASE=verifying
VER=$(NONCE="$VNONCE" KEY="$BACK" jq -n '{nonce: env.NONCE, key: env.KEY}' | api PUT sys/rekey/verify --data @-)
printf '%s' "$VER" | jq -e '.complete == true' >/dev/null || die "rekey/verify 没有返回 complete"
PHASE=finished
rm -f "$STASH"
echo "✅ 新 unseal key 已生效，旧 key 作废；vault-auto-unseal、vault-backup-keys$([ -n "$LOCAL" ] && echo "、本机 $KEYS_FILE") 已更新"

# ── 5. 等 kubelet 把新 Secret 同步进 pod 的挂载文件（只比哈希）──
want=$(printf '%s' "$NEW_B64" | sha)
got=""
for _ in $(seq 1 36); do
  got=$(k exec vault-0 -c vault -- sha256sum "$MOUNTED" 2>/dev/null | cut -d' ' -f1 || true)
  [ "$got" = "$want" ] && break
  sleep 5
done
if [ "$got" = "$want" ]; then
  echo "✅ vault-0 挂载的 key 文件已是新值"
else
  echo "⚠️ 3 分钟内 vault-0 的挂载文件还没更新。删 pod 会按 Secret 重新挂载，不影响下一步，但先别慌着重启容器" >&2
fi
printf '\n下一步（证明自动解封用的是新 key）：\n'
printf '  kubectl --context %s -n %s delete pod vault-0\n' "$CTX" "$NS"
printf '  # 约 30s 后，Sealed 应为 false\n'
printf '  kubectl --context %s -n %s exec vault-0 -c vault -- vault status | grep Sealed\n' "$CTX" "$NS"
printf '别处若还有旧 key 的离线副本（密码管理器等），一并换掉。\n'
