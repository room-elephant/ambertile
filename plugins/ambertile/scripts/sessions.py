"""The engine: every session Claude Code runs, or ran lately, as plain data.

rebuild.py -> sessions.py -> sessions.json -> whatever shows the sessions.

Reads session status records from <data-dir>/session-status/ (keyed by session UUID),
written by hook.py as Claude Code's lifecycle hooks fire. Sessions in Claude Code's
own registry that no hook has reported yet get a record here, so every running
session has a card. Both use the session UUID, so there is nothing to reconcile.

What a session's state is and how to resume it are decided here. How sessions are
shown is up to what reads sessions.json: the macOS app, and build_dashboard.py for the page.

rebuild.py runs it, one rebuild at a time. Hooks still write records meanwhile, so every
change to one takes its lock.
"""
import calendar
import glob
import json
import os
import re
import shlex
import sys
import time
from collections import namedtuple

import settings
import status_io
from status_io import pid_alive

# There is no cutoff by age, and adding one would be wrong: a live session can go days
# without a hook. See the liveness section in CLAUDE.md.

LIVE_STATES = ("running", "waiting", "asked", "idle")

# Events that neither start nor end a turn. Their hooks can finish in any order, so the
# state they leave on a record is only a guess until the registry confirms it.
WITHIN_TURN = ("PreToolUse", "PermissionRequest", "PostToolBatch", "Notification")

# Claude keeps a subagent's description to a few words, but nothing enforces it.
MAX_SUBAGENT = 80

# Start times identify a process, so they must read the same wherever they are printed.
PS_ENV = {"LC_ALL": "C", "TZ": "UTC"}
# The same dates, but without C's way of writing an app's name that isn't plain ASCII.
TABLE_ENV = {"LC_ALL": "", "LC_TIME": "C", "LC_CTYPE": "en_US.UTF-8", "TZ": "UTC"}
PS_SECONDS = 5

# A pinned session says so when its conversation has this long left.
WARN_SECONDS = 5 * 86400

PIN = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pin_session.py")

# What the stop command ends with.
REBUILD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rebuild.py")


def pid_checks_reliable(sessions):
    """Whether a dead pid can be believed here.

    Where other processes are hidden, every pid looks dead and every session would be
    marked ended. One that reads alive shows that isn't the case.
    """
    for s in sessions:
        pid = s.get("pid")
        if pid and pid_alive(pid) is True:
            return True
    return False


Process = namedtuple("Process", "parent tty state started path")


def processes():
    """Every running process as {pid: Process}, or {} if `ps` is not allowed here."""
    out = status_io.output(["ps", "-axo", "pid=,ppid=,tty=,stat=,lstart=,comm="], PS_SECONDS,
                           env=dict(os.environ, **TABLE_ENV))
    rows = (line.split(None, 9) for line in out.splitlines())
    return {r[0]: Process(r[1], r[2], r[3], " ".join(r[4:9]), r[9])
            for r in rows if len(r) == 10}


def is_exiting(pid, procs):
    """Whether a process has exited but can't be removed yet.

    macOS keeps it while an app still holds its closed terminal, possibly for days,
    and os.kill says it is alive the whole time.
    """
    p = procs.get(str(pid))
    return bool(p) and ("E" in p.state or p.state.startswith("Z"))


def is_reused(pid, started, procs):
    """Whether another process now has this pid, going by when the first one started."""
    p = procs.get(str(pid))
    return bool(p and started) and p.started != started


def is_left_running(pid, kind, procs):
    """Whether a session outlived the terminal it was started in.

    Having no terminal is not enough: apps such as Obsidian run sessions without
    one. Here whatever started it is gone as well, or stuck exiting, so nothing is
    left to show it in.
    """
    p = procs.get(str(pid))
    return (bool(p) and p.tty == "??" and kind in ("", "interactive")
            and (p.parent == "1" or is_exiting(p.parent, procs)))


def is_known(pid, started, procs):
    """Whether the process with this pid is surely the session's, going by its start time."""
    p = procs.get(str(pid))
    return bool(p and started) and p.started == started


