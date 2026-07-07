# Loop Coach

**Loop Coach reviews your own Claude Code and Codex sessions and tells you where a
loop would have made them faster or higher-quality — then hands you the exact
command to set that loop up next time.**

It runs silently after each session, keeps a running, state-aware HTML report,
and never nags you twice about something you already dismissed.

Built on the loop taxonomy from the Claude Code team's article
[*Getting started with loops*](https://x.com/ClaudeDevs/article/2074208949205881033)
(by [@delba_oliveira](https://x.com/delba_oliveira)).

---

## The idea

A **loop** is an agent repeating cycles of work until a stop condition is met.
Most people drive every task by hand, one prompt at a time, even when part of the
work could be handed off. Loop Coach finds those hand-off opportunities in your
actual session history and maps each to one of four loop types:

| Loop | You hand off | Use it when | Reach for |
|---|---|---|---|
| **Turn-based** | the *check* | you are exploring or deciding | a custom verification **skill** |
| **Goal-based** | the *stop condition* | you know what "done" looks like and can measure it | `/goal` |
| **Time-based** | the *trigger* | work recurs, or you must poll an external system | `/loop`, `/schedule` |
| **Proactive** | the *prompt* | recurring, well-defined streams (triage, migrations) | all of the above + dynamic workflows |

The point is not to wrap everything in a loop. A clean one-off gets a "no loop
needed" and nothing more. The value is catching the tasks where *you* were the
bottleneck.

## What you get

- **Silent per-session analysis.** A Claude Code `SessionEnd` hook or Codex
  `Stop` hook analyzes sessions in the background. Claude uses a cheap fast
  model by default; Codex uses your configured model unless `LOOP_COACH_MODEL`
  is set. Trivial sessions are skipped.
- **A running HTML report** at `~/.loop-coach/report.html` — open suggestions
  grouped by loop type, each with the transcript evidence, a copy-paste setup
  command, and a guardrail; plus tiles for open / adopted / dismissed / seen.
- **State-aware suggestions.** A suggestion you dismiss stays dismissed. One you
  adopt moves to "loops you now run". The same pattern seen again just bumps a
  counter instead of duplicating — enforced in the store, not just the prompt.
- **Four Claude Code commands** to read and curate: `/loop-report`,
  `/loop-review`, `/loop-dismiss`, `/loop-adopt`.

## Install

### Claude Code (hook + commands + skill)

```
/plugin marketplace add lazzyms/loop-coach
/plugin install loop-coach@loop-coach
```

Restart Claude Code so the plugin, its `SessionEnd` hook, and the `/loop-*`
commands load. That is all — analysis now happens automatically after each
session.

Optional backstop for skipped backlog (matches cadence to how often you'll act
on it):

```
/schedule every weekday 6pm: run /loop-review --days 1
```

### Codex (hook + skill)

```
codex plugin marketplace add lazzyms/loop-coach
codex plugin add loop-coach@loop-coach
```

Start a new Codex session so the plugin skill and `Stop` hook load. Codex does
not load the Claude Code `/loop-*` slash commands, but the hook updates the same
`~/.loop-coach/report.html` report and you can still run the helper directly:

```bash
PY=$(find ~/.codex/plugins/cache -path '*/loop-coach/skills/loop-coach/loopcoach.py' -print -quit)
python3 "$PY" report
```

### Skill-only install for Codex or GitHub Copilot CLI

Use this if you only want the skill without the Codex hook, or for Copilot,
which reads `SKILL.md` skills but not this plugin hook. Clone and run the
installer:

```bash
git clone https://github.com/lazzyms/loop-coach.git
cd loop-coach
./install.sh            # symlinks the skill into ~/.codex/skills and ~/.copilot/skills
```

Then in Codex or Copilot, say **"loop coach: review my sessions for loops"**,
or run the helper directly:

```bash
python3 ~/.codex/skills/loop-coach/loopcoach.py list --days 3
python3 ~/.codex/skills/loop-coach/loopcoach.py digest <transcript.jsonl>
```

`install.sh copy` copies instead of symlinking; `INCLUDE_CLAUDE=1 ./install.sh`
also installs the personal skill for Claude Code (use this only if you did **not**
install the plugin, to avoid a duplicate).

## Claude Code commands

| Command | Does |
|---|---|
| `/loop-report` | Render + show open suggestions grouped by loop type. Read-only. |
| `/loop-review [--days N]` | Analyze recent sessions now. Also the right target for a daily `/schedule`. |
| `/loop-dismiss <id> …` | Mark suggestions dismissed so they stop resurfacing. |
| `/loop-adopt <id> …` | Mark suggestions adopted once you've set the loop up. |

## The helper (`loopcoach.py`)

Pure-Python, stdlib only, tool-agnostic. It does the deterministic work so the
model spends tokens on judgment.

```
list                 recent sessions across both tools (newest first)
digest   <path>      compact, loop-relevant digest of one transcript
gate     <path>      exit 0 if a session is worth analyzing, 1 if trivial/self
sweep                transcript paths not yet ingested (newest first)
store-show           dump stored suggestions (for the model to read)
upsert   <json|->    add/update one suggestion (dedups, preserves your status)
status   <id> <s>    set status: open | discarded | adopted
mark-ingested <p..>  record transcripts as seen
render               (re)write the HTML report
report               text summary of open suggestions
```

## How it works

A `SessionEnd` hook is a shell command — it cannot run the model cheaply inline.
So the hook launches a **backgrounded, headless `claude -p`** pass that runs the
skill's *Automated ingest* procedure. That design has two traps, both handled:

1. The analysis run is itself a Claude session, so its own `SessionEnd` would
   re-fire the hook. An env flag (`LOOP_COACH_ANALYZING`) short-circuits it, and
   `gate`/`sweep` skip any transcript whose first line is the ingest marker.
2. Running inline would stall session close, and running on the default model
   would overpay. The pass is backgrounded + `disown`ed, gated against trivial
   sessions, and routed to a fast/cheap model.

State lives in `~/.loop-coach/store.json`. `upsert` matches by fingerprint
(tool + project + loop type + title slug) and **never reopens a status you set** —
so re-running is idempotent and dismissed patterns never come back.

## Configuration

| Env var | Effect |
|---|---|
| `LOOP_COACH_DISABLE=1` | Skip the hook for a session. |
| `LOOP_COACH_MODEL=<id>` | Model for the ingest pass (default `claude-haiku-4-5-20251001`). |
| `LOOP_COACH_DIR=<path>` | Where the store, report, and hook log live (default `~/.loop-coach`). |

Hook activity is logged to `~/.loop-coach/hook.log`.

## Cost & privacy

The per-session analysis runs a real (small) model call after each non-trivial
session. It is cheap but not free; if you prefer, disable the hook and rely on a
daily `/schedule` of `/loop-review` instead.

Loop Coach reads your local session transcripts (`~/.claude/projects`,
`~/.codex/sessions`) and writes only to `~/.loop-coach`. Nothing is uploaded
anywhere; the only outbound calls are the model calls you already make with your
agent.

## License

MIT © 2026 Maulik Sompura. See [LICENSE](LICENSE).
