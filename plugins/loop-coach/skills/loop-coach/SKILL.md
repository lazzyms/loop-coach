---
name: loop-coach
description: >-
  Review recent Claude Code and Codex sessions and report where a loop would
  have made them faster or higher-quality — turn-based verification skills,
  goal-based /goal, time-based /loop and /schedule, or proactive routines and
  dynamic workflows — each with copy-paste steps to set that loop up for
  similar tasks next time. Use when the user says "loop coach", "review my
  sessions", "loop retro", "how could this session have used loops", "analyze
  my sessions for loop opportunities", or wants a retrospective on their agent
  sessions.
---

# Loop Coach

Read the user's own Claude Code / Codex session transcripts, judge each against
the four loop types below, and hand back a report: for every session, whether a
loop would have helped, the transcript evidence, and the exact command or skill
stub to set that loop up next time. The point is not to praise loops — it is to
find the one piece of each task where the user was the bottleneck and hand it
off. Sessions that were already well-scoped get a one-line "no loop needed" and
nothing more.

The helper `loopcoach.py` (in this skill's directory) does the deterministic
work — locating transcripts, filtering injected noise, pre-computing loop
signals, deduping against a persistent store, and rendering the HTML report — so
your tokens go to judgment, not JSONL parsing or bookkeeping.

This runs two ways. **Interactively** ("loop coach", `/loop-review`) you review a
set of sessions on demand. **Automatically**, the `loop-coach` plugin's SessionEnd
hook fires a backgrounded, cheap-model pass that runs the *Automated ingest*
procedure below on each finished session. Both feed one **persistent store**
(`~/.loop-coach/store.json`) and one running **HTML report**
(`~/.loop-coach/report.html`). The store is what makes suggestions state-aware:
a suggestion the user dismissed stays dismissed, one they adopted moves to
"loops you now run", and the same pattern seen again just bumps a counter instead
of duplicating.

## The four loop types (the framework you score against)

A loop is an agent repeating cycles of work until a stop condition is met.
Categorize by how it is triggered, how it stops, and what the human hands off.

| Loop | Trigger | Stops when | You hand off | Use when | Reach for |
|---|---|---|---|---|---|
| **Turn-based** (the agentic loop) | A user prompt | Claude judges the task done or needs more context | **the check** | You're exploring or deciding; short one-off tasks | A custom verification **skill** |
| **Goal-based** | A real-time prompt | Goal met **OR** turn cap hit | **the stop condition** | You know what "done" looks like and can measure it | `/goal` |
| **Time-based** | A time interval | You cancel, or the work completes (PR merges, queue empties) | **the trigger** | Work recurs, or you must poll an external system | `/loop` (local), `/schedule` (cloud) |
| **Proactive** | An event or schedule, no human present | Each task exits at its goal; the routine runs until turned off | **the prompt** | Recurring, well-defined streams (triage, migrations, dep upgrades) | All of the above + dynamic workflows + auto mode |

Managed-usage lever per type: turn-based → sharper prompts + verification skills
to cut turns; goal-based → deterministic criteria + explicit turn cap; time-based
→ longer intervals or react to events not clocks; proactive → route bulk work to
smaller/faster models, reserve the capable model for judgment calls.

## How to run a review

1. **List candidate sessions.** From this skill's directory:
   `python3 loopcoach.py list --days 3` (use `--since YYYY-MM-DD` or `--days N`,
   `--limit N`). Default target = today's sessions; otherwise review the set the
   user named (a project, a date, a specific transcript path).
2. **Digest each target.** `python3 loopcoach.py digest <path>` prints the task,
   duration, turn/tool counts, a tool histogram, the ordered user turns, and
   pre-computed loop signals. Read the digest, not the raw transcript. Only open
   the raw `.jsonl` if a recommendation hinges on a detail the digest omits.
3. **Score against the taxonomy** using the signals-to-loop map below.
4. **Write the report** in the template below. Cite turn numbers / quotes as
   evidence — never a hand-wavy "could be automated."
5. **Synthesize across sessions.** The highest-value output is the loop or skill
   that would help many sessions at once (see "System improvements to make once").

## Automated ingest (per session) — what the hook drives

This is the procedure the SessionEnd hook (and `/loop-review`) runs. It is
non-interactive and state-aware: never ask questions, make no edits outside the
store, and respect what the user already discarded or adopted. All commands below
call the `loopcoach.py` bundled in this skill's directory (its path is shown as
this skill's base directory when the skill loads); written as `loopcoach.py` for
brevity.

1. **Know the current state first.** `loopcoach.py store-show` — read every
   existing suggestion and its status. You will dedup against these; you must not
   resurface a `discarded` one or re-suggest an `adopted` one.
2. **For each transcript given** (the hook passes the finished session plus any
   backlog): `loopcoach.py digest <path>`.
3. **Judge it** against the signals-to-loop map below. Most sessions yield zero
   or one suggestion; a clean one-off yields none — do not invent one.
4. **Record adoption.** If the digest's `ADOPTION seen` line shows the user
   already ran `/goal`, `/loop`, or `/schedule` matching an open suggestion in
   that project, mark it: `loopcoach.py status adopted <id>`.
5. **Upsert real suggestions**, one per call, as JSON:
   `loopcoach.py upsert '{"tool":"codex","project":"<cwd>","loop_type":"time-based","title":"…","evidence":"turn N: \"…\"","setup":"/loop 10m …","guardrail":"…","session_key":"<path>"}'`.
   `loop_type` ∈ turn-based | goal-based | time-based | proactive. The store
   dedups by fingerprint (tool+project+loop_type+title-slug), so re-running is
   safe — a match bumps `seen_count` and refreshes an *open* item but never
   reopens a dismissed/adopted one.
6. **Mark processed.** `loopcoach.py mark-ingested <path> [<path>…]` so the next
   sweep skips them.
7. **Render.** `loopcoach.py render` rewrites the HTML report. Done — no prose
   back to the user in the automated path.

## The suggestion store & commands

The store tracks each suggestion's `status` (open → the user hasn't acted;
`discarded` → dismissed, never resurface; `adopted` → now in use), a
`seen_count`, and which sessions raised it. State transitions are enforced in
`loopcoach.py`, not just prompted — even if a later pass re-suggests a dismissed
pattern, `upsert` keeps it dismissed.

