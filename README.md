# Loadbearing

Ask the graph before you, or your coding agent, delete, hide or change something a contest still needs.

![Loadbearing web view](docs/web.png)

## Use case

People who enter hackathons and contests make promises that outlive the deadline:

- "The repository must remain public with that tag through the end of judging and the winner announcement." (this hackathon)
- "The demo URL must keep working until results."
- "Films must not be published online before the results are announced."
- "No commits after the submission deadline."

Each promise is in a different rulebook, and it binds one thing you submitted. The trouble starts with the things it does not name. A demo site that must stay up reads from a database you created for an older, finished hackathon. A README that must stay public embeds a video. A film that one contest wants hidden until results is the same film another contest wants posted publicly. Clean-up day, by hand or by a coding agent, is when these hidden links break: you delete the "old" database, make the "old" video private, push a fix to a frozen repo.

Loadbearing keeps contests, their rules, your entries, the things they showcase, the works those things are renditions of, and what depends on what in one Relate graph. Then it answers:

| Question | Command |
| --- | --- |
| Can I do this to that thing today? If not, which promise says no, and through which path? | `loadbearing check <thing> --action delete` |
| What can I clean up, and from which date? | `loadbearing cleanup` |
| Which of my promises cannot all be kept? | `loadbearing lint` |
| What is still running? | `loadbearing agenda` |
| Stop my coding agent from breaking a promise | `loadbearing-hook` (Claude Code `PreToolUse` hook) |

The relationships that matter:

```
(:Maker)-[:ENTERED]->(:Entry)-[:SUBMITTED_TO]->(:Contest)-[:IMPOSES]->(:Rule)<-[:BOUND_BY]-(:Entry)
(:Rule)-[:BINDS]->(:Artifact | :Work)
(:Entry)-[:SHOWCASES]->(:Artifact)-[:DEPENDS_ON {carries, why}]->(:Artifact)
(:Artifact)-[:RENDITION_OF]->(:Work)
```

A rule holds an artifact against an action when the rule binds the artifact, or binds the work it is a rendition of, or binds something that depends on it through `DEPENDS_ON` edges that all *carry* that action. `carries` is what makes the answer precise: deleting the database breaks the demo site, making it private does not; stopping a site does not break a video that recorded it.

## How it uses Relate

- **Mode: directory store with the JSON codec** (`store/graph.json`).
- **Why this mode:**
  - The graph is the deliverable. A judge, or you in a code review, can read and diff `store/graph.json` without any tool.
  - A directory store lets a `read_only=True` reader open beside the writer. The agent hook and the web view open the store read-only on every call, while `loadbearing load` rewrites it.
  - Persistent, so the store in this repo is the store the demo uses.
- **What the graph models:** the promises above, as 35 nodes and 63 relationships in the demo ledger.
- **Relate features used:**
  - the embedded Python client (`relate-db`, no server);
  - one explicit transaction per reload (`autocommit = False`, then `commit()` or `rollback()`), so a reader never sees half a graph;
  - variable-length paths with a path predicate (`[ds:DEPENDS_ON*0..8]` and `all(d IN ds WHERE $act IN d.carries)`);
  - `UNWIND` bulk loads with typed `DATE` parameters, and id indexes;
  - `relate serve --mcp stdio --read-only`, which serves the same store to any MCP agent.

The core query (from `loadbearing/graph.py`):

```cypher
MATCH p = (c:Contest)-[:IMPOSES]->(r:Rule)-[:BINDS]->(b)<-[:RENDITION_OF*0..1]-(a:Artifact)
          -[ds:DEPENDS_ON*0..8]->(t:Artifact {id: $t})
WHERE $act IN r.forbids AND r.until >= $on
  AND all(d IN ds WHERE $act IN d.carries)
RETURN r.kind, c.name, r.until, r.says, nodes(p), relationships(p)
```

## Setup and run

Prerequisites: Python 3.11 or later (Windows, macOS or Linux). No account, no server, no API key.

