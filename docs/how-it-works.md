# How Ambertile works

Every Claude Code session reports its own events. A hook saves each one to disk and rebuilds the page's
data, so the dashboard needs no model and no background process.

This file says what happens. The rules to follow when changing it are in [`CLAUDE.md`](../CLAUDE.md), and the
reasons for them in [`design-notes.md`](design-notes.md). What the cards mean to the user is in the [guide](guide.md).

## From an event to the page

```mermaid
flowchart TD
    cc["Your Claude Code sessions"]
    hook["<b>hook.py</b><br>saves the state each event means"]
    records[("session-status/&lt;sid&gt;.json<br>one record per session")]
    registry[("~/.claude/sessions/<br>Claude Code's session registry")]
    ps["Process table"]
    rebuild["<b>rebuild.py</b><br>one rebuild at a time"]
    engine["<b>sessions.py</b><br>decides each session's state,<br>adds missing ones, spots crashes"]
    json[("sessions.json<br>every session, for all that shows them")]
    builder["<b>build_dashboard.py</b><br>makes it readable for a browser"]
    js[("sessions.js<br>the same, as a script")]
    app["<b>macOS app</b><br>shows the page in a panel<br>and in a window"]
    page["<b>index.html</b><br>draws the cards"]

    cc -->|"runs on each event"| hook
    hook -->|"writes, under a lock"| records
    hook -->|"asks for a rebuild"| rebuild
    rebuild -->|"first"| engine
    rebuild -->|"then"| builder
    engine -->|"reads all, corrects some"| records
    engine -->|"reads status and name"| registry
    engine -->|"checks pids"| ps
    engine -->|"replaces the whole file"| json
    builder -->|"reads"| json
    builder -->|"replaces the whole file"| js
    page -->|"in a browser, loads every 2s, 10s if hidden"| js
    app -->|"loads when macOS says it changed"| json
    app -->|"passes it the sessions"| page
    app -->|"runs its stop command, when you click Stop"| rebuild
    settings["<b>settings.py</b><br>reads and saves what you chose"]
    change["<b>change_settings.py</b>"]
    chosen[("settings.json")]
    app -->|"runs it, when you change a setting"| change
    change -->|"the new value"| settings
    settings -->|"replaces the whole file"| chosen
    change -->|"asks for a rebuild, and waits"| rebuild
    pin["<b>pin_session.py</b>"]
    app -->|"runs it, when you pin a session"| pin
    pins[("pins.json")]
    pin -->|"pins it, under a lock"| pins
    engine -->|"reads, and forgets pins of deleted records"| pins
    pin -->|"asks for a rebuild, and waits"| rebuild
    engine -->|"asks how long to keep ended sessions,<br>and what to pass on, such as the theme"| settings
```

Each arrow starts at whoever acts, so a script that reads a file points at it.

- **`hook.py` only knows its event** and the record it finds. The state it saves is a first answer.
- **`rebuild.py` decides the order,** and that only one rebuild runs at a time. A hook that finds one under way leaves its
  work to it. A changed setting or a stopped session waits for its own, so that the app sees the result.
- **`sessions.py` is the engine.** It reads the registry and the process table, decides what is true about
  each session and corrects its record.
- **`settings.py` knows what you chose,** and nothing about sessions or how they are shown.
- **`sessions.json` is the one source for everything that shows the sessions.** The macOS app in the plugin's `app` folder reads it
  directly.
- **`build_dashboard.py` is for the browser,** which can't read JSON from a page on disk. It writes the same data as a
  script, and copies the page next to it.
- **`status_io.py` isn't in the diagram,** as it never runs on its own for an event. It is the shared code
  for where the files are and how they are locked, read and replaced.

Everything the plugin writes is in `~/.claude/ambertile-data`. Claude Code's own files are in `~/.claude` too, unless
`CLAUDE_CONFIG_DIR` says otherwise. The hook saves which folder it is on the session's record, so that everything finds them.

## One event, step by step

This follows an event that changes a card, such as you sending a prompt.

