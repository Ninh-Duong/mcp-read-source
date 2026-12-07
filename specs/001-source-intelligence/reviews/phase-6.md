# Ponytail review: Phase 6 (US4, service map), full

Scope: `languages/csharp/csproj.py`, `services` table (schema 3), `Context.services`, `Graph.services/service_of/
resolve_service`, `source__map`, `find_entry(service=)`, `locate` frame `service`, tests, benchmark, docs.

Cut / simplified
- `xml.etree` from the standard library; no XML dependency. Documents with a DTD or entities are refused outright
  (cheaper and safer than limiting expansion), and `_safe_batch` already turns a failed parse into "unparsed".
- One table instead of three: `refs` and `packages` are newline-joined text (nothing queries them in SQL; the
  graph reads them whole). `files.service_id` and `files.name` were not added: a file's service is the longest `dir`
  prefix, looked up in a dict by walking the path's parents (O(depth)), cached per index generation.
- An O(services) scan per entry made the new-process gate about 40 ms slower on 1,761 entries x 112 services; the
  dictionary walk removed it (found by measuring, not guessing).
- Rendering is two f-string builders (`map`, `_service_detail`); no template or table helper.
- Dependencies are resolved from project paths (`ProjectReference` normalised against the project's directory), so no name
  guessing; references outside the repository are dropped.
- Typos: stdlib `difflib` (already used by `find_entry`), after a case-insensitive exact and substring pass.

Kept, on purpose
- `service_of` ceiling: two projects in one directory are not told apart (first by name wins); marked `ponytail:`.
- `callers` trees are not annotated with services (paths already show it; add when asked).

Result: 65 tests pass (1 skipped). Benchmark (reference repo, 112 projects, 7,220 files): `map` 0.9 ms (all) / 0.6 ms (one);
other rows unchanged within the machine's noise (first build 4.9-6.7 s vs 4.7 s on the previous commit, new-process gate
141-153 ms vs 126-131 ms, measured back to back).
