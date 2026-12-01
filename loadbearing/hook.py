"""PreToolUse guard for coding agents (Claude Code hook format).

Reads the hook event JSON on stdin. If the shell command would delete, hide,
stop, change or publish something the Relate graph knows about, it asks the
graph whether a promise still holds that thing. A held thing is denied with
the promise and the graph path that explains why; everything else passes.

Wire it up (see hooks/claude-code-settings.example.json):
    {"hooks": {"PreToolUse": [{"matcher": "Bash",
      "hooks": [{"type": "command", "command": "python -m loadbearing.hook"}]}]}}

The graph is opened read-only, so the hook can run while `loadbearing load`
rewrites the directory store.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import sys

from . import graph
from .cli import explain_chain

# First match wins: the most specific intent comes first.
INTENTS = [
    ("make_private", re.compile(r"--visibility[= ]private|--privacy[= ](private|unlisted)|\bmake[-_ ]?private\b", re.I)),
    ("publish", re.compile(r"--privacy[= ]public|--visibility[= ]public|\bpublish\b|\bupload\b", re.I)),
    ("delete", re.compile(r"\b(delete|destroy|remove|rm|rmdir|del|drop|Remove-Item|unlink|purge)\b", re.I)),
    ("stop", re.compile(r"\b(stop|suspend|pause|scale\s+\S*\s*0|down)\b", re.I)),
    ("modify", re.compile(r"\bgit\s+(push|commit|rebase|reset)\b|\bforce[- ]push\b", re.I)),
]


def intent_of(command: str) -> str | None:
    for action, rx in INTENTS:
        if rx.search(command):
            return action
    return None


def targets_in(conn, text: str) -> list[str]:
    text_l = text.lower().replace("\\", "/")
    hits = []
    for row in conn.execute("MATCH (a:Artifact) RETURN a.id AS id, a.locators AS locators, a.url AS url"):
        needles = [l for l in (row["locators"] or []) if len(l) >= 4]
        if row["url"]:
            needles.append(row["url"].split("://", 1)[-1])
        for n in needles:
            n_l = n.lower().replace("\\", "/")
            if n_l.startswith("~/"):
                n_l = n_l[2:]  # match a home path however it is spelled
            if re.search(r"(?<![\w.-])" + re.escape(n_l) + r"(?![\w-])", text_l):
                hits.append(row["id"])
                break
    return hits


def decide(event: dict, store=graph.DEFAULT_STORE, today: dt.date | None = None) -> dict | None:
    """Return the hook output dict, or None to let the command run."""
    if event.get("tool_name") not in ("Bash", "PowerShell"):
        return None
    command = (event.get("tool_input") or {}).get("command", "")
    action = intent_of(command)
    if not action:
        return None
    on = today or dt.date.fromisoformat(os.environ.get("LOADBEARING_TODAY", dt.date.today().isoformat()))
    conn = graph.connect(store, read_only=True)
    try:
        scope = command
        if action == "modify":  # git acts on the repo in the working directory
            scope += " " + str(event.get("cwd", ""))
        blocked = []
        for aid in targets_in(conn, scope):
            res = graph.check(conn, aid, action, on)
            if res["verdict"] == "BLOCK":
                blocked.append(res)
    finally:
        conn.close()
    if not blocked:
        return None
    lines = []
    for res in blocked:
        lines.append(f"Loadbearing: '{res['artifact']['title']}' is still load-bearing "
                     f"({action} blocked until {res['safe_from']}).")
        for h in res["active"]:
            lines.append(f"- {h['contest']} ({h['kind']} until {h['until']}): \"{h['says']}\"")
            lines.append(f"  path: {explain_chain(h['chain'])}")
    lines.append("Ask the user before doing this, or wait until the safe date.")
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "deny",
        "permissionDecisionReason": "\n".join(lines),
    }}


def main() -> int:
    try:
        raw = sys.stdin.buffer.read() if hasattr(sys.stdin, "buffer") else sys.stdin.read().encode()
        event = json.loads(raw.decode("utf-8-sig"))  # PowerShell pipes may add a BOM
    except (json.JSONDecodeError, UnicodeDecodeError):
        return 0  # not our business; never break the agent on bad input
    store = os.environ.get("LOADBEARING_STORE", str(graph.DEFAULT_STORE))
    out = decide(event, store)
    if out:
        print(json.dumps(out, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
