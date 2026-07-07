#!/usr/bin/env python3
"""loopcoach — capture loop-improvement opportunities from Claude Code / Codex
sessions into a persistent, state-aware store and render an HTML report.

Deterministic work lives here (locate + parse transcripts, dedup, render) so the
model spends tokens only on judgment. Subcommands:

  list                 recent sessions across both tools (newest first)
  digest   <path>      compact, loop-relevant digest of one transcript
  gate     <path>      exit 0 if a session is worth analyzing, 1 if trivial/self
  sweep                print transcript paths not yet ingested (newest first)
  store-show           compact dump of stored suggestions (for the model to read)
  upsert   <json|->    add/update one suggestion; dedups, preserves user status
  status   <id> <s>    set a suggestion's status: open|discarded|adopted
  mark-ingested <p..>  record transcripts as ingested (watermark)
  render               (re)write the HTML report; prints its path
  report               text summary of open suggestions

State: $LOOP_COACH_DIR (default ~/.loop-coach) / store.json + report.html
stdlib only; runs on any python3.
"""
from __future__ import annotations
import argparse
import glob
import hashlib
import html
import json
import os
import re
import sys
from datetime import datetime, timedelta

HOME = os.path.expanduser("~")
CLAUDE_GLOB = os.path.join(HOME, ".claude", "projects", "*", "*.jsonl")
CODEX_GLOB = os.path.join(HOME, ".codex", "sessions", "*", "*", "*", "rollout-*.jsonl")
DATA_DIR = os.environ.get("LOOP_COACH_DIR", os.path.join(HOME, ".loop-coach"))
STORE_PATH = os.path.join(DATA_DIR, "store.json")
REPORT_PATH = os.path.join(DATA_DIR, "report.html")
INGEST_MARKER = "[loop-coach ingest]"
LOOP_TYPES = ["turn-based", "goal-based", "time-based", "proactive"]

NOISE_PREFIXES = (
    "base directory for this skill:", "# agents.md", "<system-reminder>",
    "<environment_context>", "<user_instructions>", "caveat:", "<command-",
    "<local-command-", "<skill", "[request interrupted",
    "this session is being continued", "<instructions>", "launching skill:",
    INGEST_MARKER.lower(),
)
DONE_RE = re.compile(r"\b(done|complete[d]?|fixed|works now|should (?:now|work)|"
                     r"all set|ready|passing|green|implemented|finished)\b", re.I)
CORRECTION_RE = re.compile(r"\b(still|again|not working|does ?n[o']?t|no,|nope|wrong|"
                           r"broke[n]?|failed|isn'?t|revert|undo|actually|that'?s not)\b", re.I)
POLL_RE = re.compile(r"\b(check|any update|is it (?:done|ready|merged)|status|did it "
                     r"(?:pass|merge|finish)|recheck|any (?:news|failures))\b", re.I)
TARGET_RE = re.compile(r"\b(score|lighthouse|coverage|tests? pass|benchmark|threshold|"
                       r"under \d|>=? ?\d|at least \d|below \d|% )\b", re.I)
ADOPT_RE = re.compile(r"(?:^|\s)/(goal|loop|schedule)\b", re.I)


# ---------- transcript parsing -------------------------------------------

def _lines(path: str):
    try:
        with open(path, "r", errors="replace") as fh:
            for line in fh:
                if line.strip():
                    yield line
    except OSError:
        return


def _json(line: str):
    try:
        return json.loads(line)
    except Exception:
        return None


