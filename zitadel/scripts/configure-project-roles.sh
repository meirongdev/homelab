#!/usr/bin/env bash
# Idempotent ZITADEL project roles + project auth settings + one user grant, via the
# management REST API (REST, not Terraform: see the header of configure-oidc-app.sh).
#
# Ensures:
#   - project PROJECT_NAME exists (created if missing)
#   - projectRoleAssertion = ROLE_ASSERTION ("Assert Roles on Authentication")
#     projectRoleCheck     = ROLE_CHECK     ("Check authorization on Authentication":
#                                            a user with no grant in the project is refused at login)
#   - every role key in ROLES exists (display name = key)
#   - optional: user GRANT_USER (exact userName, e.g. zitadel-admin@zitadel.auth.meirong.dev) holds exactly
#     GRANT_ROLES in this project
#
# Prints the org id + primary domain at the end. Vault's OIDC roles match the roles claim with
# a JSON pointer that needs the org id: /urn:zitadel:iam:org:project:roles/<role>/<orgId>
#
# Usage (repo root; ZITADEL_TOKEN comes from zitadel/terraform/.env):
#   PROJECT_NAME=Vault ROLES=vault-admin,vault-operator ROLE_ASSERTION=true ROLE_CHECK=true \
#   GRANT_USER=zitadel-admin@zitadel.auth.meirong.dev GRANT_ROLES=vault-admin \
#     ./zitadel/scripts/configure-project-roles.sh
#
# Context: docs/plans/2026-12-02-vault-oidc-and-dynamic-db-creds.md

set -euo pipefail

DOMAIN="${ZITADEL_DOMAIN:-auth.meirong.dev}"
: "${PROJECT_NAME:?set PROJECT_NAME (e.g. Vault)}"
: "${ROLES:?set ROLES (comma-separated role keys)}"
ROLE_ASSERTION="${ROLE_ASSERTION:-false}"
ROLE_CHECK="${ROLE_CHECK:-false}"
GRANT_USER="${GRANT_USER:-}"
GRANT_ROLES="${GRANT_ROLES:-}"

ENV_FILE="$(cd "$(dirname "$0")/../terraform" && pwd)/.env"
# shellcheck source=/dev/null
if [[ -f "$ENV_FILE" ]]; then set -a; source "$ENV_FILE"; set +a; fi

: "${ZITADEL_TOKEN:?set ZITADEL_TOKEN (service-user PAT) or provide zitadel/terraform/.env}"

BASE="https://${DOMAIN}/management/v1"
AUTH=(-H "Authorization: Bearer ${ZITADEL_TOKEN}" -H "Content-Type: application/json")
if [[ -n "${ZITADEL_ORG_ID:-}" ]]; then AUTH+=(-H "x-zitadel-orgid: ${ZITADEL_ORG_ID}"); fi

