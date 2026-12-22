"""The hook, from a JSON payload on stdin to the record and dashboard on disk."""
import json
import os
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from plugin_paths import PLUGIN, SCRIPTS
import hook
import rebuild
import sessions
import status_io

SID = "cccccccc-0000-0000-0000-000000000000"
ALIVE = str(os.getpid())
DEAD = "999991"


def _hook_commands(root):
    with open(os.path.join(root, "hooks", "hooks.json")) as fh:
        events = json.load(fh)["hooks"]
    return {event: entry["hooks"][0]["command"]
            for event, (entry,) in events.items()}


class HookCase(unittest.TestCase):
    """Scratch HOME, since the data lives there."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = os.path.realpath(tmp.name)
        self.project = os.path.join(self.home, "project")
        os.makedirs(os.path.join(self.home, ".claude"))
        os.makedirs(self.project)
        self.data = os.path.join(self.home, ".claude", "ambertile-data")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("CLAUDE")}
        self.env.update(HOME=self.home,
                        CLAUDE_PLUGIN_DATA=os.path.join(self.home, "unused"))
        patcher = mock.patch.dict(os.environ, self.env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def path(self, sid=SID):
        return os.path.join(self.data, "session-status", sid + ".json")

    def record(self, sid=SID):
        return status_io.load(self.path(sid))

    def payload(self, event, sid=SID, cwd=None, **extra):
        return dict(session_id=sid, hook_event_name=event,
                    cwd=cwd or self.project, **extra)

    def fire(self, event, pid=ALIVE, **kw):
        hook.handle(self.payload(event, **kw), pid)
        return self.record()

    def start_process(self, event, sid=SID, root=PLUGIN, **kw):
        """Run the command hooks.json registers, the way Claude Code does."""
        p = subprocess.Popen(
            ["sh", "-c", _hook_commands(root)[event]], stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            env=dict(self.env, CLAUDE_PID=ALIVE, CLAUDE_PLUGIN_ROOT=root))
        p.stdin.write(json.dumps(self.payload(event, sid=sid, **kw)))
        p.stdin.close()
        self.addCleanup(p.stderr.close)
        self.addCleanup(p.stdout.close)
        return p


class TestShownPrompt(unittest.TestCase):
    PASTE = '\n\n<pasted_content id="aa90">\nsecret\n</pasted_content id="aa90">\n'

    def test_shown_on_one_line(self):
        self.assertEqual(hook.shown_prompt("fix the login\n\n  page on mobile "),
                         "fix the login page on mobile")

    def test_length_limits(self):
        self.assertEqual(hook.shown_prompt("x" * 25), "")
        self.assertEqual(hook.shown_prompt("x" * 26), "x" * 26)
        self.assertEqual(hook.shown_prompt("x" * 200), "x" * 200)
        self.assertEqual(hook.shown_prompt("x" * 201), "x" * 199 + "…")

    def test_long_pastes_and_image_markers_are_dropped(self):
        self.assertEqual(hook.shown_prompt(
            "[Image #1] why does this" + self.PASTE + "fail on my laptop?" + self.PASTE),
            "why does this fail on my laptop?")
        self.assertEqual(hook.shown_prompt(self.PASTE), "")
        self.assertEqual(hook.shown_prompt("look at this" + self.PASTE), "")

    def test_paste_is_dropped_whole_whatever_it_holds(self):
        for inner in ("</pasted_content>", '</pasted_content id="bb11">',
                      '<pasted_content id="bb11">'):
            with self.subTest(inner=inner):
                self.assertEqual(hook.shown_prompt(
                    "what does this log say about it?"
                    + self.PASTE.replace("secret", inner + " secret")),
                    "what does this log say about it?")
        self.assertEqual(hook.shown_prompt(
            'what does this log say about it? <pasted_content id="a">secret'),
            "what does this log say about it?")

    def test_messages_the_user_did_not_write_are_skipped(self):
        for text in ("<task-notification>\n<task-id>b1</task-id> finished",
                     '<cross-session-message from="uds:/x">what are you doing?'):
            with self.subTest(text=text):
                self.assertEqual(hook.shown_prompt(text), "")


class TestStates(HookCase):
    def test_each_event_sets_its_state(self):
        steps = (
            ("SessionStart", None, "idle"),
            ("UserPromptSubmit", None, "running"),
            ("Notification", "permission_prompt", "waiting"),
            ("Notification", "agent_completed", "waiting"),   # informational: kept
            ("PreToolUse", None, "running"),
            ("PermissionRequest", None, "waiting"),
            ("PostToolBatch", None, "running"),
            ("Notification", "agent_completed", "running"),
            ("Notification", "", "running"),
            ("Stop", None, "idle"),
            ("Notification", "elicitation_dialog", "waiting"),
            ("Notification", "idle_prompt", "idle"),
            ("UserPromptSubmit", None, "running"),
            ("Interrupt", None, "idle"),
            ("UserPromptSubmit", None, "running"),
            ("StopFailure", None, "idle"),
            ("SessionEnd", None, "ended"),
        )
        for event, kind, expected in steps:
            extra = {} if kind is None else {"notification_type": kind}
            with self.subTest(event=event, kind=kind):
                self.assertEqual(self.fire(event, **extra)["state"], expected)

    def test_heartbeat_is_written_at_most_once_a_minute(self):
        self.fire("UserPromptSubmit")
        path = self.path()
        before = self.fire("PreToolUse", tool_name="Grep")
        for event in ("PreToolUse", "PostToolBatch"):
            with self.subTest(event=event):
                old = dict(before, ts=before["ts"] - 30)
                status_io.atomic_write(path, old)
                self.assertEqual(self.fire(event, tool_name="Grep"), old)
                status_io.atomic_write(path, dict(before, ts=before["ts"] - 61))
                self.assertGreaterEqual(self.fire(event, tool_name="Grep")["ts"], before["ts"])

    def test_new_step_is_written_at_once(self):
        self.fire("UserPromptSubmit")
        self.assertEqual(self.fire("PreToolUse", tool_name="Grep")["step"], "Searching the code")
        self.assertEqual(self.fire("PreToolUse", tool_name="Glob")["step"], "Looking for files")

    def test_name_the_builder_saved_carries_over(self):
        self.fire("SessionStart")
        status_io.atomic_write(self.path(), dict(self.record(), name="O'Brien $(x)"))
        self.assertEqual(self.fire("UserPromptSubmit")["name"], "O'Brien $(x)")

    def test_origin_and_start_time_carry_over_only_within_one_process(self):
        record = self.fire("UserPromptSubmit")
        status_io.atomic_write(self.path(), dict(record, origin="iTerm", started="then"))
        with mock.patch.object(rebuild, "shared"):      # it looks up the real one
            stopped = self.fire("Stop")
            self.assertEqual((stopped["origin"], stopped["started"]), ("iTerm", "then"))
            self.assertEqual(self.fire("SessionEnd")["origin"], "iTerm")
            resumed = self.fire("SessionStart", pid=DEAD)
            self.assertEqual((resumed["origin"], resumed["started"]), ("", ""))

    def test_prompt_stays_until_a_longer_one_replaces_it(self):
        first, second = "fix the login page on mobile", "now add a test that covers it"
        ask = lambda text: self.fire("UserPromptSubmit", prompt=text)["prompt"]
        self.assertEqual(self.fire("SessionStart")["prompt"], "")
        self.assertEqual(ask(first), first)
        self.assertEqual(ask("yes"), first)
        self.assertEqual(ask(None), first)
        self.assertEqual(self.fire("Stop")["prompt"], first)
        self.assertEqual(ask(second), second)
        self.assertEqual(self.fire("SessionEnd")["prompt"], second)
        self.assertEqual(self.fire("SessionStart")["prompt"], second)   # resumed

    def test_malformed_prior_record_is_replaced(self):
        self.fire("SessionStart")
        for text in ("[1]", "{", '{"ts": "inf", "pid": [1], "state": {}, "name": 7}'):
            with self.subTest(text=text):
                with open(self.path(), "w") as fh:
                    fh.write(text)
                self.assertEqual(self.fire("UserPromptSubmit")["state"], "running")


class TestRegistryStatus(HookCase):
    """Within a turn the registry decides; at its ends, the event does.

    The hook only knows the event. The rebuild it starts corrects the record.
    """

    def status(self, status, sid=SID, **kw):
        path = os.path.join(self.home, ".claude", "sessions", ALIVE + ".json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as fh:
            json.dump({"sessionId": sid, "status": status,
                       "statusUpdatedAt": time.time() * 1000, **kw}, fh)

    def test_name_is_recorded_and_outlives_the_registry_entry(self):
        # The entry is gone by the time SessionEnd fires, and the ended card
        # still has to say which session it was.
        self.status("busy", name="fix the login")
        self.assertEqual(self.fire("UserPromptSubmit")["name"], "fix the login")
        os.unlink(os.path.join(self.home, ".claude", "sessions", ALIVE + ".json"))
        self.assertEqual(self.fire("SessionEnd")["name"], "fix the login")

    def test_saved_title_is_recorded_instead_of_a_default_name(self):
        folder = os.path.join(self.home, ".claude", "projects", "p")
        os.makedirs(folder)
        with open(os.path.join(folder, SID + ".jsonl"), "w") as fh:
            fh.write(json.dumps({"type": "ai-title", "aiTitle": "fix the login"}) + "\n")
        self.status("busy", name="project-01", nameSource="derived")
        self.assertEqual(self.fire("UserPromptSubmit")["name"], "fix the login")

    def test_malformed_name_is_ignored(self):
        self.status("busy", name=["x"])
        self.assertEqual(self.fire("UserPromptSubmit")["name"], "")

    def test_hook_leaves_the_registry_to_the_engine(self):
        self.status("waiting", name="fix the login")
        with mock.patch.object(rebuild, "shared"):
            rec = self.fire("PreToolUse")
            self.assertEqual((rec["state"], rec["name"]), ("running", ""))
        sessions.update(self.data)
        rec = self.record()
        self.assertEqual((rec["state"], rec["name"]), ("waiting", "fix the login"))

    def test_engine_knows_which_events_are_within_a_turn(self):
        self.assertEqual(set(sessions.WITHIN_TURN), {"Notification", *hook.MID_TURN_STATE})

    def test_tool_and_permission_hooks_agree_in_either_order(self):
        # They fire ~10ms apart, so their hooks finish in any order.
        for order in (("PreToolUse", "PermissionRequest"),
                      ("PermissionRequest", "PreToolUse")):
            with self.subTest(order=order):
                self.status("busy")
                self.fire("UserPromptSubmit")
                self.status("waiting")
                for event in order:
                    rec = self.fire(event)
                self.assertEqual(rec["state"], "waiting")

    def test_late_tool_hook_does_not_undo_an_interrupt(self):
        self.fire("UserPromptSubmit")
        self.status("idle")
        self.fire("Interrupt")
        self.assertEqual(self.fire("PreToolUse")["state"], "idle")

    def test_finished_batch_after_a_prompt_is_never_skipped(self):
        # Skipping it as a heartbeat would leave the page on Waiting.
        for order in (("PreToolUse", "PermissionRequest"),
                      ("PermissionRequest", "PreToolUse")):
            with self.subTest(order=order):
                self.status("waiting")
                for event in order:
                    self.fire(event)
                self.status("busy")
                rec = self.fire("PostToolBatch")
                self.assertEqual((rec["state"], rec["event"]), ("running", "PostToolBatch"))

    def test_turn_events_win_over_a_status_that_lags(self):
        for event, status, expected in (("Stop", "busy", "idle"),
                                        ("StopFailure", "busy", "idle"),
                                        ("Interrupt", "busy", "idle"),
                                        ("UserPromptSubmit", "idle", "running")):
            with self.subTest(event=event):
                self.status(status)
                self.assertEqual(self.fire(event)["state"], expected)

    def test_event_decides_when_the_registry_cannot_say(self):
        self.status("some-new-status")
        self.assertEqual(self.fire("PermissionRequest")["state"], "waiting")
        self.status("idle", sid="another-session")
        self.assertEqual(self.fire("PostToolBatch")["state"], "running")


class TestBackgroundWork(HookCase):
    """Stop lists what still runs after Claude's reply."""

    def stop(self, tasks):
        self.fire("UserPromptSubmit")
        return self.fire("Stop", background_tasks=tasks)["state"]

    def test_subagent_keeps_the_session_running(self):
        self.assertEqual(self.stop([{"type": "shell"}, {"type": "subagent"}]), "running")

    def test_command_leaves_it_idle(self):
        # It may be a dev server: the session is free to take new work.
        self.assertEqual(self.stop([{"type": "shell"}]), "idle")

    def test_malformed_list_is_ignored(self):
        for tasks in (None, [], "subagent", 7, {"type": "subagent"}, ["subagent"],
                      [None, {"type": ["subagent"]}]):
            with self.subTest(tasks=tasks):
                self.assertEqual(self.stop(tasks), "idle")

    def test_interrupt_is_idle_whatever_still_runs(self):
        self.fire("UserPromptSubmit")
        self.assertEqual(
            self.fire("Interrupt", background_tasks=[{"type": "subagent"}])["state"], "idle")


