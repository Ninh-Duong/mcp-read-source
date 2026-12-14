from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from gitfixture import commit, git, remove_tree
from test_index import FILES

NEW_CONTROLLER = """namespace Shop.Api;
[ApiController]
public class FreshController : ControllerBase
{
    [HttpGet("fresh")]
    public IActionResult Get() => Ok();
}
"""


class RemoteBranchTest(unittest.TestCase):
    """The working copy is a clone; `release/ss` (dev) and `release/eagers` (prod) live on a bare remote."""

    def setUp(self) -> None:
        from mcp_read_source import remotesync

        self.remotesync = remotesync
        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(remove_tree, self.temp)
        self.remote = self.temp / "remote.git"
        self.work = self.temp / "work"
        self.clone = self.temp / "clone"
        self.remote.mkdir()
        git(self.remote, "init", "--bare")
        self.work.mkdir()
        git(self.work, "init")
        git(self.work, "remote", "add", "origin", str(self.remote))
        git(self.work, "checkout", "-b", "release/ss")
        self.dev = commit(self.work, FILES)
        git(self.work, "push", "origin", "release/ss")
        git(self.work, "checkout", "-b", "release/eagers")
        controller = (self.work / "src/Api/AcbController.cs").read_text(encoding="utf-8")
        self.prod = commit(self.work, {"src/Api/AcbController.cs": controller.replace('"api/[controller]"', '"api/prod/[controller]"')})
        git(self.work, "push", "origin", "release/eagers")
        git(self.work, "checkout", "release/ss")
        git(self.temp, "clone", "-b", "release/ss", str(self.remote), str(self.clone))
        self.readers: list = []

    def tearDown(self) -> None:
        for reader in self.readers:
            reader.store.close()

    def reader(self, **settings):
        from mcp_read_source.server import SourceReader

        spec = {"path": self.clone, "url": str(self.remote),
                "environments": {"dev": "release/ss", "prod": "release/eagers"}, "default_env": "dev",
                "fetch": {"min_interval_seconds": 0}, **settings}
        reader = SourceReader({"shop": spec}, context_dir=self.temp / "ai-context")
        self.readers.append(reader)
        return reader

    def push_dev(self, files: dict[str, str]) -> str:
        sha = commit(self.work, files)
        git(self.work, "push", "origin", "release/ss")
        return sha

    def assert_private(self, value: object) -> None:
        text = value if isinstance(value, str) else json.dumps(value)
        for secret in (str(self.remote), self.remote.as_posix(), str(self.temp), self.temp.as_posix()):
            self.assertNotIn(secret, text)

    def test_default_env_reads_the_remote_branch_not_the_working_copy(self) -> None:
        (self.clone / "src" / "LocalOnly.cs").write_text("namespace Shop; public class LocalOnly {}\n", encoding="utf-8")
        reader = self.reader()
        info = reader.index("shop")
        self.assertEqual((info["env"], info["branch"], info["commit"]), ("dev", "origin/release/ss", self.dev[:12]))
        self.assertTrue(info["remote"].startswith("up to date"))
        self.assertEqual(reader.search("shop", "LocalOnly", mode="symbol")["total"], 0)
        self.assertFalse(reader.read_symbol("shop", "AcbController.Get")["stale"])

        working_copy = self.reader(environments={}, default_env=None)
        self.assertEqual(working_copy.search("shop", "LocalOnly", mode="symbol")["total"], 1)
        self.assertNotIn("env", working_copy.index("shop"))

    def test_a_new_remote_commit_is_fetched_on_the_next_call(self) -> None:
        reader = self.reader()
        self.assertNotIn("GET /fresh", [m["name"] for m in reader.find_entry("shop", "FreshController")["matches"]])
        new = self.push_dev({"src/Api/FreshController.cs": NEW_CONTROLLER})
        found = reader.find_entry("shop", "FreshController")
        self.assertEqual(found["matches"][0]["name"], "GET /fresh")
        self.assertEqual(found["commit"], new[:12])
        self.assertTrue(found["remote"].startswith("fetched"))
        self.assertIn("class FreshController", reader.read("shop", "src/Api/FreshController.cs")["content"])
        self.assert_private(found)

    def test_calls_inside_the_ttl_do_not_run_git(self) -> None:
        reader = self.reader(fetch={"min_interval_seconds": 60})
        with patch.object(self.remotesync, "_git", wraps=self.remotesync._git) as spy:
            reader.index("shop")
            first = spy.call_count
            self.assertGreaterEqual(first, 1)
            self.push_dev({"src/Api/FreshController.cs": NEW_CONTROLLER})
            again = reader.find_entry("shop", "FreshController")
            self.assertEqual(spy.call_count, first)
            self.assertNotIn("GET /fresh", [m["name"] for m in again["matches"]])
            self.assertEqual(again["commit"], self.dev[:12])
            reader.find_entry("shop", "acb", env="prod")
            self.assertGreater(spy.call_count, first)

    def test_env_and_branch_select_other_branches(self) -> None:
        reader = self.reader()
        names = [match["name"] for match in reader.find_entry("shop", "acb", env="prod")["matches"]]
        self.assertEqual(names[0], "GET /api/prod/Acb/{id}")
        self.assertIn("api/prod", reader.read("shop", "src/Api/AcbController.cs", env="prod")["content"])
        self.assertNotIn("api/prod", reader.read("shop", "src/Api/AcbController.cs")["content"])
        text = reader.search("shop", "api/prod", mode="text", env="prod")
        self.assertEqual((text["source"], text["total"]), ("git", 1))
        self.assertIn("env: prod | remote:", reader.trace("shop", "AcbController.Get", env="prod").splitlines()[0])

        git(self.work, "checkout", "-b", "hotfix/x")
        hotfix = commit(self.work, {"src/Api/Hotfix.cs": "namespace Shop; public class Hotfix {}\n"})
        git(self.work, "push", "origin", "hotfix/x")
        info = reader.index("shop", branch="hotfix/x")
        self.assertEqual((info["branch"], info["commit"]), ("origin/hotfix/x", hotfix[:12]))
        self.assertNotIn("env", info)
        self.assertEqual(reader.search("shop", "Hotfix", mode="symbol", branch="hotfix/x")["total"], 1)

    def test_locate_reads_the_requested_environment(self) -> None:
        reader = self.reader()
        trace = "at Shop.Api.AcbController.Get() in /app/src/Api/AcbController.cs:line 15"
        self.assertEqual(reader.locate("shop", trace, env="prod")["env"], "prod")
        self.assertEqual(reader.locate("shop", trace)["frames"][0]["symbol"], "AcbController.Get")

    def test_two_readers_fetching_the_same_branch_at_once_both_answer(self) -> None:
        import threading

        from mcp_read_source.server import SourceReader

        new = self.push_dev({"src/Api/FreshController.cs": NEW_CONTROLLER})
        spec = {"path": self.clone, "url": str(self.remote), "environments": {"dev": "release/ss"},
                "default_env": "dev", "fetch": {"min_interval_seconds": 0}}
        outcomes: list = []

        def call() -> None:
            reader = SourceReader({"shop": spec}, context_dir=self.temp / "ai-context")
            try:
                outcomes.append(reader.find_entry("shop", "fresh")["commit"])
            except Exception as exc:  # the test reports it below
                outcomes.append(exc)
            finally:
                reader.store.close()

        threads = [threading.Thread(target=call) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(outcomes), 2)
        self.assertTrue(all(isinstance(o, str) and o in (self.dev[:12], new[:12]) for o in outcomes), outcomes)
        self.assertEqual(self.reader().find_entry("shop", "fresh")["commit"], new[:12])

    def test_unreachable_remote_answers_from_the_local_ref(self) -> None:
        reader = self.reader()
        reader.index("shop")
        gone = self.temp / "moved.git"
        shutil.move(str(self.remote), str(gone))
        self.addCleanup(lambda: self.remote.exists() or gone.rename(self.remote))
        result = reader.find_entry("shop", "acb")
        self.assertTrue(result["remote"].startswith("unreachable"))
        self.assertEqual(result["matches"][0]["name"], "GET /api/Acb/{id}")
        self.assert_private(result)

    def test_fetch_off_never_runs_git(self) -> None:
        reader = self.reader(fetch={"mode": "off"})
        with patch.object(self.remotesync, "_git", side_effect=AssertionError("git ran")):
            info = reader.index("shop")
        self.assertEqual(info["remote"], "fetch off")

    def test_bad_requests_fail_with_safe_messages(self) -> None:
        from mcp_read_source.server import SourceReadError
        from mcp_read_source.store import ContextError

        reader = self.reader()
        for kwargs, error, message in (
            ({"env": "qa"}, SourceReadError, "Unknown environment for shop; declared: "),
            ({"env": ["dev"]}, SourceReadError, "env must be a string"),
            ({"branch": "-x"}, SourceReadError, "not a valid branch name"),
            ({"branch": "a..b"}, SourceReadError, "not a valid branch name"),
            ({"branch": "nope"}, ContextError, "Branch not found on remote"),
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(error) as caught:
                reader.index("shop", **kwargs)
            self.assertIn(message, str(caught.exception))
            self.assert_private(str(caught.exception))
        with self.assertRaises(ContextError) as caught:
            self.reader(url="https://example.invalid/other.git").index("shop")
        self.assertIn("matches no remote", str(caught.exception))
        self.assertNotIn("example.invalid", str(caught.exception))

    def test_a_remote_branch_needs_a_git_repository(self) -> None:
        from mcp_read_source.server import SourceReader
        from mcp_read_source.store import ContextError

        plain = self.temp / "plain"
        plain.mkdir()
        reader = SourceReader({"shop": {"path": plain, "environments": {"dev": "release/ss"}, "default_env": "dev"}},
                              context_dir=self.temp / "other-context")
        self.addCleanup(reader.store.close)
        with self.assertRaises(ContextError) as caught:
            reader.index("shop")
        self.assertIn("need a git repository", str(caught.exception))


class RemoteConfigTest(unittest.TestCase):
    def test_invalid_source_settings_are_rejected(self) -> None:
        from mcp_read_source.server import SourceReadError, SourceReader

        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        good = {"path": root, "environments": {"dev": "release/ss"}, "default_env": "dev"}
        SourceReader({"a": good}, context_dir=root / "ctx").store.close()
        for change in (
            {"url": ""}, {"environments": {"bad env": "x"}}, {"environments": {"dev": "-x"}},
            {"default_env": "prod"}, {"fetch": {"mode": "always"}}, {"fetch": {"timeout_seconds": 0}},
            {"fetch": {"min_interval_seconds": -1}}, {"fetch": {"nope": 1}}, {"environments": []},
        ):
            with self.subTest(change=change), self.assertRaises(SourceReadError):
                SourceReader({"a": {**good, **change}}, context_dir=root / "ctx")

    def test_check_connection_lists_environments_without_urls(self) -> None:
        from mcp_read_source.server import SourceReader

        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        reader = SourceReader({"a": {"path": root, "url": "https://secret.invalid/x.git",
                                     "environments": {"dev": "release/ss"}, "default_env": "dev"}},
                              context_dir=root / "ctx")
        self.addCleanup(reader.store.close)
        result = reader.check_connection()
        self.assertEqual(result["environments"], {"a": {"default": "dev", "branches": {"dev": "release/ss"}}})
        self.assertNotIn("secret.invalid", json.dumps(result))


if __name__ == "__main__":
    unittest.main()
