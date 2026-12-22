#!/usr/bin/env python3
"""Lifecycle hook entry point: one event in, one status record updated.

Claude Code runs this for every event in hooks.json, with the payload on stdin.
All hooks are async, so several can run at once for one session and finish in any
order. Two rules follow, and everything here is arranged around them:

- Decide and write under one record lock, from a read made inside it. Anything
  read earlier may already be out of date.
- Do slow work (git, the rebuild) outside that lock.

Only the event and the earlier record count here. What Claude Code's own registry says
is up to sessions.py, which corrects the record as it rebuilds.

Prints nothing: for some events Claude Code adds a hook's stdout to the session.
"""
import json
import os
import re
import sys
import time
import traceback

import status_io

# As close to the event as a hook can tell. How long it then waits for git or the lock varies.
BEGAN = time.time()

# Hooks of events this close together can finish in the wrong order. One that seems older than
# that comes from a clock that was set back.
MAX_LATE_MS = 60_000

# Tool events fire constantly. While a session stays `running` at the same step, write at
# most this often, just to keep the record's age current.
HEARTBEAT_SECONDS = 60

# A prompt this short ("yes", "merge the pr") means little on its own, so the card
# keeps the one before it. Longer ones are cut to fit the card.
SHORT_PROMPT = 25
MAX_PROMPT = 200
# Claude keeps a command's description short, but nothing enforces it.
MAX_COMMAND = 80
# A question is cut to this. The sentence before it is kept only if both are short:
# "Does it look right?" needs it, but the rest of the reply is never saved.
MAX_ASK = 200
SHORT_ASK = 120

# Events that start or end a turn settle the state by themselves. Between them
# these cover every way a turn ends: finished, API error, or interrupted.
TURN_STATE = {
    "SessionStart": "idle",
    "UserPromptSubmit": "running",
    "Stop": "idle",
    "StopFailure": "idle",
    "Interrupt": "idle",
}

# Events within a turn. `waiting` means a prompt is open that only the user can answer.
# These hooks can finish in any order, so sessions.py checks the result.
MID_TURN_STATE = {
    "PreToolUse": "running",
    "PostToolBatch": "running",
    "PermissionRequest": "waiting",
}

# notification_type -> state, likewise checked. Every other type (agent_completed,
# auth_success, ...) says nothing about whether the user is needed, so it leaves
# the state as it was.
NOTIFICATION_STATE = {
    "permission_prompt": "waiting",
    "elicitation_dialog": "waiting",
    "elicitation_url_dialog": "waiting",
    "agent_needs_input": "waiting",
    "idle_prompt": "idle",
}

# A compaction changes no state: the turn it interrupts, or the question it follows,
# is still there. These events only save when it began and when it finished.
COMPACTION_FIELD = {
    "PreCompact": "compact_ts",
    "PostCompact": "compacted_ts",
}


# Nor does a subagent: these only keep the list of those at work.
SUBAGENT_EVENTS = ("SubagentStart", "SubagentStop")


def has_subagent(tasks):
    """Whether Stop's list of background tasks includes a subagent."""
    return isinstance(tasks, list) and any(
        isinstance(t, dict) and t.get("type") == "subagent" for t in tasks)


def command_words(task):
    """What a background command does, in Claude's words, or "".

    Never the command itself, which may hold a secret.
    """
    said = task.get("description")
    if not isinstance(said, str) or said == task.get("command"):
        return ""
    return " ".join(said.split())[:MAX_COMMAND]


def background_now(payload, prior, pid):
    """What still runs in the background after this event: the subagents, as {id: type}, and
    what each command does.

    Stop lists them all, which drops any whose end was never reported.
    """
    event, tasks = payload.get("hook_event_name"), payload.get("background_tasks")
    if event == "Stop" and isinstance(tasks, list):
        tasks = [t for t in tasks if isinstance(t, dict)]
        return {"subagents": {t["id"]: str(t.get("agent_type") or "") for t in tasks
                              if has_subagent([t]) and isinstance(t.get("id"), str)},
                "commands": [command_words(t) for t in tasks if t.get("type") == "shell"
                             and t.get("status", "running") == "running"]}
    # They don't outlive the process.
    if event == "SessionStart" or prior.get("pid") != pid:
        return {"subagents": {}, "commands": []}
    return {"subagents": prior.get("subagents", {}), "commands": prior.get("commands", [])}


