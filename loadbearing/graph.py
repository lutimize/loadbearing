"""Loadbearing: the graph side.

Everything here talks to Relate through its embedded Python client
(`pip install relate-db`, imported as `relate`). The store is a directory
store with the JSON codec, so the whole graph is one reviewable
`graph.json` and a read-only reader (the agent hook, the web view) can open
it while a writer reloads it.
"""

from __future__ import annotations

import datetime as dt
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import relate

ACTIONS = ("delete", "make_private", "stop", "modify", "publish")

# What each rule kind forbids you to do to the thing it binds, while active.
FORBIDS = {
    "KEEP_PUBLIC": ["delete", "make_private"],
    "KEEP_RUNNING": ["delete", "stop"],
    "FREEZE": ["delete", "modify"],
    "NO_PUBLIC_BEFORE": ["publish"],
    "EXCLUSIVE": [],
    "ATTEND": [],
}

DEFAULT_STORE = Path(__file__).resolve().parent.parent / "store"


class LedgerError(ValueError):
    """The ledger file is inconsistent (unknown id, bad kind, bad dates)."""


def _date(value, where: str) -> dt.date | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value))
    except ValueError as exc:
        raise LedgerError(f"{where}: not a date: {value!r}") from exc


def read_ledger(path: str | os.PathLike) -> dict:
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def _rows(ledger: dict) -> dict:
    """Validate the ledger and flatten it into parameter rows for UNWIND."""
    artifacts = {a["id"]: a for a in ledger.get("artifact", [])}
    contests = {c["id"]: c for c in ledger.get("contest", [])}
    entries = {e["id"]: e for e in ledger.get("entry", [])}

    art_rows, work_rows, rendition_rows = [], {}, []
    for a in artifacts.values():
        for key in ("id", "kind", "title"):
            if key not in a:
                raise LedgerError(f"artifact {a.get('id')!r}: missing {key}")
        art_rows.append({
            "id": a["id"], "kind": a["kind"], "title": a["title"],
            "url": a.get("url", ""), "locators": list(a.get("locators", [])),
            "lapses_on": _date(a.get("lapses_on"), f"artifact {a['id']}"),
            "lapse_note": a.get("lapse_note", ""),
        })
        if a.get("work"):
            work_rows[a["work"]] = {"id": a["work"]}
            rendition_rows.append({"artifact": a["id"], "work": a["work"]})
    for w in ledger.get("work", []):
        work_rows[w["id"]] = {"id": w["id"], "title": w.get("title", w["id"])}
    for w in work_rows.values():
        w.setdefault("title", w["id"])

    contest_rows, rule_rows, bind_rows = [], [], []
    for c in contests.values():
        contest_rows.append({
            "id": c["id"], "name": c["name"], "url": c.get("url", ""),
            "fictional": bool(c.get("fictional", True)),
            "results": _date(c.get("results"), f"contest {c['id']}"),
        })

    entry_rows, showcase_rows = [], []
    for e in entries.values():
        if e["contest"] not in contests:
            raise LedgerError(f"entry {e['id']}: unknown contest {e['contest']!r}")
        entry_rows.append({"id": e["id"], "title": e["title"], "contest": e["contest"],
                           "submitted": _date(e.get("submitted"), f"entry {e['id']}")})
        for aid in e.get("showcases", []):
            if aid not in artifacts:
                raise LedgerError(f"entry {e['id']}: unknown artifact {aid!r}")
            showcase_rows.append({"entry": e["id"], "artifact": aid})

    for c in contests.values():
        my_entries = [e for e in entries.values() if e["contest"] == c["id"]]
        for i, r in enumerate(c.get("rule", [])):
            kind = r["kind"]
            if kind not in FORBIDS:
                raise LedgerError(f"contest {c['id']}: unknown rule kind {kind!r}")
            where = f"contest {c['id']} rule {i}"
            for e in my_entries:
                rid = f"{e['id']}#{i}"
                start = _date(r.get("from"), where) or _date(e.get("submitted"), where)
                until = _date(r.get("until"), where)
                on = _date(r.get("on"), where)
                if kind == "ATTEND":
                    if on is None:
                        raise LedgerError(f"{where}: ATTEND needs 'on'")
                    start = until = on
                elif start is None or until is None:
                    raise LedgerError(f"{where}: needs 'from' (or entry.submitted) and 'until'")
                if start > until:
                    raise LedgerError(f"{where}: 'from' is after 'until'")
                rule_rows.append({
                    "id": rid, "kind": kind, "contest": c["id"], "entry": e["id"],
                    "forbids": FORBIDS[kind], "from": start, "until": until,
                    "says": r.get("says", ""), "basis": r.get("basis", "stated"),
                    "source": r.get("source", c.get("url", "")),
                    "place": r.get("place", ""),
                })
                scope = r.get("scope", "artifact")
                kinds = set(r.get("applies_to", []))
                for aid in e.get("showcases", []):
                    a = artifacts[aid]
                    if kinds and a["kind"] not in kinds:
                        continue
                    if scope == "work":
                        if a.get("work"):
                            bind_rows.append({"rule": rid, "target": a["work"], "label": "Work"})
                    elif kinds:
                        bind_rows.append({"rule": rid, "target": aid, "label": "Artifact"})

    dep_rows = []
    for d in ledger.get("dependency", []):
        for end in ("from", "to"):
            if d[end] not in artifacts:
                raise LedgerError(f"dependency: unknown artifact {d[end]!r}")
        bad = set(d.get("carries", [])) - set(ACTIONS)
        if bad:
            raise LedgerError(f"dependency {d['from']}->{d['to']}: unknown actions {sorted(bad)}")
        dep_rows.append({"from": d["from"], "to": d["to"],
                         "carries": list(d.get("carries", [])), "why": d.get("why", "")})

    maker = ledger.get("maker", {}).get("name", "maker")
    return {
        "maker": maker, "artifacts": art_rows, "works": list(work_rows.values()),
        "renditions": rendition_rows, "contests": contest_rows, "entries": entry_rows,
        "showcases": showcase_rows, "rules": rule_rows, "binds": bind_rows, "deps": dep_rows,
    }


