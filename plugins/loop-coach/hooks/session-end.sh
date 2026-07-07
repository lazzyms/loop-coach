#!/usr/bin/env bash
# Loop Coach — lifecycle hook.
# Claude Code fires this on SessionEnd. Codex fires it on Stop, so Codex waits
# briefly for the rollout file to go idle before dispatching analysis. Heavy
# work is always detached.
set -u

# Opt-out + recursion guard. The analysis pass is itself a Claude session whose
# own lifecycle hooks would re-fire this hook, so LOOP_COACH_ANALYZING exits.
[ "${LOOP_COACH_DISABLE:-}" = "1" ] && exit 0
[ "${LOOP_COACH_ANALYZING:-}" = "1" ] && exit 0

INPUT="$(cat)"
ROOT="${CLAUDE_PLUGIN_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
PY="$ROOT/skills/loop-coach/loopcoach.py"
[ -f "$PY" ] || exit 0

DIR="${LOOP_COACH_DIR:-$HOME/.loop-coach}"
mkdir -p "$DIR"
LOG="$DIR/hook.log"

TP="$(printf '%s' "$INPUT" | python3 -c 'import sys, json
try:
    print(json.loads(sys.stdin.read()).get("transcript_path", ""))
except Exception:
    print("")' 2>/dev/null)"

IS_CODEX=0
[ -n "${PLUGIN_DATA:-}" ] && [ -z "${COPILOT_PLUGIN_DATA:-}" ] && IS_CODEX=1

file_size() {
  python3 - "$1" <<'PY' 2>/dev/null
import os
import sys

try:
    print(os.path.getsize(sys.argv[1]))
except OSError:
    print("")
PY
}

if [ "$IS_CODEX" = "1" ] && [ "${LOOP_COACH_IDLE_DISPATCH:-}" != "1" ]; then
  IDLE_SECONDS="${LOOP_COACH_CODEX_IDLE_SECONDS:-90}"
  START_SIZE=""
  [ -n "$TP" ] && [ -f "$TP" ] && START_SIZE="$(file_size "$TP")"
  (
    sleep "$IDLE_SECONDS"
    if [ -n "$TP" ] && [ -f "$TP" ] && [ -n "$START_SIZE" ]; then
      [ "$(file_size "$TP")" = "$START_SIZE" ] || exit 0
    fi
    printf '%s' "$INPUT" | LOOP_COACH_IDLE_DISPATCH=1 bash "$0"
  ) >>"$LOG" 2>&1 &
  disown 2>/dev/null || true
  exit 0
fi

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

if [ "$IS_CODEX" = "1" ]; then
  CODEX="$(command -v codex || true)"
  [ -n "$CODEX" ] || exit 0
  echo "$(date '+%F %T') dispatch runner=codex count=$COUNT model=${LOOP_COACH_MODEL:-default}" >>"$LOG"
  if [ -n "${LOOP_COACH_MODEL:-}" ]; then
    LOOP_COACH_ANALYZING=1 nohup "$CODEX" exec \
      --skip-git-repo-check \
      --ephemeral \
      --ask-for-approval never \
      --sandbox danger-full-access \
      --model "$LOOP_COACH_MODEL" \
      "$PROMPT" \
      >>"$LOG" 2>&1 &
  else
    LOOP_COACH_ANALYZING=1 nohup "$CODEX" exec \
      --skip-git-repo-check \
      --ephemeral \
      --ask-for-approval never \
      --sandbox danger-full-access \
      "$PROMPT" \
      >>"$LOG" 2>&1 &
  fi
else
  CLAUDE="$(command -v claude || true)"
  [ -n "$CLAUDE" ] || exit 0
  MODEL="${LOOP_COACH_MODEL:-claude-haiku-4-5-20251001}"
  echo "$(date '+%F %T') dispatch runner=claude count=$COUNT model=$MODEL" >>"$LOG"
  LOOP_COACH_ANALYZING=1 nohup "$CLAUDE" -p "$PROMPT" \
    --permission-mode bypassPermissions \
    --model "$MODEL" \
    >>"$LOG" 2>&1 &
fi
disown 2>/dev/null || true
exit 0