def arguments(pids):
    """The full command line of these processes, as {pid: text}.

    Only for telling processes apart. It may hold a secret, so never save, show or log it.
    """
    out = status_io.output(["ps", "-ww", "-o", "pid=,args=", "-p", ",".join(pids)], PS_SECONDS,
                           env=dict(os.environ, **TABLE_ENV)) if pids else ""
    rows = (line.split(None, 1) for line in out.splitlines())
    return {r[0]: r[1] for r in rows if len(r) == 2}


def command_processes(pid, started, procs):
    """The commands that a session runs, as [{"pid", "started"}], so that an app can wait for their end.

    Claude Code starts each in a shell of its own, from a snapshot of the user's shell. Its
    other children, such as MCP servers, can last as long as the session.
    """
    if not is_known(pid, started, procs):
        return []
    children = [p for p, process in procs.items() if process.parent == str(pid) and not is_exiting(p, procs)]
    lines = arguments(children)
    return [{"pid": int(p), "started": start_time(procs[p].started)} for p in children
            if "shell-snapshots" in lines.get(p, "")]


def start_time(started):
    """When a process started, in seconds since 1970, from what `ps` says in UTC."""
    return calendar.timegm(time.strptime(started, "%a %b %d %H:%M:%S %Y"))


def stop_command(pid, started):
    """A command that stops the process that started then, and nothing else if its pid was reused.

    Forced, because sessions in this state ignored a normal request to exit. The
    conversation is saved as it goes, so nothing is lost. It then rebuilds, as no hook
    fires for a killed process and the card would stay until another session did something.
    """
    env = " ".join("%s=%s" % kv for kv in PS_ENV.items())
    return ('[ "$(%s ps -o lstart= -p %s | xargs)" = "%s" ] && kill -9 %s; '
            "python3 %s --stopped %s"
            % (env, pid, started, pid, shlex.quote(REBUILD), pid))


def wait_for_exit(pid):
    """Give a process that was just killed up to two seconds to be gone."""
    for _ in range(20):
        if has_crashed(pid, processes(), use_pid=True):
            return
        time.sleep(0.1)


def origin(pid, procs):
    """The app a session was started from, e.g. "IntelliJ IDEA", or ""."""
    name, seen = "", set()
    pid = procs[str(pid)].parent if str(pid) in procs else ""
    while pid in procs and pid not in seen:
        seen.add(pid)
        path = procs[pid].path
        pid = procs[pid].parent
        if os.path.basename(path) == "air-session":
            return "JetBrains Air"      # has no terminal tab, unlike the IDE it is in
        # The outermost app: helpers are apps too, nested in the one the user knows.
        app = re.search(r"/([^/]+)\.app/", path)
        name = app.group(1) if app else name
    return name


def save_live(path, read, changes):
    """Save what was found out about a live session since its record was `read`.

    Its name and origin can't be looked up once it ends. The state is for the hook, which
    skips a tool event that changes nothing.
    """
    changes = {k: v for k, v in changes.items() if v and v != read.get(k)}
    if not changes:
        return
    try:
        with status_io.record_lock(path):
            record = status_io.load(path)
            now = status_io.clean_record(record)
            # It may have ended, or been resumed elsewhere, since it was read.
            if not now or now.get("state") == "ended" or now.get("pid") != read.get("pid"):
                return
            # A hook that wrote meanwhile knows better, and rebuilds after this.
            if any(now.get(k) != read.get(k) for k in ("state", "event", "ts")):
                changes.pop("state", None)
            record.update(changes)
            status_io.atomic_write(path, record)
    except OSError:
        pass    # the next rebuild finds it out again


def is_local(platform):
    """Whether a pid from there means anything here. A container can share ~/.claude."""
    return platform in ("", sys.platform)


