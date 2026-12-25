# mcp-read-source

Read-only MCP access to explicitly registered local source repositories, with a per-branch
**ai-context** index so agents can follow an API flow without reading whole files. The Hub launches
this server over stdio.

```
source__map            services (one per .csproj), entry counts, dependencies
source__locate         stack trace / OpenTelemetry fields / File.cs:100  →  the method that raised it, with code
source__find_entry("GET /customers")  →  source__trace(id)  →  source__read_symbol("path:line", relations=true)
source__callers        what a change to a method or type affects: APIs, services, workers, and what could not be verified
```

`source__trace` returns the full call tree (controller → DI service → gRPC client → proto → gRPC
server → MediatR handler …) with `file:start-end` for every node; `source__callers` is the same
tree upwards. Every tool takes `env` or `branch` to read the latest commit of a declared remote
branch. See [docs/tools.md](docs/tools.md) for all tools.

## Configure projects

Create `config/private`, then copy `config/projects.example.json` to `config/private/projects.json`.
Add alias-to-root entries locally (aliases use `[A-Za-z0-9_-]`). Clients pass only the alias; no tool
returns roots.

```json
{"version":1,"projects":{"app":"<LOCAL_REPOSITORY_ROOT>"}}
```

Version 2 adds per-project settings: the languages to scan (C#/.NET today; other languages plug in as
[language packs](docs/development.md#adding-a-language-pack)) and the branches to read per environment:

```json
{"version":2,"projects":{"app":{
  "path":"<LOCAL_REPOSITORY_ROOT>","url":"<REMOTE_URL>","languages":["csharp"],
  "environments":{"prod":"release/prod","stg":"release/staging","dev":"release/dev"},"default_env":"dev"}}}
```

Add `"links":["orders"]` to a project to let flows and impact continue in the other repositories it calls.

Without `env` or `branch` a tool reads the latest commit of `default_env`; the MCP fetches that one
branch when the remote moved (checked at most once a minute). Without any `environments` the checked-out
working tree is read, as in version 1.

## How the index stays fresh

The index lives in `ai-context/<alias>-<branch>.sqlite.enc` (gitignored, local only), encrypted
with AES-256-GCM under a key wrapped by Windows DPAPI, so only the Windows account running the MCP
can decrypt it and agents only get its data through the tools. Every tool checks it first:
when the stored commit matches the checked-out commit, nothing is scanned; otherwise only changed
files are parsed again (a declared remote branch is read straight from git objects, nothing is checked out). Uncommitted edits in the working tree are reported as `stale` instead of being indexed. Details:
[docs/ai-context.md](docs/ai-context.md).

## Safety

The server never writes to source repositories and never executes repository code. The only processes it
runs are `git ls-remote` and a single-branch `git fetch` for branches you declared (fixed arguments, no
shell, hooks off, no prompts, a timeout; they write only git objects and remote-tracking refs). It rejects
traversal and symlinks that escape a project, and skips VCS, dependency, build, cache, environment,
private-config, encrypted-cache, key/certificate and generated files. It ignores binary files and
files larger than 1 MiB. A read returns at most 200 lines.

Requires Windows and Python 3.11+.

## Run and check

```powershell
uv run --locked mcp-read-source
uv run --locked python -m unittest discover tests
```

Contributor and agent rules: [AGENTS.md](AGENTS.md). Architecture: [docs/architecture.md](docs/architecture.md).
Development, benchmark and conventions: [docs/development.md](docs/development.md).