LOAD_STATEMENTS = [
    "MATCH (n) DETACH DELETE n",
    "CREATE (:Maker {name: $maker})",
    "UNWIND $artifacts AS a CREATE (:Artifact {id: a.id, kind: a.kind, title: a.title, url: a.url,"
    " locators: a.locators, lapses_on: a.lapses_on, lapse_note: a.lapse_note})",
    "UNWIND $works AS w CREATE (:Work {id: w.id, title: w.title})",
    "UNWIND $renditions AS r MATCH (a:Artifact {id: r.artifact}), (w:Work {id: r.work})"
    " CREATE (a)-[:RENDITION_OF]->(w)",
    "UNWIND $contests AS c CREATE (:Contest {id: c.id, name: c.name, url: c.url,"
    " fictional: c.fictional, results: c.results})",
    "UNWIND $entries AS e MATCH (m:Maker), (c:Contest {id: e.contest})"
    " CREATE (m)-[:ENTERED]->(x:Entry {id: e.id, title: e.title, submitted: e.submitted})"
    "-[:SUBMITTED_TO]->(c)",
    "UNWIND $showcases AS s MATCH (e:Entry {id: s.entry}), (a:Artifact {id: s.artifact})"
    " CREATE (e)-[:SHOWCASES]->(a)",
    "UNWIND $rules AS r MATCH (c:Contest {id: r.contest}), (e:Entry {id: r.entry})"
    " CREATE (c)-[:IMPOSES]->(x:Rule {id: r.id, kind: r.kind, forbids: r.forbids, from: r.from,"
    " until: r.until, says: r.says, basis: r.basis, source: r.source, place: r.place})"
    "<-[:BOUND_BY]-(e)",
    "UNWIND $binds AS b MATCH (r:Rule {id: b.rule}), (t {id: b.target})"
    " WHERE b.label IN labels(t) CREATE (r)-[:BINDS]->(t)",
    "UNWIND $deps AS d MATCH (a:Artifact {id: d.from}), (b:Artifact {id: d.to})"
    " CREATE (a)-[:DEPENDS_ON {carries: d.carries, why: d.why}]->(b)",
]