def claude_dirs(records):
    """Every folder of Claude Code that a session was seen in, and the usual one.

    Whoever rebuilds may lack a session's CLAUDE_CONFIG_DIR, such as a stop command, or have
    another one. So each record says which it was.
    """
    found = [os.path.expanduser(status_io.DEFAULT_CLAUDE_DIR), status_io.claude_dir()]
    found += [s["claude_dir"] for _, s in records if os.path.isabs(s.get("claude_dir", ""))]
    return list(dict.fromkeys(found))


def harness_sessions(procs, folders, conversations):
    """Claude Code's own registry of running sessions, sessions/*.json in each of its folders,
    as {sessionId: {"pid", "started", "kind", "cwd", "name", "state": (state, since),
    "command": whether a background command is running, "local": whether it runs here,
    "claude_dir": the folder}}.

    `started` is "" unless the process table says the same. Once one entry agrees with it,
    one that doesn't was left by a crash and its pid belongs to another process by now.

    It lists every running session, including those that started before the plugin
    was installed. It is undocumented, so nothing may break without it: a missing
    or unreadable entry leaves only what the hooks recorded.
    """
    out, entries = {}, []
    for folder, path in [(folder, path) for folder in folders for path in glob.glob(
            os.path.join(glob.escape(folder), "sessions", "*.json"))]:
        entry = status_io.load(path)
        d = status_io.clean_text(entry, ("sessionId", "kind", "cwd", "procStart", "pidDomain"))
        started = " ".join(d.get("procStart", "").split())
        local = is_local(d.get("pidDomain", ""))
        agrees = local and is_known(entry.get("pid"), started, procs)
        entries.append((entry, d, started, agrees, local, folder))
    comparable = any(agrees for _, _, _, agrees, _, _ in entries)
    for entry, d, started, agrees, local, folder in entries:
        sid = d.get("sessionId")
        if comparable and local and is_reused(entry.get("pid"), started, procs):
            continue
        # A crash can leave its entry behind. Once resumed, the session has two.
        if not sid or sid in out and pid_alive(entry.get("pid")) is not True:
            continue
        out[sid] = {"pid": entry.get("pid"), "started": started if agrees else "",
                    "kind": d.get("kind", ""), "cwd": d.get("cwd", ""),
                    "name": status_io.session_name(entry, conversations),
                    "state": status_io.registry_state(entry),
                    "command": entry.get("status") == "shell", "local": local,
                    "claude_dir": folder}
    return out


def add_unreported(data_dir, harness, procs):
    """Write a record for each running session that no hook has reported yet. Returns them.

    A record rather than just a card, so that noticing a crash, keeping the ended
    card and resuming it all work as for any other session.
    """
    added = []
    for sid, entry in harness.items():
        pid, cwd = entry.get("pid"), entry.get("cwd")
        path = status_io.record_path(data_dir, sid)
        # A dead pid is an entry left by a crash, and would bring the session back each
        # time its ended record is pruned.
        if (not path or os.path.exists(path)
                or type(pid) is not int or not cwd or not entry["local"]
                or pid_alive(pid) is False or is_exiting(pid, procs)):
            continue
        repo, branch, worktree = status_io.git_info(cwd)
        state, since = entry["state"]
        with status_io.record_lock(path):
            if os.path.exists(path):
                continue             # its first hook got here meanwhile
            record = {
                "sid": sid, "short": sid[:8],
                "repo": repo, "branch": branch, "worktree": worktree,
                "state": state or "idle", "event": "",
                "name": entry["name"], "pid": str(pid), "cwd": cwd,
                "ts": int(since), "source": "registry", "platform": sys.platform,
                "claude_dir": entry["claude_dir"],
            }
            status_io.atomic_write(path, record)
        added.append((path, record))
    return added


def repo_from_default_name(name):
    """The repo in a default session name ("web-service-2d" -> "web-service"), or "".

    A last resort, for a record with no repo and no usable folder left to ask.
    """
    if not name:
        return ""
    m = re.fullmatch(r"(.+)-[A-Za-z0-9]{2}", name)
    return m.group(1) if m else ""