def cut(text, limit):
    """Text on one line, and no longer than the limit."""
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def question(reply):
    """What a reply's last paragraph asks, as its card shows it, or "".

    A question mark in code, a link or a quote isn't Claude asking, so those are hidden
    while looking for one.
    """
    if not isinstance(reply, str):
        return ""
    text = re.sub(r"```.*?```", "", reply, flags=re.S).replace("\0", "")
    last = re.split(r"\n\s*\n", text.strip())[-1]
    last = re.sub(
        r'`[^`\n]*`|\[[^][\n]*\]\([^()\n]*\)|https?://\S+|"[^"\n]*"|“[^”\n]*”',
        lambda m: m.group().replace("?", "\0"), last)
    if "?" not in last:
        return ""
    # The card shows plain text: no list marks, link addresses, bold or code marks.
    # A line that starts with no such mark goes on with the sentence above it.
    mark = r"\s*(?:[-*+]|#+|>|\d+[.)])\s+"
    last = re.sub(r"\n(?!%s)" % mark, " ", last)
    last = re.sub("^" + mark, "", last, flags=re.M)
    last = re.sub(r"\[([^][\n]*)\]\([^()\n]*\)", r"\1", last)
    last = re.sub(r"\*\*|`", "", last)
    sentences = re.split(r"(?<=[.!?:])\s+|\n+", last)
    at = max(i for i, s in enumerate(sentences) if "?" in s)
    asked = sentences[at]
    if at and len(sentences[at - 1]) + 1 + len(asked) <= SHORT_ASK:
        asked = sentences[at - 1] + " " + asked
    return cut(asked.replace("\0", "?"), MAX_ASK)


# What Claude does with a tool, and what it asks for when that needs permission.
FILE_TOOLS = {"Edit": ("Editing", "edit"), "Write": ("Writing", "write"),
              "NotebookEdit": ("Editing", "edit"), "Read": ("Reading", "read")}
OTHER_TOOLS = {
    "Grep": ("Searching the code", "Wants to search the code"),
    "Glob": ("Looking for files", "Wants to look for files"),
    "WebSearch": ("Searching the web", "Wants to search the web"),
    "Agent": ("Handing work to a subagent", "Wants to start a subagent"),
    "Task": ("Handing work to a subagent", "Wants to start a subagent"),
    "ExitPlanMode": ("Showing you its plan", "Its plan is ready for you to review"),
}
# Only here is `description` Claude's own words about the call. In other tools it can be
# content, such as the text of a ticket.
COMMAND_TOOLS = ("Bash", "PowerShell", "Monitor")
PERMISSION = "Needs your permission"


def tool_words(payload):
    """(the step, what it asks, why it needs the user) for a tool call.

    Never the command, a whole path or an address, which may hold a secret.
    """
    name = payload.get("tool_name")
    name = name if isinstance(name, str) and name else "a tool"
    given = payload.get("tool_input")
    given = given if isinstance(given, dict) else {}

    def text(field):
        return given[field] if isinstance(given.get(field), str) else ""

    if name in COMMAND_TOOLS:
        said = cut(text("description"), MAX_COMMAND)
        return ((said, said, PERMISSION + " to run a command") if said
                else ("Running a command", "Wants to run a command", PERMISSION))
    if name == "AskUserQuestion":
        asked = given.get("questions")
        first = asked[0] if isinstance(asked, list) and asked else {}
        words = first.get("question") if isinstance(first, dict) else ""
        return ("Asking you a question",
                cut(words, MAX_ASK) if isinstance(words, str) else "", "")
    if name in FILE_TOOLS:
        doing, do = FILE_TOOLS[name]
        path = cut(os.path.basename(text("file_path") or text("notebook_path")), MAX_COMMAND)
        return "%s %s" % (doing, path or "a file"), "Wants to %s %s" % (do, path or "a file"), PERMISSION
    if name in OTHER_TOOLS:
        doing, wants = OTHER_TOOLS[name]
        return doing, wants, "" if name == "ExitPlanMode" else PERMISSION
    # "mcp__github__create_issue" -> "create issue"
    tool = cut(name.split("__")[-1].replace("_", " "), MAX_COMMAND)
    return "Using " + tool, "Wants to use " + tool, PERMISSION


