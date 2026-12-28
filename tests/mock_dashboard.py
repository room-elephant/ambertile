#!/usr/bin/env python3
"""A dashboard with every use case on it, from made-up sessions.

    python3 tests/mock_dashboard.py             # everything at once
    python3 tests/mock_dashboard.py typical     # a normal day: a few sessions of each kind
    python3 tests/mock_dashboard.py still       # that day, with nothing running or left running
    python3 tests/mock_dashboard.py morning     # nothing needs you, all ended long ago
    python3 tests/mock_dashboard.py empty       # no sessions

Nothing here writes a record or the page's data: each case says what Claude Code would
have reported, and the real hook, engine and page do the rest. So it can't show something
the plugin no longer does. It runs in a home folder of its own, never the user's.

When a card can show something new, add a case. test_mock_dashboard.py fails until the new
state or field is in one, and test_page.py checks each case on the page.
"""
import argparse
import contextlib
import json
import os
import shutil
import tempfile
import time
import uuid
import webbrowser
from pathlib import Path
from unittest import mock

import plugin_paths  # noqa: F401  makes the scripts importable
import hook
import pin_session
import rebuild
import sessions
import status_io

APPS = {"IntelliJ IDEA": "/Applications/IntelliJ IDEA.app/Contents/MacOS/idea",
        "iTerm": "/Applications/iTerm.app/Contents/MacOS/iTerm2",
        "Ghostty": "/Applications/Ghostty.app/Contents/MacOS/ghostty"}
MINUTE, HOUR, DAY = 60, 3600, 86400
FIRST_PID = 1_000_000       # above any real one, so a copied command finds no process


class Case:
    """One session: what happened to it, and what its card should then look like."""

    def __init__(self, about, section, state, repo, name="", prompt="", ago=MINUTE, events=(),
                 status="idle", branch="main", app="iTerm", kind="interactive", agents=None,
                 fate="alive", conversation=True, reported=True, worktree="", ask="", line=None,
                 step="", failure="", tasks=(), buttons=(), shows_id=False,
                 pinned=False, expiry=""):
        self.about = about                  # the use case, in words
        self.section, self.state = section, state       # where its card is, and in what state
        self.repo, self.branch, self.name, self.prompt = repo, branch, name, prompt
        self.ago = ago                      # seconds since the last event
        self.events = events                # hook events after its prompt: (name, payload)
        self.status = status                # what Claude Code's registry says
        self.app, self.kind = app, kind
        self.agents = agents or {}          # what Claude Code saves about each subagent
        self.fate = fate                    # alive, left (its terminal closed), exited, crashed
        self.conversation = conversation    # whether one was saved
        self.reported = reported            # False if it started before the plugin was installed
        self.worktree = worktree            # its folder, if not the main checkout
        self.ask = ask                      # what it needs from the user, in large type
        # The small text under the title or the question: the prompt, unless it says more.
        self.line = "You: " + prompt if line is None and prompt else line or ""
        self.step = step                    # what it does now, while running
        self.failure = failure              # why its last turn stopped
        self.tasks, self.buttons = list(tasks), list(buttons)
        self.shows_id = shows_id            # only when its title and repo aren't enough
        self.pinned = pinned                # by the user, while it was live
        self.expiry = expiry                # that Claude Code deletes its conversation soon
        self.sid = str(uuid.uuid5(uuid.NAMESPACE_URL, about))
        self.short = self.sid[:8]
        self.cwd = "/code/" + (worktree or repo) + "/" + branch

    @property
    def place(self):
        """The app, as the card says it."""
        if self.fate == "left":
            return self.app + ", tab closed"
        return self.app or "No terminal"


def stop(reply="Done.", *tasks):
    return "Stop", {"last_assistant_message": reply, "background_tasks": list(tasks)}


def command(description):
    return {"id": "b1", "type": "shell", "status": "running", "description": description,
            "command": "not shown"}


def subagent(agent):
    return "SubagentStart", {"agent_id": agent, "agent_type": "general-purpose"}


RESUME, STOP = "Copy resume command", "Copy stop command"


def tool(name, event="PreToolUse", **tool_input):
    return event, {"tool_name": name, "tool_input": tool_input}


