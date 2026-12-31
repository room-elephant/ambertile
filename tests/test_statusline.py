#!/usr/bin/env python3
"""The macOS app's status line step and the script that connects it, in a temporary HOME."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from plugin_paths import PLUGIN

RESOURCES = os.path.join(PLUGIN, "app", "Resources")
BRIDGE = os.path.join(RESOURCES, "statusline-bridge")
COMMAND = "~/.claude/ambertile-usage/statusline-bridge"
PAYLOAD = {
    "session_id": "abc-123", "cwd": "/secret/project", "cost": {"total_cost_usd": 1.5, "total_api_duration_ms": 1380},
    "rate_limits": {
        "five_hour": {"used_percentage": 23.5, "resets_at": 1738425600},
        "seven_day": {"used_percentage": 41.2, "resets_at": 1738857600},
    },
}


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.addCleanup(self.remove_home)
        self.data = os.path.join(self.home, ".claude", "ambertile-usage")
        self.env = {**os.environ, "HOME": self.home, "PROBE": "a b\nc"}
        os.makedirs(os.path.join(self.home, ".claude"))

    def remove_home(self):
        # With a chained command the bridge can still be saving, which puts files in a folder being deleted.
        deadline = time.time() + 5
        while True:
            try:
                return shutil.rmtree(self.home)
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(0.05)

    def write(self, name, text):
        path = os.path.join(self.home, ".claude", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", newline="") as file:
            file.write(text)
        return path

    def read(self, name):
        with open(os.path.join(self.home, ".claude", name), newline="") as file:
            return file.read()

    def sessions(self):
        path = os.path.join(self.data, "sessions")
        return sorted(os.listdir(path)) if os.path.isdir(path) else []


class BridgeTest(Base):
    def bridge(self, payload, chained=None):
        if chained is not None:
            self.write("ambertile-usage/chained-command", chained)
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return subprocess.run([BRIDGE], input=data, env=self.env, capture_output=True, timeout=10)

    def wait_for_save(self):
        # With a chained command the save finishes in the background.
        deadline = time.time() + 5
        while self.sessions() != ["abc-123.json"] and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.sessions(), ["abc-123.json"])

    def saved(self):
        return json.loads(self.read("ambertile-usage/sessions/abc-123.json"))

    def test_saves_only_the_limits(self):
        before = int(time.time())
        result = self.bridge(PAYLOAD)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))
        saved = self.saved()
        self.assertTrue(before <= saved["heard"] <= time.time())
        self.assertEqual(saved.pop("at"), saved.pop("heard"))
        limits = PAYLOAD["rate_limits"]
        file = os.stat(os.path.join(self.data, "history.jsonl")).st_ino
        self.assertEqual(saved, {**limits, "api_ms": 1380, "unsure": 1, "recorded": {**limits, "unsure": 1, "file": file}})

    def after(self, saved, api_ms, percentage=23.5):
        """What it saves over `saved`, for a session with this API time."""
        self.write("ambertile-usage/sessions/abc-123.json", json.dumps(saved))
        limits = {"five_hour": {"used_percentage": percentage, "resets_at": 1738425600}}
        self.bridge({**PAYLOAD, "cost": {"total_api_duration_ms": api_ms}, "rate_limits": limits})
        return self.saved()

    def test_an_idle_session_keeps_when_it_heard(self):
        # It saves its last reply's numbers again at every refresh. JSON::PP saves this one as 29.
        saved = {"api_ms": 1380, "heard": 1000}
        for _ in range(2):
            saved = self.after(saved, 1380, 28.999999999999996)
            self.assertEqual(saved["heard"], 1000)

    def test_a_reply_with_the_same_numbers_is_news(self):
        first = self.after({"api_ms": 1380, "heard": 1000}, 1380)
        second = self.after(first, 1957)
        self.assertEqual(first["five_hour"], second["five_hour"])
        self.assertGreater(second["heard"], time.time() - 60)

    def test_numbers_of_another_session_are_not_news(self):
        # After /clear, Claude Code passes on the old limits under the new id, with an API time of 0.
        self.bridge({**PAYLOAD, "cost": {"total_api_duration_ms": 0}})
        self.assertNotIn("heard", self.saved())
        # An older save can finish last.
        lower = self.after({"api_ms": 1380, "heard": 1000}, 500)
        self.assertNotIn("heard", lower)
        self.assertGreater(self.after(lower, 501)["heard"], time.time() - 60)

    def test_leaves_out_when_it_heard_if_it_cannot_tell(self):
        for before in ({}, [], {"api_ms": None}):
            with self.subTest(before=before):
                self.assertNotIn("heard", self.after(before, 1380))
        for cost in (None, [], {}, {"total_api_duration_ms": "x"}, {"total_api_duration_ms": None}):
            with self.subTest(cost=cost):
                self.bridge({**PAYLOAD, "cost": cost})
                self.assertEqual(self.saved(), PAYLOAD["rate_limits"])

    def history(self):
        path = os.path.join(self.data, "history.jsonl")
        if not os.path.isfile(path):
            return []
        with open(path) as file:
            return [json.loads(line) for line in file]

    def test_history_gets_a_line_when_a_reply_changes_the_numbers(self):
        def reply(api_ms, percentage, resets_at=1738857600):
            limits = {**PAYLOAD["rate_limits"], "seven_day": {"used_percentage": percentage, "resets_at": resets_at}}
            self.bridge({**PAYLOAD, "cost": {"total_api_duration_ms": api_ms}, "rate_limits": limits})
            return len(self.history())
        self.assertEqual(reply(10, 28.999999999999996), 1)
        self.assertEqual(reply(10, 28.999999999999996), 1)  # idle
        self.assertEqual(reply(20, 28.999999999999996), 2)  # now it is sure
        self.assertEqual(reply(30, 28.999999999999996), 2)  # a reply that changed nothing
        self.assertEqual(reply(40, 28.999999999999996, 1738857605), 2)  # the same window
        self.assertEqual(reply(50, 30), 3)
        self.assertEqual(reply(60, 30, 1738857600 + 7 * 86400), 4)
        self.assertEqual(reply(70, 1, 1738857600 + 7 * 86400), 5)  # Anthropic reset it
        last = self.history()[-1]
        self.assertGreater(last.pop("at"), time.time() - 60)
        self.assertEqual(last, {"five_hour": PAYLOAD["rate_limits"]["five_hour"],
                                "seven_day": {"used_percentage": 1, "resets_at": 1738857600 + 7 * 86400}})
        self.assertEqual(os.stat(os.path.join(self.data, "history.jsonl")).st_mode & 0o777, 0o600)

    def test_history_leaves_out_what_no_reply_said(self):
        self.bridge({**PAYLOAD, "cost": {"total_api_duration_ms": 0}})  # after /clear
        self.bridge({**PAYLOAD, "cost": None})
        self.assertEqual(self.history(), [])

    def report(self, api_ms, percentage):
        limits = {"seven_day": {"used_percentage": percentage, "resets_at": 1738857600}}
        self.bridge({**PAYLOAD, "cost": {"total_api_duration_ms": api_ms}, "rate_limits": limits})
        return [line["seven_day"]["used_percentage"] for line in self.history()]

    def test_history_has_numbers_that_change_before_the_api_time(self):
        self.report(1000, 40)
        self.assertEqual(self.report(1000, 45), [40, 45])
        self.assertEqual(self.report(2000, 45), [40, 45])

    def test_history_has_numbers_that_were_saved_without_a_line(self):
        self.report(1000, 40)
        self.report(500, 45)  # an older save that finishes last, which is not news
        self.assertEqual(self.report(2000, 45), [40, 45])

    def test_history_says_when_the_reply_may_be_older(self):
        self.report(1000, 30)  # the first the bridge sees of a session that had replies before
        self.report(2000, 31)
        self.assertEqual([line.get("unsure") for line in self.history()], [1, None])

    def test_history_is_sure_of_a_session_seen_from_its_start(self):
        self.report(0, 30)
        self.report(1000, 30)
        self.assertEqual([line.get("unsure") for line in self.history()], [None])

    def test_a_line_that_was_not_written_is_tried_again(self):
        path = os.path.join(self.data, "history.jsonl")
        os.makedirs(path)
        self.bridge(PAYLOAD)
        at = self.saved()["at"] - 100
        self.write("ambertile-usage/sessions/abc-123.json", json.dumps({**self.saved(), "at": at}))
        os.rmdir(path)
        self.bridge(PAYLOAD)
        self.bridge(PAYLOAD)
        self.assertEqual(self.history(), [{**PAYLOAD["rate_limits"], "at": at, "unsure": 1}])

    def test_a_late_line_has_the_time_of_its_own_numbers(self):
        path = os.path.join(self.data, "history.jsonl")
        self.report(1000, 40)
        self.report(2000, 40)
        long_ago = {**self.saved(), "heard": 1000, "at": 1000}
        self.write("ambertile-usage/sessions/abc-123.json", json.dumps(long_ago))
        os.remove(path)
        os.makedirs(path)
        self.report(2000, 45)  # changed before the API time did, and the line fails
        os.rmdir(path)
        self.assertEqual(self.report(2000, 45), [45])
        self.assertGreater(self.history()[0]["at"], time.time() - 60)

    def test_a_reply_with_the_same_numbers_makes_them_sure(self):
        self.report(1000, 40)
        self.report(2000, 40)
        self.assertEqual(self.report(3000, 40), [40, 40])
        self.assertEqual([line.get("unsure") for line in self.history()], [1, None])

    def test_a_deleted_history_starts_with_the_current_numbers(self):
        self.report(1000, 40)
        self.report(2000, 40)
        os.remove(os.path.join(self.data, "history.jsonl"))
        self.assertEqual(self.report(3000, 40), [40])

    def test_every_session_starts_again_after_the_history_is_deleted(self):
        other = {**PAYLOAD, "session_id": "other"}
        self.bridge(other)
        self.report(1000, 45)
        path = os.path.join(self.data, "history.jsonl")
        os.rename(path, path + ".old")  # a deleted one's number on disk could be given to the next file
        self.bridge(other)
        self.assertEqual(self.report(1000, 45), [41.2, 45])
        self.assertEqual(self.report(1000, 45), [41.2, 45])

    def test_a_line_cut_short_spoils_no_other(self):
        self.write("ambertile-usage/history.jsonl", '{"at":17')
        self.bridge(PAYLOAD)
        first, second = self.read("ambertile-usage/history.jsonl").splitlines()
        self.assertEqual(first, '{"at":17')
        self.assertEqual(json.loads(second)["seven_day"], PAYLOAD["rate_limits"]["seven_day"])

    def test_history_keeps_every_line_of_sessions_that_save_at_once(self):
        running = []
        for number in range(20):
            process = subprocess.Popen([BRIDGE], stdin=subprocess.PIPE, env=self.env)
            running.append((process, json.dumps({**PAYLOAD, "session_id": f"s{number}"}).encode()))
        for process, payload in running:
            process.stdin.write(payload)
            process.stdin.close()
        for process, _ in running:
            self.assertEqual(process.wait(timeout=10), 0)
        self.assertEqual(len(self.history()), 20)

    def test_a_history_that_cannot_be_written_changes_nothing_else(self):
        os.makedirs(os.path.join(self.data, "history.jsonl"))
        result = self.bridge(PAYLOAD)
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))
        self.assertEqual(self.sessions(), ["abc-123.json"])

    def test_saves_one_window(self):
        limits = {"seven_day": PAYLOAD["rate_limits"]["seven_day"]}
        self.bridge({**PAYLOAD, "rate_limits": limits})
        self.assertEqual(set(json.loads(self.read("ambertile-usage/sessions/abc-123.json"))), {"seven_day", "api_ms", "heard", "at", "unsure", "recorded"})

    def test_writes_nothing_without_usable_data(self):
        other = {"spend_limit": {"used_percentage": 5, "resets_at": 1740787200}}
        for payload in (b"", b"{oops", b"[]", b"null", {"session_id": "abc-123"},
                        {**PAYLOAD, "rate_limits": other}, {**PAYLOAD, "rate_limits": {"five_hour": None}},
                        {**PAYLOAD, "session_id": "../../evil"}, {**PAYLOAD, "session_id": None}):
            with self.subTest(payload=payload):
                result = self.bridge(payload)
                self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"", b""))
                self.assertEqual(self.sessions(), [])

    def test_chained_command_gets_identical_stdin(self):
        # Includes trailing newlines, a NUL byte and more than one pipe buffer.
        payload = json.dumps({**PAYLOAD, "pad": "é" * 100_000}, ensure_ascii=False).encode() + b"\n\n"
        for data in (payload, b"not json\0\n\n", b""):
            self.assertEqual(self.bridge(data, "cat").stdout, data)

    def test_chained_command_environment_output_and_exit_code(self):
        result = self.bridge(PAYLOAD, 'printf "%s|%s" "$PROBE" ~; echo oops >&2; exit 7')
        self.assertEqual(result.stdout.decode(), f"a b\nc|{self.home}")
        self.assertEqual((result.stderr, result.returncode), (b"oops\n", 7))
        self.wait_for_save()

    def test_environment_is_unchanged(self):
        def env_of(command):
            out = subprocess.run(command, input=b"{}", env=self.env, capture_output=True).stdout
            # The shell itself maintains these two.
            return sorted(l for l in out.split(b"\0") if not l.startswith((b"SHLVL=", b"_=")))
        self.write("ambertile-usage/chained-command", "/usr/bin/env -0")
        self.assertEqual(env_of([BRIDGE]), env_of(["/bin/sh", "-c", "/usr/bin/env -0"]))

    def test_chained_command_that_ignores_stdin(self):
        big = {**PAYLOAD, "pad": "x" * 500_000}
        result = self.bridge(big, "echo hi")
        self.assertEqual((result.stdout, result.returncode), (b"hi\n", 0))
        self.wait_for_save()

    def test_save_failure_does_not_affect_chained_command(self):
        self.write("ambertile-usage/sessions", "a file where the directory should be")
        result = self.bridge(PAYLOAD, "cat >/dev/null; echo fine")
        self.assertEqual((result.stdout, result.stderr, result.returncode), (b"fine\n", b"", 0))

    def test_never_calls_itself(self):
        result = self.bridge(PAYLOAD, COMMAND)
        self.assertEqual((result.returncode, result.stdout), (0, b""))


    def test_another_bridge_can_be_chained(self):
        self.assertEqual(self.bridge(PAYLOAD, "echo ~/.claude/other/statusline-bridge").returncode, 0)
        self.assertIn(b"other/statusline-bridge", self.bridge(PAYLOAD, "echo ~/.claude/other/statusline-bridge").stdout)


class ConnectTest(Base):
    ORIGINAL = ('{\n  "model" : "opus",\n  "hooks" : {"a" : "\\/x", "statusLine" : 1},\n  "statusLine" : {\n'
                '    "command" : "~\\/.claude\\/mine.sh \\"é\\"",\n    "padding" : 1,\n    "refreshInterval" : 5\n  },\n'
                '  "tui" : "é"\n}')

    def tool(self, verb, folder=".claude"):
        return subprocess.run([sys.executable, os.path.join(RESOURCES, "statusline.py"), verb,
                               os.path.join(self.home, folder)], env=self.env,
                              capture_output=True, encoding="utf-8", timeout=20)

    def test_round_trip_through_symlink(self):
        real = os.path.join(self.home, "dotfiles.json")
        link = self.write("settings.json", "")
        os.replace(link, real)
        os.symlink(real, link)
        self.write("settings.json", self.ORIGINAL)

        for _ in range(2):  # the second run must not chain the bridge to itself
            self.assertEqual(self.tool("connect").returncode, 0)
            self.assertEqual(self.read("ambertile-usage/chained-command"), '~/.claude/mine.sh "é"')
        changed = json.loads(self.read("settings.json"))
        self.assertEqual(changed["statusLine"], {
            "command": "~/.claude/ambertile-usage/statusline-bridge", "padding": 1, "refreshInterval": 5})
        backups = os.listdir(os.path.join(self.data, "backups"))
        self.assertEqual(self.read("ambertile-usage/backups/" + backups[0]), self.ORIGINAL)

        self.assertEqual(self.tool("disconnect").returncode, 0)
        self.assertEqual(self.read("settings.json"), self.ORIGINAL)
        self.assertTrue(os.path.islink(link))

    def test_another_folder_of_claude_code(self):
        self.write("settings.json", "{}")
        self.write("../my claude/settings.json", self.ORIGINAL)
        self.assertEqual(self.tool("connect", "my claude").returncode, 0)
        self.assertEqual(json.loads(self.read("../my claude/settings.json"))["statusLine"]["command"], COMMAND)
        self.assertEqual(self.read("settings.json"), "{}")
        self.assertEqual(self.tool("disconnect", "my claude").returncode, 0)
        self.assertEqual(self.read("../my claude/settings.json"), self.ORIGINAL)

    def test_without_previous_status_line(self):
        for original in ("{}", '{\n  "model": "opus"\n}\n', None):
            with self.subTest(original=original):
                if original is None:
                    os.remove(os.path.join(self.home, ".claude", "settings.json"))
                else:
                    self.write("settings.json", original)
                self.assertEqual(self.tool("connect").returncode, 0)
                self.assertEqual(json.loads(self.read("settings.json"))["statusLine"]["type"], "command")
                self.assertEqual(self.read("ambertile-usage/chained-command"), "")
                self.assertEqual(self.tool("disconnect").returncode, 0)
                self.assertEqual(json.loads(self.read("settings.json")), json.loads(original or "{}"))

    def test_invalid_settings_are_left_alone(self):
        self.write("settings.json", "{oops")
        for verb in ("connect", "disconnect"):
            result = self.tool(verb)
            self.assertEqual(result.returncode, 3)
            self.assertIn("valid JSON", result.stdout)
        self.assertEqual(self.read("settings.json"), "{oops")
        self.assertFalse(os.path.exists(self.data))

    def test_disconnecting_keeps_a_status_line_changed_since(self):
        self.write("settings.json", self.ORIGINAL)
        self.tool("connect")
        self.write("settings.json", '{"statusLine": {"command": "new.sh"}}')
        self.assertEqual(self.tool("disconnect").returncode, 0)
        self.assertEqual(self.read("settings.json"), '{"statusLine": {"command": "new.sh"}}')

    def test_connecting_again_after_a_change_chains_the_new_one(self):
        self.write("settings.json", self.ORIGINAL)
        self.tool("connect")
        self.write("settings.json", '{"statusLine": {"command": "new.sh"}}')
        self.assertEqual(self.tool("connect").returncode, 0)
        self.assertEqual(self.read("ambertile-usage/chained-command"), "new.sh")
        self.tool("disconnect")
        self.assertEqual(self.read("settings.json"), '{"statusLine": {"command": "new.sh"}}')

    def test_connecting_puts_back_a_missing_bridge(self):
        self.write("settings.json", self.ORIGINAL)
        self.tool("connect")
        bridge = os.path.join(self.data, "statusline-bridge")
        os.remove(bridge)
        self.assertEqual(self.tool("connect").returncode, 0)
        self.assertTrue(os.access(bridge, os.X_OK))

    def test_an_unknown_earlier_status_line_is_never_guessed(self):
        text = json.dumps({"statusLine": {"type": "command", "command": COMMAND}})
        self.write("settings.json", text)
        result = self.tool("disconnect")
        self.assertEqual((result.returncode, self.read("settings.json")), (3, text))
        self.assertIn("earlier status line", result.stdout)

    def test_a_damaged_earlier_status_line_is_never_guessed(self):
        self.write("settings.json", self.ORIGINAL)
        self.tool("connect")
        connected = self.read("settings.json")
        for damaged in ("", "{oops", "[]", "{}"):
            with self.subTest(damaged=damaged):
                self.write("ambertile-usage/previous-statusline.json", damaged)
                result = self.tool("disconnect")
                self.assertEqual((result.returncode, self.read("settings.json")), (3, connected))
                self.assertIn("earlier status line", result.stdout)

    def test_disconnecting_keeps_what_else_was_changed(self):
        self.write("settings.json", '{"statusLine": {"type": "command", "command": "mine.sh", "padding": 1}}')
        self.tool("connect")
        self.write("settings.json", self.read("settings.json").replace('"padding": 1', '"padding": 4'))
        self.assertEqual(self.tool("disconnect").returncode, 0)
        self.assertEqual(json.loads(self.read("settings.json"))["statusLine"],
                         {"type": "command", "command": "mine.sh", "padding": 4})

    def test_says_why_it_could_not_read_the_settings(self):
        with open(os.path.join(self.home, ".claude", "settings.json"), "wb") as file:
            file.write(b'{"a": "\xff"}')
        result = self.tool("connect")
        self.assertEqual(result.returncode, 3)
        self.assertIn("UTF-8", result.stdout)

    @unittest.skipIf(os.getuid() == 0, "root can write anywhere")
    def test_says_why_it_could_not_save(self):
        self.write("settings.json", self.ORIGINAL)
        folder = os.path.join(self.home, ".claude")
        os.chmod(folder, 0o500)
        self.addCleanup(os.chmod, folder, 0o700)
        result = self.tool("connect")
        self.assertEqual((result.returncode, self.read("settings.json")), (3, self.ORIGINAL))
        self.assertIn("Permission denied", result.stdout)

    def test_keeps_only_the_last_backups(self):
        self.write("settings.json", "{}")
        for second in range(8):
            self.write("ambertile-usage/backups/settings-20200101-00000%d.json" % second, "{}")
        self.tool("connect")
        left = sorted(os.listdir(os.path.join(self.data, "backups")))
        self.assertEqual(len(left), 5)
        self.assertEqual(left[0], "settings-20200101-000004.json")


if __name__ == "__main__":
    unittest.main()
