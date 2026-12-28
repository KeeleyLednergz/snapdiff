import io
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from snapdiff import cli
from snapdiff import diff as diffmod
from snapdiff import snapshot as snapmod


class TreeCase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="snapdiff-test-")
        self.addCleanup(shutil.rmtree, self.root, True)

    def write(self, rel, content, mtime=None):
        path = os.path.join(self.root, rel)
        parent = os.path.dirname(path)
        if parent and not os.path.isdir(parent):
            os.makedirs(parent)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def snap(self):
        return snapmod.build(self.root)


class BuildTests(TreeCase):
    def test_collects_files_with_relative_paths(self):
        self.write("a.txt", "a")
        self.write("sub/b.txt", "b")
        snap = self.snap()
        self.assertEqual(sorted(snap["entries"]), ["a.txt", "sub/b.txt"])

    def test_skips_default_excludes(self):
        self.write("keep.txt", "k")
        self.write("node_modules/pkg/index.js", "n")
        self.write(".git/config", "g")
        snap = self.snap()
        self.assertEqual(sorted(snap["entries"]), ["keep.txt"])

    def test_extra_exclude(self):
        self.write("keep.txt", "k")
        self.write("build/out.bin", "o")
        snap = snapmod.build(self.root, excludes=["build"])
        self.assertEqual(sorted(snap["entries"]), ["keep.txt"])

    def test_records_digest(self):
        self.write("a.txt", "hello")
        entry = self.snap()["entries"]["a.txt"]
        self.assertEqual(entry["size"], 5)
        self.assertEqual(len(entry["sha256"]), 64)

    def test_large_file_skips_digest(self):
        buf = "x" * 2048
        self.write("big.bin", buf)
        old = snapmod.HASH_LIMIT
        snapmod.HASH_LIMIT = 1024
        try:
            entry = self.snap()["entries"]["big.bin"]
        finally:
            snapmod.HASH_LIMIT = old
        self.assertNotIn("sha256", entry)

    def test_save_and_load_roundtrip(self):
        self.write("a.txt", "a")
        snap = self.snap()
        path = os.path.join(self.root, "..", "snap.json")
        path = os.path.abspath(path)
        try:
            snapmod.save(snap, path)
            again = snapmod.load(path)
            self.assertEqual(again["entries"], snap["entries"])
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_rejects_bad_version(self):
        path = os.path.join(tempfile.mkdtemp(prefix="snapdiff-bad-"), "s.json")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('{"version": 9, "entries": {}}')
        with self.assertRaises(ValueError):
            snapmod.load(path)
        os.remove(path)
        os.rmdir(os.path.dirname(path))


class CompareTests(TreeCase):
    def test_detects_added_and_removed(self):
        self.write("stay.txt", "1")
        self.write("gone.txt", "2")
        before = self.snap()
        os.remove(os.path.join(self.root, "gone.txt"))
        self.write("new.txt", "3")
        result = diffmod.compare(before, self.snap())
        self.assertEqual([x["path"] for x in result["added"]], ["new.txt"])
        self.assertEqual([x["path"] for x in result["removed"]], ["gone.txt"])
        self.assertEqual(result["modified"], [])

    def test_detects_content_change_at_same_size(self):
        self.write("a.txt", "abcd")
        before = self.snap()
        self.write("a.txt", "abce")
        result = diffmod.compare(before, self.snap())
        self.assertEqual(len(result["modified"]), 1)
        self.assertEqual(result["modified"][0]["path"], "a.txt")

    def test_same_content_is_unchanged_even_if_mtime_moves(self):
        self.write("a.txt", "abcd", mtime=1000000)
        before = self.snap()
        os.utime(os.path.join(self.root, "a.txt"), (2000000, 2000000))
        result = diffmod.compare(before, self.snap())
        self.assertEqual(result["modified"], [])
        self.assertEqual(result["unchanged"], 1)

    def test_rename_is_paired(self):
        self.write("old-name.txt", "same bytes")
        before = self.snap()
        os.rename(os.path.join(self.root, "old-name.txt"), os.path.join(self.root, "new-name.txt"))
        result = diffmod.compare(before, self.snap())
        self.assertEqual(result["renamed"], [{"from": "old-name.txt", "to": "new-name.txt"}])
        self.assertEqual(result["added"], [])
        self.assertEqual(result["removed"], [])

    def test_rewritten_file_is_not_a_rename(self):
        self.write("one.txt", "aaa")
        before = self.snap()
        os.remove(os.path.join(self.root, "one.txt"))
        self.write("two.txt", "bbb")
        result = diffmod.compare(before, self.snap())
        self.assertEqual(result["renamed"], [])
        self.assertEqual(len(result["added"]), 1)
        self.assertEqual(len(result["removed"]), 1)

    def test_meta_only_change_without_digest(self):
        self.write("big.bin", "y" * 64)
        old_limit = snapmod.HASH_LIMIT
        snapmod.HASH_LIMIT = 16
        try:
            before = self.snap()
            os.utime(os.path.join(self.root, "big.bin"), (int(time.time()) + 100, int(time.time()) + 100))
            after = self.snap()
        finally:
            snapmod.HASH_LIMIT = old_limit
        result = diffmod.compare(before, after)
        self.assertEqual(len(result["modified"]), 1)
        self.assertEqual(result["modified"][0]["reason"], "mtime")


