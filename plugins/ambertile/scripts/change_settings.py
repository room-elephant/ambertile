#!/usr/bin/env python3
"""Changes what the user chose, and shows it at once. The macOS app runs this, with the command
it finds in sessions.json and what to change, such as `--theme dark`.
"""
import argparse

import rebuild
import settings
import status_io


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data-dir")
    parser.add_argument("--kept-hours", type=int, choices=range(1, settings.MAX_KEPT_HOURS + 1),
                        metavar="HOURS", help="how long ended sessions are kept")
    parser.add_argument("--theme", choices=settings.THEMES)
    args = vars(parser.parse_args())
    data_dir = status_io.resolve_data_dir(args.pop("data_dir"))
    settings.save(data_dir, **{name: value for name, value in args.items() if value is not None})
    rebuild.now(data_dir)


if __name__ == "__main__":
    main()
