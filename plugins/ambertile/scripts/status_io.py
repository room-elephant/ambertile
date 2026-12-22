"""Path resolution and JSON I/O for the ambertile.

Single source of truth for WHERE state lives and HOW status JSON is read and
written. The other scripts import it.
"""
import contextlib
import fcntl
import glob
import json
import math
import os
import re
import subprocess
import tempfile
import time

DEFAULT_CLAUDE_DIR = "~/.claude"
DEFAULT_CLEANUP_DAYS = 30

# Far longer than any write takes.
LEFTOVER_SECONDS = 3600

# Answers in milliseconds, except on a network drive that is gone. Claude Code sets no limit
# on an async hook, and a rebuild that never ends would stop every later one.
GIT_SECONDS = 3


def resolve_data_dir(cli_arg=None):
    """The data dir, created if needed: one fixed place unless a flag overrides it.

    Not CLAUDE_PLUGIN_DATA: only hooks have it, so /ambertile:dashboard would look somewhere else.
    """
    d = os.path.abspath(os.path.expanduser(cli_arg or "~/.claude/ambertile-data"))
    os.makedirs(os.path.join(d, "session-status"), exist_ok=True)
    return d


def status_dir(data_dir):
    return os.path.join(data_dir, "session-status")


def record_path(data_dir, sid):
    """Where the record of a session is, or "" if its id can't be a file name."""
    if not isinstance(sid, str) or not re.fullmatch(r"[\w-]{1,64}", sid, re.ASCII):
        return ""
    return os.path.join(status_dir(data_dir), sid + ".json")


def pins_path(data_dir):
    """The sessions the user pinned. Only pin_session.py writes it, and the engine tidies it."""
    return os.path.join(data_dir, "pins.json")


def read_pins(data_dir):
    """{"pinned": {sid: when}, "unpinned": {sid: when}}, or None if the file is there but broken.

    A broken file must not count as "nothing pinned", or the engine would delete the pinned sessions.
    One bad entry costs only itself.
    """
    path = pins_path(data_dir)
    if not os.path.exists(path):
        return {"pinned": {}, "unpinned": {}}
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(d, dict):
        return None
    pins = {}
    for kind in ("pinned", "unpinned"):
        given = d.get(kind) if isinstance(d.get(kind), dict) else {}
        pins[kind] = {}
        for sid, when in given.items():
            try:
                pins[kind][sid] = int(float(when))
            except (TypeError, ValueError, OverflowError):
                pass    # one bad entry costs only its own pin
    return pins


def write_pins(data_dir, pins):
    """Only inside `record_lock(pins_path(data_dir))`, with the pins read there."""
    atomic_write_text(pins_path(data_dir), json.dumps(pins, indent=1, sort_keys=True) + "\n")


def out_html(data_dir):
    return os.path.join(data_dir, "index.html")


def out_data(data_dir):
    return os.path.join(data_dir, "sessions.js")


def out_json(data_dir):
    return os.path.join(data_dir, "sessions.json")


def load(path):
    """The JSON object in a file, or {} if it is missing, broken or not an object."""
    try:
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError, RecursionError):
        return {}
    return d if isinstance(d, dict) else {}


def atomic_write_text(path, text):
    """Write text to path in one step, so a reader never sees half a file.

    The temp file needs a name of its own, as several writers can run at once, and has
    to be in the same folder for the replace to be atomic. Every write goes through here.
    """
    d = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp = tempfile.mkstemp(dir=d, prefix=os.path.basename(path) + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        # Never leave a stray temp behind on failure (disk full, encoding error).
        try:
            os.unlink(tmp)
        except OSError:
            pass    # the first error is the one to report
        raise


def atomic_write(path, obj):
    """Write obj to path as JSON, atomically."""
    atomic_write_text(path, json.dumps(obj))


@contextlib.contextmanager
def record_lock(path, timeout=2.0):
    """Let one writer at a time change the files in a folder. Every writer takes it.

    Read inside it too: a decision made on an earlier read is already stale.

    After `timeout` it goes ahead without the lock, as losing an update is worse than a
    rare overlap. The lock file is never deleted, or two writers could each lock their own.
    The kernel drops the lock if its holder dies, so it can't go stale.
    """
    deadline = time.monotonic() + timeout
    with open(os.path.join(os.path.dirname(path), ".lock"), "a") as lock:
        while True:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.02)
        yield


