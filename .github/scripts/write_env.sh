#!/usr/bin/env bash
# Writes .env from the SECRETS repository secret (the contents of a .env file)
# and masks every value so no key can appear in the public Actions logs.
set -euo pipefail
printf '%s\n' "${SECRETS_ENV:-}" > .env
while IFS= read -r line; do
  case "$line" in ''|'#'*) continue ;; esac
  value="${line#*=}"
  [ -z "$value" ] && continue
  echo "::add-mask::$value"
  IFS=',' read -ra parts <<< "$value"
  for p in "${parts[@]}"; do [ -n "$p" ] && echo "::add-mask::$p"; done
done < .env
echo "wrote .env with $(grep -c '=' .env || true) entries"
