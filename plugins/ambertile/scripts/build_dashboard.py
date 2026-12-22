"""Makes the dashboard page follow sessions.json.

rebuild.py calls it once that file is written. It writes two files next to it: sessions.js,
the same data as a script, as a browser blocks a page on disk from reading JSON, and
index.html, a copy of web/index.html, which draws it. How a session looks, its order and
its age are the page's job.
"""
import hashlib
import json
import os

import status_io

PAGE_SOURCE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "web", "index.html")


def install_page(data_dir):
    """Copy the page next to its data, if it changed. Returns its version."""
    with open(PAGE_SOURCE, encoding="utf-8") as fh:
        page = fh.read()
    path = status_io.out_html(data_dir)
    try:
        with open(path, encoding="utf-8") as fh:
            current = fh.read()
    except (OSError, ValueError):
        current = None
    if page != current:
        status_io.atomic_write_text(path, page)
    return hashlib.sha256(page.encode("utf-8")).hexdigest()[:12]


def build(data_dir):
    """Write the page and the sessions it draws."""
    with open(status_io.out_json(data_dir), encoding="utf-8") as fh:
        data = json.load(fh)
    # Page first: the data names the page version it needs.
    status_io.atomic_write_text(status_io.out_data(data_dir), "window.SESSIONS = "
                                + json.dumps({"page": install_page(data_dir), **data}) + ";\n")
