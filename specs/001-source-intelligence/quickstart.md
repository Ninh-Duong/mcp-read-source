# Quickstart

**Feature**: `001-source-intelligence` | **Branch**: main | **Date**: 2026-12-07

```json
{ "version": 2, "projects": { "wec-be": {
  "path": "D:\\Visual Studio\\wec.be", "url": "https://<git-host>/<org>/wec.be.git",
  "languages": ["csharp"],
  "environments": { "prod": "release/eagers", "stg": "release/staging", "dev": "release/ss" },
  "default_env": "dev", "fetch": { "mode": "auto", "min_interval_seconds": 60, "timeout_seconds": 30 } } } }
```
Luồng của Agent:
1. `source__map("wec-be")`
2. `source__locate("wec-be", "<stack trace>", env="prod")`
3. `source__callers(...)` / `source__read_symbol(..., relations=true)`

