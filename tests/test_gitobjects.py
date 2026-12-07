from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from gitfixture import commit, git, remove_tree


def big(version: int) -> str:
    lines = [f"line {i} of a long shared file body used to force delta compression" for i in range(2000)]
    lines[version * 7] = f"changed in version {version}"
    return "\n".join(lines) + "\n"


class GitObjectsTest(unittest.TestCase):
    def setUp(self) -> None:
        from mcp_read_source.gitobjects import GitObjects

        self.temp = Path(tempfile.mkdtemp())
        self.addCleanup(remove_tree, self.temp)
        self.repo = self.temp / "repo"
        self.repo.mkdir()
        git(self.repo, "init")
        self.versions = [commit(self.repo, {"src/big.cs": big(i), "src/small.cs": "class A {}\n"}) for i in range(5)]
        self.objects = GitObjects(self.repo / ".git")

    def read_all(self) -> None:
        for index, commit_sha in enumerate(self.versions):
            tree = self.objects.commit_tree(commit_sha)
            self.assertEqual(self.objects.blob_at(tree, "src/big.cs").decode(), big(index))
            self.assertEqual(self.objects.blob_at(tree, "src/small.cs"), b"class A {}\n")

    def test_reads_loose_objects_and_trees(self) -> None:
        self.read_all()
        tree = self.objects.commit_tree(self.versions[-1])
        self.assertEqual([(name, mode) for name, mode, _ in self.objects.tree(tree)], [("src", 0o40000)])
        self.assertIsNone(self.objects.blob_at(tree, "src/missing.cs"))
        self.assertIsNone(self.objects.blob_at(tree, "nodir/big.cs"))

    def test_reads_packed_objects_with_delta_chains(self) -> None:
        git(self.repo, "repack", "-adf", "--depth=50", "--window=50")
        deltas = [line for line in git(self.repo, "verify-pack", "-v", *[
            str(p) for p in (self.repo / ".git" / "objects" / "pack").glob("*.idx")]).splitlines()
            if len(line.split()) == 7]
        self.assertTrue(deltas, "the fixture must contain deltified objects")
        self.assertFalse(list((self.repo / ".git" / "objects").glob("??/*")), "no loose objects remain")
        self.read_all()

    def test_a_pack_created_after_the_first_read_is_found(self) -> None:
        self.read_all()
        new = commit(self.repo, {"src/new.cs": "class New {}\n"})
        git(self.repo, "repack", "-adf")
        tree = self.objects.commit_tree(new)
        self.assertEqual(self.objects.blob_at(tree, "src/new.cs"), b"class New {}\n")

    def test_missing_or_unsupported_objects_raise_safe_errors(self) -> None:
        from mcp_read_source.gitobjects import GitObjectError

        for sha in ("0" * 40, "abc"):
            with self.subTest(sha=sha), self.assertRaises(GitObjectError) as caught:
                self.objects.read(sha)
            self.assertNotIn(str(self.temp), str(caught.exception))


if __name__ == "__main__":
    unittest.main()
