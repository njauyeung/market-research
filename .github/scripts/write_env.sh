#!/usr/bin/env bash
# Writes .env from the SECRETS repository secret (the contents of a .env file)
# and masks every value so no key can appear in the public Actions logs.
set -euo pipefail
printf '%s\n' "${SECRETS_ENV:-}" > .env
while IFS= read -r line; do
  case "$line" in ''|'#'*) continue ;; esac
  value="${line#*=}"
  [ -z "$value" ] && continue
  # short values (flags like 1/true) aren't secrets; masking them garbles the logs
  if [ ${#value} -ge 6 ]; then echo "::add-mask::$value"; fi
  IFS=',' read -ra parts <<< "$value"
  for p in "${parts[@]}"; do if [ ${#p} -ge 6 ]; then echo "::add-mask::$p"; fi; done
done < .env
echo "wrote .env with $(grep -c '=' .env || true) entries"
