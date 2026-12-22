"""What the user chose, in <data-dir>/settings.json. Only this module reads or writes it.

The engine asks it how long to keep ended sessions. What only matters to whatever shows them,
such as the theme, the engine passes on without looking at it.
change_settings.py changes them.
"""
import os
import shlex

import status_io

# Claude Code deletes the conversation then, unless told otherwise.
MAX_KEPT_HOURS = status_io.DEFAULT_CLEANUP_DAYS * 24
THEMES = ("system", "light", "dark")
CHANGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "change_settings.py")
DEFAULTS = {"kept_hours": 24, "theme": "system"}


def settings_file(data_dir):
    return os.path.join(data_dir, "settings.json")


def read(data_dir):
    """Every setting, with a value that makes sense whatever is in the file."""
    path = settings_file(data_dir)
    saved = status_io.load(path)
    chosen = {**DEFAULTS, **saved}
    hours = chosen["kept_hours"]
    # A broken file must not delete what the user chose to keep.
    if type(hours) is not int or not 1 <= hours <= MAX_KEPT_HOURS or (
            not saved and os.path.exists(path)):
        hours = MAX_KEPT_HOURS
    theme = chosen["theme"] if chosen["theme"] in THEMES else DEFAULTS["theme"]
    return {"kept_hours": hours, "theme": theme}


def save(data_dir, **changes):
    path = settings_file(data_dir)
    with status_io.record_lock(path):
        status_io.atomic_write(path, {**read(data_dir), **changes})


def command(data_dir):
    """Changes them. The app adds what to change, such as `--theme dark`."""
    return "python3 %s --data-dir %s" % (shlex.quote(CHANGE), shlex.quote(data_dir))


def shown(data_dir):
    """What sessions.json says for whatever shows the sessions."""
    return {"theme": read(data_dir)["theme"], "settings": command(data_dir)}