CASES = [
    Case("waiting for permission, with a subagent", "needs", "waiting", "payments-api",
         "Move webhooks to the new queue",
         "Switch the Stripe webhooks to the new queue and run the migration on staging",
         5 * MINUTE, [subagent("a1"), tool("Bash", "PermissionRequest", command="not shown",
                                           description="Run the migration on staging")],
         "waiting", "webhook-queue", "IntelliJ IDEA", worktree="payments-api-webhooks",
         ask="Run the migration on staging", line="Needs your permission to run a command",
         agents={"a1": {"description": "Check the staging database"}},
         tasks=["Subagent: Check the staging database"]),
    Case("asked you something", "needs", "asked", "web-app", "Checkout on small screens",
         "The pay button is cut off on an iPhone SE, can you find out why and fix it?",
         32 * MINUTE, [stop("The footer covers it. Shall I make it scroll?")],
         branch="fix/checkout-small-screens", ask="The footer covers it. Shall I make it scroll?"),
    Case("asked you, with a command still running", "needs", "asked", "docs-site", "Docs search",
         "Add search to the docs site and show me how it looks", 45 * MINUTE,
         [stop("It's on port 4000. Does it look right?", command("Serve the docs site"))],
         "shell", app="Ghostty", ask="It's on port 4000. Does it look right?",
         tasks=["Command: Serve the docs site"]),
    Case("waiting, with no word on what for", "needs", "waiting", "api-gateway", "API keys",
         "Let partners make a second API key before the first one expires", 50 * MINUTE,
         [("Notification", {"notification_type": "elicitation_dialog"})], "waiting",
         ask="Open it to see what it needs"),
    Case("waiting to edit a file", "needs", "waiting", "billing", "VAT on credit notes",
         "Credit notes should use the VAT rate of their invoice", 2 * MINUTE,
         [tool("Edit", "PermissionRequest", file_path="/code/billing/credit_note.py")], "waiting",
         ask="Wants to edit credit_note.py", line="Needs your permission"),
    Case("waiting to run a command that has no description", "needs", "waiting", "infra",
         "Clean up old images", "Remove container images older than 90 days", 4 * MINUTE,
         [tool("Bash", "PermissionRequest", command="not shown")], "waiting",
         ask="Wants to run a command", line="Needs your permission"),
    Case("waiting to use a connected tool", "needs", "waiting", "web-app", "Cookie banner",
         "Open an issue for everything that is wrong with the cookie banner", 7 * MINUTE,
         [tool("mcp__github__create_issue", "PermissionRequest", title="not shown")], "waiting",
         ask="Wants to use create issue", line="Needs your permission"),
    Case("waiting for you to review its plan", "needs", "waiting", "mobile-app", "Offline orders",
         "Plan how the app could keep the last orders offline", 8 * MINUTE,
         [tool("ExitPlanMode", "PermissionRequest", plan="not shown")], "waiting",
         ask="Its plan is ready for you to review"),
    Case("waiting for you to pick an answer", "needs", "waiting", "search-service",
         "Search ranking", "Put shoes that are in stock before the others", 11 * MINUTE,
         [tool("AskUserQuestion", "PermissionRequest",
               questions=[{"question": "Which shops should get the new ranking first?"}])],
         "waiting", ask="Which shops should get the new ranking first?"),

    Case("running, with subagents and a command", "running", "running", "web-app",
         "Upgrade to React 20",
         "Upgrade React, fix whatever breaks, and split the work between subagents", 4,
         [stop("Started.", command("Serve the app on port 3000")),
          ("UserPromptSubmit", {"prompt": "go on"}), subagent("a1"), subagent("a2"),
          tool("Bash", command="not shown", description="Run the type checker")],
         "busy", "react-20", "IntelliJ IDEA", worktree="web-app-react-20",
         step="Run the type checker",
         agents={"a1": {"description": "Fix the type errors in the cart"}},
         tasks=["Subagent: Fix the type errors in the cart", "Subagent: general-purpose",
                "Command: Serve the app on port 3000"]),
    Case("running, after you stopped one of its subagents", "running", "running", "mobile-app",
         "Smaller app bundle", "Find out what makes the app so large and remove what we can", 20,
         [subagent("a1"), subagent("a2"), tool("Read", file_path="/code/mobile-app/Podfile")],
         "busy", step="Reading Podfile",
         agents={"a1": {"description": "Measure the images", "stoppedByUser": True},
                 "a2": {"description": "Look for unused libraries"}},
         tasks=["Subagent: Look for unused libraries"]),
    Case("replied, but its subagent still works", "running", "running", "billing",
         "Review the invoice export", "Review the invoice export and tell me what is missing",
         2 * MINUTE, [subagent("a1"), stop("I'll report back.", {
             "id": "a1", "type": "subagent", "agent_type": "general-purpose"})], "busy",
         step="Waiting for its subagent",
         agents={"a1": {"description": "Compare the export with the spec"}},
         tasks=["Subagent: Compare the export with the spec"]),
    Case("compacting its conversation", "running", "running", "search-service",
         "Slow queries on the product page",
         "Check why the product search takes over two seconds for some shops", 12,
         [tool("Grep", pattern="search"), ("PreCompact", {"trigger": "auto"})], "busy",
         tasks=["Compacting the conversation"]),
    Case("running, with very long texts", "running", "running", "infra",
         "Terraform plan for the new region, with every module that has to move before it",
         "Plan the eu-west-3 region and tell me what it would cost. " * 6, 30,
         [tool("Edit", file_path="/code/infra/network.tf")], "busy",
         "feature/eu-west-3-with-a-branch-name-that-does-not-fit-on-one-line", "Ghostty",
         worktree="infra-eu-west-3", step="Editing network.tf"),
    Case("running, before its first step", "running", "running", "docs-site", "Release notes",
         "Write the release notes for version 4 from the merged pull requests", 3, (), "busy",
         step="You: Write the release notes for version 4 from the merged pull requests"),
    Case("a background agent at work", "running", "running", "docs-site", "Check the code samples",
         "Run every code sample in the guides and list the broken ones", 6 * MINUTE,
         [tool("Bash", command="not shown", description="Run the Python samples")], "busy",
         kind="bg", app="", step="Run the Python samples"),

    Case("idle", "idle", "idle", "infra", "Renew the staging certificate",
         "Check when the staging certificate expires and renew it", 90 * MINUTE, [stop()]),
    Case("idle, in a worktree", "idle", "idle", "web-app", "Gift cards",
         "Let people pay with a gift card at the checkout", 50 * MINUTE, [stop()],
         branch="gift-cards", worktree="web-app-gift-cards"),
    Case("idle, as its last turn failed", "idle", "idle", "search-service", "Index the new shops",
         "Add the shops that joined this month to the search index", 12 * MINUTE,
         [tool("Bash", command="not shown", description="Build the index"),
          ("StopFailure", {"error": "rate_limit", "error_details": "not shown"})],
         failure="Stopped: rate limit"),
    Case("idle, with a command still running", "idle", "idle", "mobile-app",
         "Flaky snapshot tests",
         "Run the snapshot tests twenty times and tell me which ones fail", 7 * MINUTE,
         [stop("Running.", command("Run the snapshot tests twenty times"))], "shell",
         tasks=["Command: Run the snapshot tests twenty times"]),
    Case("idle, with a command started since its last reply", "idle", "idle", "api-gateway",
         "Rate limits", "Raise the rate limit for the partner API to 500 a minute", 25 * MINUTE,
         [stop()], "shell", tasks=["Command: A command started after Claude's last reply"]),
    Case("unnamed, and another has the same repo", "idle", "idle", "docs-site",
         prompt="Fix the broken links in the guides", ago=150 * MINUTE, events=[stop()],
         shows_id=True),
    Case("the other unnamed one", "idle", "idle", "docs-site",
         prompt="Translate the landing page into Portuguese", ago=160 * MINUTE, events=[stop()],
         shows_id=True),
    Case("a background agent from before the plugin was installed", "idle", "idle",
         "mobile-app", "Nightly crash report", ago=3 * DAY, kind="bg", app="", reported=False),

    Case("left running when its terminal closed", "left", "asked", "billing", "Invoice rounding",
         "Why is the total one cent off on some invoices?", 6 * HOUR,
         [stop("Two roundings. Should I keep only the last?")], app="IntelliJ IDEA", fate="left",
         ask="Two roundings. Should I keep only the last?", buttons=[RESUME, STOP]),
    Case("left running, with nothing to resume", "left", "idle", "api-gateway",
         "Opened by mistake", ago=8 * HOUR, app="IntelliJ IDEA", fate="left", conversation=False,
         line="Nothing to resume", buttons=[STOP]),
    Case("left running, waiting for permission", "left", "waiting", "infra", "Rotate the API keys",
         "Rotate the keys of the partner API", 3 * HOUR,
         [tool("Bash", "PermissionRequest", command="not shown",
               description="Restart the gateway")], "waiting", app="IntelliJ IDEA", fate="left",
         ask="Restart the gateway", line="Needs your permission to run a command",
         buttons=[RESUME, STOP]),
    Case("left running, and still working", "left", "running", "web-app", "Smaller pictures",
         "Convert every product picture to AVIF", 25 * MINUTE,
         [tool("Bash", command="not shown", description="Convert the pictures")], "busy",
         app="IntelliJ IDEA", fate="left", line="", step="Convert the pictures",
         buttons=[RESUME, STOP]),
    Case("left running, after its last turn failed", "left", "idle", "docs-site",
         "Release checklist", "Turn the release notes into a checklist", 4 * HOUR,
         [("StopFailure", {"error": "server_error"})], app="IntelliJ IDEA", fate="left",
         failure="Stopped: server error", buttons=[RESUME, STOP]),

    Case("idle, and pinned", "idle", "idle", "billing", "Dunning emails",
         "Draft the three emails for an invoice that isn't paid in time", 130 * MINUTE, [stop()],
         pinned=True),

    Case("pinned, and ended since", "pinned", "ended", "mobile-app", "Quiet hours",
         "Ask me again which tests I should do on my phone", 3 * DAY,
         [stop("What happened in each of the three?")], app="IntelliJ IDEA", fate="exited",
         buttons=[RESUME], pinned=True),
    Case("pinned, with little time left to resume it", "pinned", "ended", "infra",
         "Move the backups", "Compare what it costs to keep the backups in another region", 26 * DAY,
         [stop()], fate="exited", buttons=[RESUME], pinned=True,
         expiry="Claude deletes this in 4 days unless you resume it"),

    Case("crashed just now", "ended", "ended", "search-service", "Synonyms for shoe sizes",
         "Let people find a shoe by its size in any country", 9 * MINUTE,
         [tool("WebSearch", query="not shown")], "busy",
         fate="crashed", buttons=[RESUME]),
    Case("ended lately", "ended", "ended", "web-app", "Flaky login test",
         "The login test fails about one time in ten, find out why", 40 * MINUTE, [stop()],
         fate="exited", buttons=[RESUME]),
    Case("ended lately, unnamed", "ended", "ended", "payments-api",
         prompt="Review the refund endpoint before I merge it", ago=4 * HOUR, events=[stop()],
         branch="refunds", worktree="payments-api-refunds", fate="exited", buttons=[RESUME]),
] + [
    Case("ended long ago: " + name, "ended", "ended", repo, name, prompt, hours * HOUR, [stop()],
         fate="exited", buttons=[RESUME])
    for repo, name, prompt, hours in (      # more than the page shows at first
        ("mobile-app", "Deep links", "Links in our emails should open the app if there is one", 5),
        ("billing", "VAT rates for 2027", "Add the new VAT rates, but keep the old invoices", 7),
        ("infra", "Alert on full disks", "Add an alert for when a disk is over 90 percent full", 10),
        ("web-app", "Dark mode colours", "Try darker greys in the settings page", 12),
        ("web-app", "Cart badge count", "The badge shows one item too many after removing one", 15),
        ("api-gateway", "Partner timeouts", "Find out why calls to the partner fail at night", 17),
        ("web-app", "Offline mode", "What would it take to open the last order offline?", 20))]