def _text_blocks(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out = []
        for b in content:
            if isinstance(b, dict) and b.get("type") in ("text", "input_text", "output_text"):
                out.append(b.get("text", ""))
        return "\n".join(out)
    return ""


def _is_noise(text: str) -> bool:
    t = text.strip().lower()
    return (not t) or any(t.startswith(p) for p in NOISE_PREFIXES)


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip().lower()[:70]


def _slug(s: str, n: int = 6) -> str:
    words = re.findall(r"[a-z0-9]+", s.lower())
    return "-".join(words[:n])


def _slug_to_path(path: str) -> str:
    slug = os.path.basename(os.path.dirname(path))
    return slug.replace("-", "/") if slug.startswith("-") else slug


def parse(path: str) -> dict:
    codex = "rollout-" in os.path.basename(path)
    users, done_at, tools = [], [], {}
    first_ts = last_ts = cwd = None
    idx = 0
    for line in _lines(path):
        o = _json(line)
        if not o:
            continue
        ts = o.get("timestamp")
        if ts:
            first_ts = first_ts or ts
            last_ts = ts
        if codex:
            p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
            if o.get("type") == "session_meta":
                cwd = p.get("cwd") or cwd
                continue
            if o.get("type") != "response_item":
                continue
            if p.get("type") == "message":
                text = _text_blocks(p.get("content"))
                if p.get("role") == "user" and not _is_noise(text):
                    idx += 1
                    users.append((idx, text.strip()))
                elif p.get("role") == "assistant" and text and DONE_RE.search(text):
                    done_at.append(idx)
            elif p.get("type") in ("function_call", "local_shell_call", "custom_tool_call"):
                name = p.get("name") or ("shell" if p.get("type") == "local_shell_call" else p.get("type"))
                tools[name] = tools.get(name, 0) + 1
        else:
            cwd = cwd or o.get("cwd")
            msg = o.get("message") if isinstance(o.get("message"), dict) else {}
            role = msg.get("role")
            if o.get("type") == "user" and role == "user":
                text = _text_blocks(msg.get("content"))
                if not _is_noise(text):
                    idx += 1
                    users.append((idx, text.strip()))
            elif o.get("type") == "assistant" and role == "assistant":
                content = msg.get("content")
                if isinstance(content, list):
                    for b in content:
                        if isinstance(b, dict) and b.get("type") == "tool_use":
                            tools[b.get("name", "?")] = tools.get(b.get("name", "?"), 0) + 1
                text = _text_blocks(content)
                if text and DONE_RE.search(text):
                    done_at.append(idx)
    joined = "\n".join(t for _, t in users)
    seen: dict[str, int] = {}
    for _, t in users:
        seen[_norm(t)] = seen.get(_norm(t), 0) + 1
    return {
        "tool": "codex" if codex else "claude",
        "path": path,
        "project": (cwd or _slug_to_path(path)),
        "start": first_ts, "end": last_ts,
        "user_turns": len(users), "tool_calls": sum(tools.values()),
        "tools": tools, "users": users,
        "first_prompt": (users[0][1] if users else ""),
        "signals": {
            "reprompts_after_done": sum(1 for d in done_at if d < len(users)),
            "correction_hits": len(CORRECTION_RE.findall(joined)),
            "polling_hits": len(POLL_RE.findall(joined)),
            "target_hits": len(TARGET_RE.findall(joined)),
            "adoption": sorted({m.lower() for m in ADOPT_RE.findall(joined)}),
            "repeated_asks": {k: c for k, c in seen.items() if c >= 2 and k},
        },
    }


# ---------- store ---------------------------------------------------------

def _key(path: str) -> str:
    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0
    raw = f"{os.path.realpath(path)}:{size}"
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def load_store() -> dict:
    try:
        with open(STORE_PATH) as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {"version": 1, "seq": 0, "ingested": {}, "suggestions": []}


def save_store(s: dict) -> None:
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = STORE_PATH + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(s, fh, indent=2)
    os.replace(tmp, STORE_PATH)


def _today() -> str:
    return datetime.now().strftime("%Y-%m-%d")


# ---------- commands: read/analyze ---------------------------------------

def cmd_list(a) -> int:
    cutoff = _cutoff(a)
    rows = []
    for pattern in (CLAUDE_GLOB, CODEX_GLOB):
        for path in glob.glob(pattern):
            try:
                m = os.path.getmtime(path)
            except OSError:
                continue
            if cutoff and m < cutoff:
                continue
            rows.append((m, path))
    rows.sort(reverse=True)
    if not rows:
        print("No sessions in window. Widen with --days N or --since YYYY-MM-DD.")
        return 0
    for m, path in rows[: a.limit]:
        d = _cheap(path)
        when = datetime.fromtimestamp(m).strftime("%Y-%m-%d %H:%M")
        proj = d["project"].replace(HOME, "~")
        print(f"[{d['tool']:6}] {when}  {os.path.getsize(path)//1024:>5}K  {proj}")
        print(f"           {d['first_prompt'][:150] or '(no user prompt)'}")
        print(f"           {path}")
    return 0


def cmd_digest(a) -> int:
    d = parse(a.path)
    dur = _dur(d["start"], d["end"])
    s = d["signals"]
    print(f"# Session digest — {d['tool']}")
    print(f"- project: {d['project'].replace(HOME, '~')}")
    print(f"- window: {_iso(d['start'])} → {_iso(d['end'])}  ({dur})")
    print(f"- user turns: {d['user_turns']}   tool calls: {d['tool_calls']}")
    print(f"- transcript: {d['path']}")
    print("\n## Pre-computed loop signals")
    print(f"- completion-claims then more user turns: {s['reprompts_after_done']}  (→ early-stop; /goal or verify skill)")
    print(f"- correction phrases: {s['correction_hits']}  (→ weak self-verify; verify skill)")
    print(f"- polling phrases: {s['polling_hits']}  (→ time-based /loop or /schedule)")
    print(f"- measurable-target phrases: {s['target_hits']}  (→ goal-based /goal)")
    if s["repeated_asks"]:
        print(f"- repeated near-identical asks: {list(s['repeated_asks'].items())[:5]}  (→ recurring; /loop or /schedule)")
    if s["adoption"]:
        print(f"- ADOPTION seen (user already ran): {', '.join('/' + x for x in s['adoption'])}  (→ mark matching suggestions adopted)")
    if d["tools"]:
        top = sorted(d["tools"].items(), key=lambda kv: -kv[1])[:12]
        print("\n## Tool-use histogram\n  " + ", ".join(f"{n}×{c}" for n, c in top))
    print("\n## User turns (in order)")
    for i, t in d["users"][: a.max_turns]:
        clean = re.sub(r"\s+", " ", t).strip()
        print(f"  {i:>2}. {clean[:220]}")
    if d["user_turns"] > a.max_turns:
        print(f"  … {d['user_turns'] - a.max_turns} more (raise with --max-turns)")
    return 0


def cmd_gate(a) -> int:
    """exit 0 = analyze this session; exit 1 = skip (trivial or loop-coach's own)."""
    if _is_ingest_session(a.path):
        print("skip: loop-coach ingest session", file=sys.stderr)
        return 1
    d = parse(a.path)
    if d["user_turns"] < 2 and d["tool_calls"] < 6:
        print("skip: trivial session", file=sys.stderr)
        return 1
    return 0


def cmd_sweep(a) -> int:
    store = load_store()
    done = set(store.get("ingested", {}))
    cutoff = _cutoff(a)
    rows = []
    for pattern in (CLAUDE_GLOB, CODEX_GLOB):
        for path in glob.glob(pattern):
            try:
                m = os.path.getmtime(path)
            except OSError:
                continue
            if cutoff and m < cutoff:
                continue
            if _key(path) in done:
                continue
            rows.append((m, path))
    rows.sort(reverse=True)
    shown = 0
    for _, path in rows:
        if shown >= a.limit:
            break
        if _is_ingest_session(path):  # never analyze loop-coach's own runs
            continue
        print(path)
        shown += 1
    return 0


# ---------- commands: mutate store ---------------------------------------

def cmd_store_show(a) -> int:
    store = load_store()
    sug = store["suggestions"]
    if a.status:
        sug = [x for x in sug if x["status"] == a.status]
    if not sug:
        print("(no suggestions yet)")
        return 0
    print(f"{len(sug)} suggestion(s):")
    for x in sorted(sug, key=lambda s: (s["status"], -s.get("seen_count", 1))):
        print(f"  {x['id']} [{x['status']}] [{x['loop_type']}] "
              f"{x['project'].replace(HOME, '~')} — {x['title']} (seen×{x.get('seen_count',1)})")
        print(f"        fp={x['fingerprint']}")
    return 0


def cmd_upsert(a) -> int:
    raw = sys.stdin.read() if a.json == "-" else a.json
    try:
        rec = json.loads(raw)
    except ValueError as e:
        print(f"bad json: {e}", file=sys.stderr)
        return 2
    for req in ("tool", "project", "loop_type", "title", "setup"):
        if not rec.get(req):
            print(f"missing field: {req}", file=sys.stderr)
            return 2
    if rec["loop_type"] not in LOOP_TYPES:
        print(f"loop_type must be one of {LOOP_TYPES}", file=sys.stderr)
        return 2
    store = load_store()
    fp = "|".join([rec["tool"], rec["project"], rec["loop_type"], _slug(rec["title"])])
    session_key = rec.get("session_key", "")
    for x in store["suggestions"]:
        if x["fingerprint"] == fp:
            x["seen_count"] = x.get("seen_count", 1) + 1
            x["last_seen"] = _today()
            if session_key and session_key not in x["sessions"]:
                x["sessions"].append(session_key)
            if x["status"] == "open":  # refine only while open; never reopen user-set status
                for f in ("title", "evidence", "setup", "guardrail"):
                    if rec.get(f):
                        x[f] = rec[f]
            save_store(store)
            print(x["id"])
            return 0
    store["seq"] += 1
    sid = f"LC-{store['seq']:04d}"
    store["suggestions"].append({
        "id": sid, "fingerprint": fp,
        "tool": rec["tool"], "project": rec["project"], "loop_type": rec["loop_type"],
        "title": rec["title"], "evidence": rec.get("evidence", ""),
        "setup": rec["setup"], "guardrail": rec.get("guardrail", ""),
        "status": "open", "seen_count": 1,
        "first_seen": _today(), "last_seen": _today(),
        "sessions": [session_key] if session_key else [],
    })
    save_store(store)
    print(sid)
    return 0


def cmd_status(a) -> int:
    if a.value not in ("open", "discarded", "adopted"):
        print("status must be open|discarded|adopted", file=sys.stderr)
        return 2
    store = load_store()
    hit = [x for x in store["suggestions"] if x["id"] in a.ids]
    if not hit:
        print(f"no suggestion(s): {a.ids}", file=sys.stderr)
        return 1
    for x in hit:
        x["status"] = a.value
    save_store(store)
    print(f"set {len(hit)} → {a.value}: {', '.join(x['id'] for x in hit)}")
    return 0


def cmd_mark_ingested(a) -> int:
    store = load_store()
    for path in a.paths:
        d = _cheap(path)
        store["ingested"][_key(path)] = {"tool": d["tool"], "project": d["project"], "at": _today()}
    save_store(store)
    print(f"marked {len(a.paths)} ingested (total {len(store['ingested'])})")
    return 0


def cmd_report(a) -> int:
    store = load_store()
    openx = [x for x in store["suggestions"] if x["status"] == "open"]
    if not openx:
        print("No open loop suggestions. You're clean.")
        return 0
    openx.sort(key=lambda s: (-s.get("seen_count", 1), s["last_seen"]))
    print(f"{len(openx)} open loop suggestion(s):\n")
    for x in openx:
        print(f"{x['id']}  [{x['loop_type']}]  {x['project'].replace(HOME, '~')}  (seen×{x.get('seen_count',1)})")
        print(f"  {x['title']}")
        if x.get("evidence"):
            print(f"  evidence: {x['evidence']}")
        print(f"  set up:   {x['setup']}")
        if x.get("guardrail"):
            print(f"  guardrail: {x['guardrail']}")
        print()
    print(f"HTML report: {REPORT_PATH}   (dismiss: /loop-dismiss <id>, adopt: /loop-adopt <id>)")
    return 0


# ---------- HTML render ---------------------------------------------------

CSS = """
:root{color-scheme:light dark;--bg:#fafafa;--card:#fff;--ink:#1a1a1a;--dim:#666;
--line:#e5e5e5;--code:#f4f4f5;--accent:#6b4fbb}
@media(prefers-color-scheme:dark){:root{--bg:#161618;--card:#1f1f22;--ink:#ececec;
--dim:#9a9a9a;--line:#333;--code:#111;--accent:#b199f0}}
:root[data-theme=dark]{--bg:#161618;--card:#1f1f22;--ink:#ececec;--dim:#9a9a9a;--line:#333;--code:#111;--accent:#b199f0}
:root[data-theme=light]{--bg:#fafafa;--card:#fff;--ink:#1a1a1a;--dim:#666;--line:#e5e5e5;--code:#f4f4f5;--accent:#6b4fbb}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;padding:2rem 1rem}
.wrap{max-width:900px;margin:0 auto}h1{font-size:1.5rem;margin:0 0 .25rem}
.sub{color:var(--dim);margin:0 0 1.5rem;font-size:.9rem}
.tiles{display:flex;gap:.75rem;flex-wrap:wrap;margin-bottom:1.75rem}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:.7rem 1rem;min-width:110px}
.tile b{font-size:1.6rem;display:block;line-height:1.1}.tile span{color:var(--dim);font-size:.8rem}
h2{font-size:1rem;text-transform:uppercase;letter-spacing:.04em;color:var(--dim);
border-bottom:1px solid var(--line);padding-bottom:.4rem;margin:2rem 0 1rem}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:1rem 1.15rem;margin-bottom:.9rem}
.card .top{display:flex;justify-content:space-between;gap:1rem;align-items:baseline;flex-wrap:wrap}
.title{font-weight:600;margin:0}.id{color:var(--dim);font-size:.8rem;font-family:ui-monospace,monospace}
.chips{margin:.5rem 0}.chip{display:inline-block;font-size:.72rem;padding:.12rem .5rem;border-radius:999px;
border:1px solid var(--line);color:var(--dim);margin-right:.35rem}
.chip.lt{border-color:var(--accent);color:var(--accent)}
.ev{color:var(--dim);font-size:.88rem;margin:.5rem 0}
pre{background:var(--code);border:1px solid var(--line);border-radius:8px;padding:.6rem .8rem;
overflow-x:auto;margin:.5rem 0 .3rem;font:13px/1.5 ui-monospace,SFMono-Regular,Menlo,monospace}
.guard{font-size:.83rem;color:var(--dim)}.guard b{color:var(--ink);font-weight:600}
details{margin-top:1rem}summary{cursor:pointer;color:var(--dim)}
.empty{color:var(--dim);font-style:italic}
"""


def _card(x: dict) -> str:
    ev = f'<div class="ev">{html.escape(x["evidence"])}</div>' if x.get("evidence") else ""
    guard = (f'<div class="guard"><b>Guardrail:</b> {html.escape(x["guardrail"])}</div>'
             if x.get("guardrail") else "")
    return f"""<div class="card">
  <div class="top"><p class="title">{html.escape(x['title'])}</p><span class="id">{x['id']}</span></div>
  <div class="chips"><span class="chip lt">{x['loop_type']}</span>
    <span class="chip">{html.escape(x['tool'])}</span>
    <span class="chip">{html.escape(x['project'].replace(HOME, '~'))}</span>
    <span class="chip">seen ×{x.get('seen_count', 1)}</span>
    <span class="chip">{x['first_seen']}→{x['last_seen']}</span></div>
  {ev}<pre>{html.escape(x['setup'])}</pre>{guard}
</div>"""


def cmd_render(a) -> int:
    store = load_store()
    sug = store["suggestions"]
    openx = sorted([x for x in sug if x["status"] == "open"],
                   key=lambda s: (-s.get("seen_count", 1), s["last_seen"]))
    adopted = [x for x in sug if x["status"] == "adopted"]
    discarded = [x for x in sug if x["status"] == "discarded"]
    body = [f'<div class="tile"><b>{len(openx)}</b><span>open</span></div>',
            f'<div class="tile"><b>{len(adopted)}</b><span>adopted</span></div>',
            f'<div class="tile"><b>{len(discarded)}</b><span>dismissed</span></div>',
            f'<div class="tile"><b>{len(store["ingested"])}</b><span>sessions seen</span></div>']
    sections = ['<h2>Open — hand these off next time</h2>']
    if openx:
        for lt in LOOP_TYPES:
            grp = [x for x in openx if x["loop_type"] == lt]
            if grp:
                sections.append(f'<h2 style="border:none;margin:1.4rem 0 .6rem">{lt}</h2>')
                sections += [_card(x) for x in grp]
    else:
        sections.append('<p class="empty">No open suggestions. Every recent session was well-scoped.</p>')
    if adopted:
        sections.append('<h2>Adopted — loops you now run</h2>')
        sections += [_card(x) for x in adopted]
    if discarded:
        sections.append('<details><summary>Dismissed (' + str(len(discarded)) + ')</summary>'
                        + "".join(_card(x) for x in discarded) + '</details>')
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    doc = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Loop Coach report</title><style>{CSS}</style></head><body><div class="wrap">
<h1>Loop Coach</h1><p class="sub">Where a loop would have helped your recent Claude Code &amp; Codex sessions · updated {stamp}</p>
<div class="tiles">{"".join(body)}</div>
{"".join(sections)}
</div></body></html>"""
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(REPORT_PATH, "w") as fh:
        fh.write(doc)
    print(REPORT_PATH)
    return 0


# ---------- small helpers -------------------------------------------------

def _first_user_raw(path: str) -> str:
    """First user message, WITHOUT noise filtering — used to detect loop-coach's
    own ingest sessions (whose only prompt is the INGEST_MARKER)."""
    codex = "rollout-" in os.path.basename(path)
    for i, line in enumerate(_lines(path)):
        if i > 80:
            break
        o = _json(line)
        if not o:
            continue
        if codex:
            p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
            if o.get("type") == "response_item" and p.get("type") == "message" and p.get("role") == "user":
                t = _text_blocks(p.get("content")).strip()
                if t:
                    return t
        else:
            msg = o.get("message") if isinstance(o.get("message"), dict) else {}
            if o.get("type") == "user" and msg.get("role") == "user":
                t = _text_blocks(msg.get("content")).strip()
                if t:
                    return t
    return ""


def _is_ingest_session(path: str) -> bool:
    return _first_user_raw(path).lower().startswith(INGEST_MARKER.lower())


def _cheap(path: str) -> dict:
    """project + first user prompt + tool without a full parse."""
    codex = "rollout-" in os.path.basename(path)
    cwd, prompt = None, ""
    for i, line in enumerate(_lines(path)):
        if i > 80 and prompt:
            break
        o = _json(line)
        if not o:
            continue
        if codex:
            p = o.get("payload") if isinstance(o.get("payload"), dict) else {}
            if o.get("type") == "session_meta":
                cwd = p.get("cwd") or cwd
            elif o.get("type") == "response_item" and p.get("type") == "message" and p.get("role") == "user":
                t = _text_blocks(p.get("content"))
                if not _is_noise(t) and not prompt:
                    prompt = t.strip()
        else:
            cwd = cwd or o.get("cwd")
            msg = o.get("message") if isinstance(o.get("message"), dict) else {}
            if o.get("type") == "user" and msg.get("role") == "user":
                t = _text_blocks(msg.get("content"))
                if not _is_noise(t) and not prompt:
                    prompt = t.strip()
    return {"tool": "codex" if codex else "claude",
            "project": cwd or _slug_to_path(path), "first_prompt": prompt}


def _cutoff(a):
    if getattr(a, "since", None):
        return datetime.strptime(a.since, "%Y-%m-%d").timestamp()
    if getattr(a, "days", None) is not None:
        return (datetime.now() - timedelta(days=a.days)).timestamp()
    return None


def _iso(ts):
    return (ts or "")[:19].replace("T", " ")


def _dur(start, end):
    try:
        a = datetime.fromisoformat(start[:19]); b = datetime.fromisoformat(end[:19])
        return f"{int((b - a).total_seconds() // 60)} min"
    except Exception:
        return ""


def main() -> int:
    ap = argparse.ArgumentParser(prog="loopcoach")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("list"); p.add_argument("--days", type=int, default=1)
    p.add_argument("--since"); p.add_argument("--limit", type=int, default=25); p.set_defaults(func=cmd_list)
    p = sub.add_parser("digest"); p.add_argument("path"); p.add_argument("--max-turns", type=int, default=40)
    p.set_defaults(func=cmd_digest)
    p = sub.add_parser("gate"); p.add_argument("path"); p.set_defaults(func=cmd_gate)
    p = sub.add_parser("sweep"); p.add_argument("--days", type=int, default=2)
    p.add_argument("--since"); p.add_argument("--limit", type=int, default=8); p.set_defaults(func=cmd_sweep)
    p = sub.add_parser("store-show"); p.add_argument("--status", choices=["open", "discarded", "adopted"])
    p.set_defaults(func=cmd_store_show)
    p = sub.add_parser("upsert"); p.add_argument("json", help="JSON object, or - for stdin")
    p.set_defaults(func=cmd_upsert)
    p = sub.add_parser("status"); p.add_argument("value"); p.add_argument("ids", nargs="+")
    p.set_defaults(func=cmd_status)
    p = sub.add_parser("mark-ingested"); p.add_argument("paths", nargs="+"); p.set_defaults(func=cmd_mark_ingested)
    p = sub.add_parser("render"); p.set_defaults(func=cmd_render)
    p = sub.add_parser("report"); p.set_defaults(func=cmd_report)

    a = ap.parse_args()
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
