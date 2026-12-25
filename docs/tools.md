# Tools

Every tool is read-only (`readOnlyHint`), rejects unknown arguments, and identifies projects by
alias. Every tool except `source__check_connection` and the `baton_*` tools runs the ai-context gate first (see
[ai-context.md](ai-context.md)); "scans" below means "may run the incremental scan when the commit
changed".

## Choosing the code: `env` and `branch`

Every tool except `source__check_connection` accepts two optional arguments. Which code is read, in order:
`branch` (any valid remote branch name, overrides `env`) → `env` (a key of the project's `environments`, for
example `prod`, `stg`, `dev`) → the project's `default_env` → the checked-out working tree (when the project
has no `default_env`).

A remote branch is read as its **latest commit**: before answering, the gate checks the remote (see
[ai-context.md](ai-context.md#remote-branches)) and indexes from git objects without touching the working
tree. Results then carry `env` (when chosen by environment) and `remote` (`up to date`, `fetched`,
`unreachable`, `branch missing on remote`, each with `checked Ns ago`, or `fetch off`). `branch` is
`origin/<branch>` and `stale` is never true, because file contents come from the indexed commit.

## Recommended agent workflow

-1. A new repository? `source__map(project)` first: services, their entries and dependencies.
0. An error text or stack trace from the logs? `source__locate(project, text, env="prod")` goes straight to the method and its code.
1. `source__find_entry(project, "customer search")` → pick an entry `id` (`path:line`).
2. `source__trace(project, id)` → the whole flow with `file:start-end` per node.
3. `source__read_symbol(project, "path:line", relations=true)` on the nodes you actually need (code plus direct callers and callees). `source__callers(project, "Type.Method")` answers "what does a change here affect?" (see [Impact of a change](#impact-of-a-change)).
4. `source__outline(project, path)` instead of reading a whole file to see its structure.
5. `source__search` for anything that is not a symbol; `source__read` for arbitrary line ranges.

## Reference

| Tool | Arguments | Returns |
|---|---|---|
| `source__check_connection` | none | `configured_projects` (aliases only), `languages` (`{alias: [pack names]}`) and, for projects that declare them, `environments` (`{alias: {default, branches}}`) and `links` (`{alias: [aliases it calls]}`). Never urls or paths. No gate. |
| `source__index` | `project`, `force?` | `branch`, `commit` (12 chars), `ai_context` (`cached (no scan)` or `rescanned`), `files_seen`, `parsed`, `unchanged_content`, `removed`, `seeded_from_other_branch`, `elapsed_ms`, `indexed` counts, `entries` per kind. `force=true` rescans even when the commit matches. |
| `source__find_entry` | `project`, `query`, `kind?` (`http`, `grpc`, `mediatr`, `message`), `service?`, `limit?` (1–100, default 20) | `matches[]` with `service` (when the repository has project files), `id` (`path:line`), `kind`, `name` (`GET /api/x/{id}`, `Service.Rpc`, `Request -> Handler.Handle`, `message Type -> Consumer.Method`), `handler`, `path`, `line`, `end_line`, `score`; `total`. Exact and substring matches rank first; fuzzy matching (typos) only runs when nothing matches directly. |
| `source__map` | `project`, `service?` | Plain text. Without `service`: the status line, totals, and a table with one row per service (`.csproj`): kind, directory, entry counts per kind and the services it depends on (from `ProjectReference`); entries outside every project are counted separately. The `message` column appears when there are consumers, and `messaging:` lines name the messaging packages in use; clients that address a topic by name (Kafka, RabbitMQ, Service Bus SDKs) are marked as not followed. With `service` (case, a fragment or a typo is tolerated; ambiguous or unknown names list candidates): its kind, directory, target, packages, neighbours both ways and every entry as `name → handler path:start-end`, per kind, at most 300 each. |
| `source__trace` | `project`, `entry`, `max_depth?` (default unlimited, hard cap 400), `include_external?` | Plain text: a header (branch, commit, cache state, node and call counts, legend), `flow:` (the numbered steps between services, at most 60, left out when the flow stays in one service), `not followed:` (HTTP calls and messages whose receiving side is not in the repository, or whose URL is built at run time) and the tree. A node that enters another service ends with `{service}`. `entry` accepts an entry id, `path:line`, a route, `Controller.Action`, `Service.Rpc` or `Type.Method`. Output is capped at 3000 lines (`TRUNCATED` in the header). |
| `source__outline` | `project`, `path` | Plain text: the path (plus `stale` when the file changed since the indexed commit), then each type and its methods with signatures and `Lstart-end`. |
| `source__read_symbol` | `project`, `symbol`, `start_line?`, `relations?` | `symbol`, `kind`, `path`, `start_line`, `end_line`, `signature`, `content`, `read_from`, `read_to`, `stale`, and `next_start_line` when the symbol is longer than 200 lines. `symbol` accepts `path:line`, `Type.Method` or `Type`. With `relations=true` (methods only) it also returns `callers[]` and `callees[]` one level deep, each `{symbol, at, via, lines}` (at most 30 each; `relations_truncated`), so code and neighbours arrive in one call. |
| `source__callers` | `project`, `symbol`, `max_depth?` (default 8, cap 400) | Plain text: the usual status line, the impact summary (see [Impact of a change](#impact-of-a-change)), a legend and the reverse call tree. Callers are found across DI, gRPC (client call → proto rpc → server implementation) and MediatR (`Send`/`Publish` of the handler's request), with the call lines (`Lnn`) and `[via]`; entry points are tagged `← GET /api/x`. Output is capped at 400 lines (`TRUNCATED`). `symbol` accepts what `source__trace` accepts, and a type (every method, constructor and bodied property of it). |
| `source__locate` | `project`, `text` (≤ 20,000 characters), `max_frames?` (1–10, default 5) | From an error text to the code that raised it. `text` may be a .NET stack trace, OpenTelemetry attributes (`code.filepath` + `code.lineno`), `File.cs:100`, `File.cs line 100` or `Namespace.Type.Method`. Returns the usual header, `origin` (`path:line in Type.Method`), `frames[]` (`path`, `symbol`, `service`, `kind`, `start_line`, `end_line`, `line` when the text gave one, `content`, `stale`), `affected_entries` (entry points reached by the origin method, as in `source__callers`; `affected_entries_partial` when cut short), `omitted_frames` (located beyond `max_frames`) and `skipped_frames` (not in this branch: framework, libraries, other repositories). `content` is the whole method (at most 200 lines, centred on `line`), numbered, with the error line marked `>>`. Build-time paths (`/app/src/...`, `C:\agent\...`) are matched to repository paths by their longest common trailing segments; a file that declares the frame's type breaks ties. Compiler-generated names (`<Get>d__5.MoveNext`, `<>c__DisplayClass`, lambdas) are mapped back to the method. Errors: `No application frame in input`. |
| `source__search` | `project`, `query`, `glob?`, `limit?` (1–100, default 50), `mode?` | `mode=auto` (default): identifier-like queries are looked up in ai-context symbols (types, methods, routes); if nothing matches, falls back to a text scan. `mode=symbol`: ai-context only. `mode=text`: case-insensitive substring scan of up to 20000 files. Result has `source` (`ai-context`, `disk` or `git`), `matches`, `total`, `truncated`. |
| `source__read` | `project`, `path`, `start_line?`, `max_lines?` (1–200) | `path`, `start_line`, `end_line`, `total_lines`, `content`. |

## Trace legend

```
AcbController.Get  src/Api/AcbController.cs:12-18
├─ L15 AcbService.GetAsync  src/Services/AcbService.cs:6-10  [DI IAcbService]
│  ├─ L8 CoreProto.GetItem (proto)  protos/core.proto:5-5  [gRPC client]
│  │  └─ CoreProtoService.GetItem  src/Core/CoreProtoService.cs:5-8  [gRPC server]
│  │     ├─ L7 SqlItemRepository.FindAsync  src/Core/CoreProtoService.cs:11-11  [impl IItemRepository]  ? ambiguous
│  │     │  └─ L11 SqlItemRepository.Load  src/Core/CoreProtoService.cs:11-11
│  │     └─ L7 CachedItemRepository.FindAsync  src/Core/CoreProtoService.cs:12-12  [impl IItemRepository]  ? ambiguous
│  └─ L9 AcbService.Map  src/Services/AcbService.cs:11-11
│     └─ L11 AcbService.Map  src/Services/AcbService.cs:12-12
│        └─ L12 AcbService.Map  src/Services/AcbService.cs:12-12  ⟲ recursive
├─ L16 RefreshAcbHandler.Handle  src/Handlers/RefreshAcbHandler.cs:5-5  [MediatR RefreshAcbCommand]
└─ (+1 external calls)
```

- `Lnn`: line of the call inside the parent method (several lines are joined: `L39,L41`).
- `[via]`: how the call was resolved (`DI I…`, `impl I…`, `gRPC client`, `gRPC server`,
  `MediatR X`, `extension`, `override of X`, `new`, `HTTP GET api/x/{}`, `message X`).
- `↺ see above`: already expanded earlier in this tree (each method expands once).
- `⟲ recursive`: the method is already on the current path.
- `? ambiguous`: several candidates matched; all are shown.
- `(+N external calls)`: calls into framework or library code; pass `include_external=true` to list them.

## Impact of a change

`source__callers` starts with a summary. It is syntactic, so it never says that a change is safe:

```
affected entries: GET /api/x/stock; Stock.Take
by service: Jobs: Stock.Take | Web: GET /api/x/stock
other roots: Worker.ExecuteAsync (BackgroundService)
shared by: 2 direct callers in 1 service
tests: 1 test method reaches it
not verified: 1 call to the same name on a receiver of unknown type: src/Web/XController.cs:12
verdict: affects 2 entry points in 2 services | INCOMPLETE: 1 call could not be resolved
```

- `affected entries`: every route, rpc or MediatR request that reaches the symbol through any chain of callers (at
  most 100 listed); `PARTIAL` when the search stopped after 20,000 methods. `none found` is not proof that nothing uses it.
- `by service`: the same entries per service (counts only when there are more than 20).
- `other roots`: methods that reach it and that nothing in the repository calls. In brackets: the base types from
  outside the repository, which probably run them (`BackgroundService`, `IConsumer<OrderCreated>`), or `no caller found`.
- `not verified`: calls to a method of the same name whose receiver type is unknown (`var x = Create(); x.Run()`), for the symbol
  and for every caller on the way up. Read these lines before trusting the result; the verdict says `INCOMPLETE`.
- `unknown URLs`: HTTP calls whose URL is not written in the code. Listed when the change reaches an HTTP route, because any
  of them may call it.
- Interface and abstract methods, overrides, bodied properties, method groups (`Select(Helper.Map)`) and constructors
  count as uses. A constructor that the DI container runs is reached by every member of its type.

## Linked repositories

A project may declare `links`: the aliases of the projects it calls. `source__trace` then continues in them where a gRPC
call, an HTTP call or a message leaves the repository, and `source__callers` climbs into the projects that link to the
one asked for.

- Such nodes, services and entries start with the alias: `OrdersController.Get  orders:src/Orders.cs:3-3  {orders:Orders}`.
  To read one, call the tool with that alias as `project`. They are not part of the result's `file` evidence, because a
  batonworks plan is bound to one project.
- `linked:` in the header names each project that was opened, its branch and commit, or `(not readable)`; a project that
  could not be read makes the verdict `INCOMPLETE`. A project is opened only when a call leads there.
- A linked project is read in the same environment when it declares it, else in its own `default_env`. `branch` applies
  only to the project that was asked for.
- Only linked, registered projects are searched. A caller in any other repository is not seen and not reported.
- `source__locate` lists `affected_entries` of its own project only.

## Errors

Errors are returned with `isError` and a short message that never contains absolute paths, e.g.
`Unknown project alias`, `File is not indexed`, `Several methods match: A.B @ src/a.cs:10; …`, `Unknown environment for <alias>; declared: …`, `branch is not a valid branch name`,
`No application frame in input`, `Branch not found on remote`, `Branch is not fetched and the remote was not reached`,
`The configured url matches no remote of the repository`, `Remote branches need a git repository`,
`path must remain inside the registered project`. Unexpected failures return
`Source read failed (<ExceptionType>)`.

## batonworks envelope and tools

Every result also carries the [batonworks result envelope](../../batonworks/docs/child-protocol.md) in
`structuredContent`; the text is unchanged. `status` is `ok`, `partial` (the result says `truncated`, or a tree says
`TRUNCATED`) or `error` with `error.kind` (`not_configured`, `not_found`, `upstream`, else `invalid_input` for a bad
argument; `src/mcp_read_source/baton.py`). Tools whose manifest declares `file` evidence list the files they name, as
`{"id": "F1", "type": "file", "ref": "<alias>:<relative path>[:start[-end]]"}` (at most 50).

`baton_describe` (the manifest `MEANINGS`), `baton_health` (`check`; group `source_projects`: `local` when a project
is registered, else `unset`; it reads no source root) and `baton_fetch` (always `not_found`: pages use `start_line`
and `limit`) are for batonworks only; they skip the gate and batonworks hides them from agents. The manifest declares
protocol `1.1`: every tool has `access: read`, and the `env` argument is the entity `branch`, because it picks a git
branch, not a data environment. A new or renamed tool, or one whose kind, access or `env` argument changes, updates
`MEANINGS` in the same change.