BY_ABOUT = {c.about: c for c in CASES}
TYPICAL = [BY_ABOUT[about] for about in (
    "waiting for permission, with a subagent", "asked you something",
    "running, with subagents and a command", "replied, but its subagent still works",
    "running, before its first step",
    "idle", "idle, as its last turn failed", "idle, with a command still running",
    "idle, in a worktree",
    "left running when its terminal closed", "pinned, and ended since",
    "ended lately", "ended lately, unnamed", "ended long ago: Deep links",
    "ended long ago: Dark mode colours")]

SCENES = {"all": CASES,
          "typical": TYPICAL,
          "still": [c for c in TYPICAL if c.section not in ("running", "left")],
          "morning": [c for c in CASES if c.about == "idle" or c.about.startswith("ended long")],
          "empty": []}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


COMMANDS = 1_000_000        # from a session's pid to that of its command
STARTED = "Thu Jan 01 00:00:00 1970"


def save_files(claude, case, pid, now):
    """What Claude Code itself keeps about a running session."""
    write_json(claude / "sessions" / ("%d.json" % pid), {
        "pid": pid, "sessionId": case.sid, "cwd": case.cwd, "kind": case.kind,
        "procStart": STARTED,
        # Claude Code makes a name up from the folder until there is a title.
        "name": case.name or case.repo + "-" + case.short[:2],
        "nameSource": "user" if case.name else "derived",
        "status": case.status, "statusUpdatedAt": (now - case.ago) * 1000})
    project = claude / "projects" / "mock"
    if case.conversation:
        write_json(project / (case.sid + ".jsonl"), {})
        os.utime(project / (case.sid + ".jsonl"), (now - case.ago, now - case.ago))
    for agent, info in case.agents.items():
        write_json(project / case.sid / "subagents" / ("agent-%s.meta.json" % agent), info)