def failure_now(payload, prior):
    """Why the last turn failed, such as "rate limit", or "" if it didn't.

    Only Claude Code's own code for it: its other fields quote the error, which may hold
    anything. Kept until a turn starts or ends, as a tool's hook can finish after this one.
    """
    event = payload.get("hook_event_name")
    if event == "StopFailure":
        code = payload.get("error")
        known = isinstance(code, str) and re.fullmatch(r"[a-z_]{1,40}", code)
        return code.replace("_", " ") if known and code != "unknown" else "unknown error"
    return "" if event in TURN_STATE else prior.get("failure", "")


def words_now(payload, prior, state):
    """What the card says after this event: the step under way, and what Claude asks.

    Both stay until something replaces them. A subagent's tools aren't the session's own
    step, but a permission it needs is asked of the user all the same.
    """
    event = payload.get("hook_event_name")
    step, ask, need = (prior.get(k, "") for k in ("step", "ask", "need"))
    if event == "PermissionRequest":
        doing, ask, need = tool_words(payload)
        step = step if payload.get("agent_id") else doing
    elif event == "Stop":
        step = "Waiting for its subagent" if state == "running" else ""
        ask, need = question(payload.get("last_assistant_message")) if state == "asked" else "", ""
    elif event in TURN_STATE:
        step = ask = need = ""
    elif payload.get("agent_id"):
        pass
    elif event == "PreToolUse":
        # What is asked stays: this hook can finish after PermissionRequest's.
        step = tool_words(payload)[0]
    elif event == "PostToolBatch" and state != "asked":
        ask = need = ""
    return {"step": step, "ask": ask, "need": need}


def turn_start(event, prior, pid, now):
    """When the turn began, or 0. A prompt sent while Claude works joins its turn."""
    if event == "SessionStart" or prior.get("pid") != pid:
        return now if event == "UserPromptSubmit" else 0
    if event == "UserPromptSubmit" and prior.get("state") not in ("running", "waiting"):
        return now
    return prior.get("turn_ts", 0)


def turn_end(event, state, prior, pid, now):
    """When the last turn ended by itself, or 0: one is under way, or the user interrupted it."""
    if event in ("Stop", "StopFailure") and state != "running":
        return now
    if event in TURN_STATE or prior.get("pid") != pid:
        return 0
    return prior.get("finished_ts", 0)


def shown_prompt(prompt):
    """A prompt as its card shows it, or "" when it says too little to show.

    Claude Code puts a long paste in a block of its own, which is dropped: it may
    hold anything. Messages from Claude Code or another session use the same event
    as the user's own, but come wrapped in a tag.
    """
    if not isinstance(prompt, str):
        return ""
    text = re.sub(r'<pasted_content id="([^"]*)">.*?(?:</pasted_content id="\1">|\Z)',
                  " ", prompt, flags=re.S)
    text = " ".join(re.sub(r"\[Image #\d+\]", " ", text).split())
    if len(text) <= SHORT_PROMPT or re.match(r"<[a-z][\w-]*[ >]", text):
        return ""
    return cut(text, MAX_PROMPT)


def is_compaction(payload):
    """Whether this SessionStart only says that the conversation was compacted.

    The same process carries on, perhaps in the middle of a turn.
    """
    return (payload.get("hook_event_name") == "SessionStart"
            and payload.get("source") == "compact")


