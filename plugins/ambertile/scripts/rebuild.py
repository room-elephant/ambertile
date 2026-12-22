"""Brings everything that shows the sessions up to date, one rebuild at a time.

sessions.py writes sessions.json, then build_dashboard.py makes the page follow it. Neither
knows about the other: the order is decided here.

The hook imports this, and so does change_settings.py. The command that stops a session runs it,
as no hook fires for a killed process.
"""
import argparse
import contextlib
import fcntl
import os

import build_dashboard
import sessions
import status_io


def build(data_dir, stopped=""):
    """Once, without the lock. If the page's part fails, sessions.json is already there."""
    sessions.update(data_dir, stopped)
    build_dashboard.build(data_dir)


def shared(data_dir):
    """For a hook: leaves the work to a rebuild already under way, which sees the flag."""
    open(_dirty(data_dir), "w").close()
    _finish(data_dir)


def now(data_dir, stopped=""):
    """For whoever needs the result: waits for a rebuild under way, then does its own.

    That one may have read the settings before they changed, so it must not finish last.
    """
    with _lock(data_dir):
        _lower(data_dir)
        build(data_dir, stopped)
    _finish(data_dir)       # for the hooks that found the lock taken


def _finish(data_dir):
    """Build until the flag stays down, unless someone else is at it.

    Looking again after letting go of the lock matters: a hook that raised the flag just
    before that found the lock taken and left.
    """
    while os.path.exists(_dirty(data_dir)):
        try:
            with _lock(data_dir, fcntl.LOCK_NB):
                if _lower(data_dir):
                    build(data_dir)
        except BlockingIOError:
            return


def _dirty(data_dir):
    return os.path.join(status_io.status_dir(data_dir), ".dirty")


def _lower(data_dir):
    """Take the flag down. False if it already was."""
    try:
        os.unlink(_dirty(data_dir))
    except FileNotFoundError:
        return False
    return True


@contextlib.contextmanager
def _lock(data_dir, flags=0):
    """The kernel drops the lock if its holder dies, so it can't go stale."""
    with open(os.path.join(status_io.status_dir(data_dir), ".rebuild.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | flags)
        yield


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir")
    parser.add_argument("--stopped", default="", metavar="PID")
    args = parser.parse_args()
    if args.stopped:
        sessions.wait_for_exit(args.stopped)
    now(status_io.resolve_data_dir(args.data_dir), args.stopped)


if __name__ == "__main__":
    main()