class IncludeTests(TreeCase):
    def test_include_only_keeps_matching_files(self):
        self.write("keep.py", "1")
        self.write("notes.txt", "2")
        self.write("src/app.py", "3")
        snap = snapmod.build(self.root, includes=["*.py"])
        self.assertEqual(sorted(snap["entries"]), ["keep.py", "src/app.py"])

    def test_star_also_crosses_directories(self):
        self.write("src/deep/x.py", "1")
        snap = snapmod.build(self.root, includes=["src/*.py"])
        self.assertEqual(sorted(snap["entries"]), ["src/deep/x.py"])

    def test_excludes_still_apply_with_includes(self):
        self.write("a.py", "1")
        self.write("node_modules/pkg/b.py", "2")
        snap = snapmod.build(self.root, includes=["*.py"])
        self.assertEqual(sorted(snap["entries"]), ["a.py"])

    def test_includes_are_recorded_once(self):
        self.write("a.py", "1")
        snap = snapmod.build(self.root, includes=["*.py", "*.py"])
        self.assertEqual(snap["includes"], ["*.py"])

    def test_no_match_gives_empty_snapshot(self):
        self.write("a.txt", "1")
        snap = snapmod.build(self.root, includes=["*.rs"])
        self.assertEqual(snap["entries"], {})

    def test_diff_reuses_recorded_includes(self):
        self.write("a.py", "1")
        before = snapmod.build(self.root, includes=["*.py"])
        self.write("added.txt", "2")
        after = snapmod.build(self.root, excludes=before["excludes"], includes=before["includes"])
        self.assertEqual(diffmod.compare(before, after)["added"], [])


class SummaryTests(TreeCase):
    def test_counts(self):
        self.write("a.txt", "1")
        before = self.snap()
        self.write("a.txt", "2")
        self.write("b.txt", "3")
        result = diffmod.compare(before, self.snap())
        stats = diffmod.summary(result)
        self.assertEqual(stats["added"], 1)
        self.assertEqual(stats["modified"], 1)
        self.assertEqual(stats["removed"], 0)


