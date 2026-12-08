#!/usr/bin/env bash
# 给一个 agent 建 / 对齐它的 Kubernetes 只读身份（K3s 身份方案 P3 ②，§3.3）。幂等。
#
#   AGENT=svc-agent-studio ./zitadel/scripts/configure-k8s-agent.sh          # 仓库根目录跑
#   AGENT=svc-agent-studio ROTATE=1 ./zitadel/scripts/configure-k8s-agent.sh # 换 client secret
#
# 保证：
#   - ZITADEL 机器用户 AGENT 存在，Access Token Type = JWT（apiserver 只验 JWT，不做 introspection）
#   - 它在 Kubernetes 项目里**恰好**持有 ROLE（默认 k8s-viewer）
#   - Vault secret/homelab/k8s-agent/<AGENT> 有 client_id / client_secret。只在 Vault 里还没有、或 ROTATE=1 时
#     才让 ZITADEL 生成新 secret（生成即作废旧的）；secret 只经 stdin 进 Vault，不打印、不进 argv。
# 项目 id 取自 apiserver 的 k8s/ansible/files/apiserver/authn.yaml（audiences[1]），与 apiserver 同一来源。
# 主机上怎么用这份凭据：macbook/ansible 的 k8s-agent-access.yaml（exec 插件 kube-zitadel-token）。
# 停用一个 agent：ZITADEL 控制台里停用这个机器用户；已签出的 token 最长还能用 12h（实例默认有效期）。
#
# 需要：zitadel/.env 里的 ZITADEL_TOKEN（服务用户 PAT）、可写 secret/homelab/ 的 Vault token（just vault login）。
set -euo pipefail

: "${AGENT:?set AGENT, e.g. svc-agent-studio}"
ROLE="${ROLE:-k8s-viewer}"
ROTATE="${ROTATE:-}"
DOMAIN="${ZITADEL_DOMAIN:-auth.meirong.dev}"
REPO="$(cd "$(dirname "$0")/../.." && pwd)"
VAULT_PATH="secret/homelab/k8s-agent/${AGENT}"
export VAULT_ADDR="${VAULT_ADDR:-https://vault.meirong.dev}"

[[ "$AGENT" =~ ^svc-agent-[a-z0-9-]+$ ]] || { echo "AGENT 要以 svc-agent- 开头（只含小写字母、数字、-）" >&2; exit 1; }
PROJECT_ID="$(yq '.jwt[0].issuer.audiences[1]' "$REPO/k8s/ansible/files/apiserver/authn.yaml")"
[[ "$PROJECT_ID" =~ ^[0-9]+$ ]] || { echo "读不出 Kubernetes 项目 id（authn.yaml audiences[1]）" >&2; exit 1; }

ENV_FILE="$REPO/zitadel/.env"
# shellcheck source=/dev/null
if [[ -f "$ENV_FILE" ]]; then set -a; source "$ENV_FILE"; set +a; fi
: "${ZITADEL_TOKEN:?set ZITADEL_TOKEN (service-user PAT) or provide zitadel/.env}"
export ZITADEL_TOKEN
vault token lookup >/dev/null 2>&1 || { echo "Vault token 无效：先 just vault login" >&2; exit 1; }

