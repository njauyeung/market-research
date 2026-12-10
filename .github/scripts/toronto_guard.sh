#!/usr/bin/env bash
# Decides whether this run goes ahead.
#
# GitHub cron runs in UTC, so each job has its schedule written twice, one hour
# apart (EST and EDT); the line that doesn't match Toronto time today is skipped.
# A job can have a backup schedule, and the nightly kick-off can dispatch it with
# if_missing=true. Scheduled runs and those dispatches go ahead only if no other
# run of this workflow has started in the last 10 hours, so a night is never run
# twice and, with several triggers, never missed. A plain manual run always runs.
#
# Usage: toronto_guard.sh "<cron that fired>" "<if_missing input>" <EST crons...> -- <EDT crons...>
# Needs GH_TOKEN (actions: read) and GITHUB_REPOSITORY / GITHUB_RUN_ID / GITHUB_WORKFLOW_REF.
set -uo pipefail
fired="$1"; if_missing="$2"; shift 2
est=(); edt=(); side=est
for a in "$@"; do
  if [ "$a" = "--" ]; then side=edt; continue; fi
  if [ "$side" = est ]; then est+=("$a"); else edt+=("$a"); fi
done
offset=$(TZ=America/Toronto date +%z)

go() { echo "run=true" >> "$GITHUB_OUTPUT"; exit 0; }
skip() { echo "run=false" >> "$GITHUB_OUTPUT"; echo "Skipping: $1"; exit 0; }

# another real run of this workflow in the last 10 hours?
other_run() { python3 "$(dirname "$0")/other_run.py"; }

# GitHub can fire a schedule many hours late. A nightly run that starts during
# the trading day would store half-day bars and publish a mid-session report;
# one that starts in the evening is filed under that day's date (overwriting the
# morning's report) and then blocks the real overnight run. So automatic starts
# (schedules, if_missing dispatches) only go ahead between midnight and 9 am
# Toronto. A plain manual run is never held back.
hour=$((10#$(TZ=America/Toronto date +%H)))
in_day() { [ "$hour" -ge 9 ]; }

if [ -z "$fired" ]; then
  # manual run: always goes ahead unless it was asked to fill a missed night only
  if [ "$if_missing" = "true" ]; then
    in_day && skip "automatic start outside midnight-9 am ($hour:00 Toronto)"
    [ "$(other_run)" -gt 0 ] && skip "a run already started tonight"
  fi
  go
fi

mine=("${est[@]}"); [ "$offset" = "-0400" ] && mine=("${edt[@]}")
match=no
for c in "${mine[@]}"; do [ "$fired" = "$c" ] && match=yes; done
[ "$match" = yes ] || skip "'$fired' is not today's Toronto-time trigger (offset $offset)"
in_day && skip "schedule fired late, outside midnight-9 am ($hour:00 Toronto)"

# every schedule (main or backup) runs only if tonight's run hasn't started yet
if [ "$(other_run)" -gt 0 ]; then skip "a run already started tonight"; fi
go
