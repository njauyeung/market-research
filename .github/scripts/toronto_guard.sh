#!/usr/bin/env bash
# GitHub cron runs in UTC. Each workflow has two cron lines one hour apart;
# this keeps the one that matches Toronto time today (EST or EDT) and skips the other.
# Usage: toronto_guard.sh "<cron that fired>" "<cron for EST>" "<cron for EDT>"
fired="$1"; est="$2"; edt="$3"
offset=$(TZ=America/Toronto date +%z)
if [ -z "$fired" ]; then echo "run=true" >> "$GITHUB_OUTPUT"; exit 0; fi   # manual run
if { [ "$offset" = "-0500" ] && [ "$fired" = "$est" ]; } || { [ "$offset" = "-0400" ] && [ "$fired" = "$edt" ]; }; then
  echo "run=true" >> "$GITHUB_OUTPUT"
else
  echo "run=false" >> "$GITHUB_OUTPUT"; echo "Skipping: '$fired' is not the Toronto-time trigger today (offset $offset)"
fi
