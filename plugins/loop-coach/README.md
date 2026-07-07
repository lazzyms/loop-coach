# loop-coach (Claude Code plugin)

See the [repository README](../../README.md) for what Loop Coach is, how it
works, and how to install it.

This plugin bundles:

- a **`SessionEnd` hook** (`hooks/session-end.sh`) that analyzes each finished
  session in the background on a cheap model, guarded against recursion and
  trivial sessions;
- the **`/loop-report`, `/loop-review`, `/loop-dismiss`, `/loop-adopt`**
  commands;
- the **`loop-coach` skill** (`skills/loop-coach/`) with the `loopcoach.py`
  helper that does all deterministic parsing, state, and HTML rendering.
