#!/usr/bin/env bash
# apiserver 加固的巡检：OIDC 认证 / 审计日志 / Secret 静态加密 / 匿名访问（K3s 身份方案）。只读。
#
# 为什么要有它：这几项都是 k3s 启动参数（/etc/rancher/k3s/config.yaml.d/ 的 drop-in），丢了是**静默的**——
# 节点重建漏了、有人删了 drop-in、文件改了没重启，集群照常跑，只是匿名能访问、不再审计、新 Secret 明文落库。
# 只有审计那项有 K8sAuditLogMissing 告警。这里把它们逐条固定成不变量。
#
# 用法：
#   bash scripts/verify-apiserver-hardening.sh <ssh 目标> <apiserver URL>
#     homelab:  just ansible verify-node    （= ubuntu@100.94.186.7  https://100.94.186.7:6443）
#     oracle:   just oracle verify-node     （verify-oracle-node.sh 会 source 本文件，结果并进它的结论）
#   被 source 时只定义 check_apiserver_hardening，用调用方的 ok / bad / warn。
#
# 检查：
#   1. 匿名请求 /version 必须 401（k3s 见到 authentication-config 就不再替 apiserver 关匿名，靠 authn.yaml 显式关）
#   2. 节点上 authn.yaml / audit-policy.yaml / 两个 drop-in 与仓库 k8s/ansible/files/apiserver/ 的哈希一致（漂移）
#   3. 审计策略与 drop-in 的修改时间晚于 k3s 本次启动 = 改了还没生效（⚠️ 提示，不算失败；authn.yaml 自动重载，不查）
#   4. `k3s secrets-encrypt status`：Enabled 且 All hashes match
#   5. 审计日志 5 分钟内有写入（降噪后 ESO 每分钟仍有几次 token 申请）
# 相关：k8s/ansible/tasks/apiserver-hardening.yaml（下发）、docs/reference/security.md §7。
set -uo pipefail

REPO_APISERVER_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../k8s/ansible/files/apiserver" && pwd)"

# check_apiserver_hardening <ssh 目标> <apiserver URL>
check_apiserver_hardening() {
  local target="$1" url="$2" code facts name want have
  local ssh_cmd=(ssh -i "${SSH_KEY:-$HOME/.ssh/vgio}" -o ConnectTimeout=10 -o BatchMode=yes "$target")

  code=$(curl -sk -m 10 -o /dev/null -w '%{http_code}' "$url/version" 2>/dev/null)
  case "$code" in
    401) ok "匿名访问 $url/version → 401" ;;
    000|"") bad "apiserver $url 不可达，匿名访问一项无法判定（不等于正常）" ;;
    *) bad "匿名访问 $url/version → $code：匿名认证开着（authn.yaml 的 anonymous.enabled 没生效？）" ;;
  esac

  # 远端以 root 跑一段只读脚本，每行 key=value
  if ! facts=$("${ssh_cmd[@]}" 'sudo sh -s' <<'REMOTE'
d=/etc/rancher/k3s
h() { if [ -f "$1" ]; then sha256sum "$1" | cut -c1-64; else echo missing; fi; }
m() { stat -c %Y "$1" 2>/dev/null || echo 0; }
echo "authn.yaml=$(h $d/authn.yaml)"
echo "audit-policy.yaml=$(h $d/audit-policy.yaml)"
echo "50-identity-audit.yaml=$(h $d/config.yaml.d/50-identity-audit.yaml)"
echo "51-secrets-encryption.yaml=$(h $d/config.yaml.d/51-secrets-encryption.yaml)"
start=$(systemctl show k3s -p ActiveEnterTimestamp --value)
echo "k3s_start=$(date -d "$start" +%s 2>/dev/null || echo 0)"
echo "restart_needed=$(for f in $d/audit-policy.yaml $d/config.yaml.d/50-identity-audit.yaml $d/config.yaml.d/51-secrets-encryption.yaml; do echo "$(m "$f") $(basename "$f")"; done | tr '\n' ',')"
echo "audit_age=$(( $(date +%s) - $(m /var/log/kubernetes/audit/audit.log) ))"
# 刚启动（尤其首装）时节点还没注册成控制面，status 会报 secret-encrypt error 05281，重试一会儿（2026-12-08 实测）
for _ in 1 2 3 4 5 6; do
  st=$(k3s secrets-encrypt status 2>&1)
  case "$st" in *"Encryption Status"*) break ;; esac
  sleep 5
