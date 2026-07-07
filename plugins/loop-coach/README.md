# loop-coach (Claude Code and Codex plugin)

See the [repository README](../../README.md) for what Loop Coach is, how it
works, and how to install it.

This plugin bundles:

- a **Claude Code `SessionEnd` hook** (`hooks/session-end.sh`) and a **Codex
  `Stop` hook** (`hooks/codex-hooks.json`) that analyze sessions in the
  background, guarded against recursion and trivial sessions;
- the **`/loop-report`, `/loop-review`, `/loop-dismiss`, `/loop-adopt`**
  commands for Claude Code;
- the **`loop-coach` skill** (`skills/loop-coach/`) with the `loopcoach.py`
  helper that does all deterministic parsing, state, and HTML rendering.