class TestCommands(HookCase):
    """What background commands are for is kept from the end of the turn."""

    def test_described_at_the_end_of_the_turn_and_kept_until_the_next(self):
        self.fire("UserPromptSubmit")
        rec = self.fire("Stop", background_tasks=[
            {"type": "shell", "status": "running", "description": "Run  the\n tests",
             "command": "API_KEY=hunter2 make test"},
            {"type": "shell", "status": "completed", "description": "Done already"},
            {"type": "shell", "description": ["x"]}, {"type": "subagent", "id": "a1"},
            "shell", {"type": "shell", "description": "x" * 300}])
        self.assertEqual(rec["commands"], ["Run the tests", "", "x" * hook.MAX_COMMAND])
        self.assertNotIn("hunter2", json.dumps(rec))
        for event in ("UserPromptSubmit", "PermissionRequest", "Interrupt", "Stop"):
            with self.subTest(event=event):
                self.assertEqual(self.fire(event)["commands"], rec["commands"])
        self.assertEqual(self.fire("Stop", background_tasks=[])["commands"], [])

    def test_a_command_line_given_as_its_description_is_not_saved(self):
        rec = self.fire("Stop", background_tasks=[
            {"type": "shell", "description": "KEY=hunter2 run", "command": "KEY=hunter2 run"}])
        self.assertEqual(rec["commands"], [""])

    def test_none_after_a_new_start(self):
        self.fire("UserPromptSubmit")
        self.fire("Stop", background_tasks=[{"type": "shell", "description": "Serve the docs"}])
        self.assertEqual(self.fire("SessionStart", source="resume")["commands"], [])


