#!/usr/bin/env bash
# 把「准入策略上线之前就存在」的 default ServiceAccount 收敛成 automountServiceAccountToken: false（K3s 身份方案 P3 ③）。
#
# 之后新建的 default SA 由 MutatingAdmissionPolicy default-sa-no-token-automount 自动处理（两集群的
# manifests/rbac/admission-policies.yaml）。本脚本只在两种时候用：策略刚上线时把已有的补齐；策略曾经失效
# （failurePolicy: Ignore 会吞掉错误）之后补齐。准入策略只作用于请求，不会回头改已有对象，所以需要这一步。
# 集群重建时不用它：重建出来的 default SA 全是策略上线之后创建的。
#
#   scripts/converge-default-sa.sh <context>            # 只列出会改哪些（默认不改）
#   scripts/converge-default-sa.sh <context> --apply    # 真的改（patch，幂等）
#   KUBECTL_AS=sudo:admin scripts/converge-default-sa.sh k3s-homelab-oidc --apply   # 用人员 OIDC 身份提权执行
#
# 只改**没写过**这个字段的 default SA；显式写了 true / false 的不动（和策略的 matchCondition 一致，true 是有意的例外）。
# ⚠️ 改 SA 不影响跑着的 pod：token 卷在 pod 创建时就定了，pod 重建之后才会去掉。
set -euo pipefail

ctx="${1:?usage: $0 <context> [--apply]}"
mode="${2:-}"
kc=(kubectl --context "$ctx")
if [ -n "${KUBECTL_AS:-}" ]; then kc+=(--as "$KUBECTL_AS"); fi

pending=$("${kc[@]}" get serviceaccounts -A --field-selector metadata.name=default -o json \
  | jq -r '.items[] | select(has("automountServiceAccountToken") | not) | .metadata.namespace')
total=$("${kc[@]}" get serviceaccounts -A --field-selector metadata.name=default -o name | wc -l | tr -d ' ')

if [ -z "$pending" ]; then
  echo "$ctx: all ${total} default ServiceAccounts already have automountServiceAccountToken set"
  exit 0
fi

count=$(printf '%s\n' "$pending" | wc -l | tr -d ' ')
echo "$ctx: ${count} of ${total} default ServiceAccounts have no automountServiceAccountToken:"
printf '%s\n' "$pending" | sed 's/^/  /'
if [ "$mode" != "--apply" ]; then
  echo "dry run: re-run with --apply to set them to false"
  exit 0
fi

printf '%s\n' "$pending" | while read -r ns; do
  "${kc[@]}" -n "$ns" patch serviceaccount default --type=merge \
    -p '{"automountServiceAccountToken":false}' >/dev/null
  echo "  patched $ns/default"
done
left=$("${kc[@]}" get serviceaccounts -A --field-selector metadata.name=default -o json \
  | jq '[.items[] | select(has("automountServiceAccountToken") | not)] | length')
echo "$ctx: done, ${left} left without the field"
[ "$left" = 0 ]