def delete_leftovers(folder):
    """Delete what a writer killed halfway left behind, as it can hold a prompt."""
    for path in glob.glob(os.path.join(glob.escape(folder), "*.tmp")):
        try:
            if time.time() - os.path.getmtime(path) > LEFTOVER_SECONDS:
                os.unlink(path)
        except OSError:
            pass    # another rebuild deleted it, or the next one will


def output(args, timeout, **kw):
    """What a program prints, or "" if it is missing, fails or takes too long."""
    try:
        p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, encoding="utf-8", errors="replace", **kw)
    except (OSError, ValueError):      # no such program, or an argument it can't take
        return ""
    try:
        out = p.communicate(timeout=timeout)[0]
    except subprocess.TimeoutExpired:
        # Not waited for: one stuck on a network drive that is gone may never end.
        p.kill()
        p.stdout.close()
        return ""
    return out if p.returncode == 0 else ""


def claude_dir():
    """The folder Claude Code keeps its own files in, as far as this process can tell.

    Only a hook has its session's CLAUDE_CONFIG_DIR, so it saves this on the record.
    """
    return os.path.abspath(os.path.expanduser(
        os.environ.get("CLAUDE_CONFIG_DIR") or DEFAULT_CLAUDE_DIR))


def cleanup_days(folder):
    """After how many days without a change Claude Code deletes a conversation in this folder."""
    days = load(os.path.join(folder, "settings.json")).get("cleanupPeriodDays")
    return days if type(days) is int and days > 0 else DEFAULT_CLEANUP_DAYS


def is_default_claude_dir(folder):
    return not folder or (os.path.realpath(folder)
                          == os.path.realpath(os.path.expanduser(DEFAULT_CLAUDE_DIR)))


def is_scratch_path(cwd, folder):
    """Whether cwd is in Claude's own folder, where a hook's cwd transiently lands
    (e.g. ~/.claude/projects/.../tool-results). Those name no repo."""
    return cwd.startswith(os.path.join(folder, ""))


def git_info(cwd):
    """(repo, branch, worktree) for a directory; outside git, the repo is its basename.

    The repo is the main one even in a linked worktree, whose own folder is `worktree`:
    "" in the main checkout.
    """
    def git(*args):
        return output(["git", "-C", cwd, *args], GIT_SECONDS).strip()

    found = git("rev-parse", "--show-toplevel", "--git-dir", "--git-common-dir").splitlines()
    if len(found) != 3:
        return os.path.basename(cwd), "", ""
    folder = os.path.basename(found[0])
    branch = git("branch", "--show-current")
    # Either can be relative to cwd. Only a linked worktree has two different ones.
    own, common = (os.path.realpath(os.path.join(cwd, d)) for d in found[1:])
    if own == common:
        return folder, branch, ""
    # .../repo/.git, or a bare .../repo.git
    parent, name = os.path.split(common)
    repo = os.path.basename(parent) if name.startswith(".") else re.sub(r"\.git$", "", name)
    return repo, branch, folder


def pid_alive(pid):
    """True = alive and ours, False = no such process, None = can't tell.

    A process we don't own is None, not True: the sandbox refuses the check for all of
    them, so it says nothing. Nor does a live pid prove its session is (see CLAUDE.md).
    """
    try:
        os.kill(int(pid), 0)
        return True
    except (ValueError, TypeError, OverflowError):
        return None    # not a usable pid
    except ProcessLookupError:
        return False
    except PermissionError:
        return None


TEXT_FIELDS = ("sid", "short", "repo", "branch", "worktree", "state", "event", "pid", "cwd",
               "prompt", "name", "origin", "started", "step", "ask", "need", "failure", "platform",
               "claude_dir")
NUMERIC_FIELDS = ("ts", "ended_ts", "turn_ts", "finished_ts", "compact_ts", "compacted_ts",
                  "turn_event_ms")