class TestSubagents(HookCase):
    """Which subagents are at work is kept on the record, apart from the state."""

    def agent(self, event, agent, kind="Explore", **kw):
        return self.fire(event, agent_id=agent, agent_type=kind, **kw)

    def test_listed_from_start_to_stop_and_nothing_else_changes(self):
        before = self.fire("UserPromptSubmit")
        self.assertEqual(before["subagents"], {})
        self.agent("SubagentStart", "a1")
        both = self.agent("SubagentStart", "a2", "Plan")
        self.assertEqual(both, dict(before, subagents={"a1": "Explore", "a2": "Plan"}))
        self.assertEqual(self.fire("PermissionRequest")["subagents"], both["subagents"])
        self.assertEqual(self.agent("SubagentStop", "a1")["subagents"], {"a2": "Plan"})

    def test_start_and_stop_reach_the_page(self):
        self.fire("UserPromptSubmit")
        for event, shown in (("SubagentStart", ["Explore"]), ("SubagentStop", [])):
            self.agent(event, "a1")
            with open(os.path.join(self.data, "sessions.js")) as fh:
                data = json.loads(fh.read()[len("window.SESSIONS = "):-2])
            self.assertEqual(data["live"][0]["agents"], shown)

    def test_internal_agent_is_ignored(self):
        # They send a stop, with no type, and never a start.
        before = self.fire("UserPromptSubmit")
        with mock.patch.object(rebuild, "shared") as shared:
            self.assertEqual(self.agent("SubagentStop", "a9", ""), before)
        shared.assert_not_called()

    def test_end_of_turn_drops_the_ones_no_hook_reported(self):
        self.fire("UserPromptSubmit")
        self.agent("SubagentStart", "killed")
        rec = self.fire("Stop", background_tasks=[
            {"type": "shell", "id": "b1"}, {"type": "subagent", "id": ["x"]},
            {"type": "subagent", "id": "a2", "agent_type": "Plan"}])
        self.assertEqual(rec["subagents"], {"a2": "Plan"})
        self.assertEqual(self.fire("Stop")["subagents"], {"a2": "Plan"})   # it didn't say
        self.assertEqual(self.fire("Stop", background_tasks=[])["subagents"], {})

    def test_interrupt_keeps_them(self):
        # Watched in a real session: they work on, and wake it when done.
        self.fire("UserPromptSubmit")
        self.agent("SubagentStart", "a1")
        self.assertEqual(self.fire("Interrupt")["subagents"], {"a1": "Explore"})

    def test_none_outlive_their_process(self):
        self.fire("UserPromptSubmit", pid=DEAD)
        self.agent("SubagentStart", "a1", pid=DEAD)
        self.assertEqual(self.fire("SessionStart")["subagents"], {})
        self.agent("SubagentStart", "a2", pid=DEAD)              # dead by now: may write
        self.assertEqual(self.fire("UserPromptSubmit")["subagents"], {})

    def test_not_noted_on_a_record_it_may_not_change(self):
        self.assertEqual(self.agent("SubagentStart", "a1"), {})
        self.fire("UserPromptSubmit")
        ended = self.fire("SessionEnd")
        self.assertEqual(self.agent("SubagentStart", "a1"), ended)

    def test_malformed_id_or_list_is_ignored(self):
        self.fire("UserPromptSubmit")
        for agent in (None, 7, ["a"]):
            self.assertEqual(self.agent("SubagentStart", agent)["subagents"], {})
        for broken in ([1], "x", {"a1": 7}):
            status_io.atomic_write(self.path(), dict(self.record(), subagents=broken))
            self.assertEqual(self.agent("SubagentStart", "a2")["subagents"], {"a2": "Explore"})

    def test_several_starting_at_once_are_all_kept(self):
        self.fire("UserPromptSubmit")
        procs = [self.start_process("SubagentStart", agent_id="a%d" % i, agent_type="Plan")
                 for i in range(8)]
        for p in procs:
            self.assertEqual((p.stdout.read(), p.stderr.read(), p.wait()), ("", "", 0))
        self.assertEqual(set(self.record()["subagents"]), {"a%d" % i for i in range(8)})


