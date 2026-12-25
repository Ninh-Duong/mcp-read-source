"""Time the ai-context pipeline against a local repository.

Usage: uv run --locked python scripts/benchmark.py <repository-root> [--query TEXT] [--branch NAME [--fetch]]

With --branch the index is built from the latest local commit of that remote branch (git objects) instead of the
working tree; fetching stays off unless --fetch is given (then ls-remote/fetch run against the real remote).

The index is written to a temporary directory that is deleted afterwards. Only timings and counts
are printed, never the repository path.
"""
from __future__ import annotations

import argparse
import re
import statistics
import tempfile
import time
from pathlib import Path

from mcp_read_source import crypto
from mcp_read_source.server import SourceReader


def timed(label: str, action, repeat: int = 1):
    samples = []
    result = None
    for _ in range(repeat):
        started = time.perf_counter()
        result = action()
        samples.append((time.perf_counter() - started) * 1000)
    suffix = f" (median of {repeat})" if repeat > 1 else ""
    print(f"{label:<34} {statistics.median(samples):9.1f} ms{suffix}")
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("--query", default="get", help="find_entry query used to pick an entry to trace")
    parser.add_argument("--branch", help="read this remote branch from git objects instead of the working tree")
    parser.add_argument("--fetch", action="store_true", help="with --branch: allow ls-remote/fetch (touches the remote)")
    args = parser.parse_args()
    spec: dict = {"path": args.root}
    if args.branch:
        spec.update(environments={"bench": args.branch}, default_env="bench",
                    fetch={"mode": "auto" if args.fetch else "off", "min_interval_seconds": 60})
    with tempfile.TemporaryDirectory() as context_dir:
        reader = SourceReader({"bench": spec}, context_dir=context_dir)
        try:
            first = timed("first build", lambda: reader.index("bench"))
            print(f"source: {first.get('branch')} remote: {first.get('remote', 'working tree')}")
            timed("gate, commit unchanged (TTL hit)", lambda: reader.index("bench"), 20)
            other = SourceReader({"bench": spec}, context_dir=context_dir)
            timed("gate in a new process (decrypt)", lambda: other.index("bench"))
            other.store.close()
            timed("forced incremental rescan", lambda: reader.index("bench", force=True))
            store = reader.store
            path, loaded = next(iter(store._loaded.items()))
            label = crypto.label_hash("bench", first["branch"])
            timed("seal + atomic write (save)", lambda: store._save(path, label, loaded.connection), 5)
            found = timed("find_entry", lambda: reader.find_entry("bench", args.query, limit=1), 5)
            if found["matches"]:
                entry = found["matches"][0]["id"]
                timed("trace", lambda: reader.trace("bench", entry), 5)
                timed("read_symbol", lambda: reader.read_symbol("bench", entry), 5)
                path, line = entry.rsplit(":", 1)
                trace = f"at Some.Type.Method() in /build/agent/{path}:line {line}\n   at System.Foo.Bar()"
                timed("locate (stack trace, build path)", lambda: reader.locate("bench", trace), 5)
                for match in reader.find_entry("bench", args.query, limit=20)["matches"]:
                    tree = reader.trace("bench", match["id"]).rsplit("\n\n", 1)[1].splitlines()
                    if len(tree) > 1 and (callee := re.search(r"(\S+:\d+)-\d+", tree[1])):
                        timed("callers (first callee of an entry)", lambda: reader.callers("bench", callee[1]), 5)
                        break
            overview = timed("map (all services)", lambda: reader.map("bench"), 5)
            if row := re.search(r"^\| ([^|\s]+) \|", overview.split("|---", 1)[-1], re.MULTILINE):
                timed("map (one service)", lambda: reader.map("bench", row[1]), 5)
            timed("search (symbol)", lambda: reader.search("bench", args.query, mode="symbol"), 5)
            timed("search (text fallback)", lambda: reader.search("bench", args.query, mode="text"), 3)
            database = next(Path(context_dir).glob("*.sqlite.enc"))
            print(f"indexed: {first['indexed']} entries: {first['entries']}")
            print(f"encrypted database size: {database.stat().st_size / 1e6:.1f} MB")
        finally:
            reader.store.close()


if __name__ == "__main__":
    main()
