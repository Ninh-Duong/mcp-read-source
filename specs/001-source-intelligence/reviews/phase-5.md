# Ponytail review: Phase 5 (US3, callers and relations), full

Scope: `Caller` + `Resolver.callers` (pack C#), `Context.calls_named/entries_of`, `Graph.trace(reverse)/callers_of/
affected_entries/relations`, `SourceReader.callers`, `read_symbol(relations)`, `locate.affected_entries`, tests, benchmark, docs.

Cut / reused
- No second walker: `trace(reverse=True)` runs the existing `_walk`; `callers_of` returns the same tuple shape as `children`,
  so printing, recursion marks, depth limit and truncation are shared. The only additions are one flag and the `← entry` tag.
- No stored edges and no `calls_name` index / schema bump: reverse lookup is "calls with this name" followed by the forward
  `resolve()` of each candidate, so callers can never disagree with `trace`. Measured typical 6.6 ms, so the index is not needed.
- Resolution rules are not duplicated: `Resolver.callers` calls `resolve`; the only reverse-specific logic is which calls are
  candidates (same name, `...Async` for rpcs, mediator calls with the handler's request type) and the rpc a gRPC server serves.
- `_status_line` extracted from `trace` (one header builder for `trace` and `callers`).
- One cheap prefilter (argument count) cut the worst hub case from 5.0 s to 1.5 s (together with the output caps); no further heuristics.

Kept, on purpose
- Caps (400 lines, 500 methods for affected entries, 30 relations) with explicit `TRUNCATED` / `PARTIAL` / `relations_truncated`
  signals: hub methods with 1,000+ call sites otherwise run for seconds.
- `ponytail:` ceiling stays in `_indexed_path` (Phase 4); nothing new needed here.

Result: 59 tests pass (1 skipped). Benchmark (reference repo): callers 6.6 ms typical; hub methods about 0.1 s warm, up to 1.6 s cold
(documented in docs/development.md). Other rows unchanged within noise.
