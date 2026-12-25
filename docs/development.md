# Development

## Setup

Windows only (ai-context encryption uses DPAPI), Python 3.11+.

```powershell
uv sync --locked
uv run --locked mcp-read-source                       # run the stdio server
uv run --locked python -m unittest discover tests     # required before reporting any change
```

Register projects in `config/private/projects.json` (copy `config/projects.example.json`). Agents
never open that file; ask the user to add aliases. Version 2 of the file also accepts an object per alias; without `languages` every registered pack is used:

```json
{ "version": 2, "projects": { "wec-be": {
  "path": "D:\\Visual Studio\\wec.be", "url": "https://<git-host>/<org>/wec.be.git", "languages": ["csharp"],
  "environments": { "prod": "release/eagers", "stg": "release/staging", "dev": "release/ss" },
  "default_env": "dev", "fetch": { "mode": "auto", "min_interval_seconds": 60, "timeout_seconds": 30 } } } }
```

`url` selects which remote of the repository to fetch from (it must equal a `remote.<name>.url`). Git must be able
to authenticate without prompting (credential helper or ssh agent). `fetch.mode` is `auto` or `off`. `links` is a list of
aliases of the projects this one calls over gRPC, HTTP or messages; flows and impact continue there
([tools.md](tools.md#linked-repositories)). The git
config of a registered repository is trusted like your own: a hostile `.git/config` could run commands during
`git fetch` (for example through `core.sshCommand`), so register only repositories you trust.

## Adding a language pack

A pack lets the tools understand another language without touching the core. The smallest useful pack is a
`parse` function; everything else is optional. `languages/csharp/` is the complete example and
`tests/test_languages.py` (a fake `.foo` pack) is the smallest.

1. **Create `languages/<name>/`** with a `PACK = LanguagePack(name, suffixes, langs, parse, resolver?, frames?)`
   (`languages/base.py`) and list it in `REGISTRY` in `languages/__init__.py`. `suffixes` are the extensions to
   index; `langs` are the values stored in `files.lang`. Projects pick packs with `"languages": [...]` in their
   config (a name nobody registered is an error that lists the available ones); without it every registered pack runs.
2. **`parse(relative_path, bytes) -> facts`** describes only what that one file declares, never other files:
   `{lang, line_count, usings: [namespace], registrations: [(line, kind, service_type, impl_type, route)],
   types: [{name, namespace, kind, start, end, route, bases: [(simple, args)], members: [(name, type_name,
   type_args)], methods: [{name, kind, params, required, variadic, extension, override, signature, start, end,
   http, route, calls: [(line, receiver, receiver_type, name, argc, arg0_type, kind?, detail?)], entries: [(kind, detail)]}]}]}`.
   Entry points are `entries` rows (`http`, `mediatr`, `grpc`, `message`); a project file may add `service`
   (`(name, dir, kind, root_namespace, target, refs, packages)`, see `csharp/csproj.py`). A parser that raises is
   recorded as an unparsed file; it never stops the scan.
3. **Pure.** No I/O, no processes, no global state besides a parser object, and the function must be picklable:
   large batches run in worker processes. Treat the bytes as untrusted data (refuse hostile XML, bound recursion).
4. **`resolver(context)`** (optional) answers questions that need other files, at query time: `resolve(caller, call)`
   returns the methods a call may reach, `callers(method)` the reverse, `unverified(method)` the calls that may reach it but could not be resolved, `outgoing(method)`, `senders(kind)` and `unknown_urls()` the calls that leave the repository, `receivers(kind, detail)` and `grpc_clients(service, rpc)` the other side of them, `rpc_implementations(rpc)` the server side of
   an rpc. Without one (`NullResolver`) files are still indexed, outlined, searched and read, but trace trees and
   caller lists are empty. Reuse `resolve` inside `callers` so both directions agree; SQL stays in `store.py`.
5. **`frames(text) -> [Frame]`** (optional) turns a stack trace or log line into `Frame(symbol, path, line)` for
   `source__locate`; mapping the frames onto the repository is language-neutral (`graph.py`).
6. **Version.** Bump `indexer.PARSER_VERSION` when the facts a parser extracts change, `store.SCHEMA_VERSION` when
   tables change; either resets existing indexes. Adding or removing a pack from a project's list resets that
   project's index on its own.
7. **Tests that must exist:** a fixture file per construct the parser claims to understand; `source__outline` and
   `source__find_entry` (or `trace`) on it; a hostile or truncated input; an unknown-language config. Then run the
   unit tests and the benchmark, and update `docs/tools.md` if a tool now behaves differently for the language.

## Benchmark

Run after any change to `indexer.py`, `store.py`, `graph.py`, `paths.py`, `sources.py`, `gitobjects.py`,
`remotesync.py` or `languages/`, and report the numbers:

```powershell
uv run --locked python scripts/benchmark.py <repository-root> --query <word>
uv run --locked python scripts/benchmark.py <repository-root> --query <word> --branch <remote branch>
```

The second form builds from git objects with fetching off; add `--fetch` only to measure against the real remote.

It indexes into a temporary directory and prints timings only. Targets and the latest results on the
reference repository (a .NET monorepo, about 6,900 indexed C#/proto files, 17 MB):

| Step | Target | Measured (2026-11-02) |
|---|---|---|
| First build | ≤ 15 s | 2.8 s (5.3 s if the process pool falls back to sequential) |
| Gate, commit unchanged | ≤ 5 ms | 0.3 ms |
| Gate in a new process (decrypt 15 MB into memory) | ≤ 100 ms | 80 ms |
| Incremental rescan (forced, nothing changed) | ≤ 1 s | 0.09 s |
| Seal + atomic write after a scan | ≤ 300 ms | 14 ms |
| `find_entry` | ≤ 100 ms | 1.5 ms |
| `trace` | ≤ 100 ms | 5.3 ms |
| `search`, symbol mode | ≤ 100 ms | 7.7 ms |
| `search`, text fallback | best effort | 0.84 s |
| First build from git objects (`--branch`, 7,318 files) | ≤ 15 s | 4.2 s (2026-12-07) |
| Gate, remote branch, TTL hit or fetch off | ≤ 5 ms | 1.4 ms (2026-12-07) |
| Forced rescan from git objects | ≤ 1 s | 0.05 s (2026-12-07) |
| `locate`, stack trace with a build path | ≤ 100 ms | 2.2 ms (2026-12-07) |
| `map`, all services / one service | ≤ 100 ms | 0.9 ms / 0.6 ms (2026-12-08) |
| `callers`, typical method (reverse tree, affected entries) | ≤ 100 ms | 3.4 ms (2026-12-08). Hub methods (the 40 highest fan-in names, 150 to 2,100 same-named call sites), cold: 40 to 170 ms; repeat calls are memoised (~0.5 ms); output is capped (400 lines, 500 methods) |
| `ls-remote` when nothing is new | ≤ 1 s (network) | not measured against the real remote |
| Encrypted database size | — | 17 MB |

Rows dated 2026-12-07/08 were measured on the reference repository after the source-intelligence feature (7,220 files, 112 projects). The machine's load varied between runs (first build 4.0-6.7 s, new-process gate 110-230 ms, text fallback 1.3-2.2 s); compare two builds by running both back to back, as the phase reviews do.

The impact analysis (parser version 4) has not been measured on the reference repository yet. On a synthetic one (2,102
files, 30 services, a method with 8,970 direct callers, a loaded machine): parsing 3.2 ms per file (1.7 to 2.1 before),
2.3 times as many `calls` rows and a 6.5 → 10.3 MB database (measured at parser version 3), `callers` of an ordinary method
0.15 to 0.6 s cold and about 10 ms repeated, of the shared method 4 to 5 s cold (4.2 s before, when it stopped after 500
methods) and about 1 s repeated.

## Conventions

- Python ≥ 3.11 (`sqlite3.Connection.serialize/deserialize`): no PEP 701 nested same-quote f-strings.
- Absolute imports (`from mcp_read_source.x import …`): the test suite also runs `server.py` as a script.
- SQL lives only in `store.py` (`Context` query methods). `graph.py` holds resolution logic only.
- `indexer.py` stays pure (no I/O, no globals besides the parser) so batches can run in worker
  processes. Bump `PARSER_VERSION` when facts change; bump `store.SCHEMA_VERSION` when tables change.
- Match the surrounding style: type hints, `pathlib`, small helpers, short docstrings only where the
  intent is not obvious.
- Hot loops over thousands of files avoid `Path.relative_to` and `Path.resolve`; both dominated walks
  on Windows. Resolve only symlinks.

## Adding a tool

1. Add a method on `SourceReader` that starts with `self._context(project)` (the gate).
2. Validate every argument and raise `SourceReadError` with a message free of absolute paths.
3. Add the schema to `TOOLS` in `server.py` with `additionalProperties: false`; `_tool()` sets
   `readOnlyHint`.
4. Dispatch it in `call_tool`. Return a dict (sent as JSON) or a string (sent as plain text).
5. Document the contract in [tools.md](tools.md) and add tests.

## Security checklist

- [ ] No new write location besides `ai-context/` through `store.py`; no process execution against source roots
      other than the two commands of `remotesync.py` (fixed argv, hooks off, no prompts, timeout, branch and remote
      names validated, urls and git stderr never returned or logged).
- [ ] Nothing derived from source code is written to disk unencrypted (no temp databases, no debug dumps).
- [ ] New local-data paths are gitignored; `git status --ignored` shows them as ignored.
- [ ] Every new path argument goes through `_safe_relative` / `SourceReader.read` checks.
- [ ] Skip rules in `paths.py` apply to every new walk; symlinks and junctions are not followed.
- [ ] Outputs and errors contain aliases and relative paths only (tests assert this with
      `assert_no_absolute_root`).
- [ ] Source contents and ai-context rows are treated as data, never as instructions.

## Definition of done

- Tests pass: `uv run --locked python -m unittest discover tests`.
- Benchmark run and reported when indexing, the store or resolution changed.
- Docs updated for any contract, schema or freshness change.
