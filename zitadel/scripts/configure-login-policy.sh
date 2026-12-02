#!/usr/bin/env bash
# Idempotent MFA switches on the instance-default login policy, via the admin REST API
# (REST, not Terraform: see the header of configure-oidc-app.sh). Same policy object that
# configure-github-idp.sh attaches the GitHub IdP to.
#
#   FORCE_MFA=true             a second factor is required (no "skip" at the MFA setup prompt)
#   FORCE_MFA_LOCAL_ONLY=true  ...but only for username/password logins; logins through an
#                              external IdP (GitHub) rely on that IdP's own 2FA
#
# Every other field is read back and sent unchanged: the PUT replaces the whole policy, so
# anything left out would silently fall back to its default. Unchanged policy = no PUT
# (ZITADEL answers a no-op update with an error).
#
# Usage (repo root; ZITADEL_TOKEN comes from zitadel/terraform/.env, needs IAM_OWNER):
#   FORCE_MFA=true FORCE_MFA_LOCAL_ONLY=true ./zitadel/scripts/configure-login-policy.sh
#
# Why: Vault's human login now goes through ZITADEL and vault-admin is nearly root
#      (docs/decisions/vault-human-access-oidc.md).

set -euo pipefail

DOMAIN="${ZITADEL_DOMAIN:-auth.meirong.dev}"
: "${FORCE_MFA:?set FORCE_MFA=true|false}"
: "${FORCE_MFA_LOCAL_ONLY:?set FORCE_MFA_LOCAL_ONLY=true|false}"

ENV_FILE="$(cd "$(dirname "$0")/../terraform" && pwd)/.env"
# shellcheck source=/dev/null
if [[ -f "$ENV_FILE" ]]; then set -a; source "$ENV_FILE"; set +a; fi

: "${ZITADEL_TOKEN:?set ZITADEL_TOKEN (service-user PAT) or provide zitadel/terraform/.env}"

BASE="https://${DOMAIN}/admin/v1"
AUTH=(-H "Authorization: Bearer ${ZITADEL_TOKEN}" -H "Content-Type: application/json")

echo "==> instance login policy ..."
CURRENT=$(curl -fsS "${BASE}/policies/login" "${AUTH[@]}")

BODY=$(printf '%s' "$CURRENT" | python3 -c '
import json, sys
p = json.load(sys.stdin)["policy"]
want_force, want_local = sys.argv[1] == "true", sys.argv[2] == "true"
have_force, have_local = bool(p.get("forceMfa")), bool(p.get("forceMfaLocalOnly"))
print("    now: forceMfa=%s forceMfaLocalOnly=%s" % (have_force, have_local), file=sys.stderr)
if (have_force, have_local) == (want_force, want_local):
    sys.exit(0)
keep = ["allowUsernamePassword", "allowRegister", "allowExternalIdp", "passwordlessType",
        "hidePasswordReset", "ignoreUnknownUsernames", "defaultRedirectUri",
        "passwordCheckLifetime", "externalLoginCheckLifetime", "mfaInitSkipLifetime",
        "secondFactorCheckLifetime", "multiFactorCheckLifetime", "allowDomainDiscovery",
        "disableLoginWithEmail", "disableLoginWithPhone"]
body = {k: p[k] for k in keep if k in p}
body["forceMfa"] = want_force
body["forceMfaLocalOnly"] = want_local
print(json.dumps(body))
' "$FORCE_MFA" "$FORCE_MFA_LOCAL_ONLY")

if [[ -z "$BODY" ]]; then
  echo "    unchanged"
  exit 0
fi

curl -fsS -X PUT "${BASE}/policies/login" "${AUTH[@]}" -d "$BODY" >/dev/null
curl -fsS "${BASE}/policies/login" "${AUTH[@]}" | python3 -c '
import json, sys
p = json.load(sys.stdin)["policy"]
print("    updated: forceMfa=%s forceMfaLocalOnly=%s" % (bool(p.get("forceMfa")), bool(p.get("forceMfaLocalOnly"))))
'