class TestAskedYou(HookCase):
    """A question left in the final reply, which Claude Code itself calls idle."""

    def stop(self, reply, **kw):
        self.fire("UserPromptSubmit")
        return self.fire("Stop", last_assistant_message=reply, **kw)["state"]

    def status(self, status):
        registry = os.path.join(self.home, ".claude", "sessions")
        os.makedirs(registry, exist_ok=True)
        with open(os.path.join(registry, ALIVE + ".json"), "w") as fh:
            json.dump({"sessionId": SID, "status": status,
                       "statusUpdatedAt": time.time() * 1000}, fh)

    def test_question_in_the_last_paragraph(self):
        for reply in ("Done.\n\nWant me to commit this?",
                      "Want me to do both? They would go on the same branch.",
                      "**Which one?**\n- A\n- B",
                      "Want me to run this?\n\n```\nmake\n\nmake test\n```"):
            with self.subTest(reply=reply):
                self.assertEqual(self.stop(reply), "asked")

    def test_anything_else_is_idle(self):
        for reply in ("Done.", "", None, 7, ["Which?"],
                      "Why did it fail? A stale cache.\n\nFixed and pushed.",
                      "I left `a ? b : c` alone.",
                      'I kept the "Was it worth it?" heading.',
                      "I kept the “Was it worth it?” heading.",
                      "See https://example.com/list?page=2",
                      "See [Is it fast?](https://example.com)",
                      "Run this:\n```\nls ?.txt\n```"):
            with self.subTest(reply=reply):
                self.assertEqual(self.stop(reply), "idle")

    def test_working_subagent_comes_first(self):
        self.assertEqual(
            self.stop("Shall I go on?", background_tasks=[{"type": "subagent"}]), "running")

    def test_stays_until_the_user_answers(self):
        self.stop("Shall I go on?")
        self.assertEqual(
            self.fire("Notification", notification_type="idle_prompt")["state"], "asked")
        self.status("idle")
        self.assertEqual(
            self.fire("Notification", notification_type="idle_prompt")["state"], "asked")
        # The hook of the turn's last tool can finish after Stop's.
        self.assertEqual(self.fire("PostToolBatch")["state"], "asked")
        self.assertEqual(self.fire("UserPromptSubmit")["state"], "running")
        self.assertEqual(self.fire("Stop", last_assistant_message="Done.")["state"], "idle")

    def test_only_the_question_is_saved(self):
        self.stop("The key is hunter2.\n\n" + "I changed a lot of hunter2 files. " * 5
                  + "It works. Shall I commit it? If not, hunter2 stays.")
        self.assertEqual(self.record()["ask"], "It works. Shall I commit it?")
        self.assertNotIn("hunter2", json.dumps(self.record()))

    def test_question_goes_once_it_is_answered(self):
        self.stop("Shall I go on?")
        for event in ("PostToolBatch", "PreToolUse", "Notification"):      # late ones
            with self.subTest(event=event):
                self.assertEqual(self.fire(event)["ask"], "Shall I go on?")
        self.assertEqual(self.fire("UserPromptSubmit")["ask"], "")


class TestQuestion(unittest.TestCase):
    """What the card shows of a reply that asks something."""

    def test_what_is_shown(self):
        long = "This sentence is long enough to leave no room for another one before it, as it goes on."
        for reply, shown in (
                ("Done.\n\nWant me to commit this?", "Want me to commit this?"),
                ("It's on port 4000. Does it look right?", "It's on port 4000. Does it look right?"),
                ("Want me to do both? They go on the same branch.", "Want me to do both?"),
                (long + " " + long + " Shall I?", long + " Shall I?"),
                ("**Which one?**\n- A\n- B", "Which one?"),
                ("Two left:\n1. Delete `a?b`?\n2. Keep it.", "Two left: Delete a?b?"),
                ("See [the plan?](https://x.y/z?a=b). Is it\nfine?", "See the plan?. Is it fine?"),
                ("x" * 300 + "?", "x" * 199 + "…")):
            with self.subTest(reply=reply[:40]):
                self.assertEqual(hook.question(reply), shown)


