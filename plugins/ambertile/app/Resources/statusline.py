#!/usr/bin/env python3
"""Puts the bridge in front of the user's status line in Claude Code's settings.json, or takes it out.

    statusline.py connect|disconnect <Claude Code's folder>

Only the text of the statusLine entry is replaced, so the formatting and order of the rest of the
file survive. If it can't, it changes nothing, prints why and exits with 3. The app runs it.
"""
import json
import os
import shutil
import sys
import tempfile
import time
from json.decoder import scanstring

HOME = os.path.expanduser("~")
DATA_DIR = os.path.join(HOME, ".claude", "ambertile-usage")
CHAINED = os.path.join(DATA_DIR, "chained-command")
PREVIOUS = os.path.join(DATA_DIR, "previous-statusline.json")
BRIDGE = os.path.join(DATA_DIR, "statusline-bridge")
BRIDGE_SOURCE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "statusline-bridge")
KEPT_BACKUPS = 5
COMMAND = "~/.claude/ambertile-usage/statusline-bridge"


def is_bridge(status_line):
    return isinstance(status_line, dict) and status_line.get("command") == COMMAND


def members(text, start):
    """Yields (key, key_start, value_start, value_end) for the object at text[start]."""
    def skip(i):
        while text[i] in " \t\r\n":
            i += 1
        return i

    i = skip(start + 1)
    while text[i] != "}":
        key_start = i
        key, i = scanstring(text, i + 1)
        value_start = skip(skip(i) + 1)  # past the colon
        _, value_end = json.JSONDecoder().raw_decode(text, value_start)
        yield key, key_start, value_start, value_end
        i = skip(value_end)
        if text[i] == ",":
            i = skip(i + 1)


def find(text, key, start=None):
    matches = [m for m in members(text, text.index("{") if start is None else start) if m[0] == key]
    return matches[-1] if matches else None


def with_bridge(text):
    entry = find(text, "statusLine")
    if entry:
        _, _, start, end = entry
        command = find(text, "command", start) if text[start] == "{" else None
        if command:  # keep padding, refreshInterval and so on
            return text[:command[2]] + json.dumps(COMMAND) + text[command[3]:]
        return text[:start] + json.dumps({"type": "command", "command": COMMAND}) + text[end:]
    brace = text.index("{")
    comma = "," if json.loads(text) else ""
    value = json.dumps({"type": "command", "command": COMMAND})
    return text[:brace + 1] + '\n  "statusLine": ' + value + comma + text[brace + 1:]


def without_bridge(text, previous):
    _, key_start, start, end = find(text, "statusLine")
    if previous is not None:
        theirs = find(previous, "command", 0) if previous.startswith("{") else None
        if theirs:      # keep what else they changed meanwhile, such as padding
            _, _, start, end = find(text, "command", start)
            previous = previous[theirs[2]:theirs[3]]
        return text[:start] + previous + text[end:]
    # There was no statusLine before: remove the entry and one neighbouring comma.
    after = text[end:]
    if after.lstrip().startswith(","):
        return text[:key_start].rstrip() + after.lstrip()[1:]
    return text[:key_start].rstrip().rstrip(",") + after


def read(path):
    with open(path, encoding="utf-8", newline="") as file:
        return file.read()


def write_atomically(path, text, mode=0o600):
    """Replaces a file in one step. Follows symlinks, so a dotfiles link stays a link."""
    path = os.path.realpath(path)
    if os.path.exists(path):
        mode = os.stat(path).st_mode & 0o777
    descriptor, temp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".ambertile-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as file:
            file.write(text)
        os.chmod(temp, mode)
        os.replace(temp, path)
    except BaseException:
        os.unlink(temp)
        raise


def install_bridge():
    os.makedirs(os.path.join(DATA_DIR, "sessions"), mode=0o700, exist_ok=True)
    write_atomically(BRIDGE, read(BRIDGE_SOURCE))
    os.chmod(BRIDGE, 0o700)


def earlier():
    """What statusLine was before, as [its text, or None if there was none], or [] if unknown."""
    try:
        return [json.loads(read(PREVIOUS))["statusLine"]]
    except (OSError, ValueError, LookupError, TypeError):
        return []


def back_up(path):
    """Keep only the last few: settings.json can hold a key."""
    folder = os.path.join(DATA_DIR, "backups")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    shutil.copy(path, os.path.join(folder, time.strftime("settings-%Y%m%d-%H%M%S.json")))
    for name in sorted(os.listdir(folder))[:-KEPT_BACKUPS]:
        os.remove(os.path.join(folder, name))


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("connect", "disconnect"):
        sys.exit(__doc__)
    connecting, settings_file = sys.argv[1] == "connect", os.path.join(sys.argv[2], "settings.json")
    exists = os.path.exists(settings_file)
    old = read(settings_file) if exists else "{}\n"
    try:
        settings = json.loads(old)
    except ValueError:
        settings = None
    if not isinstance(settings, dict):
        fail("Claude Code\u2019s settings.json isn\u2019t valid JSON, so nothing was changed.")
    current = settings.get("statusLine")

    if connecting:
        if is_bridge(current):
            install_bridge()        # it may be missing, or from an older app
            return
        new = with_bridge(old)
        previous = old[slice(*find(old, "statusLine")[2:])] if "statusLine" in settings else None
    else:
        if not is_bridge(current):
            return                  # changed since, so it isn't ours to put back
        if not earlier():
            fail("Your earlier status line isn\u2019t known. Change statusLine in Claude Code\u2019s settings.json yourself.")
        new = without_bridge(old, earlier()[0])

    def others(text):
        return {k: v for k, v in json.loads(text).items() if k != "statusLine"}
    if others(new) != others(old):
        fail("This would change other settings of Claude Code too, so nothing was changed.")

    if exists:
        back_up(settings_file)
    if connecting:
        # Everything the bridge needs must be in place before Claude Code can run it.
        install_bridge()
        command = current.get("command") if isinstance(current, dict) else None
        write_atomically(CHAINED, command if isinstance(command, str) else "")
        write_atomically(PREVIOUS, json.dumps({"statusLine": previous}))
    if (read(settings_file) if exists else "{}\n") != old:
        fail("Claude Code\u2019s settings.json changed in the meantime, so nothing was changed. Try again.")
    write_atomically(settings_file, new)


def fail(why):
    """The app shows this line. With any other status it takes it that Python is missing."""
    sys.stdout.buffer.write(("\n" + why + "\n").encode())
    sys.exit(3)


if __name__ == "__main__":
    try:
        main()
    except UnicodeError:
        fail("Claude Code\u2019s settings.json isn\u2019t UTF-8 text, so nothing was changed.")
    except OSError as error:
        fail("Claude Code\u2019s settings.json wasn\u2019t changed. macOS says about %s: %s."
             % (error.filename or "a file", error.strerror))