def load(ledger_path, store=DEFAULT_STORE) -> dict:
    """Rebuild the store from a ledger in ONE transaction.

    A reader that opens the store during the reload sees the old graph or the
    new one, never half of each.
    """
    rows = _rows(read_ledger(ledger_path))
    os.environ.setdefault("RELATE_SNAPSHOT_FORMAT", "json")
    with relate.connect(str(store)) as conn:
        for label in ("Artifact", "Work", "Contest", "Entry", "Rule"):
            conn.execute(f"CREATE INDEX {label.lower()}_id IF NOT EXISTS FOR (n:{label}) ON (n.id)")
        conn.autocommit = False
        try:
            for stmt in LOAD_STATEMENTS:
                conn.execute(stmt, rows)
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        counts = conn.execute(
            "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS n ORDER BY label").fetchall()
        rels = conn.execute("MATCH ()-[r]->() RETURN count(r) AS n").single()["n"]
    return {"nodes": {r["label"]: r["n"] for r in counts}, "relationships": rels}


# ---------------------------------------------------------------- queries

@dataclass
class Hold:
    rule_id: str
    kind: str
    contest: str
    entry: str
    until: dt.date
    start: dt.date
    says: str
    basis: str
    source: str
    chain: list = field(default_factory=list)  # [{"label","id","title"}, {"rel",...}, ...]

    def as_dict(self):
        d = self.__dict__.copy()
        d["until"] = self.until.isoformat()
        d["start"] = self.start.isoformat()
        return d


# A rule holds artifact $t against action $act when the rule binds $t itself,
# or binds the work $t is a rendition of, or binds something that depends on
# $t through DEPENDS_ON edges that all carry $act.
HOLD_QUERY = """
MATCH p = (c:Contest)-[:IMPOSES]->(r:Rule)-[:BINDS]->(b)<-[:RENDITION_OF*0..1]-(a:Artifact)
          -[ds:DEPENDS_ON*0..8]->(t:Artifact {id: $t})
WHERE $act IN r.forbids
  AND r.until >= $on
  AND all(d IN ds WHERE $act IN d.carries)
MATCH (e:Entry)-[:BOUND_BY]->(r)
RETURN r.id AS rule_id, r.kind AS kind, c.name AS contest, e.title AS entry,
       r.from AS start, r.until AS until, r.says AS says, r.basis AS basis, r.source AS source,
       [n IN nodes(p)[1..] | {label: labels(n)[0], id: n.id,
                             title: coalesce(n.title, n.kind, n.name)}] AS nodes,
       [x IN relationships(p)[1..] | {rel: type(x), why: coalesce(x.why, '')}] AS rels
ORDER BY r.from, r.until DESC
"""


def connect(store=DEFAULT_STORE, read_only=True):
    if not Path(store).exists():
        raise FileNotFoundError(f"no Relate store at {store}; run `loadbearing load` first")
    return relate.connect(str(store), read_only=read_only)


def resolve(conn, needle: str) -> list[dict]:
    """Find artifacts by id, locator or title (case-insensitive substring)."""
    rows = conn.execute(
        """MATCH (a:Artifact)
           WHERE a.id = $q OR $q IN a.locators
           RETURN a.id AS id, a.kind AS kind, a.title AS title, 0 AS rank
           UNION
           MATCH (a:Artifact)
           WHERE toLower(a.title) CONTAINS toLower($q)
              OR any(l IN a.locators WHERE toLower(l) CONTAINS toLower($q))
              OR toLower(a.id) CONTAINS toLower($q)
           RETURN a.id AS id, a.kind AS kind, a.title AS title, 1 AS rank""",
        {"q": needle},
    ).fetchall()
    best = {}
    for r in rows:
        if r["id"] not in best or r["rank"] < best[r["id"]]["rank"]:
            best[r["id"]] = dict(r.items())
    if any(v["rank"] == 0 for v in best.values()):
        return [v for v in best.values() if v["rank"] == 0]
    return sorted(best.values(), key=lambda v: v["id"])


def _holds(conn, artifact_id, action, on) -> list[Hold]:
    holds = []
    for row in conn.execute(HOLD_QUERY, {"t": artifact_id, "act": action, "on": on}):
        nodes, rels = row["nodes"], row["rels"]
        chain = []
        for i, n in enumerate(nodes):
            chain.append({"label": n["label"], "id": n["id"], "title": n["title"]})
            if i < len(rels):
                chain.append({"rel": rels[i]["rel"], "why": rels[i]["why"]})
        holds.append(Hold(row["rule_id"], row["kind"], row["contest"], row["entry"],
                          row["until"], row["start"], row["says"], row["basis"],
                          row["source"], chain))
    return holds


