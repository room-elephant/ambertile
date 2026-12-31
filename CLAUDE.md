# Working on this plugin

The rules that look like details but break something when changed. Two files hold the rest:

- **[`docs/how-it-works.md`](docs/how-it-works.md): what happens, and when.** Read it before changing the hook,
  the engine or the page. Update it in the same change when the flow, the states or what Claude Code reports
  change, as no test checks it. Keep function names out of it.
- **[`docs/design-notes.md`](docs/design-notes.md): why it is like this, and what was already tried.** Read the
  sections on the same subject before changing or removing a rule, and before changing how the page looks.
  A new rule goes here in a line or two; its evidence goes there.

`README.md` gets a new user started, and [`docs/guide.md`](docs/guide.md) tells what everything on the screen means. Update them in
the same change when what the user sees changes, and keep details out of the README.

**[The design canvas](https://claude.ai/artifact/KQwGWPiS9kTq1anMHTR5rK)** has the drawings, and is private to its owner.
A change to how something looks or works goes there too, in the same task. Its pages:

- **Dashboard:** all that comes from `index.html`, in a browser, in the app's window and in its panel. They share one
  drawing of a session, `Card`, so change it there.
- **macOS app:** what only the app has: the menu bar, clicking a session, Claude's limits, Settings and the notifications.
- **How it works:** the flow, function by function. If it differs from `docs/how-it-works.md`, the doc is right.

## Layout

```
LICENSE, SECURITY.md, CONTRIBUTING.md
CHANGELOG.md                            what changes for the user: a line or two with every new version
.claude-plugin/marketplace.json         what `/plugin marketplace add` reads
docs/
├── guide.md                            what the user sees, and what is saved
├── how-it-works.md                     the flow, the states, what Claude Code reports
├── design-notes.md                     why the rules below exist, and what was tried
├── demo.gif                            the README's pictures, all with the mock dashboard's sessions. In this one all but
│                                       the panel is drawn
├── app.png                             in this one the menu bar and the notifications are drawn
└── dashboard.png
plugins/ambertile/
├── .claude-plugin/plugin.json          raise `version` with every plugin change, or installs won't update
├── hooks/hooks.json                    lifecycle events → hook.py (async)
├── commands/
│   ├── dashboard.md                    prints the link to the page, and on a Mac how to get the app
│   └── app.md                          installs the app, or updates it
├── app/                                the menu bar app: `install.sh` builds it and puts it in Applications
├── web/index.html                      the page: styles + the code that draws the sessions
└── scripts/
    ├── hook.py                         hook entry point: event → record on disk
    ├── rebuild.py                      one rebuild at a time: sessions.py, then build_dashboard.py
    ├── status_io.py                    paths, record I/O, registry access
    ├── sessions.py                     the engine: records + registry → sessions.json
    ├── settings.py                     what the user chose
    ├── change_settings.py              changes it; the app runs this
    ├── pin_session.py                  pins a session or unpins it; the app runs this
    ├── build_dashboard.py              the page's builder: sessions.json → sessions.js + index.html
    └── dashboard-link.sh               what `/ambertile:dashboard` prints
tests/                                  kept out of the plugin folder, which is installed whole
├── plugin_paths.py                     finds the plugin and makes its scripts importable
├── test_hook.py                        hook → disk, including overlapping hooks
├── test_status_io.py
├── test_build_dashboard.py             the engine and the page output
├── test_settings.py
├── test_pin_session.py
├── test_app_install.py                 what `/ambertile:dashboard` prints, and when the app can't be installed
├── macos_app/test.sh                   the app's code, all but what needs a click; needs a Mac
├── test_statusline.py                  the app's status line step, and the script that connects it
├── requirements.txt                    the versions of Playwright and what it needs
├── test_page.py                        the page in Chrome, or in WebKit; needs Playwright
├── mock_dashboard.py                   opens a dashboard with every use case on it
└── test_mock_dashboard.py              fails when a state or field has no case there
```

- **`status_io.py` alone decides where state lives and how records are read and written.** Don't add a second
  path resolver or a second JSON writer.
- **`sessions.json` is the one source for everything that shows the sessions.** The app reads it, and
  `build_dashboard.py` makes the page's data from it. Neither reads the records or the registry, and
  `sessions.py` never knows about HTML or who reads the file. Only `sessions.py` uses the registry to decide what a session is doing.
- **`settings.py` alone reads and writes `settings.json`.** The engine uses only what decides something about a
  session. What is about looks goes into `sessions.json` through `settings.shown()`, unseen by the engine.
- **To show sessions another way,** read `sessions.json`.

"The builder" below means `sessions.py` where it decides something about a session, and
`build_dashboard.py` where it writes the page.

## Testing a change

```bash
python3 -m unittest discover tests   # from the repo root; only test_page.py needs an install
```

- **Work in a copy.** The installed plugin can run straight from this folder, so unfinished edits reach the
  real dashboard.
- **Tests that build need a scratch `HOME`,** or the developer's own sessions turn up in them.
- **After changing `web/index.html`,** `pip install -r tests/requirements.txt` in a virtual environment and run the tests from
  there, or `test_page.py` is skipped. Run it with `PAGE_BROWSER=webkit` too, as the app uses that. Then run `python3 tests/mock_dashboard.py` and look at both themes and a
  narrow window, as no test judges looks.
- **When a card can show something new, add a case to the mock dashboard.** It sends events through the real
  hook and engine, and never writes a record or `sessions.js` itself.
- **Fake the process table** by giving `processes()` a made-up one, as `TestProcesses` does. Only a test that runs
  a copied stop command needs real processes: mark it `@macos_only`.
- **CI has three jobs** (`.github/workflows/tests.yml`): the engine tests without Playwright and the page tests in Chrome and WebKit, on Ubuntu
  24.04 with Python 3.9, and on a Mac the engine tests again, the app's own tests and its build.
- **Pin actions to a commit,** with the version in a comment, as the repo refuses any other. Dependabot updates both.
- **Check in a real session before relying on new hook or registry behaviour,** as it is undocumented. Add what
  you see to `docs/how-it-works.md`.
- **To load a new version,** run `claude plugin marketplace update ambertile-marketplace` and
  `claude plugin update ambertile@ambertile-marketplace` in a terminal, as the first only fetches the list. Then run
  `/reload-plugins` in every open session.

## Records

- **Every writer takes `record_lock`, and the read its decision depends on is inside the lock too.** Reading
  first and locking only to write brought ended sessions back. A new writer needs a test that it waits.
- **Slow work (`git`, the rebuild) stays outside the lock,** as other writers stop waiting after 2s.
- **One lock file for each folder, never deleted.** The kernel drops the lock of a writer that dies, so never break one.
- **Run other programs with `status_io.output`,** which has a time limit. Claude Code sets none on an async hook.
- **Writers change one field.** Only the hook replaces a whole record, and it carries over `prompt`, `origin`,
  `started`, `name`, `subagents`, `commands`, `step`, `ask`, `need`, `failure`, `turn_ts`,
  `finished_ts` and `turn_event_ms`. The builder creates a record only where none exists.
- **Files are replaced with `atomic_write_text`, never written in place.** Each write has its own temp file, in
  the same folder.
- **Every rebuild goes through `rebuild.py`,** which holds a `flock` on `.rebuild.lock`. A hook uses `shared()` and leaves
  its work to a rebuild under way, through the `.dirty` flag. Whoever needs the result uses `now()`, which waits. Check
  the flag again after releasing the lock, or an event is lost.
- **One bad record costs at most its own card.** Add a new field to `TEXT_FIELDS` or `NUMERIC_FIELDS` rather
  than checking types later, and catch `OverflowError` as well as `ValueError`. A blank `""` means not set.
- **The data lives in `~/.claude/ambertile-data`,** for every reader and writer. Don't use
  `CLAUDE_PLUGIN_DATA`, which only hooks get.
- **Claude Code's own files are in the folder that the record names,** as `CLAUDE_CONFIG_DIR` can move them and only a hook
  has it. Never read `~/.claude/sessions` or `projects` directly. Our data folder stays where it is.
- **The hook prints nothing and never fails.** Its stdout can reach the model. Errors go to stderr with exit 0.

## Which sessions are alive

**Never decide it from age, or from a live pid.** Live sessions went up to 314h without a hook, while unreachable
ones started at 93h. Don't add a cutoff.

| signal | what it tells you |
|---|---|
| `SessionEnd` | ended, but it only fires on a clean exit |
| `os.kill` → no such process | gone, if pid checks work here |
| `ps` state `E` or `Z` | exited, though macOS can't remove it yet and `os.kill` still succeeds |
| `os.kill` → no permission | **nothing:** a sandbox can refuse it for every other process |
| `os.kill` succeeds | some process has that pid, not that it is this session |
| `ps` start time differs from the saved one | gone, and its pid was reused |
| age of `ts` or the registry's `updatedAt` | **nothing** |

A record becomes `ended` in exactly two ways:

- **The hook's `SessionEnd`,** unless the record's pid belongs to a newer process.
- **The builder finds a crash:** its process is gone, stuck exiting, or another one has its pid.
  `ended_ts` is **now**, not the last `ts`.

Around that:

- **Anything that ends a session because `os.kill` finds no process needs `pid_checks_reliable()`.** Where other
  processes are hidden, every pid looks dead and every session would be ended.
- **Save a start time only once the registry and `ps` agree on it,** or a change in how either writes it would end
  every live session.
- **`--resume` reuses the session id,** so an old process's late event can land on a resumed session's record.
  Keep the pid checks in `end_record` and `may_write`.
- **A session left running without its terminal is live:** never mark it `ended`. No terminal alone proves
  nothing. The page offers the stop command, and the plugin never stops a session itself. Only the app does, for one
  without a terminal, when the user clicks Stop.
- **A command's arguments are only searched,** in `arguments`, to tell which process is a command. Never save, show or log them.
- **Offer to stop a process only if its start time is the one saved for the session.** Without that, the pid may be
  another program's.
- **The stop command compares the start time before its `kill -9`,** as a copied command can outlive its pid, and
  ends with a rebuild, as no hook fires for a killed process.
- **A session only the registry knows gets a record, not just a card.** Never for a dead pid, and never over an
  existing record.
- **A pid from another system says nothing here,** such as one in a container that shares `~/.claude`. Its record says
  where it is from.
- **A pinned session is never deleted while its conversation exists.** Only the user unpins one.
- **Pins live in `pins.json`, never in a record,** which the hook replaces. Only `pin_session.py` writes it, and the engine
  drops the pins of deleted records. Deleting a record takes its lock too, so a session isn't deleted as it is pinned.
- **A broken `pins.json` deletes nothing and is never written over,** as reading it as empty would delete the pinned sessions.
- **No ended card without a saved conversation.** The record stays, as the file can be written after the exit.

## What a card shows

### State

- **State is reported, never inferred from silence.** Don't add a running timeout.
- **Turn events decide by themselves;** after one, the builder uses a registry status only if it is newer.
  **Within a turn the registry decides,** however old its status is.
- **A turn event that began before the last one saved is dropped,** as hooks can finish in the wrong order.
- **An unknown status means "can't tell",** and the event decides.
- **The corrected state is saved, not only shown,** but never over `asked`.
- **Only `Stop` can tell that a reply is a question.** An idle status or notification must not replace `asked`.
- **A failed turn is a red label on an idle card,** not a state, and never amber. Save only the error's code.
- **A subagent counts as running, a background command doesn't.**
- **A compaction is a line on the card, not a state or a new session.** The hook leaves the record alone for its
  `SessionStart`, and the builder doesn't take its `busy` for a turn.
- **Subagents and compactions leave `ts` alone,** or the builder would ignore the registry.
- **Show a command's `description`, never its command line,** which may hold a secret. The same goes for a step or
  a permission: never the command, a whole path, an address or another tool's input.
- **Of a reply, save only the question,** with at most the short sentence before it.
- **A subagent's tools aren't the session's step,** but the permission it needs is asked on the session's card.

### Repo, branch, name and prompt

- **The repo is for the folder the session started in, the branch and worktree for the one it is in now.** Ask git
  for the repo, and don't replace the other two along with it.
- **In a linked worktree the repo is the main one,** and the worktree's folder is shown beside it. It must not get a
  name and a colour as if it were another repo.
- **Every card says where its session is, in the same order:** repo and app, branch, then worktree. Never cut them.
- **Never take a repo or branch from a scratch path** under `~/.claude/`; the hook keeps the earlier folder.
- **The builder saves the name and `origin` while the session is live,** as neither can be looked up afterwards.
  `origin` is carried over only for the same pid.
- **The prompt leaves out pastes,** anything starting with a tag, and replies of up to 25 characters.

### The page

- **Text from a session goes in with `quote`,** which uses `textContent` and keeps a language that runs the other way from turning
  around what is beside it. The builder doesn't escape it, so never pass it to anything that parses
  HTML.
- **The data is a script, not JSON,** as browsers block `fetch()` of a local file over `file://`.
- **Python decides, the page draws.** What ended and the resume command stay in Python. Card order, counts and
  ages are the page's job.
- **Amber always means that the user is needed,** and solid amber is only for Waiting.
- **Only a session that needs the user gets a large mosaic.** Every other one has a badge of four tiles.
- **Only running sessions move, one tile at a time.** Measure the processor use of any new animation.
- **In a narrow window Running comes right after the sessions that need the user.** Move the sections in the page
  itself, never with CSS `order`, or the Tab key and screen readers go another way than the eye.
- **A refresh draws only the cards that changed,** and gives the focus back to the button that had it.
- **What the page tells about a click is also announced,** with `announce`, or a screen reader hears nothing of it.
- **A repo keeps its colour while it is on the page,** whatever else comes or goes.
- **No time counts seconds.** Under a minute is "<1m".
- **The filter never changes the headline,** or it could hide that a session needs the user.

### The macOS app

- **It shows what `sessions.json` says and decides nothing,** not even whether a session is alive.
- **Its panel and its window are the plugin's `index.html`, never a copy.** The app passes the sessions to the page's
  `show()`, and the page never polls there.
- **The app and the page are updated apart,** so change what they say to each other as little as possible. If you
  must, raise the version the app asks for in `Page.swift`.
- **The page can be replaced just after the sessions,** so the app watches `index.html` as well as `sessions.json`.
- **Style them under `.app`, `.panel` and `.window`,** which a browser never has.
- **Which sessions have a tab is decided alike in both:** `hasTab` in the page and in `Sessions.swift`.
- **Stopping a session runs the engine's stop command,** never a `kill` of the app's own, or the check of the start
  time is lost. One in the middle of a turn takes a second click.
- **A setting that counts without the app belongs to the plugin.** The app runs `change_settings.py` to change it. A broken
  `settings.json` must never delete a session early.
- **Its notifications only compare the sessions with the ones before.** A turn ended by itself only if `finishedTs` is
  new: an idle session may have been interrupted. What is there when the app starts is never news.
- **Only `Credits.swift` goes online,** only once the user turned it on, and only to the one address. Never save, print or renew
  Claude Code's login, and never read it with `run`, which writes to a file.
- **Claude's limits are the app's alone.** The plugin never reads, saves or passes them on, and a browser doesn't show them.
- **Only the user deletes the usage history.** A line that can't be read is skipped, never a reason to start again.
- **The status line step must never delay or break the user's own,** and only the user connects it. Change nothing in Claude
  Code's `settings.json` but the text of `statusLine`.
- **After changing the app's code,** run `tests/macos_app/test.sh`.
- **The page sends the app only a session's id,** and whether to pin it or keep the Mac awake for it, never a command, a pid or a path.
- **Only a command's own process keeps the Mac awake,** never a session or its other children. If it isn't found, hold nothing and say so.
- **A full cup always means that the Mac is kept awake,** and never amber. Whatever lets the Mac sleep empties it.
- **After changing the page, look at it in the app's window too,** as WebKit lays out some things unlike Chrome.
- **Its `Session` has only the fields of `session_view` that it uses.** Renaming or removing one of those breaks the app.
- **Blocking work goes through `blocking`,** never in a `Task`: Swift has few threads for those.
- **Never change the bundle id.** macOS keeps the user's settings and permissions under it.
- **`sessions.json` must be valid for a strict reader,** as one bad character would empty the whole app.

### The resume command

`cd <cwd> && claude --resume <full-uuid>`

- **No `--model` or `--permission-mode`:** a flag overrides what Claude Code restores by itself.
- **Never for a live session with a terminal.** One left running has the stop command in front.
- **With `CLAUDE_CONFIG_DIR=` in front if the session's folder isn't `~/.claude`,** as Claude Code only finds it there.
- **`cwd` and `sid` are quoted with `shlex.quote`,** as the user pastes this into a shell.