# api METHOD PATH [JSON_BODY] -> response body on stdout; non-2xx aborts the script (curl -f).
api() {
  local method="$1" path="$2"
  if [[ $# -ge 3 ]]; then
    curl -fsS -X "$method" "${BASE}${path}" "${AUTH[@]}" -d "$3"
  else
    curl -fsS -X "$method" "${BASE}${path}" "${AUTH[@]}"
  fi
}

# --- project -----------------------------------------------------------------
echo "==> project '${PROJECT_NAME}' ..."
PROJECT_ID=$(api POST /projects/_search '{}' | python3 -c '
import json, sys
name = sys.argv[1]
for p in (json.load(sys.stdin).get("result") or []):
    if p.get("name") == name:
        print(p.get("id", ""))
        break
' "$PROJECT_NAME")

if [[ -z "$PROJECT_ID" ]]; then
  BODY=$(python3 -c '
import json, sys
name, ra, rc = sys.argv[1:4]
print(json.dumps({"name": name, "projectRoleAssertion": ra == "true", "projectRoleCheck": rc == "true"}))
' "$PROJECT_NAME" "$ROLE_ASSERTION" "$ROLE_CHECK")
  PROJECT_ID=$(api POST /projects "$BODY" | python3 -c 'import json, sys; print(json.load(sys.stdin)["id"])')
  echo "    created ${PROJECT_ID} (roleAssertion=${ROLE_ASSERTION}, roleCheck=${ROLE_CHECK})"
else
  echo "    found ${PROJECT_ID}"
  # Only PUT when something differs: ZITADEL answers an unchanged update with an error.
  # The PUT carries the current values of the fields this script does not manage
  # (hasProjectCheck, privateLabelingSetting) so they are not reset to defaults.
  BODY=$(api GET "/projects/${PROJECT_ID}" | python3 -c '
import json, sys
p = json.load(sys.stdin)["project"]
want_ra, want_rc = sys.argv[1] == "true", sys.argv[2] == "true"
if bool(p.get("projectRoleAssertion")) == want_ra and bool(p.get("projectRoleCheck")) == want_rc:
    sys.exit(0)
print(json.dumps({
    "name": p["name"],
    "projectRoleAssertion": want_ra,
    "projectRoleCheck": want_rc,
    "hasProjectCheck": bool(p.get("hasProjectCheck")),
    "privateLabelingSetting": p.get("privateLabelingSetting", "PRIVATE_LABELING_SETTING_UNSPECIFIED"),
}))
' "$ROLE_ASSERTION" "$ROLE_CHECK")
  if [[ -n "$BODY" ]]; then
    api PUT "/projects/${PROJECT_ID}" "$BODY" >/dev/null
    echo "    updated settings (roleAssertion=${ROLE_ASSERTION}, roleCheck=${ROLE_CHECK})"
  else
    echo "    settings unchanged"
  fi
fi

# --- roles -------------------------------------------------------------------
echo "==> roles ..."
EXISTING=$(api POST "/projects/${PROJECT_ID}/roles/_search" '{}' | python3 -c '
import json, sys
print("\n".join(r.get("key", "") for r in (json.load(sys.stdin).get("result") or [])))
')
IFS=',' read -r -a WANT_ROLES <<<"$ROLES"
for role in "${WANT_ROLES[@]}"; do
  if grep -qxF -- "$role" <<<"$EXISTING"; then
    echo "    ${role}: exists"
  else
    BODY=$(python3 -c 'import json, sys; print(json.dumps({"roleKey": sys.argv[1], "displayName": sys.argv[1]}))' "$role")
    api POST "/projects/${PROJECT_ID}/roles" "$BODY" >/dev/null
    echo "    ${role}: created"
  fi
done

# --- user grant --------------------------------------------------------------
if [[ -n "$GRANT_USER" ]]; then
  echo "==> grant for user '${GRANT_USER}' ..."
  BODY=$(python3 -c '
import json, sys
print(json.dumps({"queries": [{"userNameQuery": {"userName": sys.argv[1], "method": "TEXT_QUERY_METHOD_EQUALS"}}]}))
' "$GRANT_USER")
  USER_ID=$(api POST /users/_search "$BODY" | python3 -c '
import json, sys
r = json.load(sys.stdin).get("result") or []
print(r[0]["id"] if len(r) == 1 else "")
')
  if [[ -z "$USER_ID" ]]; then
    echo "    user '${GRANT_USER}' not found (or more than one match)" >&2
    exit 1
  fi

  BODY=$(python3 -c '
import json, sys
print(json.dumps({"queries": [{"userIdQuery": {"userId": sys.argv[1]}}, {"projectIdQuery": {"projectId": sys.argv[2]}}]}))
' "$USER_ID" "$PROJECT_ID")
  # -> "<grantId> <role,role,...>" for an existing grant, empty when there is none
  CURRENT=$(api POST /users/grants/_search "$BODY" | python3 -c '
import json, sys
r = json.load(sys.stdin).get("result") or []
if r:
    print(r[0]["id"], ",".join(sorted(r[0].get("roleKeys") or [])))
')
  WANT_JSON=$(python3 -c 'import json, sys; print(json.dumps(sorted(x for x in sys.argv[1].split(",") if x)))' "$GRANT_ROLES")
  WANT_CSV=$(python3 -c 'import json, sys; print(",".join(json.loads(sys.argv[1])))' "$WANT_JSON")

  if [[ -z "$CURRENT" ]]; then
    BODY=$(python3 -c 'import json, sys; print(json.dumps({"projectId": sys.argv[1], "roleKeys": json.loads(sys.argv[2])}))' "$PROJECT_ID" "$WANT_JSON")
    api POST "/users/${USER_ID}/grants" "$BODY" >/dev/null
    echo "    granted: ${WANT_CSV}"
  else
    GRANT_ID="${CURRENT%% *}"
    HAVE_CSV="${CURRENT#* }"
    if [[ "$HAVE_CSV" == "$WANT_CSV" ]]; then
      echo "    unchanged: ${HAVE_CSV}"
    else
      BODY=$(python3 -c 'import json, sys; print(json.dumps({"roleKeys": json.loads(sys.argv[1])}))' "$WANT_JSON")
      api PUT "/users/${USER_ID}/grants/${GRANT_ID}" "$BODY" >/dev/null
      echo "    updated: ${HAVE_CSV} -> ${WANT_CSV}"
    fi
  fi
fi

# --- org (for Vault bound_claims) --------------------------------------------
api GET /orgs/me | python3 -c '
import json, sys
o = json.load(sys.stdin)["org"]
print("==> org id = %s  (primary domain %s)" % (o["id"], o.get("primaryDomain", "")))
'
echo "    project id = ${PROJECT_ID}"