```mermaid
sequenceDiagram
    autonumber
    participant C as Claude Code
    participant H as hook.py
    participant R as rebuild.py
    participant E as sessions.py
    participant B as build_dashboard.py
    participant F as Files on disk
    participant P as index.html

    C->>H: the event, as JSON
    H->>F: read the session's record
    Note over H: stops here if nothing is new
    H->>F: lock, read again, save the record
    H->>R: ask for a rebuild
    R->>F: raise the .dirty flag
    Note over R: only one hook gets the rebuild lock,<br/>the others leave
    R->>E: work out every session
    E->>F: read the registry and every record
    Note over E: decides each state, notices crashes
    E->>F: correct records, delete expired ones
    E->>F: replace sessions.json
    R->>B: make the page follow
    B->>F: read sessions.json, replace sessions.js
    Note over R: builds again if .dirty is back
    P->>F: load sessions.js, every 2s
    Note over P: redraws the cards if something changed
```

Nothing tells the page that the data changed, so a card can be as far behind as the time between two loads.
The macOS app has no such delay, as macOS tells it when `sessions.json` is replaced.

The app shows the same `index.html` twice, in its panel and in its window, and says which in the address. The page
behaves differently there:

- **It never loads `sessions.js`.** The app passes it the sessions when the page has loaded and each time
  `sessions.json` changes. Only the ages run on a timer, as they change when nothing else does.
- **A live session is a button.** It sends the session's id to the app, which opens the tab and answers whether it
  found the tab, only the app, or neither, or whether macOS refused. The session says so if it wasn't the tab.
- **One left running has a Stop button** instead of the command to copy. The app runs that command, which ends with a
  rebuild, and tells the page if the session is still there. In the middle of a turn, it takes a second click.
- **It has the system's font and colours,** and the panel folds the ended sessions and leaves out most prompts.
- **The theme and the time ended sessions are kept are the plugin's settings.** The app runs `change_settings.py` with the
  new value, using the command in `sessions.json`. That saves it in `settings.json` and rebuilds, which also deletes what is
  now too old. Every later rebuild reads that file. "Open at login" is the app's own, and macOS keeps it. So are "Show in the Dock" and
  "Let sessions keep the Mac awake".
- **Every session has a pin.** The page sends the session's id and whether to pin it, and the app runs `pin_session.py` with the command
  in `sessions.json`. The app tells the page if nothing came of it.
- **Every session that hasn't ended can have a cup,** which [keeps the Mac awake](#keeping-the-mac-awake). The page sends the session's id and whether
  it is on. The app tells the page what each cup shows, or that the user wants none.
- **The panel tells the app its height,** and what its buttons ask for. The window's filter is in the toolbar, and
  the app passes on what is typed.

The app also notifies you, through macOS, when a session:

- **waits for you,** or then needs something else,
- **asks you something,**
- **finishes** its turn, or
- **stops with an error.**

It compares each new `sessions.json` with the one before. `finishedTs` there says when the last turn ended by itself,
so an interrupted one gives no notification. Clicking one goes to the session's tab, like clicking its card, and
leaves the app's own windows where they were. If there is no tab to show, or it is about a limit, the dashboard opens. It
disappears once it is out of date, such as when you send a prompt. The app keeps which ones you want, not the plugin.

### Keeping the Mac awake

The app does this for the background commands of the sessions that the user chose:

```mermaid
flowchart LR
    ps["Process table"] -->|"children of the session's process"| engine["<b>sessions.py</b><br>finds its commands"]
    engine -->|"pid and start time of each"| json[("sessions.json")]
    json --> app["<b>macOS app</b>"]
    page["<b>index.html</b>"] -->|"a session's id, on or off"| app
    app -->|"keep awake, or let go"| macos["macOS"]
    macos -->|"a command exited, or the battery changed"| app
```

- **The engine looks for commands** when the registry says `shell`, or when the last event was the end of a turn that listed one, as
  the registry can still say `busy` just then. During a turn it doesn't look, so the list is empty.
- **The app holds each until its process exits,** also once it is no longer listed, and then 1 minute more, for Claude Code to take over. It lets go after 2 hours, counted from the click
  if the command ran already, and holds nothing on battery below 20%.
- **It asks macOS for one thing:** not to sleep because nobody uses the Mac. macOS takes that back by itself if the app quits.
- **Which sessions have it on is only in the app's memory,** so it is off after a restart. The setting itself is the app's own.
- **Seen in Claude Code** (2.1.358): during a turn it runs `caffeinate -i -t 300`. That was still there 16 to 19 seconds after a turn that left a
  command running, and gone at 2 minutes. When the command ended, the status went to `busy` and `caffeinate` came back.