def check(conn, artifact_id: str, action: str, on: dt.date) -> dict:
    """Is it safe to do `action` to the artifact on date `on`?"""
    if action not in ACTIONS:
        raise ValueError(f"action must be one of {ACTIONS}")
    art = conn.execute(
        "MATCH (a:Artifact {id: $id}) RETURN a.id AS id, a.kind AS kind, a.title AS title,"
        " a.url AS url", {"id": artifact_id}).fetchall()
    if not art:
        raise KeyError(artifact_id)
    holds = _holds(conn, artifact_id, action, on)
    active = [h for h in holds if h.start <= on]
    upcoming = [h for h in holds if h.start > on]
    safe_from = (max(h.until for h in holds) + dt.timedelta(days=1)) if holds else on
    verdict = "BLOCK" if active else ("WAIT" if upcoming else "SAFE")
    return {
        "artifact": dict(art[0].items()), "action": action, "on": on.isoformat(),
        "verdict": verdict, "safe_from": safe_from.isoformat(),
        "active": [h.as_dict() for h in active],
        "upcoming": [h.as_dict() for h in upcoming],
    }


def cleanup(conn, on: dt.date) -> list[dict]:
    """Every artifact with the first date it can be deleted, earliest first."""
    out = []
    ids = [r["id"] for r in conn.execute("MATCH (a:Artifact) RETURN a.id AS id ORDER BY id")]
    for aid in ids:
        res = check(conn, aid, "delete", on)
        holders = {h["contest"] for h in res["active"] + res["upcoming"]}
        out.append({"id": aid, "kind": res["artifact"]["kind"], "title": res["artifact"]["title"],
                    "verdict": res["verdict"], "safe_from": res["safe_from"],
                    "held_by": sorted(holders)})
    return sorted(out, key=lambda r: (r["safe_from"], r["id"]))