class TestToolWords(HookCase):
    """The step a session is at, and what it asks when that needs permission."""

    def test_every_kind_of_tool(self):
        need, command = "Needs your permission", "Needs your permission to run a command"
        for name, given, step, ask, why in (
                ("Bash", {"description": "Run  the tests", "command": "hunter2"},
                 "Run the tests", "Run the tests", command),
                ("Bash", {"command": "hunter2"}, "Running a command", "Wants to run a command", need),
                ("Edit", {"file_path": "/hunter2/a.py", "new_string": "hunter2"},
                 "Editing a.py", "Wants to edit a.py", need),
                ("Write", {}, "Writing a file", "Wants to write a file", need),
                ("NotebookEdit", {"notebook_path": "/hunter2/n.ipynb"},
                 "Editing n.ipynb", "Wants to edit n.ipynb", need),
                ("Grep", {"pattern": "hunter2"}, "Searching the code",
                 "Wants to search the code", need),
                ("mcp__github__create_issue", {"description": "hunter2"},
                 "Using create issue", "Wants to use create issue", need),
                ("WebFetch", {"url": "https://x.y/?k=hunter2"}, "Using WebFetch",
                 "Wants to use WebFetch", need),
                ("AskUserQuestion", {"questions": [{"question": "Which one?"}]},
                 "Asking you a question", "Which one?", ""),
                ("ExitPlanMode", {"plan": "hunter2"}, "Showing you its plan",
                 "Its plan is ready for you to review", "")):
            with self.subTest(name=name, given=given):
                rec = self.fire("PermissionRequest", tool_name=name, tool_input=given)
                self.assertEqual((rec["step"], rec["ask"], rec["need"]), (step, ask, why))
                self.assertNotIn("hunter2", json.dumps(rec))

    def test_malformed_input_is_ignored(self):
        for name in (None, 7, "Bash", "Edit", "AskUserQuestion"):
            for given in (None, 7, [], {"description": 7, "file_path": [], "questions": 7},
                          {"questions": [7]}, {"questions": [{"question": 7}]}):
                with self.subTest(name=name, given=given):
                    rec = self.fire("PermissionRequest", tool_name=name, tool_input=given)
                    self.assertEqual(rec["state"], "waiting")

    def test_tool_and_permission_hooks_agree_in_either_order(self):
        tool = {"tool_name": "Bash", "tool_input": {"description": "Run the tests"}}
        for events in (("PreToolUse", "PermissionRequest"), ("PermissionRequest", "PreToolUse")):
            with self.subTest(events=events):
                self.fire("UserPromptSubmit")
                for event in events:
                    rec = self.fire(event, **tool)
                self.assertEqual((rec["step"], rec["ask"]), ("Run the tests", "Run the tests"))
                self.assertEqual(self.fire("PostToolBatch")["ask"], "")

    def test_subagent_has_its_own_steps_but_its_permission_is_asked_here(self):
        self.fire("UserPromptSubmit")
        self.fire("PreToolUse", tool_name="Grep")
        tool = {"tool_name": "Bash", "agent_id": "a1", "tool_input": {"description": "Run the tests"}}
        self.assertEqual(self.fire("PreToolUse", **tool)["step"], "Searching the code")
        rec = self.fire("PermissionRequest", **tool)
        self.assertEqual((rec["step"], rec["ask"]), ("Searching the code", "Run the tests"))
        # Another subagent's finished tools don't answer it.
        self.assertEqual(self.fire("PostToolBatch", agent_id="a2")["ask"], "Run the tests")

    def test_step_ends_with_the_turn(self):
        for event in ("Stop", "StopFailure", "Interrupt", "SessionStart"):
            with self.subTest(event=event):
                self.fire("PreToolUse", tool_name="Grep")
                self.assertEqual(self.fire(event)["step"], "")
        self.assertEqual(self.fire("Stop", background_tasks=[{"type": "subagent", "id": "a1"}])
                         ["step"], "Waiting for its subagent")


class TestFailedTurn(HookCase):
    def test_says_why_in_claude_codes_own_words(self):
        for error, words in (("rate_limit", "rate limit"), ("server_error", "server error"),
                             ("unknown", "unknown error"), (None, "unknown error"),
                             ({"a": 1}, "unknown error"), ("Bad key sk-1", "unknown error")):
            with self.subTest(error=error):
                self.fire("UserPromptSubmit")
                record = self.fire("StopFailure", error=error, error_details="secret",
                                   last_assistant_message="secret")
                self.assertEqual((record["state"], record["failure"]), ("idle", words))
                self.assertNotIn("secret", json.dumps(record))

    def test_kept_until_a_turn_starts_or_ends(self):
        for event in ("UserPromptSubmit", "Stop", "Interrupt", "SessionStart"):
            with self.subTest(event=event):
                self.fire("StopFailure", error="rate_limit")
                for late, extra in (("PreToolUse", {"tool_name": "Grep"}), ("PostToolBatch", {}),
                                    ("Notification", {"notification_type": "idle_prompt"})):
                    self.assertEqual(self.fire(late, **extra)["failure"], "rate limit")
                self.assertEqual(self.fire(event)["failure"], "")


class TestTurnStart(HookCase):
    def test_kept_until_the_next_turn(self):
        def at(now, event, **kw):
            with mock.patch("time.time", lambda: now), mock.patch.object(rebuild, "shared"):
                return self.fire(event, **kw)["turn_ts"]
        self.assertEqual(at(100, "SessionStart"), 0)
        self.assertEqual(at(200, "UserPromptSubmit"), 200)
        self.assertEqual(at(210, "PreToolUse"), 200)
        self.assertEqual(at(220, "UserPromptSubmit"), 200)       # typed while Claude works
        self.assertEqual(at(230, "PermissionRequest"), 200)
        self.assertEqual(at(240, "UserPromptSubmit"), 200)
        self.assertEqual(at(250, "Stop"), 200)
        self.assertEqual(at(300, "UserPromptSubmit"), 300)
        self.assertEqual(at(310, "SessionStart", source="resume"), 0)