- **While a subagent works after the turn has ended,** the status stays `busy` and `caffeinate` stays too: seen for 3 minutes, in which a new one
  replaced the old after 4. So the app does nothing for a subagent.
- **With the cup on, on battery and with nobody at the Mac,** the display turned off after 10 minutes and the Mac stayed awake for the rest of a 15-minute
  command. Without the extra minute it slept 5 seconds after that, before Claude had picked up again.
- **A command's process** is a direct child of the session's, with `shell-snapshots` in its arguments. Seen with zsh, macOS's bash and
  a subagent's command. No other child had it.
- **`shell` came 6 to 9 ms after** a `Stop` hook had started, and the rebuild about 120 ms after that.

### Claude's limits

The app can also show how much of the 5-hour and 7-day limits is used. The plugin has no part in this:

```mermaid
flowchart LR
    cc["Claude Code"] -->|"its data, on stdin"| bridge["<b>statusline-bridge</b><br>the app's step"]
    bridge -->|"the same data"| own["your own status line"]
    bridge -->|"saves the limits"| saved[("ambertile-usage/<br>sessions/*.json")]
    bridge -->|"adds a line when a reply changed them"| history[("ambertile-usage/<br>history.jsonl")]
    app -->|"reads it for its history window"| history
    app["<b>macOS app</b>"] -->|"loads when macOS says it changed"| saved
    app -->|"passes it the limits"| page["<b>index.html</b>"]
    app -->|"runs it, when you turn this on or off"| connect["<b>statusline.py</b>"]
    connect -->|"changes only statusLine"| settings[("Claude Code's settings.json")]
    app -.->|"usage credits, only if you turn them on"| anthropic["api.anthropic.com"]
```

- **Claude Code reports the limits only to its status line,** as `rate_limits`, once a reply has arrived. It runs the
  status line for every session, and leaves a limit out once that has reset.
- **The bridge saves in a process of its own,** then becomes the command you had. So it can't delay or break it.
- **Only the app reads the history,** all of it while its window is open, and otherwise just the first lines: they tell whether a week has ended
  since it started, and then the page gets a "History…" button. A line has when the numbers were heard (`at`) and each limit's
  percentage and reset time, for the 5-hour and the 7-day window. It says what one session heard, so with several at work a line can be
  a little lower than the one before. A window's last lines tell how much of it was used, as far as Claude Code on this Mac heard.
- **A line with `unsure` may be about an older reply:** it is the first that the bridge saw of a session, whose last reply can be from long
  before. The first line of a new session has it too, if it had no limits before its first reply.
  The session's next reply adds a line without it, even if the numbers are the same.
- **A reader of the history must skip a line it can't read,** as a full disk can cut one short, and expect the same line twice.
- **A week's use is the highest number heard in it,** and a day's is how much that went up during the day. In the week in which the history
  starts, the days before and what was used until then aren't known. When Anthropic resets a week midway, its days count on from the new number. The app takes it for one if the number is more than 5 points lower and the next one is low too.
  Seen in a real history: a session said 47% when another had said 48% 50 minutes before, and then 48% again.
- **"Delete…" empties the file and keeps it,** as each session knows by the file what it has written. In a new file, every open session writes
  its last numbers again, also an idle one.
- **The app deletes a session's file after 8 days without a save,** but the history only when the user does.
- **Each session only knows the limits from its own last reply,** though they count for the whole account. The bridge saves
  them with when that reply came. The app takes the latest window, then within it the session that heard last, as a reset by
  Anthropic lowers the numbers and keeps the window's end. A slightly lower number soon after a higher one is only a late reply.
- **Seen in the status line's data** (2.1.355): `total_api_duration_ms` goes up with every reply and stays the same while idle. After
  `/clear` the new session id starts at 0, but has the limits of the session before it. A resumed session goes on from
  the API time it had.
- **The app works out the rest:** the words, whether a limit is almost reached, and when it would run out. It looks again
  every minute, as a limit resets without any session saying so.
