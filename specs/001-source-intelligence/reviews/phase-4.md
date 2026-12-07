# Ponytail review: Phase 4 (US2, `source__locate`), full

Scope: `languages/csharp/stacktrace.py`, `Frame` + `LanguagePack.frames`, `Context.files_named`, `Graph.locate_frame`,
`SourceReader.locate/_frame`, tool schema, tests, benchmark step, docs.

Cut / simplified
- No `files.name` column, no schema bump (T023 as planned): `LIKE '%/Name.cs'` over `files.path` takes 2.2 ms for the whole
  `locate` on 7,108 files. Add the column only if a benchmark says so.
- No framework-prefix list (`System.`, `Microsoft.`, ...): a frame the index does not contain is counted in `skipped_frames`.
  Fewer constants, and it also covers third-party and other-repository frames.
- Suffix matching is `os.path.commonprefix` over reversed segment lists instead of a hand-written loop.
- Reuses `Graph._locate_line`, `_method_symbol`, `methods_named` and `SourceReader.read`; no second range lookup or file reader.
- `LanguagePack.frames` is optional (`None`), so existing packs and the fake `.foo` pack are untouched.

Kept, on purpose
- Five small regexes in `stacktrace.py` (`at` frame, file+line, OTel pair, bare symbol, compiler-generated name): each is one
  input form from the spec; merging them would be harder to read than five one-liners.
- `ponytail:` ceiling in `_indexed_path`: two files that tie on path suffix, declared type and namespace are not told apart.

Also fixed while here: two statements in `server.py` (`_project_entry`, `_remote_config`) had been committed with long runs of
spaces instead of line continuations; reformatted, behaviour unchanged.

Result: 53 tests pass (1 skipped). Benchmark on the reference repo: `locate` 2.2 ms (target 100 ms); other rows unchanged.
