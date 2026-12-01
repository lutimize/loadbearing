"""loadbearing command line.

    loadbearing load   [LEDGER]                 rebuild the Relate store from a ledger
    loadbearing check  THING --action A [--on D] is it safe? which promise says no?
    loadbearing cleanup [--on D]                 what can go, and from when
    loadbearing lint   [--on D]                  promises that cannot all be kept
    loadbearing agenda [--on D] [--days N]       promises that are still running
    loadbearing serve  [--port 8791]                local web view on 127.0.0.1

Add --json to any read command for an agent-friendly envelope.
Exit codes: 0 safe / nothing found, 3 blocked or findings, 2 usage error.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

from . import graph

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_LEDGER = ROOT / "examples" / "ledger.toml"


def _date(s: str) -> dt.date:
    return dt.date.fromisoformat(s)


def _json_default(o):
    if isinstance(o, (dt.date, dt.datetime)):
        return o.isoformat()
    raise TypeError(type(o).__name__)


def emit(obj) -> None:
    print(json.dumps(obj, indent=2, default=_json_default, ensure_ascii=False))


def explain_chain(chain: list) -> str:
    parts = []
    for c in chain:
        if "rel" in c:
            parts.append(f"-[{c['rel']}" + (f": {c['why']}" if c.get("why") else "") + "]->"
                         if c["rel"] != "RENDITION_OF" else "<-[RENDITION_OF]-")
        else:
            parts.append(f"({c['label']}: {c['title']})")
    return " ".join(parts)


def render_check(res: dict) -> str:
    a = res["artifact"]
    head = {
        "BLOCK": f"BLOCK  Do not {res['action']} {a['title']} on {res['on']}.",
        "WAIT": f"WAIT   {a['title']} is free today, but a promise starts later.",
        "SAFE": f"SAFE   Nothing still depends on {a['title']} for '{res['action']}'.",
    }[res["verdict"]]
    lines = [head]
    for label, holds in (("held by", res["active"]), ("will be held by", res["upcoming"])):
        for h in holds:
            lines.append(f"  {label} {h['contest']} ({h['kind']} {h['start']} .. {h['until']}, {h['basis']})")
            lines.append(f"    \"{h['says']}\"")
            lines.append(f"    path: {explain_chain(h['chain'])}")
    if res["verdict"] != "SAFE":
        lines.append(f"  safe from {res['safe_from']}")
    return "\n".join(lines)


def pick(conn, needle: str) -> str:
    hits = graph.resolve(conn, needle)
    if not hits:
        raise SystemExit(f"loadbearing: nothing in the graph matches {needle!r}")
    if len(hits) > 1:
        names = ", ".join(h["id"] for h in hits)
        raise SystemExit(f"loadbearing: {needle!r} matches several things: {names}")
    return hits[0]["id"]


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="loadbearing", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--store", default=str(graph.DEFAULT_STORE), help="Relate directory store")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("load");    s.add_argument("ledger", nargs="?", default=str(DEFAULT_LEDGER))
    s = sub.add_parser("check");   s.add_argument("thing")
    s.add_argument("--action", required=True, choices=graph.ACTIONS)
    for name in ("check", "cleanup", "lint", "agenda"):
        s = sub.choices.get(name) or sub.add_parser(name)
        s.add_argument("--on", type=_date, default=dt.date.today(), help="date, YYYY-MM-DD")
        s.add_argument("--json", action="store_true")
    sub.choices["agenda"].add_argument("--days", type=int, default=120)
    s = sub.add_parser("serve");   s.add_argument("--port", type=int, default=8791)

    a = p.parse_args(argv)

    if a.cmd == "load":
        counts = graph.load(a.ledger, a.store)
        print(f"loaded {a.ledger} into {a.store}: {counts}")
        return 0
    if a.cmd == "serve":
        from .server import serve
        serve(a.store, a.port)
        return 0

    conn = graph.connect(a.store)
    try:
        if a.cmd == "check":
            res = graph.check(conn, pick(conn, a.thing), a.action, a.on)
            emit(res) if a.json else print(render_check(res))
            return 3 if res["verdict"] == "BLOCK" else 0
        if a.cmd == "cleanup":
            rows = graph.cleanup(conn, a.on)
            if a.json:
                emit(rows)
            else:
                for r in rows:
                    when = "now" if r["verdict"] == "SAFE" else f"from {r['safe_from']}"
                    who = f"  (held by {', '.join(r['held_by'])})" if r["held_by"] else ""
                    print(f"{when:>16}  {r['kind']:<10} {r['title']}{who}")
            return 0
        if a.cmd == "lint":
            found = graph.lint(conn, a.on)
            if a.json:
                emit(found)
            else:
                if not found:
                    print("no conflicting promises found")
                for f in found:
                    print(f"[{f['type']}] {f['title']}\n  {f['detail']}\n  path: {' > '.join(f['path'])}\n")
            return 3 if found else 0
        if a.cmd == "agenda":
            rows = graph.agenda(conn, a.on, a.days)
            if a.json:
                emit(rows)
            else:
                for r in rows:
                    span = str(r["start"]) if r["kind"] == "ATTEND" else f"{r['start']} .. {r['until']}"
                    what = ", ".join(r["targets"]) or r["place"]
                    print(f"{span:<24} {r['kind']:<16} {r['contest']}: {what}")
            return 0
    finally:
        conn.close()
    return 2


if __name__ == "__main__":
    sys.exit(main())