def true_state(state, event, ts, registry):
    """The state a session is in, given what its last event left on the record.

    Within a turn the registry decides. PreToolUse and PermissionRequest fire about 10ms
    apart, so the record may hold either one's state, and no hook fires at all when the
    user approves the prompt.

    An event that starts or ends a turn decides by itself, as the registry may not have
    caught up yet. After one, only a later change counts. `ts` is in whole seconds, hence
    the 1.

    The registry calls a session that asked something idle, so that isn't news.
    """
    registry_state, since = registry
    if not registry_state or state == "asked" and registry_state == "idle":
        return state
    return registry_state if event in WITHIN_TURN or since >= ts + 1 else state


def compaction(s, registry):
    """(whether the registry's `busy` is a compaction, whether that is still going on).

    The registry says `busy` for a compaction as it does for a turn, starting just before
    the hook. A cancelled one fires no hook, so only the registry tells that it is over.
    Once it has finished, `busy` can stay for a moment longer. Whole seconds, hence the 1.
    """
    began, finished = s.get("compact_ts", 0), s.get("compacted_ts", 0)
    registry_state, since = registry
    busy = registry_state == "running" and since < max(began, finished) + 1
    return busy, busy and began > finished


def apply_registry(s, entry):
    """Correct a record with what the registry says about its session, if anything."""
    for field in ("kind", "name"):
        if entry.get(field):
            s[field] = entry[field]
    # Without one, nothing could tell that the session crashed.
    if not s.get("pid") and type(entry.get("pid")) is int:
        s["pid"] = str(entry["pid"])
    cwd = entry.get("cwd")
    if cwd and cwd != s.get("cwd"):
        s["cwd"] = cwd
        # Ask git, as the hook does: a session can start inside a repo. Keep the hook's
        # branch and worktree: they are for the folder the session is in now.
        if not status_io.is_scratch_path(cwd, entry["claude_dir"]):
            s["repo"] = status_io.git_info(cwd)[0] or s.get("repo", "")
    if not s.get("repo"):
        s["repo"] = repo_from_default_name(s.get("name", ""))


def read_records(status_dir):
    """Every usable record as [(path, record)]."""
    paths = glob.glob(os.path.join(glob.escape(status_dir), "*.json"))
    records = [(path, status_io.clean_record(status_io.load(path))) for path in paths]
    return [(path, record) for path, record in records if record]


def corrected(record, harness, conversations):
    """A copy of a record, with what Claude Code's own files say about its session."""
    s = dict(record)
    apply_registry(s, harness.get(s.get("sid"), {}))
    s["conversation"] = conversations.get(s.get("sid"), "")
    return s


def has_crashed(pid, procs, use_pid, started=""):
    """Whether a session's process is gone, though no SessionEnd said so."""
    return bool(pid) and (is_exiting(pid, procs) or is_reused(pid, started, procs)
                          or use_pid and pid_alive(pid) is False)


def save_crash(path, pid, procs, ended_ts):
    """Mark a crashed session ended on disk, unless it was resumed since it was read."""
    try:
        with status_io.record_lock(path):
            record = status_io.load(path)
            started = status_io.clean_record(record).get("started", "")
            if (record and record.get("state") != "ended"
                    and str(record.get("pid") or pid) == pid
                    and has_crashed(pid, procs, True, started)):
                record["state"] = "ended"
                record["ended_ts"] = ended_ts
                status_io.atomic_write(path, record)
    except OSError:
        pass    # the card says ended all the same, and the next rebuild tries again


def ended_since(record, now):
    """When an ended session ended, as far as its record says."""
    return record.get("ended_ts") or record.get("ts") or now


def is_expired(record, now, hours, conversation):
    """Whether it ended too long ago: at its SessionEnd, or when its crash was noticed.

    A pinned one stays for as long as it can be resumed. If its conversation can't be found, that may
    be for a moment only, so it isn't deleted early.
    """
    if record.get("pinned_ts"):
        if conversation:
            return False
        hours = settings.MAX_KEPT_HOURS
    since = max(ended_since(record, now), record.get("unpinned_ts", 0))
    return now - since > hours * 3600


