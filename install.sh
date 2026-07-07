#!/usr/bin/env bash
# Install the Loop Coach SKILL into Codex / Copilot (and optionally Claude Code)
# skill directories.
#
# Claude Code users should prefer the plugin install (see README) which ALSO
# enables the automatic SessionEnd hook and the /loop-* commands:
#     /plugin marketplace add lazzyms/loop-coach
#     /plugin install loop-coach@loop-coach
#
# Usage:
#     ./install.sh            # symlink the skill (git pull keeps it current)
#     ./install.sh copy       # copy instead of symlink
#     INCLUDE_CLAUDE=1 ./install.sh   # also install the personal Claude skill
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
SKILL_SRC="$HERE/plugins/loop-coach/skills/loop-coach"
[ -f "$SKILL_SRC/SKILL.md" ] || { echo "error: skill not found at $SKILL_SRC"; exit 1; }

MODE="${1:-symlink}"
targets=("$HOME/.codex/skills" "$HOME/.copilot/skills")
[ "${INCLUDE_CLAUDE:-0}" = "1" ] && targets+=("$HOME/.claude/skills")

for dir in "${targets[@]}"; do
  mkdir -p "$dir"
  dst="$dir/loop-coach"
  rm -rf "$dst"
  if [ "$MODE" = "copy" ]; then
    cp -R "$SKILL_SRC" "$dst"
  else
    ln -s "$SKILL_SRC" "$dst"
  fi
  echo "installed skill -> $dst ($MODE)"
done

echo
echo "Done. In Codex or Copilot, say: \"loop coach: review my sessions for loops\","
echo "or run: python3 \"$SKILL_SRC/loopcoach.py\" list --days 3"
