# Loadbearing graph: notes for coding agents

Before you delete, make private, stop, push to, or publish anything the user once submitted to a contest or hackathon, ask this graph whether a promise still holds it.

## Two ways in

1. Command line (simplest): `loadbearing check <repo slug | URL | path | id> --action <delete|make_private|stop|modify|publish> --json`.
   - `verdict` is `BLOCK`, `WAIT` or `SAFE`.
   - Exit code 3 means blocked.
   - `active[].chain` is the graph path that explains why.
2. MCP: `relate serve --database ./store --mcp stdio --read-only` (see `hooks/mcp.example.json`). Use `get_schema`, then `read_cypher` with the queries below. The store is read-only for you; the user changes it by editing the ledger and running `loadbearing load`.

## Schema

```
(:Maker)-[:ENTERED]->(:Entry {id, title, submitted})-[:SUBMITTED_TO]->(:Contest {id, name, url, fictional, results})
(:Contest)-[:IMPOSES]->(:Rule {id, kind, forbids, from, until, says, basis, source, place})<-[:BOUND_BY]-(:Entry)
(:Rule)-[:BINDS]->(:Artifact {id, kind, title, url, locators, lapses_on, lapse_note})
(:Rule)-[:BINDS]->(:Work {id, title})
(:Entry)-[:SHOWCASES]->(:Artifact)
(:Artifact)-[:DEPENDS_ON {carries, why}]->(:Artifact)
(:Artifact)-[:RENDITION_OF]->(:Work)
```

- `Rule.kind` is one of `KEEP_PUBLIC`, `KEEP_RUNNING`, `FREEZE`, `NO_PUBLIC_BEFORE`, `EXCLUSIVE` or `ATTEND`.
- `Rule.forbids` lists the actions the rule forbids while `from <= date <= until`.
- `DEPENDS_ON.carries` lists the actions on the target that break the source.
- `Rule.basis` says whether the rule is quoted (`stated`) or partly assumed. Tell the user when it is assumed.

## Queries

What holds artifact `$t` against action `$act` on or after `$on`:

```cypher
MATCH p = (c:Contest)-[:IMPOSES]->(r:Rule)-[:BINDS]->(b)<-[:RENDITION_OF*0..1]-(a:Artifact)
          -[ds:DEPENDS_ON*0..8]->(t:Artifact {id: $t})
WHERE $act IN r.forbids AND r.until >= date($on)
  AND all(d IN ds WHERE $act IN d.carries)
RETURN c.name AS contest, r.kind AS kind, r.from AS from, r.until AS until, r.says AS says,
       [n IN nodes(p) | coalesce(n.title, n.name, n.kind)] AS path
```

Find an artifact from what the user typed:

```cypher
MATCH (a:Artifact)
WHERE a.id = $q OR $q IN a.locators OR toLower(a.title) CONTAINS toLower($q)
RETURN a.id, a.kind, a.title, a.locators
```

Everything still running after a date:

```cypher
MATCH (c:Contest)-[:IMPOSES]->(r:Rule) WHERE r.until >= date($on)
OPTIONAL MATCH (r)-[:BINDS]->(t)
RETURN r.kind, c.name, r.from, r.until, collect(t.title) AS binds ORDER BY r.until
```

## Rules for you

- If anything holds the thing, do not act. Show the user the contest, the quoted rule, the path and the safe date, and ask.
- Loadbearing only knows what is in the ledger. A thing that is not in the graph is "unknown", not "safe".
