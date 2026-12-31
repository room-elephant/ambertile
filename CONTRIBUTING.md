# Contributing

**For a bug,** open an issue with your versions of macOS, Claude Code and the plugin, what you did and what the card showed.
Leave out anything private: the files in `~/.claude/ambertile-data` hold parts of your prompts.

**For a change:**

1. Read [`CLAUDE.md`](CLAUDE.md). It has the layout and the rules that break something when they are changed. The
   [design notes](docs/design-notes.md) say why each one is there.
2. Make it, with a test that fails without it. Only the page tests need an install.
3. Run `python3 -m unittest discover tests` and, if you touched the app, `tests/macos_app/test.sh`.
4. Raise `version` in `plugin.json`, as installs don't update without it, and add a line to the [changelog](CHANGELOG.md).
   A new feature raises the middle number, anything else the last.

`python3 tests/mock_dashboard.py` opens a dashboard with every kind of session on it, so you don't need real ones.

You can skip the design canvas that `CLAUDE.md` mentions. It is private, and the maintainer keeps it up to date.