def with_pins(s, pins):
    """The session, with when the user pinned or unpinned it, which pins.json has and not the record.

    Nothing is pinned as far as a broken pins.json tells, but then nothing is deleted either.
    """
    sid = s.get("sid", "")
    s["pinned_ts"] = pins["pinned"].get(sid, 0) if pins else 0
    s["unpinned_ts"] = pins["unpinned"].get(sid, 0) if pins else 0
    return s


def delete_expired(path, now, hours, conversation, data_dir):
    """Delete an ended record that is too old, unless it was resumed or pinned since it was read.

    The pins' lock too, so that a session is not deleted just as it is pinned.
    """
    try:
        with status_io.record_lock(path), status_io.record_lock(status_io.pins_path(data_dir)):
            pins = status_io.read_pins(data_dir)
            record = with_pins(status_io.clean_record(status_io.load(path)), pins)
            if (pins is not None and record.get("state") == "ended"
                    and is_expired(record, now, hours, conversation)):
                os.remove(path)
    except OSError:
        pass    # kept too long rather than lost, until the next rebuild


def tidy_pins(data_dir):
    """Forget the pins of sessions whose record is gone."""
    try:
        with status_io.record_lock(status_io.pins_path(data_dir)):
            pins = status_io.read_pins(data_dir)
            if pins is None:
                return
            kept = {kind: {sid: when for sid, when in given.items()
                           if os.path.isfile(status_io.record_path(data_dir, sid))}
                    for kind, given in pins.items()}
            if kept != pins:
                status_io.write_pins(data_dir, kept)
    except OSError:
        pass    # a pin without a record does no harm


def keep_ended(path, s, now, hours, data_dir, pins):
    """Whether an ended session still gets a card. Deletes its record once too old."""
    s["ended_ts"] = ended_since(s, now)
    if pins is not None and is_expired(s, now, hours, s["conversation"]):
        delete_expired(path, now, hours, s["conversation"], data_dir)
        return False
    if s.get("pinned_ts"):
        s["cleanup_ts"] = cleanup_time(s, now)
    # Opened and closed without a word: there is nothing to resume. The record stays,
    # as the conversation can be saved just after the exit.
    return bool(s["conversation"])


def cleanup_time(s, now):
    """When Claude Code deletes the conversation, if that is soon, or 0.

    It goes by when the file last changed.
    """
    try:
        changed = os.path.getmtime(s["conversation"])
    except OSError:
        return 0
    at = int(changed) + status_io.cleanup_days(s.get("claude_dir") or status_io.claude_dir()) * 86400
    return at if at - now <= WARN_SECONDS else 0


def subagent_labels(s):
    """What each subagent at work is doing, or its type where that isn't known."""
    labels = []
    for agent, kind in s.get("subagents", {}).items():
        info = status_io.subagent_info(s["conversation"], agent)
        # Its SubagentStop is late, or never comes: none came when the user stopped it.
        if info.get("finished") is True or info.get("stoppedByUser") is True:
            continue
        text = status_io.clean_text(info, ("description",)).get("description", "")
        labels.append(" ".join(text.split())[:MAX_SUBAGENT] or kind or "subagent")
    return labels


def background_commands(s, entry, procs):
    """What a live session's commands do, in words, and those of their processes that are found.

    What each does was saved at the end of the last turn. Between turns the registry says
    whether any still runs, as one can end without a hook, and one started since that turn
    isn't on the list. Within a turn only the list is left, out of date at worst until the
    turn ends.
    """
    saved = s.get("commands", [])
    in_shell = entry.get("command", False)
    # Just after a turn the registry can still say `busy`, so its hook's own list counts too.
    look = in_shell or (s.get("event") == "Stop" and saved)
    found = command_processes(s.get("pid"), s.get("started", ""), procs) if look else []
    if s["state"] in ("asked", "idle"):
        saved = (saved or [""]) if in_shell or found else []
    return [c or "A command started after Claude's last reply" for c in saved], found