def lint(conn, on: dt.date) -> list[dict]:
    """Promises that cannot all be kept. Each finding names the graph path."""
    findings = []

    # 1. One contest needs a work kept public while another forbids publishing it.
    for r in conn.execute(
        """MATCH (c1:Contest)-[:IMPOSES]->(k:Rule {kind: 'KEEP_PUBLIC'})-[:BINDS]->(a:Artifact)
                 -[:RENDITION_OF]->(w:Work)<-[:BINDS]-(n:Rule {kind: 'NO_PUBLIC_BEFORE'})
                 <-[:IMPOSES]-(c2:Contest)
           WHERE c1 <> c2 AND k.from <= n.until AND n.from <= k.until AND k.until >= $on
           RETURN c1.name AS keep, c2.name AS hide, a.title AS artifact, w.title AS work,
                  k.from AS k_from, k.until AS k_until, n.until AS n_until, k.says AS k_says,
                  n.says AS n_says""", {"on": on}):
        overlap_from = max(r["k_from"], on)
        overlap_to = min(r["k_until"], r["n_until"])
        findings.append({
            "type": "CONTRADICTION", "severity": "high",
            "title": f"'{r['work']}' must be public and hidden at the same time",
            "detail": (f"{r['keep']} needs {r['artifact']} public until {r['k_until']}; "
                       f"{r['hide']} forbids publishing the work before {r['n_until']}. "
                       f"Both apply {overlap_from} to {overlap_to}."),
            "path": ["Contest: " + r["keep"], "KEEP_PUBLIC", "Artifact: " + r["artifact"],
                     "RENDITION_OF", "Work: " + r["work"], "NO_PUBLIC_BEFORE",
                     "Contest: " + r["hide"]],
        })

    # 2. A contest demands exclusivity but the same work is entered elsewhere.
    for r in conn.execute(
        """MATCH (c1:Contest)-[:IMPOSES]->(x:Rule {kind: 'EXCLUSIVE'})-[:BINDS]->(w:Work)
                 <-[:RENDITION_OF]-(a:Artifact)<-[:SHOWCASES]-(e2:Entry)-[:SUBMITTED_TO]->(c2:Contest)
           WHERE c1 <> c2 AND x.until >= $on
           RETURN DISTINCT c1.name AS excl, c2.name AS other, w.title AS work, a.title AS artifact,
                  x.says AS says""", {"on": on}):
        findings.append({
            "type": "EXCLUSIVITY", "severity": "high",
            "title": f"'{r['work']}' is entered in two contests, one of which wants it exclusively",
            "detail": f"{r['excl']}: \"{r['says'].rstrip('.')}.\" It is also entered in {r['other']} as {r['artifact']}.",
            "path": ["Contest: " + r["excl"], "EXCLUSIVE", "Work: " + r["work"], "RENDITION_OF",
                     "Artifact: " + r["artifact"], "SHOWCASES", "Contest: " + r["other"]],
        })

    # 3. Two ceremonies you promised to attend on the same day.
    for r in conn.execute(
        """MATCH (c1:Contest)-[:IMPOSES]->(a1:Rule {kind: 'ATTEND'}),
                 (c2:Contest)-[:IMPOSES]->(a2:Rule {kind: 'ATTEND'})
           WHERE a1.from = a2.from AND c1.id < c2.id AND a1.from >= $on
           RETURN a1.from AS day, c1.name AS one, c2.name AS two, a1.place AS p1, a2.place AS p2""",
        {"on": on}):
        findings.append({
            "type": "CLASH", "severity": "medium",
            "title": f"Two attendance promises on {r['day']}",
            "detail": f"{r['one']} ({r['p1'] or 'place tbd'}) and {r['two']} ({r['p2'] or 'place tbd'}).",
            "path": ["Contest: " + r["one"], "ATTEND " + str(r["day"]), "Contest: " + r["two"]],
        })

    # 4. Something will lapse on its own (trial, expiring share link) while a rule still needs it.
    for r in conn.execute(
        """MATCH (t:Artifact) WHERE t.lapses_on IS NOT NULL AND t.lapses_on >= $on
           RETURN t.id AS id, t.title AS title, t.lapses_on AS lapses, t.lapse_note AS note""",
        {"on": on}):
        holds = [h for h in _holds(conn, r["id"], "stop", r["lapses"])
                 + _holds(conn, r["id"], "delete", r["lapses"]) if h.until > r["lapses"]]
        if holds:
            worst = max(holds, key=lambda h: h.until)
            findings.append({
                "type": "LAPSE", "severity": "high",
                "title": f"{r['title']} lapses on {r['lapses']} but is needed until {worst.until}",
                "detail": f"{r['note'] or 'It lapses on its own.'} {worst.contest}: \"{worst.says}\"",
                "path": [c.get("title") or c.get("rel") for c in worst.chain],
            })
    return findings


def agenda(conn, on: dt.date, days: int = 120) -> list[dict]:
    end = on + dt.timedelta(days=days)
    rows = conn.execute(
        """MATCH (c:Contest)-[:IMPOSES]->(r:Rule)
           WHERE r.until >= $on AND r.from <= $end
           OPTIONAL MATCH (r)-[:BINDS]->(t)
           RETURN r.kind AS kind, c.name AS contest, r.from AS start, r.until AS until,
                  r.says AS says, r.place AS place, collect(coalesce(t.title, t.id)) AS targets
           ORDER BY until, contest""", {"on": on, "end": end}).fetchall()
    return [dict(r.items()) for r in rows]


def overview(conn) -> dict:
    """Nodes and relationships for the web view."""
    nodes = [dict(r.items()) for r in conn.execute(
        """MATCH (n) WHERE NOT n:Maker
           RETURN n.id AS id, labels(n)[0] AS label,
                  coalesce(n.title, n.name, n.kind) AS title, n.kind AS kind,
                  n.until AS until, n.from AS start
           ORDER BY label, id""")]
    rels = [dict(r.items()) for r in conn.execute(
        """MATCH (a)-[r]->(b) WHERE NOT a:Maker
           RETURN a.id AS source, b.id AS target, type(r) AS type, r.why AS why""")]
    for n in nodes:
        for k in ("until", "start"):
            if isinstance(n.get(k), dt.date):
                n[k] = n[k].isoformat()
    return {"nodes": nodes, "relationships": rels}
