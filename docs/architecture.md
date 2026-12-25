# Architecture

mcp-read-source is a read-only MCP server (stdio) that lets an AI agent understand registered local
repositories quickly. Instead of searching and reading whole files, the agent asks for an API entry
point and receives its full call tree with `file:start-end` for every node, then reads only the
methods it needs.

## Modules

| Module | Responsibility |
|---|---|
| `server.py` | MCP tool schemas, argument validation, path safety, text search, file reads. `SourceReader` is the facade every tool calls. |
| `store.py` | The ai-context store. The **only** module that reads or writes `ai-context/`. Owns the gate (`ContextStore.ensure`), the schema, incremental scans, all SQL, the in-memory databases and the per-database file locks. |
| `crypto.py` | Encryption at rest: DPAPI-wrapped key, AES-256-GCM sealing of database images. Imported only by `store.py`. |
| `languages/` | One pack per language (`base.LanguagePack`, registered in `languages/__init__.py`): `parse` turns one file into facts (C#: tree-sitter; `.proto`: regex), `resolver` resolves calls at query time and finds callers, the reverse direction (C#: MediatR, DI, gRPC, base classes, extension methods), `frames` reads stack traces and log lines into `Frame(symbol, path, line)` (C#: `stacktrace.py`); a project file can also yield a `service` fact (C#: `csproj.py`, one service per `.csproj`). Parsers are pure and safe in worker processes. |
| `indexer.py` | Dispatches a file to the pack that owns its extension. |
| `graph.py` | Language-neutral query logic over facts: entry points, trace trees, outlines, symbol lookup, mapping error-text frames onto indexed files (`locate_frame`), reverse trees (`trace(reverse=True)` reuses the forward walker), affected entry points, relations and the service map (`services`, `service_of`); call resolution is delegated to the owning pack's resolver. No SQL. |
| `gitmeta.py` | Reads the checked-out branch and commit from `.git` files (HEAD, refs, packed-refs, worktrees). Never runs git. |
| `gitobjects.py` | Reads git objects from files: loose objects, pack index v2, OFS/REF deltas, trees. Read-only, never runs git. |
| `remotesync.py` | The only module that runs a process: `git ls-remote` and a single-branch `git fetch`, behind a TTL. Also validates branch names and finds the remote by url. |
| `sources.py` | The two places an index is built from: `WorkTree` (stat) and `GitTree` (a commit's tree, blob shas). |
| `paths.py` | Shared file-safety rules: skipped directories/files/suffixes, generated-file patterns, the indexing walker. |

## Request lifecycle

```
tool call
  └─ SourceReader._context(alias)                         every tool except check_connection
       └─ ContextStore.ensure(alias, root, target)
            0. target (env/branch/default_env)?  → remotesync: TTL → ls-remote → fetch one branch
               → ref refs/remotes/<remote>/<branch>, source = GitTree
            1. gitmeta.read_head(root)        → branch + commit       (file reads, ~1 ms; no target)
            2. load ai-context/<alias>-<branch>.sqlite.enc into memory
               (decrypt only if the file changed; missing → seed from the newest DB of the alias)
            3. stored commit and branch == HEAD?  → return Context, NO scan
               otherwise → lock, incremental scan (stat, sha1, parse changed files),
                           seal with AES-256-GCM, atomic rename
  └─ Graph(context) / Context queries                    resolve, trace, outline, find
  └─ optional read through SourceReader.read()           path-checked, ≤ 200 lines (disk or git blob)
```

## Design decisions

- **Store facts per file, resolve at query time.** A file only records what it declares itself
  (types, methods, line ranges, raw calls such as `_service.GetAsync`, DI registrations, proto rpcs).
  Edges such as "A calls B" are never stored: they depend on the whole repository (DI, interface
  implementations), so storing them would force global rebuilds when one file changes. Updating
  the store is therefore always proportional to the number of changed files.
- **One SQLite database per alias and branch**, so switching branches never overwrites another
  branch's index. A new branch is seeded from an existing one, and git checkout only rewrites
  files that differ, so the first scan on a new branch is incremental.
- **Branches are read from git objects, not checked out.** `env`/`branch` need no working copy of that branch, so
  production code can be read while the working tree is on another branch.
- **Commit-based freshness.** If the stored commit equals HEAD, the store is trusted without
  touching the source tree. Uncommitted edits are not indexed until the next commit; reads report
  `stale: true` when the file on disk differs from the index (see [ai-context.md](ai-context.md)).
- **No pre-rendered per-API files.** Rendering a trace from SQLite takes milliseconds; pre-rendered
  trees would go stale whenever a shared service changes.
- **Encrypted at rest, plaintext only in memory.** The DPAPI-wrapped key ties the index to the
  Windows account that runs the MCP; agents reading the files see ciphertext only. See the threat
  model in [ai-context.md](ai-context.md#threat-model).
- **Generated and build output is never indexed** (`bin/`, `obj/`, EF `Migrations/`, `*.Designer.cs`,
  `*.g.cs`). On the reference .NET repository these were 96% of the bytes and never part of an API flow.

## Call resolution (languages/csharp/resolve.py)

For each raw call inside a method, in order:

1. **MediatR**: `Send/Publish(new XRequest(...))` (or a typed local/parameter) → `Handle` in types
   implementing `IRequestHandler<XRequest, …>` / `INotificationHandler<XRequest>`.
2. **Receiver type**: local/parameter declared type, else member chain on the caller's type and its
   base classes (`_repo.Customers.Find` → member `_repo` → its type → member `Customers` → …),
   else a static type name.
3. **gRPC**: a receiver type `XClient` with method `M` or `MAsync` → proto `service X { rpc M }`
   (node marked `[gRPC client]`) → `override M` in types deriving `XBase` (`[gRPC server]`).
4. **Interfaces**: implementations registered in DI (`AddScoped<I, Impl>`) win; otherwise every type
   implementing the interface (generic arguments matched when possible). Test projects are only
   used when nothing else matches.
   With no implementation in the repository, the interface method itself is the target.
5. **Classes**: the method in the type or its base classes, plus every override below the declared type (an abstract
   method is replaced by them). This also covers a base class that calls its own virtual method.
6. **Extension methods**: unresolved instance calls fall back to unique `this`-parameter methods,
   preferring namespaces visible to the caller (usings and enclosing namespaces).

Object creations (`new X(...)`, `: base(...)`) resolve to constructors, and members used without a call (`x.Total`,
`Select(Helper.Map)`) to bodied properties and methods; one that resolves to nothing is dropped, not counted as external.

`callers` runs the same resolution backwards. `Graph.impact` walks it up to the entry points and also collects what it
could not decide (`Resolver.unverified`), so that "no caller found" is never reported as "safe to change".

Calls that leave the process are linked by what both sides write in the code (`_remote_targets`):

- **HTTP**: the URL of `GetAsync`, `PostAsJsonAsync`, … or `new HttpRequestMessage` (a literal, an interpolated or
  concatenated string, a local or a field of the file) without host and query, against the routes. Segments are compared
  from the end, because the client's base address may hold the first ones; the closest routes win and ties are ambiguous.
- **Messages**, for any library: a sending verb (`Publish`, `Send`, `Produce`, …) with a typed message, against classes
  that implement a generic interface and take that type. An interface named like a consumer (`IConsumer<T>`,
  `IHandleMessages<T>`) is enough; any other (`IReactTo<T>`) counts only when it has one such method, that returns nothing,
  and something sends `T`. That keeps `IValidator<T>`, `IRepository<T>` and `IEntityTypeConfiguration<T>` out.

A request is never matched to a route of the caller's own project, so a gateway that exposes the path it forwards does not
seem to call itself. What stays unmatched (`Resolver.outgoing`) is looked up in the linked projects (`Resolver.receivers`),
and the reverse for callers (`Graph.remote_callers`). `Links` opens those projects on demand, each through the gate; a node
of the walk is a method of one `Graph`, and a graph of a linked project prefixes what it prints with its alias.

Overloads are filtered by argument count. When several candidates remain, every candidate is shown
and marked `? ambiguous`. Anything else is counted as an external call (framework, NuGet, LINQ).

## Limits

- Resolution is syntactic: no type inference for `var x = Factory()` results, no generic constraint
  solving, no reflection. Ambiguity is reported, never hidden.
- URLs and topic names from configuration are not linked; they are reported (`not followed`, `unknown URLs`).
- Only C# and `.proto` are indexed. Other files are still available through text search and reads.
- Reads are capped at 200 lines per call and files larger than 1 MiB are skipped.