done
echo "enc_enabled=$(printf '%s\n' "$st" | grep -c '^Encryption Status: Enabled')"
echo "enc_hashes=$(printf '%s\n' "$st" | grep -c 'All hashes match')"
echo "enc_stage=$(printf '%s\n' "$st" | sed -n 's/^Current Rotation Stage: //p')"
REMOTE
  ) || [ -z "$facts" ]; then
    bad "ssh $target 失败，文件 / 加密 / 审计几项无法判定（不等于正常）"
    return
  fi
  # 函数在 bash 里是全局的：加前缀，免得被 source 时和调用方重名
  _ah_fact() { printf '%s\n' "$facts" | sed -n "s/^$1=//p"; }

  for name in authn.yaml audit-policy.yaml 50-identity-audit.yaml 51-secrets-encryption.yaml; do
    want=$(shasum -a 256 "$REPO_APISERVER_DIR/$name" | cut -c1-64)
    have=$(_ah_fact "$name")
    if [ "$have" = "$want" ]; then ok "$name 与仓库一致"
    elif [ "$have" = missing ]; then bad "$name 不在节点上：跑 apiserver-identity.yaml -e activate=true（重建的节点应由 setup-k3s 放好）"
    else bad "$name 与仓库不一致（漂移）：先看 ansible-playbook playbooks/apiserver-identity.yaml -e activate=true --check --diff"
    fi
  done

  local start pending=""
  start=$(_ah_fact k3s_start)
  while IFS=' ' read -r mtime fname; do
    [ -n "$fname" ] && [ "${mtime:-0}" -gt "${start:-0}" ] && pending="$pending $fname"
  done <<<"$(_ah_fact restart_needed | tr ',' '\n')"
  if [ -n "$pending" ]; then
    warn "k3s 本次启动之后改过:${pending} —— 重启 k3s 才生效（审计策略与 drop-in 不热加载）"
  else
    ok "审计策略与 drop-in 都已在 k3s 本次启动时生效"
  fi

  if [ "$(_ah_fact enc_enabled)" = 1 ] && [ "$(_ah_fact enc_hashes)" = 1 ]; then
    ok "Secret 静态加密 Enabled，hashes match（stage $(_ah_fact enc_stage)）"
  else
    bad "Secret 静态加密状态不对：sudo k3s secrets-encrypt status（51-secrets-encryption.yaml 没生效？）"
  fi

  local age
  age=$(_ah_fact audit_age)
  if [ "${age:-999999}" -lt 300 ]; then ok "审计日志 ${age}s 前有写入"
  else bad "审计日志 ${age}s 没写入：50-identity-audit.yaml 没生效，或 apiserver 不在写审计"
  fi
}

# 直接运行（不是被 source）
if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  [ $# -eq 2 ] || { echo "usage: $0 <ssh target> <apiserver url>" >&2; exit 2; }
  pass=0; fail=0
  ok()   { printf '  \033[32m✅\033[0m %s\n' "$1"; pass=$((pass+1)); }
  bad()  { printf '  \033[31m❌\033[0m %s\n' "$1"; fail=$((fail+1)); }
  warn() { printf '  \033[33m⚠️\033[0m  %s\n' "$1"; }
  printf '\n\033[1mapiserver 加固（%s）\033[0m\n' "$2"
  check_apiserver_hardening "$1" "$2"
  printf '\n\033[1m结论: %d 项通过, %d 项失败\033[0m\n' "$pass" "$fail"
  [ "$fail" -eq 0 ]
fi
