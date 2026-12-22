#!/bin/bash
# For /ambertile:dashboard: the link to the page and, on a Mac without the app, how to get it.
cd "$(dirname "$0")" || exit
# As a proper address: a terminal would end the link at a space.
python3 -B -c 'import pathlib, status_io
print(pathlib.Path(status_io.out_html(status_io.resolve_data_dir())).as_uri())'
if [ "$(uname)" = Darwin ] && [ ! -d "/Applications/Ambertile.app" ] && [ ! -d "$HOME/Applications/Ambertile.app" ]; then
    echo
    echo 'Want it in your menu bar? Run `/ambertile:app`.'
fi