BASE="https://${DOMAIN}/management/v1"
# api METHOD PATH [JSON_BODY]：PAT 经 --variable 从环境变量取，不进 argv。非 2xx 直接失败（-f）。
api() {
  local args=(-fsS -X "$1" "${BASE}$2" --variable %ZITADEL_TOKEN
              --expand-header 'Authorization: Bearer {{ZITADEL_TOKEN}}' -H 'Content-Type: application/json')
  if [[ $# -ge 3 ]]; then curl "${args[@]}" -d "$3"; else curl "${args[@]}"; fi
}
py() { python3 -c "$1" "${@:2}"; }

echo "==> machine user ${AGENT}"
USER_JSON=$(api POST /users/_search "{\"queries\":[{\"userNameQuery\":{\"userName\":\"${AGENT}\",\"method\":\"TEXT_QUERY_METHOD_EQUALS\"}}]}")
USER_ID=$(py 'import json,sys; r=json.loads(sys.argv[1]).get("result") or []; print(r[0]["id"] if r else "")' "$USER_JSON")
DESC="K8s read-only agent identity (homelab repo, docs/plans/2026-12-07-k8s-identity-and-access.md P3)"
if [[ -z "$USER_ID" ]]; then
  USER_ID=$(api POST /users/machine "{\"userName\":\"${AGENT}\",\"name\":\"${AGENT}\",\"description\":\"${DESC}\",\"accessTokenType\":\"ACCESS_TOKEN_TYPE_JWT\"}" \
    | py 'import json,sys; print(json.load(sys.stdin)["userId"])')
  echo "    created ${USER_ID}"
else
  TOKEN_TYPE=$(py 'import json,sys; print((json.loads(sys.argv[1])["result"][0].get("machine") or {}).get("accessTokenType",""))' "$USER_JSON")
  if [[ "$TOKEN_TYPE" != ACCESS_TOKEN_TYPE_JWT ]]; then
    api PUT "/users/${USER_ID}/machine" "{\"name\":\"${AGENT}\",\"description\":\"${DESC}\",\"accessTokenType\":\"ACCESS_TOKEN_TYPE_JWT\"}" >/dev/null
    echo "    ${USER_ID}: access token type ${TOKEN_TYPE:-unset} -> JWT"
  else
    echo "    exists ${USER_ID} (JWT)"
  fi
fi

echo "==> grant in project ${PROJECT_ID}: ${ROLE}"
GRANTS=$(api POST /users/grants/_search "{\"queries\":[{\"userIdQuery\":{\"userId\":\"${USER_ID}\"}}]}")
GRANT_STATE=$(py '
import json, sys
pid, role = sys.argv[2], sys.argv[3]
g = [x for x in (json.loads(sys.argv[1]).get("result") or []) if x.get("projectId") == pid]
if not g: print("missing")
elif sorted(g[0].get("roleKeys") or []) == [role]: print("ok")
else: print("update " + g[0]["id"])' "$GRANTS" "$PROJECT_ID" "$ROLE")
case "$GRANT_STATE" in
  ok) echo "    ok" ;;
  missing) api POST "/users/${USER_ID}/grants" "{\"projectId\":\"${PROJECT_ID}\",\"roleKeys\":[\"${ROLE}\"]}" >/dev/null; echo "    granted" ;;
  update*) api PUT "/users/${USER_ID}/grants/${GRANT_STATE#update }" "{\"roleKeys\":[\"${ROLE}\"]}" >/dev/null; echo "    roles set to [${ROLE}]" ;;
esac

echo "==> client secret in Vault ${VAULT_PATH}"
if vault kv get -field=client_id "$VAULT_PATH" >/dev/null 2>&1 && [[ -z "$ROTATE" ]]; then
  echo "    present (ROTATE=1 to replace)"
else
  umask 077
  SECRET_JSON=$(api PUT "/users/${USER_ID}/secret" '{}')
  # 含 secret 的 JSON 只走 stdin（printf 是 bash 内建，不产生 argv），secret 经管道直进 vault 的 stdin
  CLIENT_ID=$(printf '%s' "$SECRET_JSON" | python3 -c 'import json,sys; print(json.load(sys.stdin)["clientId"])')
  printf '%s' "$SECRET_JSON" | python3 -c 'import json,sys; sys.stdout.write(json.load(sys.stdin)["clientSecret"])' \
    | vault kv put "$VAULT_PATH" client_id="$CLIENT_ID" client_secret=- >/dev/null
  unset SECRET_JSON
  echo "    written (client_id ${CLIENT_ID}); hosts pick it up on the next just k8s-agent-access"
fi
