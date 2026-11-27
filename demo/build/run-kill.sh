#!/bin/bash
# Real kill-switch run: start PR Sentry on a demo target repo whose test
# suite has one slow test (6s), drop the STOP file ~3s in (mid test run),
# and capture the monitor output + exit code.
set -u
DEMO=~/workspace/agentware/demo/build
cd ~/workspace/agentware/pr-sentry
rm -f "$DEMO/STOP-kill"
: > "$DEMO/run-kill.log"
( sleep 3; touch "$DEMO/STOP-kill" ) &
python3 src/main.py \
  --inbox "$DEMO/inbox-slow" \
  --repo "$DEMO/target-repo-slow" \
  --out "$DEMO/runs-kill" \
  --traces "$DEMO/traces-kill" \
  --stop-file "$DEMO/STOP-kill" >> "$DEMO/run-kill.log" 2>&1
echo "agent exit code: $?" >> "$DEMO/run-kill.log"
cat "$DEMO/run-kill.log"
echo "--- halt event in trace ---"
grep -h '"halt"' "$DEMO"/traces-kill/*.jsonl || echo "NO HALT EVENT FOUND"
