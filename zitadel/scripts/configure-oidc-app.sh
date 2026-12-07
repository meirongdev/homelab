#!/usr/bin/env bash
# Generic, idempotent ZITADEL OIDC client provisioner, via the management REST API.
#
# WHY REST and not the Terraform module: the zitadel TF provider drives the v1
# gRPC API. Native-gRPC *write* responses lose their trailers across the
# Cloudflare edge ("server closed the stream without sending trailers"), and a
# direct/bypass connection fails ZITADEL's instance-host check. REST is plain
# HTTP/JSON — no trailers — and works through the gateway. Same reason SMTP and
# the 被移除的旧 OAuth 脚本 had its own. See
# docs/records/2026-06-07-zitadel-console-grpc-404.md.
#
# Generalises 被移除的旧 OAuth 脚本: creates (idempotently) a WEB OIDC app
# with BASIC client auth in a project (default "Homelab"). On first create it
# prints clientId + clientSecret ONCE and a ready-to-paste `vault kv put`. These
# apps are confidential server-side clients (they hold the secret and exchange
# the auth code themselves) — so WEB + BASIC, exactly like 旧网关的 oauth2-proxy admin.
#
# Config from zitadel/.env (ZITADEL_TOKEN = service-user PAT) or env.
# Optional ZITADEL_ORG_ID targets a specific org (else the token's default org).
#
# Usage:
#   APP_NAME=stirling-pdf \
#   REDIRECT_URIS=https://pdf.meirong.dev/login/oauth2/code/oidc,https://pdf.meirong.dev/login/oauth2/code/zitadel \
#   POST_LOGOUT_URIS=https://pdf.meirong.dev/ \
#   VAULT_PATH=secret/oracle-k3s/stirling-pdf \
#   ./configure-oidc-app.sh
#
# REDIRECT_URIS / POST_LOGOUT_URIS are comma-separated. By default VAULT_PATH only
# shapes the printed helper command and nothing is written.
#
# Optional (all default off; existing callers behave exactly as before):
#   ID_TOKEN_ROLE_ASSERTION=true  put the user's project roles into the ID token
#                                 (needed when the RP authorizes on roles, e.g. Vault)
#   APP_TYPE=native               a public NATIVE client instead of WEB + BASIC: no client secret,
#                                 auth code + PKCE, refresh token and device code grants. For CLIs
#                                 that log in on the user's machine (kubelogin / kubectl). Nothing
#                                 secret is created, so VAULT_PATH / WRITE_VAULT do not apply.
#   DEV_MODE=true                 ZITADEL "development mode": relaxes the https-only rule
#                                 for redirect URIs (only if ZITADEL flags an http://localhost one)
#   WRITE_VAULT=1                 store the new client id/secret in Vault at VAULT_PATH instead
#                                 of printing the secret (secret goes in via stdin). Checked up
#                                 front: refuses to run if Vault is unreachable or VAULT_PATH exists.

set -euo pipefail

DOMAIN="${ZITADEL_DOMAIN:-auth.meirong.dev}"
PROJECT_NAME="${ZITADEL_PROJECT_NAME:-Homelab}"

: "${APP_NAME:?set APP_NAME (e.g. stirling-pdf)}"
: "${REDIRECT_URIS:?set REDIRECT_URIS (comma-separated)}"
POST_LOGOUT_URIS="${POST_LOGOUT_URIS:-}"
VAULT_PATH="${VAULT_PATH:-secret/homelab/${APP_NAME}-oidc}"
ID_TOKEN_ROLE_ASSERTION="${ID_TOKEN_ROLE_ASSERTION:-false}"
DEV_MODE="${DEV_MODE:-false}"
WRITE_VAULT="${WRITE_VAULT:-}"
APP_TYPE="${APP_TYPE:-web}"
case "$APP_TYPE" in web|native) ;; *) echo "APP_TYPE must be web or native" >&2; exit 1 ;; esac
if [[ "$APP_TYPE" == native && -n "$WRITE_VAULT" ]]; then
  echo "APP_TYPE=native has no client secret; drop WRITE_VAULT" >&2; exit 1
