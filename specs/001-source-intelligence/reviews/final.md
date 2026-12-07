# Ponytail review: whole feature 001 (phases 1-8), ultra

Scope: every file the feature touched, checked for dead code, duplication across phases and speculative structure.

Checked
- Dead definitions: an AST scan of every function and class in `src/` against `src/`, `tests/` and `scripts/` found
  none unreferenced; vulture reports only a `__exit__` signature and a SQLite attribute.
- Ruff F/E9/B/SIM/UP: five notes, all in code that predates the feature (`crypto.py`, `store.py` lock and zip) plus the
  bounded `lru_cache` in `gitobjects.py` that is kept on purpose (phase 1-3 review).
- Cross-phase duplication: the status-line builder is shared by `trace`, `callers`, `map`; the reverse tree reuses the
  forward walker; services, entries, callers and relations are memoised per index generation in one dict.

Cut in this pass
- Argument validation was copy-pasted in seven tools (text length, positive integers, bounded integers, the old
  `_check_limit`). Replaced by `_check_text` and `_check_int`; messages unchanged, tests untouched.

Deliberately not built (YAGNI, each recorded in tasks/spec)
- Language auto-detect, warm-up and background fetch, `files.name/service_id`, a fetch lock,
  stored edges, pre-rendered docs.

Left open on purpose (appended by converge, Phase 9): T043 (Amendment A vs the code: lock and argv), T044 (hub methods
and SC-003; closed afterwards, see `phase-9.md`), T045 (real-remote measurement), T048 (FR-012; closed afterwards by removing FR-012).

Result: 68 tests pass (1 skipped). Final benchmark on the reference repository (machine busier than earlier runs): TTL-hit
gate 0.6 ms, `find_entry` 3.5 ms, `trace` 0.5 ms, `locate` 3.7 ms, `callers` 3.6 ms, `map` 1.0 / 0.5 ms; first build 6.5 s,
new-process gate 190 ms (the same code measured 4.0-6.7 s and 110-230 ms across the day; back-to-back comparisons with
the previous commit showed no difference).