class TestTurnEnd(HookCase):
    def at(self, now, event, **kw):
        with mock.patch("time.time", lambda: now), mock.patch.object(rebuild, "shared"):
            return self.fire(event, **kw)["finished_ts"]

    def test_kept_until_the_next_turn(self):
        self.assertEqual(self.at(100, "UserPromptSubmit"), 0)
        self.assertEqual(self.at(110, "Stop"), 110)
        self.assertEqual(self.at(180, "Notification", notification_type="idle_prompt"), 110)
        self.assertEqual(self.at(200, "UserPromptSubmit"), 0)
        self.assertEqual(self.at(210, "StopFailure", error="rate_limit"), 210)
        self.assertEqual(self.at(300, "SessionStart", source="resume"), 0)

    def test_a_question_ends_the_turn_too(self):
        self.assertEqual(self.at(110, "Stop", last_assistant_message="Shall I?"), 110)

    def test_an_interrupted_turn_did_not_finish(self):
        self.at(100, "Stop")
        self.at(200, "UserPromptSubmit")
        self.assertEqual(self.at(210, "Interrupt"), 0)

    def test_not_while_a_subagent_is_still_on_the_task(self):
        self.at(100, "UserPromptSubmit")
        self.assertEqual(self.at(110, "Stop", background_tasks=[{"type": "subagent", "id": "a1"}]), 0)


class TestCompaction(HookCase):
    """SessionStart also fires after a compaction, which starts nothing."""

    def compact(self, **kw):
        return self.fire("SessionStart", source="compact", **kw)

    def registry(self, status):
        path = os.path.join(self.home, ".claude", "sessions", ALIVE + ".json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        status_io.atomic_write(path, {
            "pid": int(ALIVE), "sessionId": SID, "cwd": self.project,
            "status": status, "statusUpdatedAt": time.time() * 1000})

    def test_record_is_left_as_it_was(self):
        for state, event, extra in (
                ("running", "UserPromptSubmit", {}),
                ("waiting", "PermissionRequest", {}),
                ("asked", "Stop", {"last_assistant_message": "Shall I merge it?"}),
                ("idle", "Stop", {})):
            with self.subTest(state=state):
                before = self.fire(event, **extra)
                self.assertEqual(before["state"], state)
                self.assertEqual(self.compact(), before)

    def test_busy_registry_does_not_replace_a_question(self):
        self.fire("Stop", last_assistant_message="Shall I merge it?")
        self.registry("busy")
        self.assertEqual(self.compact()["state"], "asked")

    def test_without_a_record_none_is_made(self):
        # The next build adds one from the registry, with the right state.
        self.registry("busy")
        self.assertEqual(self.compact(), {})
        sessions.update(self.data)
        self.assertEqual(self.record()["state"], "running")

    def test_ended_session_is_not_revived(self):
        self.fire("UserPromptSubmit")
        ended = self.fire("SessionEnd")
        self.assertEqual(self.compact(), ended)

    def test_older_process_cannot_take_the_record_back(self):
        self.fire("SessionStart", pid=DEAD)
        self.fire("SessionStart", pid=ALIVE)
        self.assertEqual(self.compact(pid=DEAD)["pid"], ALIVE)

    def test_start_and_finish_are_saved_and_nothing_else_changes(self):
        before = self.fire("Stop", last_assistant_message="Shall I merge it?")
        self.registry("busy")
        began = self.fire("PreCompact", trigger="manual")
        self.assertEqual(began, dict(before, compact_ts=began["compact_ts"]))
        done = self.fire("PostCompact", trigger="manual")
        self.assertEqual(done, dict(began, compacted_ts=done["compacted_ts"]))
        self.assertGreaterEqual(done["compacted_ts"], began["compact_ts"])

    def test_next_prompt_forgets_the_compaction(self):
        self.fire("Stop")
        self.fire("PreCompact")
        rec = self.fire("UserPromptSubmit")
        self.assertNotIn("compact_ts", rec)
        self.assertNotIn("compacted_ts", rec)

    def test_compaction_is_not_saved_on_a_record_it_may_not_change(self):
        for event in ("PreCompact", "PostCompact"):
            with self.subTest(event=event):
                self.assertEqual(self.fire(event), {})       # no record to note it on
        self.fire("SessionStart", pid=DEAD)
        before = self.fire("SessionStart", pid=ALIVE)
        self.assertEqual(self.fire("PreCompact", pid=DEAD), before)
        ended = self.fire("SessionEnd")
        self.assertEqual(self.fire("PostCompact"), ended)

    def test_saving_a_compaction_waits_for_the_lock(self):
        self.fire("Stop")
        with mock.patch.object(rebuild, "shared"):
            with status_io.record_lock(self.path()):
                t = threading.Thread(target=self.fire, args=("PreCompact",))
                t.start()
                time.sleep(0.2)
                self.assertNotIn("compact_ts", self.record())
                status_io.atomic_write(self.path(), dict(self.record(), name="kept"))
            t.join()
        self.assertEqual(self.record()["name"], "kept")
        self.assertIn("compact_ts", self.record())

    def test_compaction_hooks_print_nothing(self):
        # PreCompact's stdout would become instructions for the summary.
        self.fire("Stop")
        for event in ("PreCompact", "PostCompact"):
            p = self.start_process(event)
            self.assertEqual((p.stdout.read(), p.stderr.read(), p.wait()), ("", "", 0))

    def test_every_other_source_still_claims_the_record(self):
        for source in ("startup", "resume", "clear", "fork"):
            with self.subTest(source=source):
                self.fire("SessionStart", pid=DEAD)
                self.fire("UserPromptSubmit", pid=DEAD)
                rec = self.fire("SessionStart", source=source)
                self.assertEqual((rec["state"], rec["pid"]), ("idle", ALIVE))