User-facing commands (plugin slash commands):

- `/loop-report` — render + show open suggestions grouped by loop type, and the
  `report.html` path. Read-only; does not analyze new sessions.
- `/loop-review [--days N]` — run the Automated ingest procedure on demand over
  recent sessions. This is also the right command to put behind a daily
  `/schedule` for reliable Codex coverage and backlog catch-up.
- `/loop-dismiss <id> …` — mark suggestions `discarded` (e.g. wrong call, or a
  loop you deliberately won't set up). They stop resurfacing.
- `/loop-adopt <id> …` — mark suggestions `adopted` once you've set the loop up.

Turn the automation off per-session with `LOOP_COACH_DISABLE=1`, change the
ingest model with `LOOP_COACH_MODEL`, or relocate data with `LOOP_COACH_DIR`.
Hook activity is logged to `~/.loop-coach/hook.log`.

## Signals → which loop (how to read a digest)

- **`reprompts_after_done` high, or user turns like "still failing", "that's not
  right", "you missed X" after a completion claim** → the agent self-verified
  weakly. Hand off **the check**: write a **turn-based verification skill**. If
  the target was also measurable, add **`/goal`**.
- **A measurable target in the ask (score, coverage, tests passing, latency
  under N) + many back-and-forth turns, or the agent stopped at "good enough"**
  → hand off **the stop condition**: **`/goal … , stop after N tries`**.
- **`polling_hits` high — "check the PR", "any CI failures yet", "is it merged"**
  → hand off **the trigger**: **`/loop`** locally or **`/schedule`** in the cloud;
  react to the event rather than re-asking.
- **`repeated_asks` (same prompt run across sessions), or a task the user clearly
  does on a cadence** → **`/loop`** / **`/schedule`**.
- **A recurring stream of well-defined items (triage N reports, migrate N files,
  upgrade deps) done manually or one-at-a-time** → **proactive**: compose
  `/schedule` + `/goal` + a verify skill + a **dynamic workflow** (parallel
  worktrees + adversarial judge) + auto mode.
- **Few turns, clean finish, no corrections, one-off** → **no loop needed.** Say
  so and move on. Not every task earns a loop.

## Steps to set up each loop (what the report's recommendations point to)

**Turn-based — write a verification skill.** When the agent kept handing back
work the user had to re-check, encode that manual check as a `SKILL.md` with
quantitative, tool-backed steps so the agent verifies its own work end-to-end.
The more numeric the check, the better it self-verifies. Stub:

```markdown
---
name: verify-<thing>
description: Verify any <thing> change end-to-end before declaring it done.
---
# Verifying <thing>
Never report done on a successful edit alone. Verify it as a reviewer would:
1. <bring the change up — start the server / run the build / open the page>.
2. <exercise it — click the control, hit the endpoint, run the flow> and
   confirm the expected observable state change (screenshot / response / row).
3. <objective gate — zero new console errors; tests green; score ≥ threshold>.
If any step fails, fix and rerun from step 1 — never hand back partial work.
```

**Goal-based — `/goal`.** Give a deterministic success criterion and a turn cap;
an evaluator model sends the agent back each time it tries to stop early.

```bash
/goal get the homepage Lighthouse score to 90 or above, stop after 5 tries
```

**Time-based — `/loop` (local) or `/schedule` (cloud).** `/loop` re-runs a prompt
on an interval on your machine and stops when you quit; `/schedule` promotes it
to a cloud routine that survives your laptop.

```bash
/loop 5m check my PR, address review comments, and fix failing CI
/schedule every weekday 9am: summarize overnight #eng messages and post the digest
```

Match the interval to how often the watched thing actually changes; prefer
reacting to an event over a tight clock.

**Proactive — compose the primitives.** For a recurring stream with no human in
the loop: `/schedule` to fire it, `/goal` to define done, a verify skill for
"good", a dynamic workflow to parallelize, and auto mode so it doesn't stop for
permission.

```bash
/schedule every hour: check the project-feedback channel for bug reports.
/goal: don't stop until every report found this run is triaged, actioned, and
responded to. When fixing a bug, use a workflow to explore three solutions in
parallel worktrees and have a judge adversarially review them.
```

## Carry these into every recommendation

Quality (so the loop's output stays good): keep the codebase clean so the agent
copies good patterns; give it a way to verify itself (skills); keep framework
docs reachable; use a second agent with fresh context for review (`/code-review`).
When a result misses the bar, don't just fix the instance — encode the fix into
the skill so every future iteration clears it.

Token cost (so the loop stays cheap): pick the smallest primitive and cheapest
model that fits; set clear stop criteria so it doesn't grind past done; pilot a
dynamic workflow on a slice before a big run; use scripts for deterministic
steps; don't run routines more often than the input changes. Point the user at
`/usage`, `/goal` (no args), and `/workflows` to inspect spend.

## Report template

```markdown
# Loop Coach — <N> sessions reviewed (<date range>)

## Top opportunity across sessions
<the one skill or routine to build that helps the most sessions — see below>

## Per session

### <tool> · <project> · <date> <time>  (<duration>, <N> turns, <M> tool calls)
Task: <one line: what this session was trying to do>
Loop fit: <loop type> | or: "Already well-scoped — no loop needed."
Evidence: <turn numbers / quotes — e.g. "declared done at turn 3; you reopened
  it 4× ('still 500s', 'nope', 'still broken')">
Set it up next time:
    <exact /goal, /loop, /schedule command, or verify-skill stub>
Guardrail: <stop condition / interval / model choice from the token rules>

## System improvements to make once
<Skills/routines to create that pay off across many sessions, ranked. This is
the article's "encode it to improve the system for all future iterations."
e.g. "Create verify-backend skill — 4/6 sessions show manual API re-checking.">
```

## Automation topology (what fires when)

- **SessionEnd hook** (installed by the `loop-coach` plugin) analyzes each
  finished Claude Code session in the background, on a fast/cheap model, and
  also sweeps un-ingested Codex sessions. It gates out trivial sessions and
  guards against re-firing on its own analysis runs. This is the "monitor every
  session" path.
- **Daily `/schedule`** is the reliable backstop for Codex sessions and any
  backlog the hook skipped (a day of only-trivial Claude sessions won't trigger
  a sweep). Recommended:

  ```bash
  /schedule every weekday 6pm: run /loop-review --days 1
  ```

- **On demand**: `/loop-review` to analyze now, `/loop-report` to read the
  latest, `/loop-dismiss` / `/loop-adopt` to curate.

Prefer the daily routine over tightening the hook — match cadence to how often
you'll act on the report, and keep the per-session model cheap.

## Pre-flight (check before delivering the report)

1. Does **every** recommendation cite specific transcript evidence (turn numbers
   or quotes), not a vibe?
2. Does every recommendation include a **copy-pasteable** command or skill stub?
3. Did you mark already-well-scoped sessions "no loop needed" instead of forcing
   a loop onto them?
4. Does each loop have a **guardrail** (turn cap, interval, or model tier) drawn
   from the token rules?
5. Did you surface the **cross-session** "make once" improvement, not just
   per-session notes?
