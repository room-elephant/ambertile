"""What the user chose: settings.py, and what the engine and the page do with it."""
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import plugin_paths  # noqa: F401
import rebuild
import settings
import status_io


class TestSettings(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        patcher = mock.patch.dict(os.environ, HOME=home.name)     # or the developer's sessions show
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        self.conversations = Path(home.name, ".claude", "projects", "p")
        self.conversations.mkdir(parents=True)
        self.data = os.path.join(home.name, "it's here")          # quoted in the command
        self.file = Path(self.data, "settings.json")
        os.makedirs(status_io.status_dir(self.data))
        rebuild.build(self.data)

    def shown(self):
        """What the app gets, and what the page does."""
        text = Path(self.data, "sessions.js").read_text()
        return (json.loads(Path(self.data, "sessions.json").read_text()),
                json.loads(text[len("window.SESSIONS = "):-len(";\n")]))

    def change(self, *options):
        """Runs the command that the app finds in the data."""
        command = " ".join([self.shown()[0]["settings"], *options])
        return subprocess.run(["sh", "-c", command], capture_output=True, text=True)

    def ended(self, hours_ago):
        sid = "%08d-1" % hours_ago
        (self.conversations / (sid + ".jsonl")).touch()
        path = Path(status_io.status_dir(self.data), sid + ".json")
        path.write_text(json.dumps({"sid": sid, "short": sid[:8], "state": "ended", "cwd": "/tmp",
                                    "ended_ts": int(time.time()) - hours_ago * 3600}))
        return path

    def test_without_a_choice(self):
        self.assertEqual(settings.read(self.data), {"kept_hours": 24, "theme": "system"})
        for data in self.shown():
            self.assertEqual((data["keptHours"], data["theme"]), (24, "system"))
        self.assertFalse(self.file.exists())

    def test_a_change_is_saved_and_shown_and_leaves_the_others(self):
        for options in (["--kept-hours", "72"], ["--theme", "dark"]):
            r = self.change(*options)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertEqual(json.loads(self.file.read_text()), {"kept_hours": 72, "theme": "dark"})
        rebuild.build(self.data)                                # any later rebuild keeps to it
        for data in self.shown():
            self.assertEqual((data["keptHours"], data["theme"]), (72, "dark"))

    def test_ended_sessions_are_kept_that_long(self):
        self.change("--kept-hours", "72")
        kept, old = self.ended(71), self.ended(73)
        rebuild.build(self.data)
        self.assertEqual([s["short"] for s in self.shown()[0]["ended"]], ["00000071"])
        self.assertEqual((kept.exists(), old.exists()), (True, False))
        self.change("--kept-hours", "24")                         # a shorter time counts at once
        self.assertEqual((self.shown()[0]["ended"], kept.exists()), ([], False))

    def test_a_wrong_value_is_refused(self):
        self.change("--kept-hours", "72")
        for options in (["--kept-hours", "0"], ["--kept-hours", "721"], ["--kept-hours", "x"],
                        ["--theme", "blue"]):
            with self.subTest(options):
                self.assertNotEqual(self.change(*options).returncode, 0)
                self.assertEqual(settings.read(self.data), {"kept_hours": 72, "theme": "system"})

    def test_a_broken_file_deletes_nothing_early(self):
        for text in ("", "{", "[]", '{"kept_hours": "72"}', '{"kept_hours": true}',
                     '{"kept_hours": 0}', '{"kept_hours": 1e999}', '{"kept_hours": null}'):
            with self.subTest(text):
                self.file.write_text(text)
                kept = self.ended(700)
                rebuild.build(self.data)
                self.assertTrue(kept.exists())
                self.change("--theme", "dark")                    # nor does another change
                self.assertTrue(kept.exists())
        for theme in ("3", "[]", "null", '"blue"'):
            self.file.write_text('{"theme": %s}' % theme)
            self.assertEqual(settings.read(self.data), {"kept_hours": 24, "theme": "system"})

    def test_a_change_waits_for_another(self):
        with status_io.record_lock(str(self.file)):
            writer = threading.Thread(target=settings.save, args=(self.data,), kwargs={"theme": "dark"})
            writer.start()
            writer.join(0.2)
            self.assertTrue(writer.is_alive())
            self.file.write_text('{"kept_hours": 72}')
        writer.join()
        self.assertEqual(settings.read(self.data), {"kept_hours": 72, "theme": "dark"})

    def test_a_change_is_not_undone_by_a_rebuild_under_way(self):
        read, go = threading.Event(), threading.Event()
        shown = settings.shown

        def slow(data_dir):
            result = shown(data_dir)
            read.set()
            go.wait(10)
            return result
        with mock.patch.object(settings, "shown", slow):
            hook = threading.Thread(target=rebuild.shared, args=(self.data,))
            hook.start()
            read.wait(10)                                         # it has the old theme
        app = threading.Thread(target=self.change, args=("--theme", "dark"))
        app.start()
        app.join(1)
        self.assertTrue(app.is_alive())                           # waits for its turn
        go.set()
        hook.join()
        app.join()
        self.assertEqual([data["theme"] for data in self.shown()], ["dark", "dark"])


if __name__ == "__main__":
    unittest.main()