def new_state(payload, prior_state):
    """The state this event puts the session in, as far as the event can tell."""
    event = payload.get("hook_event_name")
    # Claude has replied but its subagent is still on the task, and will wake the
    # session when done. A background command doesn't count: it may never end.
    if event == "Stop" and has_subagent(payload.get("background_tasks")):
        return "running"
    if event == "Stop" and question(payload.get("last_assistant_message")):
        return "asked"
    if event in TURN_STATE:
        return TURN_STATE[event]
    if event == "Notification":
        state = NOTIFICATION_STATE.get(payload.get("notification_type"))
    else:
        state = MID_TURN_STATE.get(event)
    # A question stays open until the next prompt. Claude Code sends an idle
    # notification a minute later, and a tool's hook can finish after Stop's.
    if prior_state == "asked" and state in ("idle", "running"):
        return "asked"
    return state or prior_state or "idle"


def is_redundant_heartbeat(payload, state, prior, now):
    return (payload.get("hook_event_name") in ("PreToolUse", "PostToolBatch")
            and state == prior.get("state") == "running"
            and now - prior.get("ts", 0) < HEARTBEAT_SECONDS
            and all(prior.get(k, "") == v for k, v in words_now(payload, prior, state).items()))


def has_news(payload, state, prior, now):
    """Whether this event changes anything worth writing.

    A compaction doesn't. Writing the record anyway would make it newer than a
    registry status it hasn't taken into account, and the builder would ignore that.
    """
    if is_compaction(payload):
        return False
    return not is_redundant_heartbeat(payload, state, prior, now)


def may_write(event, prior, pid):
    """Whether this event may still change the record.

    `--resume` reuses the session id, so successive processes share one record,
    and a hook from the old process can land after the new one has started.
    SessionStart is how a process claims the record, so it always may.
    """
    if event == "SessionStart":
        return True
    # `ended` is terminal: a hook that was in flight when the session exited must
    # not bring it back.
    if prior.get("state") == "ended":
        return False
    # The process running this hook is alive. If the record names a different
    # process that is alive too, that one owns it and this event is from an older
    # generation. Letting it through would put the old pid back, and the old
    # SessionEnd would then match it and end a live session.
    owner = prior.get("pid", "")
    return not (owner and pid and owner != pid
                and status_io.pid_alive(owner) is True)


def is_overtaken(event, prior, pid, began_ms):
    """Whether a later event that started or ended a turn was saved before this one.

    Without this, a Stop that finishes after the hook of the next prompt leaves a working
    session on Idle, newer than what the registry says.
    """
    return (event in TURN_STATE and prior.get("pid") == pid
            and 0 < prior.get("turn_event_ms", 0) - began_ms < MAX_LATE_MS)


