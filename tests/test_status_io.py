import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from plugin_paths import PLUGIN, SCRIPTS
import status_io


class TestResolveDataDir(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.default = os.path.join(self.home, ".claude", "ambertile-data")

    def test_same_place_for_hooks_and_everyone_else(self):
        # Only hooks have CLAUDE_PLUGIN_DATA; following it would split the data.
        for env in ({}, {"CLAUDE_PLUGIN_DATA": os.path.join(self.home, "plugin")}):
            with self.subTest(env=env), \
                    patch.dict(os.environ, dict(env, HOME=self.home), clear=True):
                self.assertEqual(status_io.resolve_data_dir(), self.default)
                self.assertTrue(os.path.isdir(os.path.join(self.default, "session-status")))

    def test_flag_overrides_it(self):
        flag = os.path.join(self.home, "flag")
        self.assertEqual(status_io.resolve_data_dir(flag), flag)

    def test_dashboard_command_links_to_the_page_the_builder_writes(self):
        with open(os.path.join(PLUGIN, "commands", "dashboard.md")) as fh:
            command = re.search(r"^!`(.+)`$", fh.read(), re.M).group(1)
        with patch.dict(os.environ, HOME=self.home, CLAUDE_PLUGIN_ROOT=PLUGIN):
            link = subprocess.run(["sh", "-c", command], capture_output=True,
                                  text=True).stdout.splitlines()[0]
            self.assertEqual(
                link, "file://" + status_io.out_html(status_io.resolve_data_dir()))


class TestGitInfo(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(os.path.realpath(tmp.name))

    def git(self, *args, cwd=None):
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                       cwd=cwd or self.folder, capture_output=True)

    def info(self, *parts):
        path = self.folder.joinpath(*parts)
        path.mkdir(parents=True, exist_ok=True)
        return status_io.git_info(str(path))

    def test_worktree_belongs_to_the_main_repo(self):
        self.git("init", "-q", "-b", "main", "app")
        self.git("commit", "-q", "--allow-empty", "-m", "x", cwd=self.folder / "app")
        self.git("worktree", "add", "-b", "fix", "../app-fix", cwd=self.folder / "app")
        self.assertEqual(self.info("app"), ("app", "main", ""))
        self.assertEqual(self.info("app", "sub"), ("app", "main", ""))
        self.assertEqual(self.info("app-fix"), ("app", "fix", "app-fix"))
        self.assertEqual(self.info("app-fix", "sub"), ("app", "fix", "app-fix"))

    def test_worktree_of_a_bare_repo(self):
        self.git("init", "-q", "-b", "main", "app")
        self.git("commit", "-q", "--allow-empty", "-m", "x", cwd=self.folder / "app")
        for bare, tree in (("other.git", "tree1"), ("other/.bare", "tree2")):
            with self.subTest(bare=bare):
                self.git("clone", "-q", "--bare", "app", bare)
                self.git("worktree", "add", str(self.folder / tree), "main", cwd=self.folder / bare)
                self.assertEqual(self.info(tree), ("other", "main", tree))

    def test_outside_git_the_folder_is_the_repo(self):
        self.assertEqual(self.info("notes"), ("notes", "", ""))


class TestUnusualText(unittest.TestCase):
    def test_files_are_utf8_whatever_the_language(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "a.json")
            Path(path).write_text('{"cwd": "/Jo\u00e3o"}', encoding="utf-8")
            code = "import sys, status_io; print(ascii(status_io.load(sys.argv[1])['cwd']))"
            out = subprocess.run([sys.executable, "-c", code, path], capture_output=True, text=True,
                                 env=dict(os.environ, PYTHONPATH=SCRIPTS, LC_ALL="en_US.ISO8859-1",
                                          PYTHONUTF8="0")).stdout
        self.assertEqual(out.strip(), r"'/Jo\xe3o'")

    def test_home_folder_with_a_pattern_in_its_name(self):
        with tempfile.TemporaryDirectory(prefix="[ab]") as home, \
                patch.dict(os.environ, HOME=home):
            saved = Path(home, ".claude", "projects", "p", "s1.jsonl")
            saved.parent.mkdir(parents=True)
            saved.touch()
            self.assertEqual(status_io.conversations([os.path.join(home, ".claude")]), {"s1": str(saved)})

    def test_an_id_that_is_no_file_name_has_no_record(self):
        for sid in ("../../escaped", "a/b", "", "x" * 65, "\u00e9", None, 7, ["a"]):
            with self.subTest(sid):
                self.assertEqual(status_io.record_path("/data", sid), "")
        self.assertEqual(status_io.record_path("/data", "ab-1"), "/data/session-status/ab-1.json")


class TestLoadAndWrite(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_load_missing_returns_empty(self):
        """load() on missing file returns {}."""
        result = status_io.load("/no/such/file.json")
        self.assertEqual(result, {})

    def test_atomic_write_roundtrip(self):
        """atomic_write() and load() roundtrip correctly."""
        p = str(self.tmp_path / "s.json")
        status_io.atomic_write(p, {"sid": "abc", "ts": 5})
        result = status_io.load(p)
        self.assertEqual(result, {"sid": "abc", "ts": 5})
        # Temp file should be cleaned up
        self.assertFalse(os.path.exists(p + ".tmp"))


class TestConcurrentAtomicWrite(unittest.TestCase):
    """atomic_write must give each writer its own temp file.

    A shared `<path>.tmp` is the same file for every writer, and hooks fire async.
    Two writers then interleave into
    one temp: one os.replace moves it, the other fails with ENOENT, and a reader
    can see a half-written document. Reproduced reliably before the fix (27 torn
    reads and 544 replace failures over this workload).
    """

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp_dir.name, "rec.json")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_concurrent_writers_never_tear_or_fail(self):
        import json
        import threading

        status_io.atomic_write(self.path, {"seed": True})
        failures, torn = [], []

        def writer(n):
            for i in range(40):
                try:
                    status_io.atomic_write(
                        self.path, {"writer": n, "i": i, "pad": "x" * 400})
                    with open(self.path) as fh:
                        json.load(fh)      # must always parse
                except ValueError as e:
                    torn.append(repr(e))
                except OSError as e:
                    failures.append(repr(e))

        threads = [threading.Thread(target=writer, args=(n,)) for n in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

        self.assertEqual(torn, [], "reader observed a torn/unparseable record")
        self.assertEqual(failures, [], "atomic_write raised under contention")

    def test_no_temp_files_left_behind(self):
        status_io.atomic_write(self.path, {"a": 1})
        leftover = [f for f in os.listdir(self.tmp_dir.name) if f != "rec.json"]
        self.assertEqual(leftover, [], "atomic_write leaked a temp file")

    def test_temp_is_removed_when_write_fails(self):
        """A serialisation failure must not leave a stray temp behind."""
        class Unserialisable:
            pass

        with self.assertRaises(TypeError):
            status_io.atomic_write(self.path, {"bad": Unserialisable()})
        leftover = [f for f in os.listdir(self.tmp_dir.name) if f != "rec.json"]
        self.assertEqual(leftover, [])


class TestRecordLock(unittest.TestCase):
    """record_lock serialises read-modify-write where a stale snapshot is fatal.

    `ended` is terminal, so a writer acting on an outdated read can end a live
    session for good.
    """

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp_dir.name, "s.json")

    def tearDown(self):
        self.tmp_dir.cleanup()

    COUNT = """
import sys, time
import status_io
path = sys.argv[1]
for _ in range(20):
    with status_io.record_lock(path, timeout=30):
        n = status_io.load(path)["n"]
        time.sleep(0.0005)         # widen the read-modify-write window
        status_io.atomic_write(path, {"n": n + 1})
"""

    def test_processes_take_turns(self):
        # Real processes, as the writers are.
        status_io.atomic_write(self.path, {"n": 0})
        running = [subprocess.Popen([sys.executable, "-c", self.COUNT, self.path],
                                    env=dict(os.environ, PYTHONPATH=SCRIPTS)) for _ in range(4)]
        self.assertEqual([p.wait() for p in running], [0] * 4)
        self.assertEqual(status_io.load(self.path)["n"], 80, "lost an update")

    def holder(self):
        """A process that has the lock."""
        p = subprocess.Popen(
            [sys.executable, "-c", ("import sys, time, status_io\n"
                                    "with status_io.record_lock(sys.argv[1]):\n    print(flush=True)\n    time.sleep(60)"),
             self.path], stdout=subprocess.PIPE, env=dict(os.environ, PYTHONPATH=SCRIPTS))
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        p.stdout.readline()
        return p

    def seconds_to_get_it(self, timeout):
        began = time.monotonic()
        with status_io.record_lock(self.path, timeout):
            return time.monotonic() - began

    def test_a_slow_holder_keeps_it_from_the_next_ones(self):
        """Going ahead after the timeout must not take the lock from whoever has it."""
        self.holder()
        for _ in range(2):
            self.assertGreaterEqual(self.seconds_to_get_it(0.2), 0.2)

    def test_a_dead_holder_is_no_obstacle(self):
        p = self.holder()
        p.kill()
        p.wait()
        self.assertLess(self.seconds_to_get_it(30), 20)

    def test_released_on_an_exception(self):
        with self.assertRaises(RuntimeError):
            with status_io.record_lock(self.path):
                raise RuntimeError("boom")
        self.assertLess(self.seconds_to_get_it(30), 20)


if __name__ == "__main__":
    unittest.main()