class TestWhoMayWrite(HookCase):
    def test_late_hook_cannot_reopen_an_ended_session(self):
        self.fire("SessionStart")
        self.fire("SessionEnd")
        for event in ("PreToolUse", "Stop", "Notification", "UserPromptSubmit"):
            rec = self.fire(event)
            self.assertEqual(rec["state"], "ended", event)
            self.assertIn("ended_ts", rec)

    def test_resume_reopens_the_record(self):
        self.fire("SessionStart")
        self.fire("SessionEnd")
        rec = self.fire("SessionStart")
        self.assertEqual(rec["state"], "idle")
        self.assertNotIn("ended_ts", rec)

    def test_older_process_cannot_touch_a_resumed_session(self):
        self.fire("SessionStart", pid=DEAD)
        self.fire("SessionStart", pid=ALIVE)
        self.assertEqual(self.fire("PreToolUse", pid=DEAD)["pid"], ALIVE)
        self.assertEqual(self.fire("SessionEnd", pid=DEAD)["state"], "idle")
        self.assertEqual(self.fire("SessionEnd", pid=ALIVE)["state"], "ended")

    def test_missing_pid_still_ends(self):
        self.fire("SessionStart", pid="")
        self.assertEqual(self.fire("SessionEnd", pid=ALIVE)["state"], "ended")
        self.fire("SessionStart")
        self.assertEqual(self.fire("SessionEnd", pid="")["state"], "ended")


class TestLateHooks(HookCase):
    """Hooks of events that follow closely can finish in the wrong order."""

    def at(self, began, event, **kw):
        with mock.patch.object(rebuild, "shared"):
            hook.handle(self.payload(event, **kw), ALIVE, began)
        return self.record()

    def test_one_overtaken_by_the_next_prompt_changes_nothing(self):
        now = time.time()
        for late in ("Stop", "SessionStart", "Interrupt", "StopFailure"):
            with self.subTest(late):
                self.at(now, "SessionStart")
                prompted = self.at(now + 1.02, "UserPromptSubmit")
                self.assertEqual(self.at(now + 1.01, late), prompted)
                self.assertEqual(self.at(now + 1.03, "PreToolUse", tool_name="Grep")["state"], "running")
                self.assertEqual(self.at(now + 1.01, late)["state"], "running")
                self.assertEqual(self.at(now + 1.04, "Stop")["state"], "idle")
                os.unlink(self.path())

    def test_a_clock_that_was_set_back_stops_nothing(self):
        now = time.time()
        self.at(now, "UserPromptSubmit")
        self.assertEqual(self.at(now - 3600, "Stop")["state"], "idle")

    def test_without_a_pid_the_one_the_engine_found_stays(self):
        with mock.patch.object(rebuild, "shared"):
            before = self.fire("UserPromptSubmit", pid="")
            status_io.atomic_write(self.path(), dict(before, pid=ALIVE, origin="iTerm", turn_ts=100))
            after = self.fire("PermissionRequest", pid="", tool_name="Grep")
        self.assertEqual([after[k] for k in ("pid", "origin", "turn_ts")], [ALIVE, "iTerm", 100])


class TestChangesDuringAHook(HookCase):
    """Something else writes the record after a hook first read it.

    git runs between that first read and the locked one, so writing from there
    lands in the gap every time, with no timing involved.
    """

    def fire_with(self, event, change):
        def git_info(_cwd):
            change()
            return "r", "b", ""
        with mock.patch.object(status_io, "git_info", git_info):
            return self.fire(event)

    def test_session_ended_meanwhile_stays_ended(self):
        self.fire("UserPromptSubmit")
        rec = self.fire_with("Stop", lambda: hook.end_record(self.path(), ALIVE))
        self.assertEqual(rec["state"], "ended")

    def test_name_written_meanwhile_is_kept(self):
        self.fire("UserPromptSubmit")
        rec = self.fire_with("Stop", lambda: status_io.atomic_write(
            self.path(), dict(self.record(), name="new")))
        self.assertEqual((rec["state"], rec["name"]), ("idle", "new"))

    def test_session_resumed_meanwhile_keeps_its_new_owner(self):
        self.fire("SessionStart", pid=DEAD)

        def resume():
            status_io.atomic_write(self.path(), dict(self.record(), pid=ALIVE))
        with mock.patch.object(status_io, "git_info",
                               lambda _cwd: (resume(), ("r", "b", ""))[1]):
            self.assertEqual(self.fire("Stop", pid=DEAD)["pid"], ALIVE)

    def test_hook_and_session_end_wait_for_the_lock(self):
        self.fire("SessionStart")
        for event in ("UserPromptSubmit", "SessionEnd"):
            with self.subTest(event=event):
                before = self.record()
                with status_io.record_lock(self.path()):
                    t = threading.Thread(target=self.fire, args=(event,))
                    t.start()
                    time.sleep(0.4)
                    self.assertEqual(self.record(), before)
                t.join()
                self.assertNotEqual(self.record(), before)


class TestCwd(HookCase):
    def test_repo_and_branch_come_from_git(self):
        repo = os.path.join(self.home, "My Repo")
        sub = os.path.join(repo, "sub")
        os.makedirs(sub)
        subprocess.run(["git", "init", "-q", "-b", "feat/x", repo], check=True)
        rec = self.fire("SessionStart", cwd=sub)
        self.assertEqual((rec["repo"], rec["branch"], rec["worktree"], rec["cwd"]),
                         ("My Repo", "feat/x", "", sub))

    def test_scratch_cwd_keeps_the_real_one(self):
        scratch = os.path.join(self.home, ".claude/projects/x/tool-results")
        self.fire("SessionStart")
        rec = self.fire("UserPromptSubmit", cwd=scratch)
        self.assertEqual((rec["repo"], rec["cwd"]), ("project", self.project))

    def test_scratch_cwd_with_nothing_earlier_names_no_repo(self):
        scratch = os.path.join(self.home, ".claude/projects/x/tool-results")
        self.assertEqual(self.fire("Stop", cwd=scratch)["repo"], "")


