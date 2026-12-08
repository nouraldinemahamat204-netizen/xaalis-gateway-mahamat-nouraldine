#!/usr/bin/env sh
# Lance Schemathesis contre une passerelle deja demarree (marchand puis administrateur).
set -eu
BASE_URL="${BASE_URL:-http://localhost:8000}"
KEY="${DEMO_SECRET_KEY:-sk_test_de000001_demoKeyNotASecret}"
ADMIN="$(uv run python -m xaalis.admin_token)"
uv run schemathesis run "$BASE_URL/openapi.json" -H "Authorization: Bearer $KEY" \
  --exclude-path-regex '^/v1/admin|/stream$' --max-examples 30 --request-timeout 10
uv run schemathesis run "$BASE_URL/openapi.json" -H "Authorization: Bearer $ADMIN" \
  --include-path-regex '^/v1/admin' --max-examples 30 --request-timeout 10