```bash
git clone https://github.com/lutimize/loadbearing && cd loadbearing
python -m venv .venv
# Windows: .venv\Scripts\activate     macOS/Linux: source .venv/bin/activate
pip install -e .
```

The store is already in the repo. First results (the demo data is set around the judging week, so pass `--on 2026-12-14` to see what a judge would see on that day):

```bash
loadbearing check autumn-pg --action delete --on 2026-12-14
loadbearing lint --on 2026-12-14
loadbearing cleanup --on 2026-12-14
loadbearing serve            # http://127.0.0.1:8791/?on=2026-12-14
```

Expected first answer:

```
BLOCK  Do not delete autumn-jam Postgres (free tier) on 2026-12-14.
  held by Civic Data Sprint (fictional) (KEEP_RUNNING 2026-12-01 .. 2027-01-15, stated)
    "The demo URL must keep working until results."
    path: (Rule: KEEP_RUNNING) -[BINDS]-> (Artifact: binday demo site) -[DEPENDS_ON: Bin Day reused the autumn database for its collection schedule table]-> (Artifact: autumn-jam Postgres (free tier))
  safe from 2027-01-16
```

`lint` finds four problems in the demo ledger: a contradiction (one film must be public and hidden at the same time), an exclusivity breach, two ceremonies on one day, and a free-tier database that lapses before the demo that needs it may stop.

Every read command takes `--json` for an agent-friendly envelope. Exit code 3 means blocked or findings, 0 means safe.

### Rebuild the graph from your own ledger

The ledger is a TOML file people edit by hand (`examples/ledger.toml` documents every field):

```bash
loadbearing load examples/ledger.toml      # rebuilds store/ in one transaction
```

### Guard a coding agent (Claude Code hook)

Copy `hooks/claude-code-settings.example.json` into your project's `.claude/settings.json`. Before every shell command, the hook reads the command, guesses the action (`delete`, `make_private`, `stop`, `modify`, `publish`), finds the things the command names (repo slugs, URLs, file paths from each artifact's `locators`), and asks the graph. A held thing is denied with the promise and the path:

```bash
echo '{"tool_name":"Bash","tool_input":{"command":"gh repo edit demo-maker/loadbearing --visibility private"}}' \
  | LOADBEARING_TODAY=2026-12-14 loadbearing-hook
```

```
Loadbearing: 'loadbearing repo' is still load-bearing (make_private blocked until 2026-12-18).
- Relate by Neo4j Hackathon (KEEP_PUBLIC until 2026-12-17): "must remain public with that tag through the end of judging and the winner announcement"
```

`LOADBEARING_STORE` points the hook at another store. `LOADBEARING_TODAY` fixes the date for demos.

### Let any MCP agent query the graph

With the Relate CLI installed ([install guide](https://relatedb.ai/docs/get-started/install)), `hooks/mcp.example.json` serves this store read-only over MCP (`get_schema`, `read_cypher`). `AGENTS.md` gives an agent the schema and the queries to ask.

### Tests

```bash
python -m unittest discover -s tests -v
```

16 tests load the ledger into a temporary store and cover every verdict, the four lint findings, the hook, and the one-transaction reload (a failed reload keeps the old graph).

## Where the data lives

- `store/`: the persistent Relate directory store (JSON codec). `store/graph.json` is the whole graph.
- `examples/ledger.toml`: the source the store is built from.

All contests, entries and artifacts in the demo ledger are fictional, except the Relate by Neo4j Hackathon, whose two rules are quoted from https://relate.devpost.com/rules. No real accounts are touched: Loadbearing only reads its own graph and never runs the commands it checks.

## Built with

- Relate by Neo4j 1.2.0 (`relate-db` Python client; Relate CLI for the optional MCP server)
- Python standard library (`tomllib`, `http.server`, `unittest`)
- AI-assisted development: the code, tests and docs were written with Claude Code (an AI coding assistant).

## License

MIT