def complete_live(s, entry, procs):
    """Add what only the registry and the process table know about a live session."""
    pid = s.get("pid")
    state = s.get("state")
    s["state"] = state if state in LIVE_STATES else "idle"
    registry = entry.get("state", (None, 0))
    busy_compacting, s["compacting"] = compaction(s, registry)
    if not busy_compacting:
        s["state"] = true_state(s["state"], s.get("event"), s.get("ts", 0), registry)
    s["commands"], s["processes"] = background_commands(s, entry, procs)
    s["agents"] = subagent_labels(s)
    # Unknown once the app has quit, so what was saved earlier stays.
    s["origin"] = origin(pid, procs) or s.get("origin", "")
    # Only if the process is surely this session: after a crash its pid can belong to any other.
    started = s.get("started", "")
    if is_left_running(pid, s.get("kind", ""), procs) and is_known(pid, started, procs):
        s["stop"] = stop_command(pid, started)
        resume = resume_command(s) if s["conversation"] else ""
        # Stopped first: two processes would be writing to the same conversation.
        s["resume"] = resume and s["stop"] + "; " + resume


def load_sessions(data_dir, hours, stopped=""):
    """Every session to show, as (live, ended).

    Also brings the records up to date: adds missing ones, corrects those of live
    sessions, marks crashed ones ended and deletes old ended ones.

    `stopped` is the pid that a stop command has just dealt with. It ran in the user's own
    terminal, so if that pid looks dead it is, even when no other session is alive.
    """
    now = time.time()
    status_dir = status_io.status_dir(data_dir)
    procs = processes()
    reports = read_records(status_dir)
    folders = claude_dirs(reports)
    conversations = status_io.conversations(folders)
    harness = harness_sessions(procs, folders, conversations)
    for folder in (data_dir, status_dir):
        status_io.delete_leftovers(folder)
    reports += add_unreported(data_dir, harness, procs)
    pins = status_io.read_pins(data_dir)
    records = [(path, read, with_pins(corrected(read, harness, conversations), pins))
               for path, read in reports]
    use_pid = pid_checks_reliable([s for _, _, s in records if is_local(s.get("platform", ""))])

    live, ended = [], []
    for path, read, s in records:
        pid = s.get("pid")
        local = is_local(s.get("platform", ""))
        table = procs if local else {}
        if s.get("state") != "ended" and local and has_crashed(
                pid, table, use_pid or pid == stopped, s.get("started", "")):
            # Ended now, as far as we know. The last hook can be days old, which would
            # delete the record before anyone could resume the session.
            s["state"], s["ended_ts"] = "ended", int(now)
            save_crash(path, pid, table, s["ended_ts"])
        if s.get("state") != "ended":
            entry = harness.get(s.get("sid"), {})
            if str(entry.get("pid")) == pid:
                s["started"] = entry["started"] or s.get("started", "")
            complete_live(s, entry, table)
            found = {k: s.get(k, "") for k in ("pid", "name", "origin", "started")}
            # Not over a question, which the registry doesn't know about: it can say
            # `busy` for a compaction just before the hook for that has written.
            if read.get("event") in WITHIN_TURN and read.get("state") != "asked":
                found["state"] = s["state"]
            save_live(path, read, found)
            live.append(s)
        elif keep_ended(path, s, now, hours, data_dir, pins):
            ended.append(s)
    tidy_pins(data_dir)

    live.sort(key=lambda s: s.get("sid", ""))     # a fixed order; the page sorts the cards
    ended.sort(key=lambda s: -s["ended_ts"])      # most recently ended first
    return live, ended


def is_default_name(name, folders):
    """Whether Claude Code made the name up ("<folder>-<2 chars>") rather than the user."""
    return any(f and name.startswith(f + "-")
               and re.fullmatch(r"[A-Za-z0-9]{2}", name[len(f) + 1:]) for f in folders)


def resume_command(s):
    """The command that reopens a session, or "" without its folder or id.

    Claude Code brings back the model and permission mode itself. A flag for either
    would override what the session was using. It only finds it in the folder it was saved in.
    """
    sid = s.get("sid", "")
    cwd = s.get("cwd", "")
    if not (sid and cwd):
        return ""
    folder = s.get("claude_dir", "")
    where = "" if status_io.is_default_claude_dir(folder) else f"CLAUDE_CONFIG_DIR={shlex.quote(folder)} "
    return f"cd {shlex.quote(cwd)} && {where}claude --resume {shlex.quote(sid)}"


