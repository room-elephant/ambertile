"""Pinning a session: pin_session.py, and what the engine does with a pinned one."""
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
import pin_session
import rebuild
import status_io

SID, DAY = "aaaaaaaa-1", 86400


class TestPinSession(unittest.TestCase):
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        patcher = mock.patch.dict(os.environ, HOME=home.name)     # or the developer's sessions show
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        self.claude = Path(home.name, ".claude")
        self.conversation = self.claude / "projects" / "p" / (SID + ".jsonl")
        self.conversation.parent.mkdir(parents=True)
        self.data = os.path.join(home.name, "it's here")          # quoted in the command
        os.makedirs(status_io.status_dir(self.data))
        self.path = Path(status_io.record_path(self.data, SID))

    def pins(self, **pins):
        if pins:
            Path(status_io.pins_path(self.data)).write_text(json.dumps(pins))
        return json.loads(Path(status_io.pins_path(self.data)).read_text())

    def ended(self, days_ago, changed=None, pinned=False, **kw):
        """A session that ended, with a conversation that changed last as many days ago."""
        if pinned:
            self.pins(pinned={SID: 1})
        now = time.time()
        self.conversation.touch()
        at = now - (days_ago if changed is None else changed) * DAY
        os.utime(self.conversation, (at, at))
        self.path.write_text(json.dumps({"sid": SID, "short": SID[:8], "state": "ended", "cwd": "/tmp",
                                         "ended_ts": int(now - days_ago * DAY), **kw}))

    def shown(self):
        rebuild.build(self.data)
        return json.loads(Path(self.data, "sessions.json").read_text())

    def pin(self, *options):
        """Runs the command that the app finds in the data, as the app does."""
        return subprocess.run(["sh", "-c", self.shown()["pin"] + ' "$@"', "sh", *options],
                              capture_output=True, text=True)

    def test_a_pinned_session_outlives_the_others(self):
        self.ended(0.5)
        r = self.pin(SID)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertTrue(json.loads(Path(self.data, "sessions.json").read_text())["ended"][0]["pinned"])
        self.assertEqual(self.pins(), {"pinned": {SID: mock.ANY}, "unpinned": {}})
        self.ended(20)
        self.assertEqual([s["pinned"] for s in self.shown()["ended"]], [True])

    def test_an_unpinned_one_has_its_usual_time_again(self):
        self.ended(20, pinned=True)
        self.pin("--off", SID)
        self.assertEqual([s["pinned"] for s in self.shown()["ended"]], [False])
        self.pins(pinned={}, unpinned={SID: int(time.time()) - 2 * DAY})
        self.assertEqual((self.shown()["ended"], self.path.exists()), ([], False))
        self.assertEqual(self.pins(), {"pinned": {}, "unpinned": {}})      # forgotten with it

    def test_it_warns_five_days_before_the_conversation_goes(self):
        for changed, cleanup, warns in ((24, None, False), (26, None, True), (40, None, True), (26, 365, False),
                                        (361, 365, True), (3, 7, True), (26, "x", True), (26, 0, True)):
            with self.subTest(changed=changed, cleanup=cleanup):
                (self.claude / "settings.json").write_text(
                    json.dumps({} if cleanup is None else {"cleanupPeriodDays": cleanup}))
                self.ended(400, changed, pinned=True)
                until = self.shown()["ended"][0]["cleanupTs"]
                self.assertEqual(bool(until), warns)
                if warns:
                    days = cleanup if type(cleanup) is int and cleanup else 30
                    self.assertAlmostEqual(until, time.time() + (days - changed) * DAY, delta=5)
        self.pins(pinned={})
        self.ended(0, 29)                                         # only a pinned one
        self.assertEqual(self.shown()["ended"][0]["cleanupTs"], 0)

    def test_without_its_conversation_it_goes_but_not_at_once(self):
        for days, exists in ((20, True), (31, False)):
            self.ended(days, pinned=True)
            self.conversation.unlink()
            self.assertEqual((self.shown()["ended"], self.path.exists()), ([], exists))

    def test_a_session_that_is_not_there(self):
        for sid in (SID, "../settings"):
            self.assertNotEqual(self.pin(sid).returncode, 0)
        self.assertFalse(self.path.exists())

    def test_it_waits_for_the_lock(self):
        self.ended(1)
        self.pins(pinned={"other": 1})
        with status_io.record_lock(status_io.pins_path(self.data)):
            writer = threading.Thread(target=pin_session.pin, args=(self.data, SID, True))
            writer.start()
            writer.join(0.2)
            self.assertTrue(writer.is_alive())
            self.pins(pinned={"other": 1, "another": 2})
        writer.join()
        self.assertEqual(sorted(self.pins()["pinned"]), sorted(["another", "other", SID]))

    def test_the_record_is_left_alone(self):
        self.ended(0.5)
        before = self.path.read_text()
        self.pin(SID)
        self.assertEqual(self.path.read_text(), before)

    def test_a_broken_file_deletes_nothing_and_is_not_written_over(self):
        self.ended(20)
        Path(status_io.pins_path(self.data)).write_text("{ not json")
        r = self.pin(SID)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("can't be read", r.stderr)
        self.assertEqual(Path(status_io.pins_path(self.data)).read_text(), "{ not json")
        self.assertEqual(([s["pinned"] for s in self.shown()["ended"]], self.path.exists()), ([False], True))

    def test_one_bad_entry_costs_only_itself(self):
        self.ended(20)
        self.pins(pinned={SID: "x", "b": 1}, unpinned=[])
        self.assertEqual(status_io.read_pins(self.data), {"pinned": {"b": 1}, "unpinned": {}})


if __name__ == "__main__":
    unittest.main()
