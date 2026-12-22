#!/usr/bin/env python3
"""Pins a session, so that it stays after it has ended, or unpins it, and shows that at once. The
macOS app runs this, with the command it finds in sessions.json and the session's id.
"""
import argparse
import os
import sys
import time

import rebuild
import status_io


def pin(data_dir, sid, on):
    """Save it in pins.json. False if there is no such session.

    Under the lock that the engine takes before it deletes a record, so that a session is never
    pinned just as it goes. Raises ValueError if pins.json is broken: writing it anew would lose
    the other pins.
    """
    path = status_io.record_path(data_dir, sid)
    if not path:
        return False
    with status_io.record_lock(status_io.pins_path(data_dir)):
        if not os.path.isfile(path):
            return False
        pins = status_io.read_pins(data_dir)
        if pins is None:
            raise ValueError("broken")
        now = int(time.time())
        pins["pinned" if on else "unpinned"][sid] = now
        # Unpinned, one that ended long ago would be deleted at once, perhaps after a slip of the mouse.
        pins["unpinned" if on else "pinned"].pop(sid, None)
        status_io.write_pins(data_dir, pins)
    return True


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir")
    parser.add_argument("--off", action="store_true", help="unpin it")
    parser.add_argument("sid")
    args = parser.parse_args()
    data_dir = status_io.resolve_data_dir(args.data_dir)
    try:
        found = pin(data_dir, args.sid, not args.off)
    except ValueError:
        sys.exit(status_io.pins_path(data_dir) + " can't be read, so it was left as it is.")
    rebuild.now(data_dir)
    sys.exit(0 if found else "There is no such session.")


if __name__ == "__main__":
    main()