def update_record(path, payload, pid, began):
    """Apply one event to the session's record. Returns whether it was written."""
    sid, event = payload["session_id"], payload.get("hook_event_name", "")
    prior = status_io.clean_record(status_io.load(path))
    state = new_state(payload, prior.get("state"))
    if not has_news(payload, state, prior, time.time()):
        return False             # the common case: skip before doing any real work

    # A scratch cwd says nothing about the repo, and writing it would lose the
    # real one, which nothing can recover once the session has ended. SessionStart
    # always has the real cwd, so there is a good earlier value to keep.
    cwd, claude_dir = payload.get("cwd") or os.getcwd(), status_io.claude_dir()
    if status_io.is_scratch_path(cwd, claude_dir):
        cwd = prior.get("cwd") or cwd
    repo, branch, worktree = (("", "", "") if status_io.is_scratch_path(cwd, claude_dir)
                              else status_io.git_info(cwd))

    with status_io.record_lock(path):
        prior = status_io.clean_record(status_io.load(path))
        now = int(time.time())
        state = new_state(payload, prior.get("state"))
        if not pid and event != "SessionStart":
            pid = prior.get("pid", "")       # found by the engine
        began_ms = int(began * 1000)
        if (not has_news(payload, state, prior, now)
                or not may_write(event, prior, pid)
                or is_overtaken(event, prior, pid, began_ms)):
            return False
        # A fresh record, so ended_ts goes: a session that fires a hook hasn't ended.
        # The builder works out the name, the origin and the start time. A resumed session
        # is a new process, perhaps in another app.
        same = prior if prior.get("pid") == pid else {}
        prompt = (event == "UserPromptSubmit" and shown_prompt(payload.get("prompt"))
                  or prior.get("prompt", ""))
        status_io.atomic_write(path, {
            "sid": sid, "short": sid[:8],
            "repo": repo, "branch": branch, "worktree": worktree,
            "state": state, "event": event, **words_now(payload, prior, state),
            "failure": failure_now(payload, prior),
            "turn_ts": turn_start(event, prior, pid, now),
            "finished_ts": turn_end(event, state, prior, pid, now),
            "prompt": prompt, "name": prior.get("name", ""),
            "origin": same.get("origin", ""), "started": same.get("started", ""),
            **background_now(payload, prior, pid),
            "turn_event_ms": began_ms if event in TURN_STATE else same.get("turn_event_ms", 0),
            "pid": pid, "cwd": cwd, "ts": now, "source": "hook", "platform": sys.platform,
            "claude_dir": claude_dir,
        })
    return True


def save_compaction(path, event, pid):
    """Note on the record that a compaction began or finished. Returns whether it did.

    `ts` stays as it was: a newer one would make the builder ignore a registry status
    this hook hasn't taken into account. The next event that writes drops both fields.
    """
    with status_io.record_lock(path):
        record = status_io.load(path)
        prior = status_io.clean_record(record)
        if not prior or not may_write(event, prior, pid):
            return False
        record[COMPACTION_FIELD[event]] = int(time.time())
        status_io.atomic_write(path, record)
    return True


def save_subagent(path, payload, pid):
    """Note on the record that a subagent started or stopped. Returns whether it did.

    Claude Code's own internal agents stop without having started, and are ignored.
    """
    event, agent = payload["hook_event_name"], payload.get("agent_id")
    with status_io.record_lock(path):
        record = status_io.load(path)
        prior = status_io.clean_record(record)
        if not prior or not isinstance(agent, str) or not may_write(event, prior, pid):
            return False
        running = dict(prior.get("subagents", {}))
        if event == "SubagentStart":
            running[agent] = str(payload.get("agent_type") or "")
        elif running.pop(agent, None) is None:
            return False
        record["subagents"] = running
        status_io.atomic_write(path, record)
    return True


def end_record(path, pid):
    """Mark the session ended, unless a newer process has claimed the record.

    With no pid on either side there is nothing to compare, and ending it is the
    safer default.
    """
    with status_io.record_lock(path):
        record = status_io.load(path)
        owner = str(record.get("pid") or "")
        if not record or (owner and pid and owner != pid):
            return
        record["state"] = "ended"
        record["ended_ts"] = int(time.time())
        status_io.atomic_write(path, record)


def handle(payload, pid, began=None):
    data_dir = status_io.resolve_data_dir()
    path = status_io.record_path(data_dir, payload.get("session_id"))
    if not path:
        return
    event = payload.get("hook_event_name")
    if event == "SessionEnd":
        end_record(path, pid)
    elif event in COMPACTION_FIELD:
        if not save_compaction(path, event, pid):
            return
    elif event in SUBAGENT_EVENTS:
        if not save_subagent(path, payload, pid):
            return
    elif not update_record(path, payload, pid, began or time.time()):
        return
    import rebuild       # only here: most tool events stop before this
    rebuild.shared(data_dir)


def main():
    try:
        handle(json.load(sys.stdin.buffer), os.environ.get("CLAUDE_PID", ""), BEGAN)
    except Exception:
        # Never fail the session over its dashboard; `claude --debug` shows this.
        traceback.print_exc()


if __name__ == "__main__":
    main()
