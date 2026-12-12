#!/usr/bin/env bash
# Print the id of the KV namespace "fr165-relay-FEED".
# Usage: kv_namespace_id.sh [--create]
# Env: CLOUDFLARE_API_TOKEN, CLOUDFLARE_ACCOUNT_ID
set -euo pipefail

TITLE="fr165-relay-FEED"
BASE="https://api.cloudflare.com/client/v4/accounts/${CLOUDFLARE_ACCOUNT_ID:?CLOUDFLARE_ACCOUNT_ID not set}/storage/kv/namespaces"
: "${CLOUDFLARE_API_TOKEN:?CLOUDFLARE_API_TOKEN not set}"
CREATE=0
[ "${1:-}" = "--create" ] && CREATE=1

fail() { echo "::error::$1" >&2; exit 1; }

resp=$(curl -sS --max-time 15 -H "Authorization: Bearer $CLOUDFLARE_API_TOKEN" "$BASE?per_page=100") \
  || fail "KV namespace list request failed"
[ "$(echo "$resp" | jq -r '.success')" = "true" ] || fail "KV namespace list failed: $(echo "$resp" | jq -c '.errors')"

id=$(echo "$resp" | jq -r --arg t "$TITLE" '[.result[] | select(.title==$t) | .id][0] // empty')
if [ -n "$id" ]; then
  echo "$id"
  exit 0
fi

[ "$CREATE" = 1 ] || fail "KV namespace $TITLE does not exist (run with --create)"

resp=$(curl -sS --max-time 15 -X POST -H "Authorization: Bearer $CLOUDFLARE_API_TOKEN" \
  -H "Content-Type: application/json" -d "{\"title\":\"$TITLE\"}" "$BASE") \
  || fail "KV namespace create request failed"
[ "$(echo "$resp" | jq -r '.success')" = "true" ] || fail "KV namespace create failed: $(echo "$resp" | jq -c '.errors')"
id=$(echo "$resp" | jq -r '.result.id // empty')
[ -n "$id" ] || fail "KV namespace create returned no id"
echo "$id"