fi

# Load zitadel/.env if the vars aren't already exported.
ENV_FILE="$(cd "$(dirname "$0")/.." && pwd)/.env"
# shellcheck source=/dev/null
if [[ -f "$ENV_FILE" ]]; then set -a; source "$ENV_FILE"; set +a; fi

: "${ZITADEL_TOKEN:?set ZITADEL_TOKEN (service-user PAT) or provide zitadel/.env}"

# The client secret is shown exactly once, at creation. Check the Vault side before creating
# anything, so a failure here never leaves an app whose secret has nowhere to go.
if [[ -n "$WRITE_VAULT" ]]; then
  export VAULT_ADDR="${VAULT_ADDR:-https://vault.meirong.dev}"
  vault token lookup >/dev/null
  if vault kv get "$VAULT_PATH" >/dev/null 2>&1; then
    echo "WRITE_VAULT: ${VAULT_PATH} already exists; refusing to overwrite it" >&2
    exit 1
  fi
fi

BASE="https://${DOMAIN}/management/v1"
AUTH=(-H "Authorization: Bearer ${ZITADEL_TOKEN}" -H "Content-Type: application/json")
if [[ -n "${ZITADEL_ORG_ID:-}" ]]; then AUTH+=(-H "x-zitadel-orgid: ${ZITADEL_ORG_ID}"); fi

