import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from plugin_paths import PLUGIN, SCRIPTS

import build_dashboard
import rebuild
import sessions

BUILD = os.path.join(SCRIPTS, "rebuild.py")
PAGE = os.path.join(PLUGIN, "web", "index.html")

# Tests that run a copied command against a real process. The command calls `ps` itself,
# so no mock can stand in, and only macOS's `ps` writes a lost terminal as "??".
macos_only = unittest.skipUnless(
    sys.platform == "darwin", "runs a copied command against a real macOS process")


def setUpModule():
    """Scratch HOME: a build makes cards for whatever the registry there lists, so
    a developer's own sessions would turn up in these tests."""
    home = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(home.cleanup)
    patcher = mock.patch.dict(os.environ, HOME=home.name)
    patcher.start()
    os.environ.pop("CLAUDE_CONFIG_DIR", None)
    unittest.addModuleCleanup(patcher.stop)


def _read_data(data_dir):
    """What the page would load from sessions.js."""
    with open(os.path.join(data_dir, "sessions.js")) as fh:
        text = fh.read()
    prefix, suffix = "window.SESSIONS = ", ";\n"
    assert text.startswith(prefix) and text.endswith(suffix), text[:80]
    return json.loads(text[len(prefix):-len(suffix)])


def _repos(data_dir):
    d = _read_data(data_dir)
    return [s["repo"] for s in d["live"] + d["ended"]]


def _conversation(sid, *entries):
    """Save a conversation, as Claude Code does once something is said."""
    folder = os.path.expanduser("~/.claude/projects/some-project")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, sid + ".jsonl"), "w") as fh:
        fh.writelines(json.dumps(e) + "\n" for e in entries)


def _write(status, sid, conversation=True, **kw):
    if conversation:
        _conversation(sid)
    rec = {"sid": sid, "short": sid[:8], "repo": "r", "branch": "b",
           "state": "waiting", "pid": "1", "cwd": "/tmp", "ts": 9999999999}
    rec.update(kw)
    with open(os.path.join(status, sid + ".json"), "w") as fh:
        json.dump(rec, fh)


