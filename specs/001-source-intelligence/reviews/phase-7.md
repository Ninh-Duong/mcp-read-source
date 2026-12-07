# Ponytail review: Phase 7 (US5, language declaration and new packs), full

Scope: `NullResolver` default in `languages/base.py`, `tests/test_languages.py`, "Adding a language pack" in
`docs/development.md`, spec/tasks notes.

Cut
- Language auto-detect (T037) is not built: with one pack it would only guess what the config can say in one line, and
  without `languages` every registered pack already runs. Revisit when a second pack exists and a repository mixes
  languages in a way the config cannot express.
- No pack "hooks" or capability flags beyond `resolver` and `frames`, both optional.

Added, and why it earns its place
- `NullResolver` (about 10 lines): the open-source goal is that a contributor can start with `parse` alone. Before this,
  a parse-only pack crashed `trace`, `callers` and `read_symbol(relations)` with an unexpected error. The fake `.foo`
  pack now has no resolver and a test asserts every tool answers (empty call edges).

Kept
- Phase 2's test for registration, unknown language and index reset covers T036; no duplicate test added.
- The guide lists only what the code enforces (facts shape, pure/picklable, versioning, required tests).

Result: 66 tests pass (1 skipped). Benchmark compared back to back with the previous commit on the reference repo: first
build 5.3 s vs 5.2 s, new-process gate 155 ms vs 152 ms, forced rescan 192 ms vs 216 ms (a second pair drifted together,
7.3 s / 209 ms vs 6.7 s / 162 ms: machine noise, no code in the hot path changed).