def process_table(cases):
    """{pid: Process} for these sessions and the apps they run in."""
    apps = {name: str(FIRST_PID - 1 - i) for i, name in enumerate(APPS)}
    table = {apps[name]: sessions.Process("1", "??", "S", STARTED, path)
             for name, path in APPS.items()}
    for pid, case, orphan in cases:
        if case.status == "shell":
            table[str(pid + COMMANDS)] = sessions.Process(str(pid), "??", "S", STARTED, "/bin/zsh")
        table[str(pid)] = sessions.Process(
            "1" if orphan else apps.get(case.app, "2"),
            "??" if orphan or not case.app else "ttys001", "S", STARTED, "claude")
    return table


def build(folder, cases, now=None):
    """Write the dashboard for these cases to `folder`, as of `now`."""
    now = int(now or time.time())
    pids = {FIRST_PID + i: case for i, case in enumerate(cases)}
    git = {case.cwd: (case.repo, case.branch, case.worktree) for case in cases}
    table = {}

    def send(case, pid, event, ago, payload=()):
        with mock.patch("time.time", lambda: now - ago):
            hook.handle(dict(payload, session_id=case.sid, hook_event_name=event,
                             cwd=case.cwd), str(pid))

    with contextlib.ExitStack() as stack:
        home = stack.enter_context(tempfile.TemporaryDirectory())
        claude = Path(home, ".claude")
        # Only what lies outside the plugin is made up: the clock, git and the processes.
        for patch in (mock.patch.dict(os.environ, HOME=home),
                      mock.patch("time.time", lambda: now),
                      mock.patch.object(status_io, "git_info", lambda cwd: git[cwd]),
                      mock.patch.object(status_io, "pid_alive", lambda pid: str(pid) in table),
                      mock.patch.object(sessions, "pid_alive", lambda pid: str(pid) in table),
                      mock.patch.object(sessions, "processes", lambda: table),
                      mock.patch.object(sessions, "arguments",
                                        lambda pids: {pid: "/bin/zsh shell-snapshots" for pid in pids}),
                      mock.patch.object(rebuild, "shared", lambda data_dir: None)):
            stack.enter_context(patch)
        os.environ.pop("CLAUDE_CONFIG_DIR", None)
        data_dir = status_io.resolve_data_dir()

        # First they all run, which is when the engine learns their names and apps.
        table.update(process_table([(pid, case, False) for pid, case in pids.items()]))
        for pid, case in pids.items():
            save_files(claude, case, pid, now)
            if not case.reported:
                continue
            events = [("SessionStart", {"source": "startup"})]
            if case.prompt:
                events.append(("UserPromptSubmit", {"prompt": case.prompt}))
            events.extend(case.events)
            for i, (event, payload) in enumerate(events):
                send(case, pid, event, case.ago + 10 * (len(events) - 1 - i), payload)
            if case.pinned:
                pin_session.pin(data_dir, case.sid, True)
        rebuild.build(data_dir)

        # Then some exit, crash or lose their terminal.
        for pid, case in pids.items():
            if case.fate == "exited":
                send(case, pid, "SessionEnd", case.ago)
                (claude / "sessions" / ("%d.json" % pid)).unlink()
        table.clear()
        table.update(process_table([(pid, case, case.fate == "left") for pid, case in pids.items()
                                    if case.fate in ("alive", "left")]))
        rebuild.build(data_dir)

        os.makedirs(folder, exist_ok=True)
        for path in (status_io.out_html(data_dir), status_io.out_data(data_dir),
                     status_io.out_json(data_dir)):
            shutil.copy(path, folder)
    return Path(folder, "index.html").resolve()


def main():
    parser = argparse.ArgumentParser(description="Show a dashboard with made-up sessions.")
    parser.add_argument("scene", nargs="?", default="all", choices=SCENES)
    parser.add_argument("--no-open", action="store_true", help="only print where the page is")
    args = parser.parse_args()
    # Always the same place, so a tab that is already open shows the new one by itself.
    page = build(Path(tempfile.gettempdir(), "ambertile-mock"), SCENES[args.scene])
    print(page)
    if not args.no_open:
        webbrowser.open(page.as_uri())


if __name__ == "__main__":
    main()