# --- project -----------------------------------------------------------------
echo "==> finding project '${PROJECT_NAME}' ..."
PROJECTS=$(curl -fsS -X POST "${BASE}/projects/_search" "${AUTH[@]}" -d '{}')
PROJECT_ID=$(printf '%s' "$PROJECTS" | python3 -c "
import json,sys
d=json.load(sys.stdin); name=sys.argv[1]
for p in (d.get('result') or []):
    if p.get('name')==name: print(p.get('id','')); break
" "$PROJECT_NAME" || true)

if [[ -z "${PROJECT_ID:-}" ]]; then
  echo "==> creating project '${PROJECT_NAME}' ..."
  PROJECT_ID=$(curl -fsS -X POST "${BASE}/projects" "${AUTH[@]}" \
    -d "$(python3 -c "import json,sys; print(json.dumps({'name': sys.argv[1]}))" "$PROJECT_NAME")" \
    | python3 -c "import json,sys; print(json.load(sys.stdin)['id'])")
  echo "    created project ${PROJECT_ID}"
else
  echo "    found project ${PROJECT_ID}"
fi

# --- oidc app ----------------------------------------------------------------
echo "==> finding app '${APP_NAME}' ..."
APPS=$(curl -fsS -X POST "${BASE}/projects/${PROJECT_ID}/apps/_search" "${AUTH[@]}" -d '{}')
APP_ID=$(printf '%s' "$APPS" | python3 -c "
import json,sys
d=json.load(sys.stdin); name=sys.argv[1]
for a in (d.get('result') or []):
    if a.get('name')==name: print(a.get('id','')); break
" "$APP_NAME" || true)

if [[ -n "${APP_ID:-}" ]]; then
  CLIENT_ID=$(printf '%s' "$APPS" | python3 -c "
import json,sys
d=json.load(sys.stdin); name=sys.argv[1]
for a in (d.get('result') or []):
    if a.get('name')==name: print((a.get('oidcConfig') or {}).get('clientId','')); break
" "$APP_NAME" || true)
  echo "    found existing app ${APP_ID} (clientId=${CLIENT_ID})"
  echo "    clientSecret is shown only at creation; if lost, regenerate with:"
  echo "      curl -X POST '${BASE}/projects/${PROJECT_ID}/apps/${APP_ID}/oidc_config/_regenerate_clientsecret' \\"
  echo "        -H 'Authorization: Bearer \$ZITADEL_TOKEN' -H 'Content-Type: application/json' -d '{}'"
  exit 0
fi

echo "==> creating OIDC ${APP_TYPE} app '${APP_NAME}' ..."
BODY=$(python3 - "$APP_NAME" "$REDIRECT_URIS" "$POST_LOGOUT_URIS" "$ID_TOKEN_ROLE_ASSERTION" "$DEV_MODE" "$APP_TYPE" <<'PY'
import json,sys
_, name, redirects, logouts, id_token_roles, dev_mode, app_type = sys.argv
def split(s): return [x.strip() for x in s.split(',') if x.strip()]
native = app_type == "native"
print(json.dumps({
  "name": name,
  "redirectUris": split(redirects),
  "postLogoutRedirectUris": split(logouts),
  "responseTypes": ["OIDC_RESPONSE_TYPE_CODE"],
  "grantTypes": ["OIDC_GRANT_TYPE_AUTHORIZATION_CODE", "OIDC_GRANT_TYPE_REFRESH_TOKEN",
                 "OIDC_GRANT_TYPE_DEVICE_CODE"] if native else ["OIDC_GRANT_TYPE_AUTHORIZATION_CODE"],
  "appType": "OIDC_APP_TYPE_NATIVE" if native else "OIDC_APP_TYPE_WEB",
  "authMethodType": "OIDC_AUTH_METHOD_TYPE_NONE" if native else "OIDC_AUTH_METHOD_TYPE_BASIC",
  "accessTokenType": "OIDC_TOKEN_TYPE_BEARER",
  "idTokenRoleAssertion": id_token_roles == "true",
  "devMode": dev_mode == "true",
}))
PY
)
RESP=$(curl -fsS -X POST "${BASE}/projects/${PROJECT_ID}/apps/oidc" "${AUTH[@]}" -d "$BODY")
CLIENT_ID=$(printf '%s' "$RESP" | python3 -c "import json,sys; print(json.load(sys.stdin).get('clientId',''))")
CLIENT_SECRET=$(printf '%s' "$RESP" | python3 -c "import json,sys; print(json.load(sys.stdin).get('clientSecret',''))")

# e.g. an http:// redirect URI on a non-dev-mode web app. The app is created anyway; whether
# ZITADEL then rejects that URI at login time is what decides if DEV_MODE=true is needed.
printf '%s' "$RESP" | python3 -c '
import json, sys
d = json.load(sys.stdin)
if d.get("noneCompliant"):
    print("    WARNING: ZITADEL reports compliance problems for this app:")
    for p in d.get("complianceProblems") or []:
        print("      -", p.get("key", ""), p.get("localizedMessage", ""))
'

if [[ "$APP_TYPE" == native ]]; then
  echo ""
  echo "    created native OIDC app '${APP_NAME}' (clientId=${CLIENT_ID}); public client, no secret"
  exit 0
fi

if [[ -n "$WRITE_VAULT" ]]; then
  printf '%s' "$CLIENT_SECRET" | vault kv put "$VAULT_PATH" oauth_client_id="$CLIENT_ID" oauth_client_secret=- >/dev/null
  echo ""
  echo "    created OIDC app '${APP_NAME}' (clientId=${CLIENT_ID})"
  echo "    credentials stored in Vault ${VAULT_PATH} (oauth_client_id / oauth_client_secret); the secret was not printed"
  exit 0
fi

cat <<EOF

    created OIDC app '${APP_NAME}' — client credentials (shown ONCE):
      client-id     = ${CLIENT_ID}
      client-secret = ${CLIENT_SECRET}

==> store them in Vault for ESO (run from a host with vault access):

  vault kv put ${VAULT_PATH} \\
    oauth_client_id='${CLIENT_ID}' \\
    oauth_client_secret='${CLIENT_SECRET}'

  (merge — if the path already holds other keys, fetch + re-put them too, or use
   'vault kv patch ${VAULT_PATH} oauth_client_id=... oauth_client_secret=...')

ESO then syncs these into the app's K8s Secret. Done.
EOF