def clean_text(d, fields):
    """Copy of d in which each of `fields` is valid text or absent."""
    out = dict(d)
    for field in fields:
        v = out.pop(field, None)
        if isinstance(v, str):
            # A lone surrogate is valid JSON but can't be written to the page.
            out[field] = v.encode("utf-8", "replace").decode("utf-8")
    return out


def clean_record(d):
    """Give every field the hook and the builder use the type they expect.

    Done once, as a record is read, so that one edited by hand costs at most its own
    card and never the whole page.
    """
    if type(d.get("pid")) is int:
        d = dict(d, pid=str(d["pid"]))     # written as a number, still a pid
    out = clean_text(d, TEXT_FIELDS)
    for field in NUMERIC_FIELDS:
        if field in out:
            try:
                out[field] = int(float(out[field]))
            except (TypeError, ValueError, OverflowError):
                out[field] = 0     # includes the blank "not ended" placeholder
    if "subagents" in out:
        agents = out["subagents"] if isinstance(out["subagents"], dict) else {}
        out["subagents"] = clean_text({k: v for k, v in agents.items()
                                       if isinstance(v, str)}, agents)
    if "commands" in out:
        commands = out["commands"] if isinstance(out["commands"], list) else []
        out["commands"] = [clean_text({"c": c}, ("c",)).get("c", "") for c in commands]
    return out


# `shell`: the turn is over, but a command Claude started is still running.
REGISTRY_STATE = {"busy": "running", "waiting": "waiting", "idle": "idle",
                  "shell": "idle"}


TITLE_SEARCH_BYTES = 256 * 1024


def conversations(folders):
    """Every conversation saved in these folders of Claude Code, as {session id: path}.

    Listed once for each rebuild: looking for each session's own read every project's folder
    again and again.
    """
    return {os.path.splitext(os.path.basename(path))[0]: path for folder in folders
            for path in glob.glob(os.path.join(glob.escape(folder), "projects", "*", "*.jsonl"))}


def subagent_info(conversation, agent):
    """What Claude Code saved about a subagent of the session with this conversation, or {}.

    Written before SubagentStart fires. Undocumented, like the registry.
    """
    if not conversation or not re.fullmatch(r"[\w-]{1,64}", agent, re.ASCII):
        return {}             # the id becomes part of a file name
    return load(os.path.join(os.path.splitext(conversation)[0], "subagents",
                             "agent-%s.meta.json" % agent))


def saved_title(conversation):
    """The title Claude Code gave a session, from the end of its conversation, or "".

    It is written again and again as the conversation grows, so the last part is
    enough; the whole file can be many MB.
    """
    try:
        with open(conversation, "rb") as fh:
            fh.seek(max(0, os.path.getsize(fh.name) - TITLE_SEARCH_BYTES))
            lines = fh.read().splitlines()
    except OSError:
        return ""
    for line in reversed(lines):
        if b'"ai-title"' not in line:
            continue
        try:
            d = json.loads(line)
        except (ValueError, RecursionError):
            continue
        if isinstance(d, dict) and d.get("type") == "ai-title":
            title = clean_text(d, ("aiTitle",)).get("aiTitle")
            if title:
                return title
    return ""


def session_name(entry, conversations):
    """What to call the session of a registry entry, or "".

    Resuming a session resets its registry name to a default like "services-70",
    but the title it had is still in the conversation.
    """
    d = clean_text(entry, ("sessionId", "name"))
    title = ""
    if entry.get("nameSource") == "derived":
        title = saved_title(conversations.get(d.get("sessionId"), ""))
    return title or d.get("name", "")


def registry_state(entry):
    """(state, since) from a registry entry, or (None, 0) if it doesn't say.

    The registry is undocumented, so an unknown status means "can't tell", never a guess.
    """
    status = entry.get("status")
    state = REGISTRY_STATE.get(status) if isinstance(status, str) else None
    try:
        since = float(entry.get("statusUpdatedAt")) / 1000
    except (TypeError, ValueError, OverflowError):
        return None, 0
    return (state, since) if state and math.isfinite(since) else (None, 0)