- **Usage credits come from Anthropic,** as the status line doesn't have them. The app takes Claude Code's login from the Keychain and
  asks the address that `/usage` uses. It does so every 5 minutes while the menu bar may show them or the panel or the window
  is open. It never renews the login: an expired one waits for Claude Code to do that.
- **Seen in the answer** (December 2026): `extra_usage` has `is_enabled`, `monthly_limit`, `used_credits`, `currency` and
  `decimal_places`. Both amounts are in the smallest unit, so 1000 with 2 places is €10.00. It doesn't say when the month starts.
- **If something else changes the status line,** the app says so in Settings and leaves it to you to connect it again.

An update builds the new app and copies it to Applications while the old one still runs. Then the old one quits and the two
swap places. If a step fails, the old one is put back and opened again.

The app watches `index.html` too. When a plugin update replaces it, the app loads the new one and passes it the sessions.

Neither the browser nor the app knows more than the last rebuild did (see [Known limits](#known-limits)).

## What moves a card between states

```mermaid
stateDiagram-v2
    state "Live session" as Live {
        [*] --> Idle
        Idle --> Running: you send a prompt
        Running --> Idle: turn ends
        Running --> Waiting: permission prompt
        Waiting --> Running: you approve
        Waiting --> Idle: you interrupt
        Running --> Asked: reply ends with a question
        Asked --> Running: you answer
    }
    state "Asked you" as Asked
    Live --> Ended: exit or crash
    Ended --> Live: resume
    Ended --> [*]: deleted after 24h, or the time you chose, unless pinned
```

Silence never changes a state: a tool that runs for an hour still shows as running.

A session becomes **Ended** when:

- its `SessionEnd` hook fires, which only happens on a clean exit, or
- `sessions.py` finds that its process is gone, stuck exiting, or that another process has its pid by now.

**Pinned** isn't a state but a mark in `pins.json`, apart from the records, that only the user sets and removes. A pinned session that has ended
is kept while its conversation exists. Claude Code deletes that once the file hasn't changed for `cleanupPeriodDays`, 30 unless
its `settings.json` says otherwise. The engine reads that setting in the session's own folder, and not in a project's or an organization's
settings, which can set it too. Seen in December 2026: conversations begun over 50 days before were there, as they had changed since.
While `pins.json` can't be read, no ended session is deleted.

**Left running** isn't a state but a section of its own, for live sessions that outlived their terminal.

### What else is under way

A card can also list these, which don't change its state:

| line | shows while |
|---|---|
| compacting | the conversation is being compacted |
| subagent | a subagent works, saying what it does |
| command | a background command runs, saying what it does |

A running card also shows the step Claude is at, which changes with each tool. A step that is new is saved at
once; one that isn't only refreshes the record, at most once a minute.

A subagent keeps the session at Running after Claude's reply. A command doesn't, as it may never end.

## What Claude Code reports

Two sources say what a session is doing: the hooks, and the `status` in its registry entry. **The registry,
and much of what hooks send, is undocumented.** These tables were watched in real sessions on Claude Code
2.1.350 and 2.1.351.

### A turn

| moment | hook | registry `status` | card |
|---|---|---|---|
| session starts or resumes | `SessionStart` | | Idle |
| prompt submitted | `UserPromptSubmit` | `busy` | Running |
| permission prompt opens | `PreToolUse` and `PermissionRequest`, ~10ms apart | `waiting` | Waiting |
| prompt left unanswered for 6s | `Notification` (`permission_prompt`) | `waiting` | Waiting |
| **prompt approved** | **none** | `busy`, within 10ms | Running |
| tool finishes | `PostToolBatch` | `busy` | Running |
| turn ends | `Stop` | `idle` | Idle, or Asked you |
| turn is interrupted, or fails | `Interrupt`, or `StopFailure` | `idle` | Idle |
| turn ends, subagent still working | `Stop`, with it in `background_tasks` | `busy` | Running |
| turn ends, command still running | `Stop`, with it in `background_tasks` | `shell` | Idle, or Asked you |
| either of those finishes | `UserPromptSubmit`, then `Stop` | `busy`, then `idle` | Running, then Idle |
| session exits cleanly | `SessionEnd` | entry already removed | Ended |

### A failed turn

`StopFailure` fires instead of `Stop`. Watched with `claude -p` and an API that answered 429, 500 and 401.

| in the event | what it holds |
|---|---|
| `error` | a code: `rate_limit`, `server_error`, `authentication_failed`; the docs list more |
| `last_assistant_message` | the error as the user sees it, which can quote anything |

### A tool call

Watched on `PreToolUse`. `PermissionRequest` is read the same way, but its `tool_input` hasn't been watched yet.

| in the event | what it holds |
|---|---|
| `tool_name` | such as `Bash`, or `mcp__<server>__<tool>` |
| `tool_input` | what Claude passed it; for `Bash` and `Agent` that includes a `description` in a few words |
| `agent_id` | only there when a subagent made the call, whose events reach the session's hook too |

### A compaction

| moment | hook | registry `status` |
|---|---|---|
| `/compact` starts | `PreCompact` | `busy`, ~20ms earlier |
| `/compact` finishes | `SessionStart` (`compact`) and `PostCompact` | `idle`, ~40ms later |
| **`/compact` is cancelled** | **none** | `idle` |

### A subagent

| moment | what happens |
|---|---|
| it starts | `SubagentStart`, with its id and type; its `agent-<id>.meta.json` is already there |
| it finishes, or Claude stops it | `finished` in that file, then `SubagentStop` |
| the user stops it | `stoppedByUser` in that file, and nothing else until the turn ends |
| the turn ends or is interrupted | it works on, and `Stop` lists it in `background_tasks` under the same id |
| Claude Code's own internal agent finishes | `SubagentStop` with no type, and never a start |

### A prompt

| what was sent | what `UserPromptSubmit` gets |
|---|---|
| typed text, or a one-line paste | the text, with nothing to tell them apart |
| long paste | `<pasted_content id="aa90">…</pasted_content id="aa90">` inside the prompt |
| background task finished | `<task-notification>…` |
| message from another session | `<cross-session-message from=…>` |
| typed while Claude is busy | the text, before the turn ends |

## Where the rest of a card comes from

| on the card | source |
|---|---|
| name | the registry, or the title in the saved conversation after a resume |
| repo | git, for the folder the session started in; for a worktree, the repo it belongs to |
| branch, worktree | git, for the folder the session is in now |
| app | the outermost app above the process, from the process table |
| last prompt | `UserPromptSubmit`, without pastes and short replies |
| what Claude asks | the question in `Stop`'s `last_assistant_message`, or the tool in `PermissionRequest` |
| why its last turn failed | the code in `StopFailure`'s `error` |
| the step it is at | the tool in `PreToolUse`: its `description`, or a few words for each kind of tool |
| time on this turn | when the turn's first prompt was sent |
| that its turn ended by itself (only for notifications) | when `Stop` came without a subagent at work, or `StopFailure` |
| what a subagent does | the `description` in its `agent-<id>.meta.json` |
| what a command does | the `description` in `Stop`'s `background_tasks` |

A process is known by its pid and its start time. The registry has the second as `procStart`, in UTC and written as
`ps` writes it (12 of 12 sessions, on 2.1.350 to 2.1.353).

## Known limits

**A card can be late.** No hook fires when you approve a prompt, cancel a compaction or stop a subagent, when
a session crashes, or when some background commands end. `sessions.py` notices at the next rebuild, which any
session's hook can cause. If no other session is active, that can take a long time.

**A card can be wrong or incomplete:**

- *Asked you* is a guess: it looks for a question mark in the last paragraph of the reply, and misses a
  request without one.
- An open menu can show as *Waiting*, though nothing needs your permission.
- If you rename a session and exit straight away, the ended card keeps the old name.
- A background command that ends during a turn stays on the card until the turn ends.
- A session waiting for something no hook describes, such as a menu, only says to open it.
- A notification that a session waits can stay after you approve, until its tool finishes or another session's hook fires.
- The step is the last one that began: between two tools, while Claude thinks, the card still shows the first.
- A command started after Claude's last reply has no description until the next turn ends.
- The built-in `web-fetch` subagent doesn't show, as Claude Code's docs say it doesn't fire these hooks for
  plugins.

**A Claude Code update could break the undocumented parts.** Without the registry, cards would rely on hooks
alone and be wrong more often. Without the descriptions, cards would say only that something is running.