class TwoSnapshotTests(TreeCase):
    def save(self, name):
        path = os.path.abspath(os.path.join(self.root, "..", name))
        snapmod.save(self.snap(), path)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        return path

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = out, err
        try:
            code = cli.main(argv)
        finally:
            sys.stdout, sys.stderr = old_out, old_err
        return code, out.getvalue(), err.getvalue()

    def test_second_snapshot_is_compared_directly(self):
        self.write("a.txt", "one")
        self.write("keep.txt", "same")
        before = self.save("before.json")
        self.write("a.txt", "two")
        self.write("b.txt", "new")
        after = self.save("after.json")
        code, out, _ = self.run_cli(["diff", before, after])
        self.assertEqual(code, 0)
        self.assertIn("+ b.txt", out)
        self.assertIn("! a.txt", out)
        self.assertIn("1 unchanged", out)

    def test_two_snapshots_work_after_the_tree_is_gone(self):
        self.write("a.txt", "one")
        before = self.save("before.json")
        self.write("a.txt", "two")
        after = self.save("after.json")
        shutil.rmtree(self.root)
        code, out, _ = self.run_cli(["diff", before, after])
        self.assertEqual(code, 0)
        self.assertIn("! a.txt", out)

    def test_path_is_refused_with_a_second_snapshot(self):
        self.write("a.txt", "one")
        before = self.save("before.json")
        self.write("a.txt", "two")
        after = self.save("after.json")
        code, _, err = self.run_cli(["diff", before, after, "--path", self.root])
        self.assertEqual(code, 2)
        self.assertIn("--path", err)

    def test_json_names_both_snapshots(self):
        self.write("a.txt", "one")
        before = self.save("before.json")
        self.write("a.txt", "two")
        after = self.save("after.json")
        code, out, _ = self.run_cli(["diff", before, after, "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["snapshot_to"], after)
        self.assertEqual(payload["summary"]["modified"], 1)

    def test_live_diff_still_works_with_one_snapshot(self):
        self.write("a.txt", "one")
        before = self.save("before.json")
        self.write("a.txt", "two")
        code, out, _ = self.run_cli(["diff", before])
        self.assertEqual(code, 0)
        self.assertIn("! a.txt", out)


class PruneTests(TreeCase):
    def setUp(self):
        super().setUp()
        self.home = tempfile.mkdtemp(prefix="snapdiff-home-")
        self.addCleanup(shutil.rmtree, self.home, True)
        old = os.environ.get("SNAPDIFF_HOME")
        os.environ["SNAPDIFF_HOME"] = self.home
        self.addCleanup(self._restore_home, old)

    def _restore_home(self, old):
        if old is None:
            os.environ.pop("SNAPDIFF_HOME", None)
        else:
            os.environ["SNAPDIFF_HOME"] = old

    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = out, err
        try:
            code = cli.main(argv)
        finally:
            sys.stdout, sys.stderr = old_out, old_err
        return code, out.getvalue(), err.getvalue()

    def store(self):
        return cli.default_path(os.path.abspath(self.root))

    def seed(self, count, start=1700000000, step=3600):
        """Write `count` snapshots of self.root into the store, oldest first."""
        folder = self.store()
        if not os.path.isdir(folder):
            os.makedirs(folder)
        paths = []
        for i in range(count):
            created = start + i * step
            snap = snapmod.build(self.root)
            snap["created"] = created
            name = time.strftime("%Y%m%d-%H%M%S", time.localtime(created)) + ".json"
            path = os.path.join(folder, name)
            snapmod.save(snap, path)
            paths.append(path)
        return paths

    def test_keeps_the_newest_and_removes_the_rest(self):
        paths = self.seed(5)
        code, out, _ = self.run_cli(["prune", self.root, "--keep", "2"])
        self.assertEqual(code, 0)
        self.assertIn("removed 3", out)
        left = sorted(os.listdir(self.store()))
        self.assertEqual(left, sorted(os.path.basename(p) for p in paths[-2:]))

    def test_keep_above_count_removes_nothing(self):
        self.seed(3)
        code, out, _ = self.run_cli(["prune", self.root, "--keep", "10"])
        self.assertEqual(code, 0)
        self.assertIn("nothing to remove", out)
        self.assertEqual(len(os.listdir(self.store())), 3)

    def test_dry_run_touches_nothing(self):
        self.seed(4)
        code, out, _ = self.run_cli(["prune", self.root, "--keep", "1", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("would remove 3", out)
        self.assertEqual(len(os.listdir(self.store())), 4)

    def test_keep_zero_is_refused(self):
        self.seed(2)
        code, _, err = self.run_cli(["prune", self.root, "--keep", "0"])
        self.assertEqual(code, 2)
        self.assertIn("--keep", err)
        self.assertEqual(len(os.listdir(self.store())), 2)

    def test_snapshot_of_another_root_is_left_alone(self):
        self.seed(2)
        other = snapmod.build(self.root)
        other["root"] = "/somewhere/else"
        other["created"] = 1800000000
        foreign = os.path.join(self.store(), "99999999-999999.json")
        snapmod.save(other, foreign)
        code, out, _ = self.run_cli(["prune", self.root, "--keep", "1"])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(foreign))
        self.assertIn("left alone", out)

    def test_unreadable_file_is_left_alone(self):
        self.seed(2)
        junk = os.path.join(self.store(), "20260101-000000.json")
        with open(junk, "w", encoding="utf-8") as fh:
            fh.write("{ not json")
        code, out, _ = self.run_cli(["prune", self.root, "--keep", "1"])
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(junk))
        self.assertEqual(len(os.listdir(self.store())), 2)

    def test_json_lists_kept_and_removed(self):
        self.seed(3)
        code, out, _ = self.run_cli(["prune", self.root, "--keep", "1", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(len(payload["removed"]), 2)
        self.assertEqual(len(payload["kept"]), 1)
        self.assertEqual(payload["keep"], 1)
        self.assertFalse(payload["dry_run"])

    def test_no_store_prints_and_succeeds(self):
        code, out, _ = self.run_cli(["prune", self.root, "--keep", "1"])
        self.assertEqual(code, 0)
        self.assertIn("no snapshots", out)


if __name__ == "__main__":
    unittest.main()