class TestCustomClaudeFolder(HookCase):
    """Claude Code keeps its files where CLAUDE_CONFIG_DIR says. Only a hook knows that."""

    def setUp(self):
        super().setUp()
        self.claude = os.path.join(self.home, "my claude")
        self.save("projects/p/%s.jsonl" % SID, {})
        self.registered(SID)

    def save(self, name, value):
        path = os.path.join(self.claude, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        status_io.atomic_write(path, value)

    def registered(self, sid, pid=int(ALIVE)):
        self.save("sessions/%s.json" % sid, {
            "pid": pid, "sessionId": sid, "cwd": self.project, "name": "Fix the login",
            "status": "busy", "statusUpdatedAt": time.time() * 1000 + 5000})

    def fire_there(self, event, **kw):
        with mock.patch.dict(os.environ, CLAUDE_CONFIG_DIR=self.claude):
            return self.fire(event, **kw)

    def shown(self):
        """Rebuilt by something without the variable, such as the app or a stop command."""
        rebuild.build(self.data)
        return status_io.load(status_io.out_json(self.data))

    def test_its_registry_and_conversations_are_found(self):
        self.fire_there("Stop")
        self.registered("dddddddd-1")                   # no hook reported this one
        data = self.shown()
        self.assertEqual([(s["short"], s["name"], s["state"]) for s in data["live"]],
                         [(s, "Fix the login", "running") for s in ("cccccccc", "dddddddd")])
        self.assertEqual(data["claudeDir"], self.claude)

    def test_an_ended_session_is_resumed_there(self):
        self.fire_there("Stop")
        os.unlink(os.path.join(self.claude, "sessions", SID + ".json"))
        self.fire_there("SessionEnd")
        (card,) = self.shown()["ended"]
        self.assertEqual(card["resume"], "cd %s && CLAUDE_CONFIG_DIR='%s' claude --resume %s"
                         % (self.project, self.claude, SID))

    def test_a_scratch_folder_there_names_no_repo(self):
        rec = self.fire_there("Stop", cwd=os.path.join(self.claude, "projects/x/tool-results"))
        self.assertEqual(rec["repo"], "")

    def test_the_usual_folder_is_not_named_in_the_command(self):
        for folder in ("", os.path.join(self.home, ".claude")):
            self.assertNotIn("CLAUDE_CONFIG_DIR", sessions.resume_command(
                {"sid": SID, "cwd": "/tmp", "claude_dir": folder}))


class TestRebuild(HookCase):
    def test_flag_raised_while_another_builds_is_not_lost(self):
        """A hook that raises the flag while the lock is held leaves the work to
        the holder, which must look again after it lets go."""
        os.makedirs(os.path.join(self.data, "session-status"))
        dirty = os.path.join(self.data, "session-status", ".dirty")
        for first in (rebuild.shared, rebuild.now):
            build = mock.Mock()

            def during(*_args):
                if build.call_count == 1:
                    rebuild.shared(self.data)        # lock is taken: returns at once
                    self.assertTrue(os.path.exists(dirty))
            build.side_effect = during
            with self.subTest(first.__name__), mock.patch.object(rebuild, "build", build):
                first(self.data)
                self.assertEqual(build.call_count, 2)
                self.assertFalse(os.path.exists(dirty))


class TestAsRegistered(HookCase):
    """Real processes, started from the commands in hooks.json."""

    def _shown(self):
        with open(os.path.join(self.data, "sessions.js")) as fh:
            d = json.loads(fh.read()[len("window.SESSIONS = "):-len(";\n")])
        return {s["short"]: s["state"] for s in d["live"] + d["ended"]}

    def test_runs_from_a_path_with_spaces_and_prints_nothing(self):
        # Claude Code can add a hook's stdout to the session.
        root = os.path.join(self.home, "Claude Plugins", "ambertile")
        os.makedirs(os.path.dirname(root))
        os.symlink(PLUGIN, root)
        folder = os.path.join(self.home, ".claude", "projects", "p")
        os.makedirs(folder)         # an ended session needs a conversation to show
        open(os.path.join(folder, SID + ".jsonl"), "w").close()
        for event in _hook_commands(root):
            p = self.start_process(event, root=root)
            self.assertEqual((p.wait(), p.stdout.read(), p.stderr.read()),
                             (0, "", ""), event)
        self.assertEqual(self._shown(), {"cccccccc": "ended"})

    def test_bad_input_does_not_fail_the_session(self):
        for text in ("", "not json", "[1]", "{}"):
            p = subprocess.run(["python3", os.path.join(SCRIPTS, "hook.py")],
                               input=text, text=True, capture_output=True, env=self.env)
            self.assertEqual((p.returncode, p.stdout), (0, ""), text)

    def test_ended_wins_however_the_hooks_overlap(self):
        for i in range(12):
            sid = f"{i:08d}-x"
            self.fire("UserPromptSubmit", sid=sid)
            first = self.start_process("Stop", sid=sid)
            time.sleep(i * 0.015)
            last = self.start_process("SessionEnd", sid=sid)
            first.wait()
            last.wait()
            self.assertEqual(self.record(sid)["state"], "ended", f"overlap {i}")

    def test_dashboard_is_current_after_a_burst(self):
        sids = [f"{i:08d}-x" for i in range(10)]
        for p in [self.start_process("UserPromptSubmit", sid=s) for s in sids]:
            p.wait()
        self.assertEqual(self._shown(), {s[:8]: "running" for s in sids})
        self.assertFalse(os.path.exists(
            os.path.join(self.data, "session-status", ".dirty")))


if __name__ == "__main__":
    unittest.main()