class TestBuildDashboard(unittest.TestCase):
    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp_dir.name)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_builds_the_page_and_its_data(self):
        data = str(self.tmp_path)
        status = os.path.join(data, "session-status")
        os.makedirs(status)
        _write(status, "aaaaaaaa-0000-0000-0000-000000000000")
        r = subprocess.run(["python3", BUILD, "--data-dir", data],
                            capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout, "")       # the stop command runs it in a terminal
        self.assertEqual([s["state"] for s in _read_data(data)["live"]], ["waiting"])
        self.assertEqual(_repos(data), ["r"])
        with open(os.path.join(data, "index.html")) as fh, open(PAGE) as src:
            self.assertEqual(fh.read(), src.read())

    def test_dead_pid_not_ended_when_all_pids_unreliable(self):
        # Only record has a definitely-dead pid => pid_checks_reliable() is
        # False => guard must NOT downgrade it to ended.
        data = str(self.tmp_path)
        status = os.path.join(data, "session-status")
        os.makedirs(status)
        _write(status, "bbbbbbbb-0000-0000-0000-000000000000",
               state="waiting", pid="999999")
        r = subprocess.run(["python3", BUILD, "--data-dir", data],
                            capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        page = _read_data(data)
        self.assertEqual([s["state"] for s in page["live"]], ["waiting"])
        self.assertEqual(page["ended"], [])

    def test_clean_quit_stays_ended_and_prunes_after_24h(self):
        # ended 25h ago => pruned from disk after a build.
        data = str(self.tmp_path)
        status = os.path.join(data, "session-status")
        os.makedirs(status)
        old = os.path.join(status, "dddddddd-0000-0000-0000-000000000000.json")
        with open(old, "w") as fh:
            json.dump({"sid": "dddddddd-0000-0000-0000-000000000000",
                       "short": "dddddddd", "repo": "r", "state": "ended",
                       "pid": "1", "cwd": "/tmp",
                       "ended_ts": int(time.time()) - 25 * 3600,
                       "ts": int(time.time()) - 25 * 3600}, fh)
        r = subprocess.run(["python3", BUILD, "--data-dir", data],
                            capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(os.path.exists(old))  # pruned


class TestSessionView(unittest.TestCase):
    """The fields a card is drawn from."""

    def _session(self, **kw):
        r = {"sid": "abcd1234-x", "short": "abcd1234", "repo": "r",
             "branch": "b", "state": "running", "cwd": "/tmp", "ts": 1755000000}
        r.update(kw)
        return sessions.session_view(r)

    def test_kind_is_passed_through(self):
        self.assertEqual(self._session(kind="background")["kind"], "background")

    def test_only_ended_sessions_offer_resume(self):
        for state in ("running", "waiting", "asked", "idle"):
            self.assertEqual(self._session(state=state)["resume"], "", state)
        self.assertEqual(
            self._session(state="ended", ended_ts=1755000123)["resume"],
            "cd /tmp && claude --resume abcd1234-x")

    def test_default_name_is_dropped_and_chosen_name_kept(self):
        self.assertEqual(self._session(name="r-9f")["name"], "")
        self.assertEqual(self._session(name="auth work")["name"], "auth work")
        # Claude Code makes it from the folder, which in a worktree isn't the repo's.
        self.assertEqual(self._session(name="r-fix-9f", worktree="r-fix")["name"], "")
        self.assertEqual(self._session(name="r-fix-9f")["name"], "r-fix-9f")

    def test_words_show_only_in_the_state_they_are_about(self):
        for state, shown in (("waiting", ("a", "n", "")), ("asked", ("a", "", "")),
                             ("running", ("", "", "s")), ("idle", ("", "", "")),
                             ("ended", ("", "", ""))):
            with self.subTest(state=state):
                card = self._session(state=state, ask="a", need="n", step="s")
                self.assertEqual((card["ask"], card["need"], card["step"]), shown)
                self.assertEqual(self._session(state=state, failure="f")["failure"],
                                 "f" if state == "idle" else "")
        self.assertEqual(self._session(step="s", compacting=True)["step"], "")

    def test_turn_no_hook_saw_begin_counts_from_the_last_change(self):
        self.assertEqual(self._session(turn_ts=5)["turnTs"], 5)
        self.assertEqual(self._session()["turnTs"], 1755000000)

    def test_times_are_epochs_and_missing_ones_are_zero(self):
        self.assertEqual(self._session(ended_ts=1755000123)["endedTs"], 1755000123)
        bare = sessions.session_view({"state": "idle"})
        self.assertEqual(self._session(finished_ts=7)["finishedTs"], 7)
        self.assertEqual((bare["ts"], bare["endedTs"], bare["finishedTs"]), (0, 0, 0))

    def test_text_is_passed_as_written(self):
        # The page inserts it with textContent, so escaping here would show up
        # as literal entities on the card.
        prompt = "<b>O'Brien</b> & </script> \u2028"
        self.assertEqual(self._session(prompt=prompt)["prompt"], prompt)


class TestJson(unittest.TestCase):
    """sessions.json, which everything that shows the sessions follows."""

    def test_the_page_is_made_from_it(self):
        with tempfile.TemporaryDirectory() as data:
            os.makedirs(os.path.join(data, "session-status"))
            rebuild.build(data)
            path = os.path.join(data, "sessions.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"live": [], "ended": [{"repo": "caf\u00e9"}]}, fh, ensure_ascii=False)
            build_dashboard.build(data)
            page = _read_data(data)
            self.assertTrue(page.pop("page"))
            self.assertEqual(page, {"live": [], "ended": [{"repo": "caf\u00e9"}]})

    def test_it_is_written_even_if_the_page_fails(self):
        with tempfile.TemporaryDirectory() as data:
            os.makedirs(os.path.join(data, "session-status"))
            with mock.patch.object(build_dashboard, "PAGE_SOURCE", "/nowhere"), self.assertRaises(OSError):
                rebuild.build(data)
            with open(os.path.join(data, "sessions.json")) as fh:
                self.assertEqual(json.load(fh)["live"], [])

    def test_json_has_the_sessions_and_what_finds_their_tab(self):
        with tempfile.TemporaryDirectory() as data:
            status = os.path.join(data, "session-status")
            os.makedirs(status)
            _write(status, "aaaaaaaa-1", pid=str(os.getpid()), cwd="/tmp/a b")
            rebuild.build(data)
            with open(os.path.join(data, "sessions.json")) as fh:
                written = json.load(fh)
            [s] = written["live"]
            self.assertEqual((s["sid"], s["pid"], s["cwd"]), ("aaaaaaaa-1", str(os.getpid()), "/tmp/a b"))
            page = _read_data(data)
            del page["page"]
            self.assertEqual(written, page)

    def test_json_is_valid_text_even_if_a_prompt_is_not(self):
        with tempfile.TemporaryDirectory() as data:
            status = os.path.join(data, "session-status")
            os.makedirs(status)
            _write(status, "aaaaaaaa-1", pid=str(os.getpid()), prompt="caf\u00e9 \ud83d cut")
            rebuild.build(data)
            with open(os.path.join(data, "sessions.json"), encoding="utf-8") as fh:
                [s] = json.load(fh)["live"]
            self.assertEqual(s["prompt"], "caf\u00e9 ? cut")


class TestRepoFromDefaultName(unittest.TestCase):
    """Last-resort repo recovery from a default session name when repo is blank
    and no cwd survives (ended session, harness file gone). A default name has the
    shape "<repo>-<2 alnum>"; only that shape is stripped."""

    def test_recovers_repo_from_default_name(self):
        self.assertEqual(sessions.repo_from_default_name("web-service-2d"), "web-service")

    def test_hyphenated_repo(self):
        self.assertEqual(sessions.repo_from_default_name("capi-forms-fdg-94"),
                         "capi-forms-fdg")

    def test_non_default_shape_returns_empty(self):
        # A user-chosen name whose final segment isn't exactly 2 alnum chars must
        # not be stripped — better a blank repo than a mangled one.
        self.assertEqual(sessions.repo_from_default_name("plugin-development"), "")
        self.assertEqual(sessions.repo_from_default_name("monitor"), "")

    def test_empty(self):
        self.assertEqual(sessions.repo_from_default_name(""), "")


class TestResumeCommand(unittest.TestCase):
    """The command must bring back the session as it was, and must survive being
    pasted into a shell."""

    def _rec(self, **kw):
        r = {"sid": "abcd1234-x", "cwd": "/tmp"}
        r.update(kw)
        return r

    def test_leaves_the_model_and_mode_to_claude_code(self):
        """It restores both when resuming, and any flag would override that."""
        self.assertEqual(sessions.resume_command(self._rec()),
                         "cd /tmp && claude --resume abcd1234-x")

    @unittest.skipUnless(shutil.which("zsh"), "zsh is not installed")
    def test_quoted_command_survives_zsh_parsing(self):
        """Paste-test the real thing: zsh must parse the command without globbing
        (verified via `-n`, which parses but does not execute)."""
        import subprocess
        cmd = sessions.resume_command(self._rec())
        p = subprocess.run(["zsh", "-n", "-c", cmd],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, f"zsh rejected: {p.stderr}")
        self.assertNotIn("no matches found", p.stderr)

    def test_cwd_with_spaces_cds_to_the_right_directory(self):
        """An unquoted path with a space splits into two words, so `cd` lands
        somewhere else entirely (or fails) — a plain "~/My Projects/x" bug, no
        hostile input needed. The quoted path must round-trip through a shell
        back to the exact original."""
        cwd = "/tmp/My Projects/repo dir"
        cmd = sessions.resume_command(self._rec(cwd=cwd))
        path_arg = cmd.split(" && ", 1)[0][len("cd "):]
        out = subprocess.run(["bash", "-c", f"printf '%s' {path_arg}"],
                             capture_output=True, text=True).stdout
        self.assertEqual(out, cwd)

    def test_shell_metacharacters_in_cwd_are_inert(self):
        """A path is pasted into a shell by the user, so metacharacters in it must
        not be interpreted."""
        with tempfile.TemporaryDirectory() as d:
            canary = os.path.join(d, "PWNED")
            cwd = f"/tmp/repo$(touch {canary})"
            cmd = sessions.resume_command(self._rec(cwd=cwd))
            path_arg = cmd.split(" && ", 1)[0][len("cd "):]
            subprocess.run(["bash", "-c", f"printf '%s' {path_arg} >/dev/null"],
                           capture_output=True, text=True)
            self.assertFalse(os.path.exists(canary),
                             "command substitution in cwd was executed")

    def test_sid_is_quoted(self):
        cmd = sessions.resume_command(self._rec(sid="a b; id"))
        self.assertIn("'a b; id'", cmd)

    def test_no_command_without_cwd(self):
        self.assertEqual(sessions.resume_command({"sid": "a"}), "")


class TestFilesWrittenAtomically(unittest.TestCase):
    """Every output file goes through status_io.atomic_write_text, and rebuilds that need
    their own result wait for each other."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data = self.tmp_dir.name
        status = os.path.join(self.data, "session-status")
        os.makedirs(status)
        _write(status, "aaaaaaaa-1111-2222-3333-444444444444")

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_concurrent_builds_do_not_fail(self):
        import threading
        errors = []

        def build_once():
            r = subprocess.run(["python3", BUILD, "--data-dir", self.data],
                               capture_output=True, text=True)
            if r.returncode != 0:
                errors.append(r.stderr)

        ts = [threading.Thread(target=build_once) for _ in range(6)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        self.assertEqual(errors, [], "a concurrent build failed")
        self.assertEqual([f for f in os.listdir(self.data) if f.endswith(".tmp")], [])
        self.assertEqual(_repos(self.data), ["r"])


class TestSlowGit(unittest.TestCase):
    def test_a_git_that_hangs_does_not_stop_the_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake = os.path.join(tmp, "git")
            with open(fake, "w") as fh:
                fh.write("#!/bin/sh\nexec sleep 60\n")
            os.chmod(fake, 0o755)
            began = time.monotonic()
            with mock.patch.dict(os.environ, PATH=tmp + os.pathsep + os.environ["PATH"]), \
                    mock.patch.object(sessions.status_io, "GIT_SECONDS", 0.2):
                self.assertEqual(sessions.status_io.git_info("/tmp/some-repo"), ("some-repo", "", ""))
            self.assertLess(time.monotonic() - began, 10)


class TestInstallPage(unittest.TestCase):
    """The page is copied beside its data, and rewritten only when it changed."""

    def test_unchanged_page_is_left_alone_and_changed_page_is_replaced(self):
        with tempfile.TemporaryDirectory() as d:
            source = os.path.join(d, "source.html")
            patcher = mock.patch.object(build_dashboard, "PAGE_SOURCE", source)
            patcher.start()
            self.addCleanup(patcher.stop)
            with open(source, "w") as fh:
                fh.write("one")
            first = build_dashboard.install_page(d)
            with mock.patch.object(build_dashboard.status_io, "atomic_write_text") as write:
                self.assertEqual(build_dashboard.install_page(d), first)
                write.assert_not_called()
            with open(source, "w") as fh:
                fh.write("two")
            # Open tabs reload when the version in the data changes.
            self.assertNotEqual(build_dashboard.install_page(d), first)
            with open(os.path.join(d, "index.html")) as fh:
                self.assertEqual(fh.read(), "two")


class TestPage(unittest.TestCase):
    """Properties of the static page that are easy to break in an edit."""

    @classmethod
    def setUpClass(cls):
        with open(PAGE, encoding="utf-8") as fh:
            cls.html = fh.read()

    def test_makes_no_network_requests(self):
        for needle in ("http://", "https://", "fetch(", "XMLHttpRequest"):
            # fetch() is named in a comment explaining why it can't be used.
            # The address is the name of SVG, for the tab's icon, and is never loaded.
            code = (self.html.replace("block fetch() of", "")
                    .replace('"http://www.w3.org/2000/svg"', ""))
            self.assertNotIn(needle, code)

    def test_never_parses_a_string_as_html(self):
        # Prompts and names can hold anything.
        for sink in (".innerHTML", ".outerHTML", "insertAdjacentHTML",
                     "document.write", "createContextualFragment", "DOMParser",
                     "eval("):
            self.assertNotIn(sink, self.html)

    def test_mono_stack_names_real_faces(self):
        # On macOS bare `monospace` is Courier, which breaks the number columns.
        self.assertIn("ui-monospace", self.html)
        self.assertIn("Menlo", self.html)


class TestStalenessDefersToPid(unittest.TestCase):
    """`ts` age must not evict a session whose process is observably alive.

    A session idling at its prompt fires no hooks, so its `ts` ages without
    bound while the process stays up. Applying STALE_SECONDS unconditionally
    hid live sessions from the grid (18 of 23 on the machine this was found on).
    """

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data = self.tmp_dir.name
        self.status = os.path.join(self.data, "session-status")
        os.makedirs(self.status)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_ancient_ts_with_live_pid_stays_live(self):
        ancient = int(time.time()) - 11 * 86400   # far beyond STALE_SECONDS
        # os.getpid() is this process: observably alive, so pid checks are
        # reliable and the PID is the authoritative liveness signal.
        _write(self.status, "aaaaaaaa-0000-0000-0000-000000000000",
               repo="quietrepo", ts=ancient, pid=str(os.getpid()))
        r = subprocess.run(["python3", BUILD, "--data-dir", self.data],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([s["repo"] for s in _read_data(self.data)["live"]], ["quietrepo"],
                         "live-but-quiet session was dropped from the live set")

    def test_ancient_ts_is_never_evicted_on_age_alone(self):
        # Replaces an earlier test that asserted an 8h cutoff still applied when
        # pids were unobservable. That cutoff was removed: `ts` age cannot
        # separate live from dead (measured, live ran to 314h while dead started
        # at 93h), and once EPERM correctly reads as unknown no peer pid reads
        # alive, so a pid-gated cutoff evicted every live session. Records now
        # leave the grid only via SessionEnd or a process that is gone.
        patcher = mock.patch.object(sessions, "pid_alive", lambda pid: None)
        patcher.start()                      # liveness unknowable
        self.addCleanup(patcher.stop)

        ancient = int(time.time()) - 13 * 86400
        _write(self.status, "bbbbbbbb-0000-0000-0000-000000000000",
               repo="ancientrepo", ts=ancient, pid="999991")
        _write(self.status, "cccccccc-0000-0000-0000-000000000000",
               repo="freshrepo", ts=int(time.time()), pid="999992")
        live, _ended = sessions.load_sessions(self.data, 24)
        repos = [s.get("repo") for s in live]
        self.assertIn("ancientrepo", repos,
                      "age alone must not evict: it cannot prove death")
        self.assertIn("freshrepo", repos)


class TestTrueState(unittest.TestCase):
    """When the registry corrects the state an event left on the record."""

    def _show(self, state, ts, status, since, event="Stop"):
        entry = {"status": status, "statusUpdatedAt": since * 1000}
        return sessions.true_state(
            state, event, ts, sessions.status_io.registry_state(entry))

    def test_within_a_turn_the_registry_decides_however_old(self):
        for event in sessions.WITHIN_TURN:
            with self.subTest(event=event):
                self.assertEqual(self._show("running", 100, "waiting", 99, event), "waiting")
                self.assertEqual(self._show("waiting", 100, "busy", 60, event), "running")
                self.assertEqual(self._show("running", 100, "idle", 60, event), "idle")
                self.assertEqual(self._show("asked", 100, "idle", 60, event), "asked")
                self.assertEqual(self._show("waiting", 100, "new", 60, event), "waiting")

    def test_approved_prompt_is_running_before_any_hook_says_so(self):
        self.assertEqual(self._show("waiting", 100, "busy", 109.3), "running")

    def test_question_outlasts_the_idle_that_follows_it(self):
        for status in ("idle", "shell"):
            self.assertEqual(self._show("asked", 100, status, 200), "asked")
        self.assertEqual(self._show("asked", 100, "busy", 200), "running")

    def test_age_alone_changes_nothing(self):
        # A tool can run, or a prompt stay open, for hours.
        self.assertEqual(self._show("running", 100, "busy", 90), "running")
        self.assertEqual(self._show("waiting", 100, "waiting", 99.9), "waiting")

    def test_status_older_than_the_record_is_ignored(self):
        # Stop can fire just before the registry leaves `busy`. ts is in whole
        # seconds, so a status from within that second may be older too.
        self.assertEqual(self._show("idle", 100, "busy", 60), "idle")
        self.assertEqual(self._show("idle", 100, "busy", 100.4), "idle")

    def test_unknown_or_malformed_status_changes_nothing(self):
        for status in ("new", "", None, 7, ["busy"]):
            self.assertEqual(self._show("waiting", 100, status, 200), "waiting")
        for since in (None, "x", [1], float("nan")):
            entry = {"status": "busy", "statusUpdatedAt": since}
            self.assertEqual(sessions.true_state(
                "waiting", "PermissionRequest", 100, sessions.status_io.registry_state(entry)), "waiting")

    def test_registry_is_matched_by_session(self):
        with tempfile.TemporaryDirectory() as home:
            data = os.path.join(home, "data")
            status = os.path.join(data, "session-status")
            registry = os.path.join(home, ".claude", "sessions")
            os.makedirs(status)
            os.makedirs(registry)
            _write(status, "aaaaaaaa-1", ts=100)
            _write(status, "bbbbbbbb-2", ts=100)
            with open(os.path.join(registry, "1.json"), "w") as fh:
                json.dump({"sessionId": "aaaaaaaa-1", "status": "busy",
                           "statusUpdatedAt": 200000}, fh)
            with mock.patch.dict(os.environ, HOME=home):
                live, _ended = sessions.load_sessions(data, 24)
            self.assertEqual({s["sid"]: s["state"] for s in live},
                             {"aaaaaaaa-1": "running", "bbbbbbbb-2": "waiting"})


UNDESCRIBED = "A command started after Claude's last reply"


class TestSessionsFromRegistry(unittest.TestCase):
    """A running session gets a card whether or not a hook ever fired for it."""

    SID = "aaaaaaaa-0000-0000-0000-000000000000"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.data = os.path.join(self.home, "data")
        self.status = os.path.join(self.data, "session-status")
        self.registry = os.path.join(self.home, ".claude", "sessions")
        self.project = os.path.join(self.home, "proj")
        for d in (self.status, self.registry, self.project):
            os.makedirs(d)
        patcher = mock.patch.dict(os.environ, HOME=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def register(self, file="1.json", **kw):
        entry = {"pid": os.getpid(), "sessionId": self.SID, "cwd": self.project,
                 "kind": "interactive", "name": "fix the login", "status": "idle",
                 "statusUpdatedAt": 1000500}
        entry.update(kw)
        with open(os.path.join(self.registry, file), "w") as fh:
            json.dump(entry, fh)

    def build(self):
        rebuild.build(self.data)
        return _read_data(self.data)

    def record(self):
        with open(os.path.join(self.status, self.SID + ".json")) as fh:
            return json.load(fh)

    def test_session_without_a_hook_gets_a_full_card(self):
        subprocess.run(["git", "init", "-q", "-b", "topic", self.project], check=True)
        self.register()
        (card,) = self.build()["live"]
        self.assertEqual(
            {k: card[k] for k in ("short", "repo", "branch", "name", "state", "ts")},
            {"short": "aaaaaaaa", "repo": "proj", "branch": "topic",
             "name": "fix the login", "state": "idle", "ts": 1000})

    def test_folder_inside_the_repo_keeps_the_repo_title(self):
        sub = os.path.join(self.project, "api")
        os.makedirs(sub)
        subprocess.run(["git", "init", "-q", "-b", "topic", self.project], check=True)
        _write(self.status, self.SID, repo="other", branch="in-worktree", cwd=self.home)
        self.register(cwd=sub)
        (card,) = self.build()["live"]
        self.assertEqual((card["repo"], card["branch"]), ("proj", "in-worktree"))

    def test_scratch_folder_does_not_change_the_title(self):
        _write(self.status, self.SID, repo="proj", branch="topic", cwd=self.project)
        self.register(cwd=os.path.join(self.home, ".claude", "projects", "x", "tool-results"))
        (card,) = self.build()["live"]
        self.assertEqual((card["repo"], card["branch"]), ("proj", "topic"))

    def test_existing_record_is_kept(self):
        _write(self.status, self.SID, prompt="busy with it", repo="r", cwd=self.project)
        before = self.record()
        self.register()
        self.build()
        self.assertEqual(self.record(), dict(before, name="fix the login"))

    def test_ended_session_is_not_brought_back(self):
        _write(self.status, self.SID, state="ended", ended_ts=int(time.time()))
        self.register()
        data = self.build()
        self.assertEqual((len(data["live"]), len(data["ended"])), (0, 1))

    def test_default_name_gives_way_to_the_saved_title(self):
        # Resuming a session resets its registry name to the default.
        title = {"type": "ai-title", "aiTitle": "Old title"}
        for entries, expected in (
                ([title, {"type": "user"}, dict(title, aiTitle="Fix the login"),
                  {"type": "user", "message": "x" * 1000}], "Fix the login"),
                ([title, {"type": "ai-title", "aiTitle": 7}, ["ai-title"]], "Old title"),
                ([{"type": "user", "message": '"ai-title"'}], "")):
            with self.subTest(expected=expected):
                _conversation(self.SID, *entries)
                self.register(name="proj-01", nameSource="derived")
                self.assertEqual(self.build()["live"][0]["name"], expected)

    def test_chosen_name_wins_over_the_saved_title(self):
        _conversation(self.SID, {"type": "ai-title", "aiTitle": "Fix the login"})
        self.register(name="mine", nameSource="user")
        self.assertEqual(self.build()["live"][0]["name"], "mine")

    def test_leftover_entry_of_a_dead_process_makes_no_card(self):
        # Otherwise a crashed session would return each time its record is pruned.
        self.register(pid=999999)
        self.assertEqual(self.build()["live"], [])

    THEN, LATER = "Thu Dec  3 01:02:03 2026", "Thu Dec 17 01:02:03 2026"

    def build_with(self, started):
        """Build while this process, which every session here claims, started at that time."""
        table = {str(os.getpid()): sessions.Process(
            "1", "ttys001", "S", " ".join(started.split()), "claude")}
        with mock.patch.object(sessions, "processes", lambda: table):
            return self.build()

    def test_crash_is_noticed_though_another_process_has_the_pid(self):
        _conversation(self.SID)
        self.register(procStart=self.THEN, status="busy")
        for _ in range(2):
            self.assertEqual(len(self.build_with(self.THEN)["live"]), 1)
        self.assertEqual(self.record()["started"], "Thu Dec 3 01:02:03 2026")
        for registered in (True, False):       # the crash may have left its entry behind
            with self.subTest(registered=registered):
                running = self.record()
                if not registered:
                    os.remove(os.path.join(self.registry, "1.json"))
                data = self.build_with(self.LATER)
                self.assertEqual((len(data["live"]), len(data["ended"])), (0, 1))
                self.assertEqual(self.record()["state"], "ended")
                sessions.status_io.atomic_write(
                    os.path.join(self.status, self.SID + ".json"), dict(running, state="running"))

    def test_start_time_is_trusted_only_once_the_table_has_agreed(self):
        # Were either written another way one day, every live session would be ended.
        for odd in (self.LATER, "1765933323", "", 7, None):
            with self.subTest(procStart=odd):
                self.register(procStart=odd)
                for _ in range(2):
                    self.assertEqual(len(self.build_with(self.THEN)["live"]), 1)
                self.assertFalse(self.record().get("started"))

    def test_start_time_of_a_resumed_session_is_not_put_on_the_old_process(self):
        _write(self.status, self.SID, pid="1")
        self.register(procStart=self.THEN)
        self.build_with(self.THEN)
        self.assertNotIn("started", self.record())

    def test_leftover_entry_whose_pid_was_reused_makes_no_card(self):
        self.register(procStart=self.THEN)
        self.register(file="2.json", sessionId="bbbbbbbb-1", procStart=self.LATER)
        self.assertEqual([s["short"] for s in self.build_with(self.LATER)["live"]], ["bbbbbbbb"])

    def test_missing_pid_is_taken_from_the_registry(self):
        # Without one, nothing could tell that the session crashed.
        _write(self.status, self.SID, pid="", state="idle")
        _write(self.status, "bbbbbbbb-1", pid=str(os.getpid()))        # stays alive
        self.register()
        self.build()
        self.assertEqual(self.record()["pid"], str(os.getpid()))

        _write(self.status, self.SID, pid="", state="idle")
        self.register(pid=999999)
        self.assertEqual([s["short"] for s in self.build()["ended"]], ["aaaaaaaa"])
        self.assertEqual(self.record()["state"], "ended")

    def test_session_in_a_container_is_not_judged_by_its_pid(self):
        # It can share ~/.claude, but its pids are its own.
        _write(self.status, self.SID, pid="999999", platform="elsewhere")
        _write(self.status, "bbbbbbbb-1", pid=str(os.getpid()))
        self.register(pid=999999, pidDomain="elsewhere", status="busy",
                      statusUpdatedAt=time.time() * 1000 + 10**13)
        self.assertEqual([(s["short"], s["state"]) for s in self.build()["live"]],
                         [("aaaaaaaa", "running"), ("bbbbbbbb", "waiting")])
        # Nor does one no hook reported get a card: here its pid may be any program's.
        self.register(sessionId="cccccccc-1", pidDomain="elsewhere")
        self.assertEqual(len(self.build()["live"]), 2)

    def test_it_can_be_resumed_after_a_crash(self):
        _conversation(self.SID)
        self.register()
        self.register(file="2.json", sessionId="bbbbbbbb-1")   # stays alive
        self.build()
        crashed = dict(self.record(), pid="999999")
        with open(os.path.join(self.status, self.SID + ".json"), "w") as fh:
            json.dump(crashed, fh)
        (card,) = self.build()["ended"]
        self.assertIn("--resume " + self.SID, card["resume"])

    def test_live_name_follows_the_registry(self):
        _write(self.status, self.SID, name="old name")
        self.register(name="new name")
        self.assertEqual(self.build()["live"][0]["name"], "new name")
        self.register(name="")
        self.assertEqual(self.build()["live"][0]["name"], "new name")

    def test_approved_prompt_is_saved(self):
        _write(self.status, self.SID, event="PermissionRequest", ts=100)
        before = self.record()
        self.register(status="busy")
        self.build()
        self.assertEqual(self.record(), dict(before, state="running", name="fix the login"))

    def test_question_is_never_overwritten(self):
        # A compaction makes the registry say busy just before its hook has written.
        for event in ("Stop", "Notification"):
            with self.subTest(event=event):
                _write(self.status, self.SID, state="asked", event=event, ts=100)
                self.register(status="busy")
                self.build()
                self.assertEqual(self.record()["state"], "asked")
                self.register(status="idle")
                self.assertEqual(self.build()["live"][0]["state"], "asked")

    def test_unchanged_record_is_not_written(self):
        _write(self.status, self.SID, event="PreToolUse", state="running")
        self.register(status="busy")
        self.build()
        with mock.patch.object(sessions.status_io, "atomic_write") as write:
            self.build()
        write.assert_not_called()

    def test_entry_left_by_a_crash_does_not_hide_the_resumed_one(self):
        stale = {"pid": 999999, "status": "waiting", "name": "stale"}
        for files in (("1.json", "2.json"), ("2.json", "1.json")):
            with self.subTest(files=files):
                _write(self.status, self.SID, event="PreToolUse", state="running",
                       pid=str(os.getpid()))
                self.register(file=files[0], **stale)
                self.register(file=files[1], status="busy")
                for order in (sorted, lambda p: sorted(p, reverse=True)):
                    paths = order([os.path.join(self.registry, f) for f in files])
                    with mock.patch.object(sessions.glob, "glob", lambda _p: paths):
                        entry = sessions.harness_sessions({}, [os.path.join(self.home, ".claude")], {})[self.SID]
                    self.assertEqual(entry["name"], "fix the login")
                self.assertEqual(self.build()["live"][0]["state"], "running")

    def test_sessions_sharing_a_name_each_keep_it(self):
        self.register()
        self.register(file="2.json", sessionId="bbbbbbbb-1")
        self.assertEqual([c["name"] for c in self.build()["live"]],
                         ["fix the login"] * 2)

    def test_unusable_entry_costs_only_its_own_card(self):
        good = "bbbbbbbb-1"
        self.register(file="2.json", sessionId=good)
        for bad in ({"sessionId": "../escape"}, {"sessionId": "x" * 300},
                    {"sessionId": "nul\0"}, {"sessionId": 7}, {"pid": None},
                    {"pid": ["x"]}, {"pid": "abc"}, {"cwd": ""}, {"cwd": 5}):
            with self.subTest(bad=bad):
                self.register(**bad)
                self.assertEqual([c["short"] for c in self.build()["live"]],
                                 [good[:8]])
        self.register(cwd="/nul\0/dir")        # usable, if odd: must not abort
        self.assertEqual(len(self.build()["live"]), 2)

    def test_background_command_is_shown_while_it_runs(self):
        _write(self.status, self.SID, state="idle", commands=["Serve the docs", ""])
        self.register(status="shell")
        (card,) = self.build()["live"]
        self.assertEqual((card["state"], card["commands"]), ("idle", ["Serve the docs", UNDESCRIBED]))
        # It can end without a hook, so it must not outlive the status.
        self.register(status="idle")
        self.assertEqual(self.build()["live"][0]["commands"], [])

    def test_command_started_since_the_turn_ended_is_still_shown(self):
        _write(self.status, self.SID, state="idle")
        self.register(status="shell")
        self.assertEqual(self.build()["live"][0]["commands"], [UNDESCRIBED])

    def test_bad_list_of_commands_costs_only_the_words(self):
        for bad in ("Serve", [3, None], {"a": "b"}):
            with self.subTest(bad=bad):
                _write(self.status, self.SID, state="idle", commands=bad)
                self.register(status="shell")
                self.assertIn(self.build()["live"][0]["commands"],
                              ([UNDESCRIBED], [UNDESCRIBED, UNDESCRIBED]))

    def test_background_command_is_shown_on_a_busy_card_too(self):
        # The registry says `busy` then, or `waiting`, whatever still runs in the background.
        for state, status in (("running", "busy"), ("waiting", "waiting")):
            with self.subTest(state=state):
                _write(self.status, self.SID, state=state, commands=["Serve the docs", ""])
                self.register(status=status)
                (card,) = self.build()["live"]
                self.assertEqual((card["state"], card["commands"]),
                                 (state, ["Serve the docs", UNDESCRIBED]))

    def test_busy_card_shows_only_the_saved_commands(self):
        # A new prompt's hook can land before the registry leaves `shell`.
        _write(self.status, self.SID, state="running")
        self.register(status="shell")
        (card,) = self.build()["live"]
        self.assertEqual((card["state"], card["commands"]), ("running", []))

    def compacting_card(self, state, status, since, now, **record):
        """The card's (state, note) for a record last written 100s before `now`."""
        _write(self.status, self.SID, state=state, ts=now - 100, **record)
        self.register(status=status, statusUpdatedAt=since * 1000)
        (card,) = self.build()["live"]
        return card["state"], card["compacting"]

    def test_compaction_is_noted_and_keeps_the_state(self):
        now = int(time.time())
        for state in ("asked", "idle", "running"):
            with self.subTest(state=state):
                # The registry says busy just before the hook fires.
                self.assertEqual(self.compacting_card(
                    state, "busy", now - 10.02, now, compact_ts=now - 10), (state, True))

    def test_finished_compaction_is_not_mistaken_for_a_turn(self):
        # PostCompact fires about 40ms before the registry leaves busy.
        now = int(time.time())
        self.assertEqual(self.compacting_card(
            "asked", "busy", now - 10, now, compact_ts=now - 10, compacted_ts=now),
            ("asked", False))

    def test_cancelled_compaction_leaves_no_note(self):
        # No hook fires; the registry just goes back to idle.
        now = int(time.time())
        self.assertEqual(self.compacting_card(
            "asked", "idle", now - 5, now, compact_ts=now - 10), ("asked", False))

    def test_turn_after_a_compaction_is_running(self):
        # Its hook hasn't written yet, so the record still has the compaction.
        now = int(time.time())
        for extra in ({}, {"compacted_ts": now - 10}):
            with self.subTest(extra=extra):
                self.assertEqual(self.compacting_card(
                    "asked", "busy", now - 5, now, compact_ts=now - 20, **extra),
                    ("running", False))

    def test_unusable_status_time_still_makes_a_card(self):
        for i, since in enumerate((None, "x", float("nan"), float("inf"), -1e999)):
            with self.subTest(since=since):
                self.register(sessionId="cccccccc-%d" % i, statusUpdatedAt=since)
                self.assertEqual([(c["state"], c["ts"]) for c in self.build()["live"]],
                                 [("idle", 0)] * (i + 1))


class TestSubagents(unittest.TestCase):
    """What a card says about the subagents on its record."""

    SID = "aaaaaaaa-0000-0000-0000-000000000000"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = os.path.join(tmp.name, "data")
        self.status = os.path.join(self.data, "session-status")
        os.makedirs(self.status)
        patcher = mock.patch.dict(os.environ, HOME=tmp.name)
        patcher.start()
        self.addCleanup(patcher.stop)

    def info(self, agent, **kw):
        """Save what Claude Code does next to the conversation."""
        folder = os.path.expanduser("~/.claude/projects/some-project/%s/subagents" % self.SID)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "agent-%s.meta.json" % agent), "w") as fh:
            json.dump(kw, fh)

    def agents(self, subagents, **kw):
        _write(self.status, self.SID, pid=str(os.getpid()), subagents=subagents, **kw)
        rebuild.build(self.data)
        data = _read_data(self.data)
        return (data["live"] + data["ended"])[0]["agents"]

    def test_description_or_else_type(self):
        self.info("a1", description="Fix the  lock\n bug")
        self.info("a2", description=["x"])
        self.assertEqual(
            self.agents({"a1": "general-purpose", "a2": "Explore", "a3": "Plan", "a4": ""}),
            ["Fix the lock bug", "Explore", "Plan", "subagent"])

    def test_finished_one_is_gone_before_its_hook(self):
        self.info("a1", description="Fix the lock", finished=True)
        self.assertEqual(self.agents({"a1": "Explore"}), [])

    def test_one_the_user_stopped_is_gone(self):
        # Watched on 2.1.351: no SubagentStop came, and nothing said it had finished.
        self.info("a1", description="Tour the repo", stoppedByUser=True)
        self.info("a2", description="Fix the lock", stoppedByUser=False)
        self.assertEqual(self.agents({"a1": "general-purpose", "a2": "Explore"}), ["Fix the lock"])

    def test_long_description_is_cut(self):
        self.info("a1", description="x" * 1000)
        self.assertEqual(self.agents({"a1": ""}), ["x" * sessions.MAX_SUBAGENT])

    def test_id_never_leaves_the_folder(self):
        secret = os.path.expanduser("~/.claude/projects/some-project/secret.meta.json")
        self.info("a1")
        with open(secret, "w") as fh:
            json.dump({"description": "secret"}, fh)
        self.assertEqual(self.agents({"x/../../../secret": "Explore"}), ["Explore"])

    def test_ended_session_has_none(self):
        self.assertEqual(self.agents({"a1": "Explore"}, state="ended",
                                     ended_ts=int(time.time())), [])


class TestProcesses(unittest.TestCase):
    """What the process table adds: where a session lives, and whether it is dying."""

    IDEA = "/Applications/IntelliJ IDEA.app/Contents/MacOS/idea"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = tmp.name
        self.status = os.path.join(self.data, "session-status")
        os.makedirs(self.status)

    THEN = "Thu Dec 17 01:02:03 2026"

    def proc(self, parent="1", tty="ttys001", state="S", path="claude"):
        return sessions.Process(parent, tty, state, self.THEN, path)

    def origin(self, *ancestors):
        """Origin of a session under these processes, nearest first."""
        procs = {"10": self.proc("11", path="claude")}
        for i, path in enumerate(ancestors):
            last = i == len(ancestors) - 1
            procs[str(11 + i)] = self.proc("1" if last else str(12 + i), path=path)
        procs["1"] = self.proc("0", path="/sbin/launchd")
        return sessions.origin("10", procs)

    def test_origin_is_the_app_that_started_it(self):
        for ancestors, expected in (
                (["/bin/zsh", self.IDEA], "IntelliJ IDEA"),
                (["-zsh", "/usr/bin/login", "/A/Orca.app/Contents/R/Orca Terminal Host.app/x"],
                 "Orca"),
                (["node", ("/Applications/Obsidian.app/Contents/Frameworks/"
                           "Obsidian Helper (Renderer).app/Contents/MacOS/Obsidian Helper (Renderer)"),
                  "/Applications/Obsidian.app/Contents/MacOS/Obsidian"], "Obsidian"),
                (["/Applications/IntelliJ IDEA.app/Contents/plugins/air-plugin/air-session"],
                 "JetBrains Air"),
                (["/Users/me/Library/Caches/JetBrains/air/bin/air-session"], "JetBrains Air"),
                (["/bin/zsh"], ""),
                ([], "")):
            with self.subTest(ancestors=ancestors):
                self.assertEqual(self.origin(*ancestors), expected)

    SHELL = "/bin/zsh -c source ~/.claude/shell-snapshots/snapshot-zsh-1.sh && eval 'TOKEN=hunter2 make'"

    def commands(self, record, status, args, session_state="S", started=THEN):
        """What sessions.json says of the commands of the session 10, whose children are 21, 22 and so on."""
        table = {"10": self.proc(state=session_state)}
        table.update({pid: self.proc("10" if pid != "30" else "20") for pid in args})
        asked = []

        def arguments(pids):
            asked.extend(pids)
            return {pid: args[pid] for pid in pids}
        s = dict({"pid": "10", "started": started, "state": "idle"}, **record)
        with mock.patch.object(sessions, "arguments", arguments):
            sessions.complete_live(s, {"command": status == "shell", "state": (None, 0)}, table)
        view = sessions.session_view(s)
        self.assertNotIn("hunter2", json.dumps([s, view]))
        return [p["pid"] for p in view["processes"]], view["commands"], asked

    def test_a_sessions_commands_are_found_among_its_children(self):
        # 22 is an MCP server, and 30 is what a command started.
        args = {"21": self.SHELL, "22": "node server.js", "23": self.SHELL, "30": self.SHELL}
        found, words, _ = self.commands({"commands": ["Build", "Serve"]}, "shell", args)
        self.assertEqual((found, words), ([21, 23], ["Build", "Serve"]))

    def test_a_commands_start_is_in_seconds(self):
        self.assertEqual(sessions.start_time(self.THEN), 1797469323)

    def test_just_after_a_turn_the_registry_can_still_say_busy(self):
        found, words, _ = self.commands({"commands": ["Build"], "event": "Stop"}, "busy", {"21": self.SHELL})
        self.assertEqual((found, words), ([21], ["Build"]))

    def test_no_command_is_guessed(self):
        args = {"21": self.SHELL}
        for why, call in (
                ("none has a snapshot", ({}, "shell", {"21": "node server.js"})),
                ("the turn ended without one", ({"event": "Stop"}, "idle", args)),
                ("a turn is under way, with commands of its own",
                 ({"commands": ["Build"], "event": "UserPromptSubmit", "state": "running"}, "busy", args))):
            with self.subTest(why):
                self.assertEqual(self.commands(*call)[0], [])
        with self.subTest("the pid is another process's by now"):
            found, _, asked = self.commands({}, "shell", args, started="Mon Dec 14 01:02:03 2026")
            self.assertEqual((found, asked), ([], []))

    @macos_only
    def test_arguments_of_a_real_process(self):
        child = subprocess.Popen(["/bin/sh", "-c", "sleep 30; : shell-snapshots"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        pid, procs = str(child.pid), sessions.processes()
        me = str(os.getpid())
        self.assertIn("shell-snapshots", sessions.arguments([pid])[pid])
        self.assertIn({"pid": child.pid, "started": sessions.start_time(procs[pid].started)},
                      sessions.command_processes(me, procs[me].started, procs))
        self.assertLess(abs(sessions.start_time(procs[pid].started) - time.time()), 60)

    def test_origin_survives_an_unusable_table(self):
        self.assertEqual(sessions.origin("10", {}), "")
        self.assertEqual(sessions.origin(None, {}), "")
        self.assertEqual(sessions.origin("1", {"1": self.proc("2"), "2": self.proc("1")}), "")

    def test_origin_is_still_known_once_the_session_ended(self):
        me = str(os.getpid())
        path = os.path.join(self.status, "aaaaaaaa-1.json")
        _write(self.status, "aaaaaaaa-1", pid=me)

        def build(procs):
            with mock.patch.object(sessions, "processes", lambda: procs):
                rebuild.build(self.data)
            data = _read_data(self.data)
            return (data["live"] + data["left"] + data["ended"])[0]

        in_idea = {me: self.proc("11"), "11": self.proc("1", path=self.IDEA)}
        self.assertEqual(build(in_idea)["origin"], "IntelliJ IDEA")
        # The app quit, but the session is still running.
        self.assertEqual(build({me: self.proc("1")})["origin"], "IntelliJ IDEA")
        record = sessions.status_io.load(path)
        sessions.status_io.atomic_write(
            path, dict(record, state="ended", ended_ts=int(time.time())))
        card = build({})
        self.assertEqual((card["state"], card["origin"]), ("ended", "IntelliJ IDEA"))

    def test_nothing_is_saved_on_a_record_that_changed_hands_meanwhile(self):
        path = os.path.join(self.status, "aaaaaaaa-1.json")
        for change in ({"state": "ended"}, {"pid": "77"}):
            with self.subTest(change=change):
                _write(self.status, "aaaaaaaa-1", **dict({"pid": "10"}, **change))
                before = sessions.status_io.load(path)
                sessions.save_live(path, {"pid": "10"}, {"origin": "iTerm", "name": "n"})
                self.assertEqual(sessions.status_io.load(path), before)

    def test_state_a_hook_wrote_meanwhile_is_kept(self):
        path = os.path.join(self.status, "aaaaaaaa-1.json")
        read = {"pid": "10", "state": "running", "event": "PreToolUse", "ts": 100}
        for change in ({"state": "idle", "event": "Stop"}, {"ts": 101}):
            with self.subTest(change=change):
                _write(self.status, "aaaaaaaa-1", **dict(read, **change))
                before = sessions.status_io.load(path)
                sessions.save_live(path, read, {"state": "waiting", "origin": "iTerm"})
                self.assertEqual(sessions.status_io.load(path), dict(before, origin="iTerm"))

    def test_saving_waits_for_the_lock(self):
        path = os.path.join(self.status, "aaaaaaaa-1.json")
        _write(self.status, "aaaaaaaa-1", pid="10")
        with sessions.status_io.record_lock(path):
            t = threading.Thread(target=sessions.save_live,
                                 args=(path, {"pid": "10"}, {"origin": "iTerm"}))
            t.start()
            time.sleep(0.2)
            record = sessions.status_io.load(path)
            self.assertNotIn("origin", record)
            sessions.status_io.atomic_write(path, dict(record, branch="kept"))
        t.join()
        record = sessions.status_io.load(path)
        self.assertEqual((record["origin"], record["branch"]), ("iTerm", "kept"))

    def test_macos_table_is_read_field_by_field(self):
        out = ("  412     1 ??       Ss   Thu Dec 17 01:02:03 2026     "
               "/Applications/IntelliJ IDEA.app/Contents/MacOS/idea\n"
               " 5170   412 ttys003  ?Es  Thu Dec 17 09:10:11 2026     (zsh)\n"
               " 5171  5170 ??       S+   Thu Dec 17 09:10:12 2026     claude\n"
               "  not a row\n")
        with mock.patch.object(sessions.status_io, "output", return_value=out):
            procs = sessions.processes()
        self.assertEqual(procs, {
            "412": sessions.Process("1", "??", "Ss", "Thu Dec 17 01:02:03 2026", self.IDEA),
            "5170": sessions.Process("412", "ttys003", "?Es", "Thu Dec 17 09:10:11 2026", "(zsh)"),
            "5171": sessions.Process("5170", "??", "S+", "Thu Dec 17 09:10:12 2026", "claude")})
        self.assertTrue(sessions.is_left_running("5171", "interactive", procs))

    @macos_only
    def test_names_and_start_times_whatever_the_language(self):
        # Both come from `ps`, which writes neither the same way in every language.
        me = str(os.getpid())
        with tempfile.TemporaryDirectory() as folder:
            app = os.path.join(folder, "C\u00f3digo.app", "run")
            os.makedirs(os.path.dirname(app))
            os.symlink("/bin/sleep", app)
            p = subprocess.Popen([app, "60"])
            self.addCleanup(p.wait)
            self.addCleanup(p.kill)
            for env in ({"LC_ALL": "C"}, {"LC_ALL": "pt_PT.UTF-8"}):
                with self.subTest(env), mock.patch.dict(os.environ, env):
                    procs = sessions.processes()
                    self.assertEqual(sessions.origin("0", {
                        "0": self.proc(str(p.pid)), str(p.pid): procs[str(p.pid)]}), "C\u00f3digo")
                    printed = subprocess.run(
                        ["ps", "-o", "lstart=", "-p", me], capture_output=True, text=True,
                        env=dict(os.environ, **sessions.PS_ENV)).stdout
                    self.assertEqual(procs[me].started, " ".join(printed.split()))

    def test_real_table_lists_this_process(self):
        me = sessions.processes()[str(os.getpid())]
        self.assertEqual(me.parent, str(os.getppid()))
        self.assertIn("python", me.path.lower())

    def test_no_process_table_still_builds(self):
        _write(self.status, "aaaaaaaa-1", pid=str(os.getpid()))
        with mock.patch.object(sessions.status_io.subprocess, "Popen", side_effect=PermissionError):
            rebuild.build(self.data)
        self.assertEqual(_read_data(self.data)["live"][0]["origin"], "")

    def test_process_stuck_exiting_is_ended(self):
        # It still answers os.kill, for as long as its terminal is held open.
        me = str(os.getpid())
        _write(self.status, "aaaaaaaa-1", pid=me)
        for state, live in (("S+", 1), ("?E", 0)):
            with self.subTest(state=state), mock.patch.object(
                    sessions, "processes", lambda: {me: self.proc(state=state)}):
                rebuild.build(self.data)
                self.assertEqual(len(_read_data(self.data)["live"]), live)


    def test_left_running_needs_a_lost_terminal_and_a_dead_parent(self):
        shell, dying = self.proc(path="/bin/zsh"), self.proc(tty="??", state="?Es", path="(zsh)")
        for why, session, parent, kind, expected in (
                ("open tab", self.proc("20"), shell, "interactive", False),
                ("closed tab, shell stuck", self.proc("20", "??"), dying, "interactive", True),
                ("closed tab, shell gone", self.proc("1", "??"), None, "interactive", True),
                ("run by an app", self.proc("20", "??"), shell, "interactive", False),
                ("background agent", self.proc("1", "??"), None, "bg", False)):
            with self.subTest(why):
                procs = {"10": session, "1": self.proc("0")}
                if parent:
                    procs["20"] = parent
                self.assertEqual(sessions.is_left_running("10", kind, procs), expected)
        self.assertFalse(sessions.is_left_running("10", "interactive", {}))

    def orphan(self):
        """A real process with no terminal whose parent is gone."""
        pid = int(subprocess.run(
            ["sh", "-c", "sleep 300 >/dev/null 2>&1 & echo $!"], capture_output=True,
            text=True, start_new_session=True).stdout)

        def stop():
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass    # the test stopped it
        self.addCleanup(stop)
        return str(pid)

    def update_with_one_left_running(self, data_dir=None):
        """Build with two live sessions, the first one left running.

        Both pids are real, so they answer os.kill; only the table says how they live.
        """
        left, live = str(os.getpid()), str(os.getppid())
        procs = {left: self.proc("1", "??"), live: self.proc("1", "ttys001")}
        with mock.patch.object(sessions, "processes", lambda: procs):
            rebuild.build(data_dir or self.data)
        return left

    def test_left_running_session_is_listed_apart_and_can_be_stopped(self):
        _write(self.status, "aaaaaaaa-1", pid=str(os.getpid()), started=self.THEN)
        _write(self.status, "bbbbbbbb-1", pid=str(os.getppid()))
        left = self.update_with_one_left_running()
        data = _read_data(self.data)
        self.assertEqual([c["short"] for c in data["left"]], ["aaaaaaaa"])
        self.assertEqual([c["short"] for c in data["live"]], ["bbbbbbbb"])
        self.assertIn("kill -9 %s;" % left, data["left"][0]["stop"])
        self.assertEqual((data["live"][0]["stop"], data["live"][0]["resume"]), ("", ""))

    def test_no_stop_for_a_process_that_may_not_be_the_session(self):
        # After a crash the pid can go to any program, and this command kills it.
        _write(self.status, "aaaaaaaa-1", pid=str(os.getpid()))
        _write(self.status, "bbbbbbbb-1", pid=str(os.getppid()))
        self.update_with_one_left_running()
        data = _read_data(self.data)
        self.assertEqual(data["left"], [])
        self.assertEqual([c["stop"] for c in data["live"]], ["", ""])

    def started(self, pid):
        return sessions.processes()[pid].started

    @contextlib.contextmanager
    def home(self):
        """A home of its own, with the data in its real place, as a copied command finds it."""
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, HOME=home):
            yield sessions.status_io.resolve_data_dir()

    def run_command(self, command, shell="zsh"):
        """Run a copied command as in a new terminal, with a `claude` that only says so."""
        with tempfile.TemporaryDirectory() as bin_dir:
            fake = os.path.join(bin_dir, "claude")
            with open(fake, "w") as f:
                f.write('#!/bin/sh\necho "$PWD: $@"\n')
            os.chmod(fake, 0o755)
            env = dict(os.environ, PATH=bin_dir + os.pathsep + os.environ["PATH"])
            return subprocess.run([shell, "-c", command], env=env, check=True,
                                  capture_output=True, text=True)

    @macos_only
    def test_stop_command_moves_the_card_by_itself(self):
        # With another session alive, and with none left to show that pids can be believed.
        for others in (1, 0):
            for shell in ("sh", "bash", "zsh"):
                with self.subTest(others=others, shell=shell), self.home() as data_dir:
                    status, pid = os.path.join(data_dir, "session-status"), self.orphan()
                    _write(status, "aaaaaaaa-1", pid=pid, started=self.started(pid))
                    if others:
                        _write(status, "bbbbbbbb-1", pid=str(os.getpid()))
                    rebuild.build(data_dir)
                    out = self.run_command(_read_data(data_dir)["left"][0]["stop"], shell)
                    data = _read_data(data_dir)
                    self.assertEqual((out.stdout, out.stderr), ("", ""))
                    self.assertEqual((data["left"], len(data["live"]),
                                      [c["short"] for c in data["ended"]]),
                                     ([], others, ["aaaaaaaa"]))

    @macos_only
    def test_left_running_session_is_stopped_before_it_is_resumed(self):
        with self.home() as data_dir, tempfile.TemporaryDirectory(prefix="it's ") as cwd:
            status, pid = os.path.join(data_dir, "session-status"), self.orphan()
            cwd = os.path.realpath(cwd)
            _write(status, "aaaaaaaa-1", pid=pid, cwd=cwd, started=self.started(pid))
            rebuild.build(data_dir)
            resume = _read_data(data_dir)["left"][0]["resume"]
            self.assertEqual(self.run_command(resume).stdout, cwd + ": --resume aaaaaaaa-1\n")
            self.assertIs(sessions.pid_alive(pid), False)
            # Pasted again once the pid is gone, it still resumes.
            self.assertEqual(self.run_command(resume).stdout, cwd + ": --resume aaaaaaaa-1\n")

    def test_left_running_without_a_conversation_can_only_be_stopped(self):
        with self.home() as data_dir:
            _write(os.path.join(data_dir, "session-status"), "aaaaaaaa-1",
                   pid=str(os.getpid()), conversation=False, started=self.THEN)
            self.update_with_one_left_running(data_dir)
            left = _read_data(data_dir)["left"][0]
        self.assertEqual((bool(left["stop"]), left["resume"]), (True, ""))

    @macos_only
    def test_old_stop_command_leaves_a_reused_pid_alone(self):
        pid = self.orphan()
        command = sessions.stop_command(pid, self.THEN)     # not when this one started
        for shell in ("sh", "bash", "zsh"):
            subprocess.run([shell, "-c", command])
        self.assertIs(sessions.pid_alive(pid), True)


class TestEndedWithoutConversation(unittest.TestCase):
    def test_no_card_until_there_is_something_to_resume(self):
        with tempfile.TemporaryDirectory() as data:
            status = os.path.join(data, "session-status")
            os.makedirs(status)
            sid = "eeeeeeee-1"
            _write(status, sid, conversation=False, state="ended", ended_ts=int(time.time()))
            rebuild.build(data)
            self.assertEqual(_read_data(data)["ended"], [])
            _conversation(sid)          # it can be written after the session exits
            rebuild.build(data)
            self.assertEqual(len(_read_data(data)["ended"]), 1)


class TestDeletingAnOldRecord(unittest.TestCase):
    """A session can be resumed just as its old ended record is being deleted."""

    SID = "ffffffff-1"

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now = int(time.time())
        self.data = tmp.name
        status = sessions.status_io.status_dir(self.data)
        os.makedirs(status)
        self.path = os.path.join(status, self.SID + ".json")
        _write(status, self.SID, state="ended", ended_ts=self.now - 25 * 3600)
        self.pins = sessions.status_io.read_pins(self.data)

    def test_record_resumed_since_it_was_read_is_kept(self):
        read = dict(sessions.status_io.load(self.path), conversation="")
        resumed = {"sid": self.SID, "state": "idle", "pid": "77", "ts": self.now}
        sessions.status_io.atomic_write(self.path, resumed)
        self.assertFalse(sessions.keep_ended(self.path, read, self.now, 24, self.data, self.pins))
        self.assertEqual(sessions.status_io.load(self.path), resumed)

    def test_record_pinned_since_it_was_read_is_kept(self):
        read = dict(sessions.status_io.load(self.path), conversation="it")
        sessions.status_io.write_pins(self.data, {"pinned": {self.SID: self.now}, "unpinned": {}})
        sessions.keep_ended(self.path, read, self.now, 24, self.data, self.pins)
        self.assertTrue(os.path.exists(self.path))

    def test_nothing_is_deleted_while_the_pins_cannot_be_read(self):
        read = dict(sessions.status_io.load(self.path), conversation="it")
        self.assertTrue(sessions.keep_ended(self.path, read, self.now, 24, self.data, None))
        sessions.status_io.atomic_write_text(sessions.status_io.pins_path(self.data), "[")
        sessions.keep_ended(self.path, read, self.now, 24, self.data, self.pins)
        self.assertTrue(os.path.exists(self.path))

    def test_it_waits_for_the_lock(self):
        read = dict(sessions.status_io.load(self.path), conversation="")
        deleting = threading.Thread(
            target=sessions.keep_ended, args=(self.path, read, self.now, 24, self.data, self.pins))
        with sessions.status_io.record_lock(self.path):
            deleting.start()
            deleting.join(0.3)
            self.assertTrue(os.path.exists(self.path))
        deleting.join()
        self.assertFalse(os.path.exists(self.path))


class TestEpermIsNotLiveness(unittest.TestCase):
    """os.kill EPERM must read as unknown, not alive.

    Under this plugin's sandbox os.kill(pid, 0) raises PermissionError for every
    process the caller does not own — pid 1 (launchd) included. Mapping that to
    True made any extant pid read alive, so when a session exited and the OS
    reused its pid, the record stayed non-ended indefinitely: a card claiming a
    session was waiting 164h after the user closed it.
    """

    def test_foreign_pid_is_unknown_not_alive(self):
        # pid 1 is launchd: it exists, and we do not own it.
        self.assertIsNot(sessions.pid_alive(1), True,
                         "a process we don't own must not read as alive")
        # A pid no process holds is still definitively dead.
        self.assertIs(sessions.pid_alive(99998), False)
        # Our own process is genuinely alive.
        self.assertIs(sessions.pid_alive(os.getpid()), True)


class TestDeadPidStillEndsRecord(unittest.TestCase):
    """A pid that no process holds (ESRCH) still ends the record.

    Replaces TestPidlessOrphansAreStillReaped, which asserted that pid-less
    ancient records were reaped by the staleness cutoff. That cutoff is gone
    (see test_ancient_ts_is_never_evicted_on_age_alone). What remains is the
    unambiguous case: ESRCH means no process holds the pid, so the session is
    definitively gone and crash-detection marks it ended — the one pid-based
    conclusion that is still sound.
    """

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data = self.tmp_dir.name
        self.status = os.path.join(self.data, "session-status")
        os.makedirs(self.status)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_esrch_pid_is_marked_ended(self):
        # Own pid is the witness that makes pid checks meaningful; 999991 is
        # chosen to read ESRCH.
        _write(self.status, "wwwwwwww-0000-0000-0000-000000000000",
               repo="witnessrepo", pid=str(os.getpid()))
        _write(self.status, "aaaaaaaa-0000-0000-0000-000000000000",
               repo="deadpidrepo", pid="999991")
        live, ended = sessions.load_sessions(self.data, 24)
        self.assertIn("witnessrepo", [s.get("repo") for s in live])
        self.assertIn("deadpidrepo", [s.get("repo") for s in ended],
                      "a pid no process holds must end the record")



class TestMalformedTsDoesNotAbortBuild(unittest.TestCase):
    """Values float() accepts but int() cannot convert must not blank the page.

    int(float("inf")) raises OverflowError, which is not a ValueError subclass,
    so a guard catching only ValueError reproduced the very blank dashboard the
    read-side coercion exists to prevent.
    """

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data = self.tmp_dir.name
        self.status = os.path.join(self.data, "session-status")
        os.makedirs(self.status)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_overflowing_ts_still_renders_other_cards(self):
        for bad in ("inf", "-inf", "1e400", "nan", "not-a-number"):
            with self.subTest(value=bad):
                _write(self.status, "aaaaaaaa-0000-0000-0000-000000000000",
                       repo="healthyrepo", pid=str(os.getpid()))
                _write(self.status, "bbbbbbbb-0000-0000-0000-000000000000",
                       repo="malformedrepo", pid=str(os.getpid()), ts=bad)
                r = subprocess.run(["python3", BUILD, "--data-dir", self.data],
                                   capture_output=True, text=True)
                self.assertEqual(r.returncode, 0,
                                 f"ts={bad!r} aborted the build: {r.stderr}")
                self.assertIn("healthyrepo", _repos(self.data),
                              f"ts={bad!r} took the whole page down")

    def test_overflowing_ended_ts_still_renders(self):
        _write(self.status, "cccccccc-0000-0000-0000-000000000000",
               repo="endedrepo", state="ended", ended_ts="inf")
        r = subprocess.run(["python3", BUILD, "--data-dir", self.data],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(_repos(self.data))


class TestNonNumericTsDoesNotAbortBuild(unittest.TestCase):
    """A string `ts` must not take the whole rebuild down.

    The builder's `now - ts` once raised TypeError on one, aborting every card. A
    record edited by hand must still render.
    """

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data = self.tmp_dir.name
        self.status = os.path.join(self.data, "session-status")
        os.makedirs(self.status)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_string_ts_record_renders(self):
        _write(self.status, "dddddddd-0000-0000-0000-000000000000",
               repo="stringts", ts=str(int(time.time())), pid=str(os.getpid()))
        r = subprocess.run(["python3", BUILD, "--data-dir", self.data],
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0,
                         "a string ts aborted the build: " + r.stderr)
        self.assertTrue(_repos(self.data))


class TestCrashAfterLongIdleIsResumable(unittest.TestCase):
    """The 24h retention runs from when the death was noticed, not from the last
    hook. An idle session fires no hooks, so its `ts` can be days old; measuring
    from it deleted the record in the same build that detected the crash."""

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data = self.tmp_dir.name
        self.status = os.path.join(self.data, "session-status")
        os.makedirs(self.status)

    def tearDown(self):
        self.tmp_dir.cleanup()

    def test_crashed_session_is_kept_and_stamped_at_detection(self):
        sid = "aaaaaaaa-0000-0000-0000-000000000000"
        _write(self.status, "wwwwwwww-0000-0000-0000-000000000000",
               pid=str(os.getpid()))
        _write(self.status, sid, pid="999991", ts=int(time.time()) - 72 * 3600)
        before = int(time.time())
        _live, ended = sessions.load_sessions(self.data, 24)
        self.assertEqual([s["sid"] for s in ended], [sid])
        with open(os.path.join(self.status, sid + ".json")) as fh:
            rec = json.load(fh)
        self.assertEqual(rec["state"], "ended")
        self.assertGreaterEqual(rec["ended_ts"], before)

        # The stamp is persisted, so later builds must not restart the window.
        _live, again = sessions.load_sessions(self.data, 24)
        self.assertEqual(again[0]["ended_ts"], rec["ended_ts"])


class TestOneBadFileDoesNotAbortBuild(unittest.TestCase):
    """Whatever one JSON file holds, every other card must still render."""

    GOOD = "aaaaaaaa-0000-0000-0000-000000000000"
    BAD = "bbbbbbbb-0000-0000-0000-000000000000"
    VALUES = ("null", "7", "[1]", '{"a": 1}', "true", "NaN", "Infinity",
              "1" + "0" * 400, '"99999999999999999999"', '"\\ud800"')

    def setUp(self):
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.data = os.path.join(self.tmp_dir.name, "data")
        self.status = os.path.join(self.data, "session-status")
        self.home = os.path.join(self.tmp_dir.name, "home")
        self.registry = os.path.join(self.home, ".claude", "sessions")
        os.makedirs(self.status)
        os.makedirs(self.registry)
        _write(self.status, self.GOOD, repo="healthyrepo", pid=str(os.getpid()))

    def tearDown(self):
        self.tmp_dir.cleanup()

    def _assert_builds(self, why, expect="healthyrepo"):
        page = os.path.join(self.data, "sessions.js")
        if os.path.exists(page):
            os.unlink(page)
        # In-process: a subprocess per case would take most of a minute.
        with mock.patch.dict(os.environ, HOME=self.home), \
                mock.patch.object(sys, "argv", ["b", "--data-dir", self.data]):
            rebuild.main()
        with open(page) as fh:
            self.assertTrue(expect in fh.read(), f"{why}: no {expect!r} in the data")

    def test_record_that_is_not_an_object(self):
        for text in ("[1]", "7", '"x"', "true", "", "{"):
            with self.subTest(text=text):
                with open(os.path.join(self.status, self.BAD + ".json"), "w") as fh:
                    fh.write(text)
                self._assert_builds(f"record {text!r}")

    def test_files_nested_too_deep_to_read(self):
        deep = '{"ai-title": ' + "[" * 100_000
        for folder in (self.status, self.registry):
            with self.subTest(folder):
                path = os.path.join(folder, self.BAD + ".json")
                with open(path, "w") as fh:
                    fh.write(deep)
                self._assert_builds("nested")
                os.unlink(path)
        _conversation(self.BAD)
        path = sessions.status_io.conversations([os.path.expanduser("~/.claude")])[self.BAD]
        with open(path, "w") as fh:
            fh.write(deep)
        self.assertEqual(sessions.status_io.saved_title(path), "")

    def test_leftovers_of_a_killed_writer_are_deleted(self):
        old, new = (os.path.join(self.status, n + ".tmp") for n in ("old", "new"))
        for path in (old, new):
            open(path, "w").close()
        os.utime(old, (time.time() - 7200,) * 2)
        self._assert_builds("leftovers")
        self.assertEqual((os.path.exists(old), os.path.exists(new)), (False, True))

    def test_record_with_any_field_malformed(self):
        fields = ("sid", "short", "repo", "branch", "state", "event", "pid",
                  "cwd", "prompt", "name", "ts", "ended_ts", "subagents",
                  "worktree", "ask", "step", "turn_ts", "finished_ts")
        for state in ("idle", "running", "ended"):
            for field in fields:
                for value in self.VALUES:
                    with self.subTest(state=state, field=field, value=value[:24]):
                        rec = {"sid": self.BAD, "short": "bbbbbbbb", "repo": "r",
                               "name": "r-ab", "state": state, "cwd": "/tmp",
                               "pid": str(os.getpid()), "ts": int(time.time())}
                        rec.pop(field, None)
                        with open(os.path.join(self.status, self.BAD + ".json"),
                                  "w") as fh:
                            fh.write(json.dumps(rec)[:-1]
                                     + f', "{field}": {value}}}')
                        self._assert_builds(f"{state} {field}={value[:24]}")

    def test_registry_file_malformed(self):
        cases = [(t, "healthyrepo") for t in ("[1]", "7", "{")]
        for field in ("sessionId", "cwd", "kind", "status", "statusUpdatedAt"):
            for value in self.VALUES:
                rec = {"sessionId": self.GOOD, "cwd": "/tmp/healthyrepo",
                       "kind": "interactive", "status": "busy",
                       "statusUpdatedAt": 1}
                rec.pop(field, None)
                # A cwd that is text is used, so only the card itself is certain;
                # anything else must leave the hook's own repo in place.
                is_text_cwd = field == "cwd" and value.startswith('"')
                cases.append((json.dumps(rec)[:-1] + f', "{field}": {value}}}',
                              '"aaaaaaaa"' if is_text_cwd else "healthyrepo"))
        for text, expect in cases:
            with self.subTest(text=text[:120]):
                with open(os.path.join(self.registry, "1.json"), "w") as fh:
                    fh.write(text)
                self._assert_builds(f"registry {text[:120]}", expect)


if __name__ == "__main__":
    unittest.main()
