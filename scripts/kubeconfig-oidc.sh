#!/usr/bin/env bash
# 往本机 kubeconfig 加 ZITADEL OIDC 的人员登录（K3s 身份方案 P2 ③）。
#
#   scripts/kubeconfig-oidc.sh <cluster>    # cluster = fetch-kubeconfig 写进来的 cluster 条目：k3s-homelab | oracle-k3s
#
# 加的东西：用户 `zitadel-oidc`（两个集群共用：同一个 issuer / client，登录一次两边都能用）
#           + context `<cluster>-oidc`。已有的 admin 用户与 context 一概不碰（P2 ④ 才去掉）。
# 入口是两边的 `just oidc-kubeconfig`（k8s/ansible、cloud/oracle）。
#
# issuer 与 client id 只取自 apiserver 侧的 k8s/ansible/files/apiserver/authn.yaml，不在这里另写一份：
# audiences[0] 是 kubectl 应用的 client id，audiences[1] 是 Kubernetes 项目 id（scope 里要它，token 才带项目角色）。
#
# 登录走 kubelogin（int128，`kubectl oidc-login`，由 macbook/ansible 的 packages.yaml 装）：浏览器授权码 + PKCE，
# 回调在跑 kubectl 那台机器的 localhost:8000。token 缓存在 ~/.kube/cache/oidc-login，靠 refresh token 续期，
# 过期前不再弹浏览器。没有浏览器的机器加 `--grant-type=device-code`（ZITADEL 应用已开 device code）。
set -euo pipefail

cluster="${1:?用法: $0 <k3s-homelab|oracle-k3s>}"
repo="$(cd "$(dirname "$0")/.." && pwd)"
authn="$repo/k8s/ansible/files/apiserver/authn.yaml"
user=zitadel-oidc
context="$cluster-oidc"

issuer="$(yq '.jwt[0].issuer.url' "$authn")"
client_id="$(yq '.jwt[0].issuer.audiences[0]' "$authn")"
project_id="$(yq '.jwt[0].issuer.audiences[1]' "$authn")"
[[ "$issuer" == https://* && "$client_id" =~ ^[0-9]+$ && "$project_id" =~ ^[0-9]+$ ]] || {
  echo "❌ 没能从 $authn 读出 issuer / client id / 项目 id（读到：$issuer $client_id $project_id）" >&2; exit 1; }

kubectl config get-clusters | grep -qx "$cluster" || {
  echo "❌ kubeconfig 里没有 cluster $cluster：先跑对应的 just fetch-kubeconfig" >&2; exit 1; }
command -v kubectl-oidc_login >/dev/null || {
  echo "❌ 没装 kubelogin（kubectl-oidc_login）：cd macbook/ansible && just packages <主机>" >&2; exit 1; }

# set-credentials 对已有用户的 --exec-arg 是追加还是替换不好断言，先删再建，保证重跑结果一致。
kubectl config unset "users.$user" >/dev/null 2>&1 || true
kubectl config set-credentials "$user" \
  --exec-api-version=client.authentication.k8s.io/v1 \
  --exec-command=kubectl \
  --exec-interactive-mode=IfAvailable \
  --exec-arg=oidc-login \
  --exec-arg=get-token \
  --exec-arg="--oidc-issuer-url=$issuer" \
  --exec-arg="--oidc-client-id=$client_id" \
  --exec-arg=--oidc-extra-scope=email \
  --exec-arg=--oidc-extra-scope=profile \
  --exec-arg=--oidc-extra-scope=offline_access \
  --exec-arg=--oidc-extra-scope=urn:zitadel:iam:org:projects:roles \
  --exec-arg="--oidc-extra-scope=urn:zitadel:iam:org:project:id:$project_id:aud" >/dev/null
kubectl config set-context "$context" --cluster="$cluster" --user="$user" >/dev/null

echo "✅ context $context（用户 $user）已写入 ${KUBECONFIG:-~/.kube/config}"
echo "   首次使用会开浏览器登录 ZITADEL：kubectl --context $context auth whoami"
echo "   要 cluster-admin 时显式提权：kubectl --context $context --as=sudo:admin …（审计里记作 impersonatedUser）"
