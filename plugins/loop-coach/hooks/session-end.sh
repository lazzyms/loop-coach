#!/usr/bin/env bash
# Loop Coach — SessionEnd hook.
# On session end, analyze the finished session (plus any un-ingested backlog
# across Claude Code + Codex) for loop opportunities, via a BACKGROUNDED,
# recursion-guarded, cheap-model headless Claude run. Returns immediately so
# session close is never blocked. All heavy work happens detached.
set -u

# Opt-out + recursion guard. The analysis pass is itself a Claude session whose
# own SessionEnd would re-fire this hook — LOOP_COACH_ANALYZING short-circuits it.
[ "${LOOP_COACH_DISABLE:-}" = "1" ] && exit 0
[ "${LOOP_COACH_ANALYZING:-}" = "1" ] && exit 0

INPUT="$(cat)"
ROOT="${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
PY="$ROOT/skills/loop-coach/loopcoach.py"
[ -f "$PY" ] || exit 0

CLAUDE="$(command -v claude || true)"
[ -n "$CLAUDE" ] || exit 0

DIR="${LOOP_COACH_DIR:-$HOME/.loop-coach}"
mkdir -p "$DIR"
LOG="$DIR/hook.log"

TP="$(printf '%s' "$INPUT" | python3 -c 'import sys, json
try:
    print(json.loads(sys.stdin.read()).get("transcript_path", ""))
except Exception:
    print("")' 2>/dev/null)"

# Gate the trigger: skip trivial sessions and Loop Coach'"'"'s own ingest sessions.
if [ -n "$TP" ] && [ -f "$TP" ]; then
  python3 "$PY" gate "$TP" >>"$LOG" 2>&1 || exit 0
fi

# Batch = trigger transcript + un-ingested backlog (both tools, capped in sweep).
BATCH="$(python3 "$PY" sweep --days 3 --limit 8 2>>"$LOG")"
[ -n "$TP" ] && BATCH="$(printf '%s\n%s' "$TP" "$BATCH")"
BATCH="$(printf '%s\n' "$BATCH" | awk 'NF && !seen[$0]++')"
[ -n "$BATCH" ] || exit 0

MODEL="${LOOP_COACH_MODEL:-claude-haiku-4-5-20251001}"
COUNT="$(printf '%s\n' "$BATCH" | grep -c .)"
PROMPT="[loop-coach ingest] Non-interactively run the loop-coach skill's \"Automated ingest\" procedure over the transcripts listed below, then render the report. Do not ask questions and make no edits outside the loop-coach store. Transcripts:
$BATCH"

echo "$(date '+%F %T') dispatch count=$COUNT model=$MODEL" >>"$LOG"
LOOP_COACH_ANALYZING=1 nohup "$CLAUDE" -p "$PROMPT" \
  --permission-mode bypassPermissions \
  --model "$MODEL" \
  >>"$LOG" 2>&1 &
disown 2>/dev/null || true
exit 0