def session_view(s):
    """The fields of one session worth showing."""
    repo = s.get("repo") or "?"
    name = s.get("name", "")
    ended = s["state"] == "ended"
    asking = s["state"] in ("waiting", "asked")
    working = s["state"] == "running" and not s.get("compacting")
    worktree = s.get("worktree", "")
    return {
        "short": s.get("short", ""),
        # For finding its tab. The page has no use for these.
        "sid": s.get("sid", ""),
        "pid": s.get("pid", ""),
        "cwd": s.get("cwd", ""),
        "repo": repo,
        "branch": s.get("branch", ""),
        "worktree": worktree,          # its folder, unless it is in the main checkout
        # An unnamed session's default name would only echo the repo or the worktree.
        "name": "" if is_default_name(name, (repo, worktree)) else name,
        "kind": s.get("kind", ""),
        "state": s["state"],
        "commands": s.get("commands", []) if not ended else [],
        # Only for keeping the Mac awake while they run. Empty during a turn, and when not found.
        "processes": s.get("processes", []) if not ended else [],
        "compacting": s.get("compacting", False),
        "agents": s.get("agents", []),
        "origin": s.get("origin", ""),
        # Only for a session that outlived its terminal.
        "stop": s.get("stop", ""),
        "prompt": s.get("prompt", ""),
        # What it asks the user, and why it can't go on without them.
        "ask": s.get("ask", "") if asking else "",
        "need": s.get("need", "") if s["state"] == "waiting" else "",
        "step": s.get("step", "") if working else "",
        # Why its last turn stopped. Without it, the session would look done.
        "failure": s.get("failure", "") if s["state"] == "idle" else "",
        "ts": s.get("ts", 0),
        # A turn that began before any hook reported it: the registry's time is in `ts`.
        "turnTs": s.get("turn_ts") or s.get("ts", 0),
        # Only an app's notifications need it, as the state can't tell an interrupted turn.
        "finishedTs": s.get("finished_ts", 0),
        "endedTs": s.get("ended_ts", 0),
        "pinned": bool(s.get("pinned_ts")),
        # Only for a pinned one that can soon no longer be resumed.
        "cleanupTs": s.get("cleanup_ts", 0),
        # Never a live session with a terminal: resuming it forks or conflicts with it.
        "resume": resume_command(s) if ended else s.get("resume", ""),
    }


def pin_command(data_dir):
    """Pins a session. The app adds its id, and `--off` to unpin it."""
    return "python3 %s --data-dir %s" % (shlex.quote(PIN), shlex.quote(data_dir))


def as_data(live, ended, hours):
    """What load_sessions returns, as plain data."""
    latest = max(live + ended, key=lambda s: s.get("ts", 0), default={})
    return {
        "builtAt": int(time.time()),
        "live": [session_view(s) for s in live if not s.get("stop")],
        "left": [session_view(s) for s in live if s.get("stop")],
        "ended": [session_view(s) for s in ended],
        "keptHours": hours,
        # Where the app connects the status line, as it has no CLAUDE_CONFIG_DIR to go by.
        "claudeDir": latest.get("claude_dir") or os.path.expanduser(status_io.DEFAULT_CLAUDE_DIR),
    }


def update(data_dir, stopped=""):
    """Work out every session and write them to sessions.json."""
    hours = settings.read(data_dir)["kept_hours"]
    data = {**as_data(*load_sessions(data_dir, hours, stopped), hours),
            "pin": pin_command(data_dir), **settings.shown(data_dir)}
    # Half an emoji is no valid text. Swift would refuse the whole file for it, not one card.
    text = json.dumps(data, ensure_ascii=False).encode("utf-8", "replace").decode("utf-8")
    status_io.atomic_write_text(status_io.out_json(data_dir), text)
