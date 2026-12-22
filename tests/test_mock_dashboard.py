"""Keeps the mock dashboard complete. test_page.py checks how its cases look."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import mock_dashboard
import sessions


def build(scene, **kw):
    with tempfile.TemporaryDirectory() as folder:
        mock_dashboard.build(folder, mock_dashboard.SCENES[scene], **kw)
        text = Path(folder, "sessions.js").read_text()
    return json.loads(text[len("window.SESSIONS = "):-len(";\n")])


class TestMockDashboard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = build("all")
        cls.cards = cls.data["live"] + cls.data["left"] + cls.data["ended"]

    def test_every_state_has_a_case(self):
        self.assertEqual({c["state"] for c in self.cards}, {*sessions.LIVE_STATES, "ended"})

    def test_every_field_is_used_by_a_case(self):
        """A card that can show something new needs a case that shows it."""
        unused = [f for f in self.cards[0] if not any(c[f] for c in self.cards)]
        self.assertEqual(unused + [f for f, value in self.data.items() if not value], [])

    def test_every_case_has_a_card(self):
        self.assertEqual(sorted(c["short"] for c in self.cards),
                         sorted(c.short for c in mock_dashboard.CASES))

    def test_empty_scene_has_no_sessions(self):
        data = build("empty")
        self.assertEqual([data["live"], data["left"], data["ended"]], [[], [], []])

    def test_script_leaves_the_users_home_alone(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as tmp:
            out = subprocess.run(
                [sys.executable, mock_dashboard.__file__, "--no-open"], check=True,
                capture_output=True, text=True,
                env=dict(os.environ, HOME=home, TMPDIR=tmp, PYTHONDONTWRITEBYTECODE="1")).stdout
            self.assertTrue(Path(out.strip()).is_file())
            self.assertEqual(os.listdir(home), [])


if __name__ == "__main__":
    unittest.main()
