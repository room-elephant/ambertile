# Design notes

Why the rules in [`CLAUDE.md`](../CLAUDE.md) exist, what was measured and what was already tried. The main
headings are the same as there. What happens, and when, is in [`how-it-works.md`](how-it-works.md).

Where a Claude Code version is given, that is the one the behaviour was watched on.

## Testing a change

- **A scratch `HOME`** is needed because the data and Claude Code's registry both live there.
- **The mock dashboard** makes up only the clock, git and the processes. Everything else is the real code, so it
  can't go stale, and the tests fail until a new state or field is in one of its cases.
- **The macOS job uses the Mac's own `python3`,** as the plugin does.
- **CI uses Python 3.9** because macOS ships it as `python3`, and Ubuntu 24.04 because newer ones have no 3.9
  build. The page job sets `REQUIRE_PAGE_TESTS=1`, which turns the skip without Playwright into a failure.
- **A copied stop command can't be tested with a made-up process table,** as it calls `ps` itself. On Linux, `ps`
  writes a lost terminal as `?` and not `??`.

## Records

### Writers change one field, under the lock

A writer that rebuilt the record to set a name would blank the `state`, `pid`, `cwd` and `sid` that everything
depends on.

The writers are the hook, and the builder when it adds a record, saves a crash, corrects a live session or deletes
an old record. A lock only keeps out writers that take it.

When the hook read first and locked only to write, a `SessionEnd` landing in between was overwritten and the
ended session came back. The hook may read early to skip a redundant heartbeat, but decides again under the
lock. To test that gap, write from inside a patched `git_info`, which runs between its two reads.

The lock is best-effort on purpose: it goes ahead after the timeout, since a lost update is worse than a rare
overlap. But it never takes the lock from a slow writer. It used to be a file that each writer made and deleted, and one
that looked old was deleted. Two writers could both do that, or a slow one could delete the lock of the next, and then two or
three wrote at once. With the kernel's lock on a file that stays, neither can happen.

A writer that is killed leaves its temp file, which can hold a prompt. The rebuild deletes those after an hour.

### Other programs get a few seconds

`git` hangs in a folder on a network drive that is gone. The rebuild runs it while it holds the rebuild lock, so one such
session stopped the page for all of them. A `timeout` in `hooks.json` doesn't help, as Claude Code doesn't apply it to async
hooks. One that doesn't answer in time counts as missing.

### Files are replaced, never written in place

A shared `<path>.tmp` gave 27 half-written reads and 544 failures in 720 concurrent writes. The temp file must be
in the same folder, as `os.replace` is only atomic within a filesystem.

### Claude Code's folder is on the record

`CLAUDE_CONFIG_DIR` moves Claude Code's registry, conversations and settings. Only its hooks have the variable: the app, a
pasted stop command and another session's hook don't. So each record says which folder its session uses, and a rebuild
reads all the folders its records name. A session from before the install shows once another one of its folder did
something. Our own data stays in `~/.claude`, so that everything finds it.

The status line is connected in the folder used last when the user turns the limits on, and stays there until they turn them off.

### Rebuilds are shared

Each hook raises the `.dirty` flag, and whoever holds the lock builds until it stays down. A flag raised just
before the lock is released finds it taken, so the holder checks once more afterwards. The kernel drops the lock
if its holder dies, so it can't go stale.

A changed setting and a stopped session can't leave their work to another rebuild, as the app looks at the result at
once. They used to build without the lock, so a hook's rebuild that had read the old theme could finish last and put it
back. Now they wait for their turn.

### One bad record costs at most its own card

A single `ts` stored as text once stopped the whole page building. `clean_record` now fixes the type of every
field as a record is read, in the hook and the builder.

`int(float("inf"))` raises `OverflowError`, which isn't a subclass of `ValueError`.

## Which sessions are alive

### Never decide it from age, or from a live pid

An idle session fires no hooks, so age can't separate live from dead. An 8h cutoff used to hide live sessions.

A crash's `ended_ts` is the moment it was noticed. The last `ts` can be days old, and would delete the record
before anyone could resume the session.

### Dead pids are only believed when some pid reads alive

Other uses of a pid don't need the guard: `ps` names the process it reports on, and the rest only skip a write.
Where `ps` is refused, the build goes on without it.

### A pid can belong to another process by now

After a crash, another program could get the pid, and the card stayed on Running for as long as that one ran. So the
builder saves when the session's process started, and compares it on every build.

- **Saved only once the registry and `ps` agree on it.** If either wrote it another way one day, every live session
  would look crashed. Without a saved one, the card does as before.
- **Without a saved one there is no Stop either.** The command once had the start time of whatever had the pid when the card
  was drawn, so after a crash it could kill another program that also had no terminal.
- **An entry a crash left behind is skipped** when its time is wrong, but only if another entry's is right. It would
  otherwise bring the session back once its ended record is deleted.

### A closed terminal doesn't always end the session

IntelliJ leaves Claude running when its tab closes, and no hook fires; iTerm2 doesn't. `is_left_running` finds
sessions with no terminal whose parent process is gone or stuck exiting. The parent matters because apps like
Obsidian run sessions without a terminal.

The stop command is `kill -9` because all four sessions asked to exit normally ignored it.

Before it ended with a rebuild, the card stayed, as if the command had failed. That build, `rebuild.py --stopped
<pid>`, waits for the process to be gone, and believes that it is even when no other pid is alive, as the command
ran in the user's own terminal.

### `--resume` reuses the session id

The hooks are async, which is how an old process's event can arrive late. A late `SessionEnd` would do the most
harm: it would end a live session, and only a new `SessionStart` undoes `ended`.

### The registry says which sessions exist; hooks say what happened to them

The registry lists sessions that started before the plugin was installed, so `add_unreported` writes a record
for each one that has none.

- **A record, not just a card,** so crash detection, retention and resume need no second path.
- **Never for a dead pid.** A crash can leave its entry behind, and the session would come back each time its
  ended record was deleted.
- **Never over an existing record,** so an `ended` one stays ended.
- **No ended card without a saved conversation,** as there is nothing to resume.

### Pids from a container

A container that shares `~/.claude` runs the same hooks, and its rebuild found that every pid of the Mac was dead. That would
have ended all of the Mac's sessions, and the other way round. So a record says which system its pid is from, as the
registry does in `pidDomain`.

## What a card shows

### State

- **Turn events carry the time their hook began.** A `Stop` that got the lock after the next prompt left the session on Idle,
  newer than the registry's `busy`, until the next tool. It happened in 3 of 12 tries with both started together, and in
  none with 10ms between them. A much older one is let through, as the clock may have been set back.
- **No running timeout:** a 180s cutoff hid every longer tool call.
- **Turn events decide by themselves** because `Stop` can fire before the registry leaves `busy`, and nothing
  fires afterwards to correct it. A status older than the record hasn't caught up yet.
- **Within a turn the registry decides** because the hooks of `PreToolUse` and `PermissionRequest` finish in either
  order, so the record may hold either one's state. That is also how an approved prompt shows as running while
  its tool still works.
- **The corrected state is saved** because the hook skips tool events that change nothing. A record wrongly left
  at `running` would skip the one after an approval and leave the card on Waiting. It is never saved over
  `asked`: the registry says `busy` for a compaction just before its hook has written, and the question would be
  lost.
- **Looking for a question mark is good enough to spot a question.** Of 2,180 saved turns it marked 37%, nearly all
  real questions in the sample. Requests without one are missed on purpose: half of the "let me know" endings
  were optional.

### A failed turn

- **It used to look finished:** a session stopped by a rate limit was just Idle. In 30 days, 7 of 276 sessions had an
  API error, 8 of the 9 errors a rate limit.
- **A line on an idle card, not a state, and not amber.** The session doesn't wait for an answer, and a rate limit
  would light up every open session at once, with nothing to do but wait.
- **In a red label.** As a bold line it looked like part of the title and was missed. Red doesn't ask for the user as
  amber does, and the headline still doesn't count it.
- **Only the error's code is kept,** as the rest of the event quotes the error, which may hold anything.

### The question and the step

- **The question is the largest text on a card that needs the user,** as that is what they opened the page for. The
  session's name and last prompt only said which one it was.
- **The rest of the reply isn't saved,** as it can hold anything. The sentence before a short question is kept, as
  "Does it look right?" says nothing without it.
- **Only a command's `description` is shown as it is.** In other tools a field of that name can be content, such as
  the text of a ticket, so those get a few fixed words and at most a file's name.
- **A new step skips the once-a-minute limit,** or the card would show one that ended long ago. It costs about 0.2s of
  processor time per tool call, against 0.1s for an event that changes nothing. The hook is async, so Claude doesn't
  wait for it.
- **No time counts seconds:** under a minute is "<1m". With several sessions at work, numbers changed all over the page
  every two seconds and drew the eye away from what needs the user.
- **The time on a running card is the turn's,** as the time since its last event was always a few seconds. A prompt
  sent while Claude works joins the turn and doesn't start the time again.

### Compactions

- **Not a new session,** as it often happens in the middle of a turn. Checked with `/compact` in a real session,
  where the card stayed at Asked you. An automatic one in the middle of a turn was only replayed through the hook.
- **Not a state:** the record only says when it began and finished, so there is no state to put back. The builder
  relies on the registry to show the line, because a cancel would otherwise leave it there for good.

### Background commands

- **Every live card shows its commands:** a session waiting on its own test looked done, and one hidden on
  a busy card looked gone.
- **Between turns the registry says whether any still runs,** as one can end without a hook. Within a turn it only
  says `busy`, so all there is to show is the list from the last turn.

### Subagents

- **The hook keeps the ids, the builder finds the words.** The record has `{id: type}`, so a card can show the type
  when there is no description.
- **`Stop` replaces the whole list,** which drops one whose end was never reported. An interrupt doesn't.

### Repo, branch, name and prompt

- **Git is asked for the repo** because the session's folder can be inside one: using its own name showed `api`
  instead of the repo.
- **A linked worktree used to show its own folder as the repo,** so sessions of one repo had different names and
  colours. `--git-common-dir` leads to the main one.
- **Where a session is, is never cut short,** and is in the same place on every card: the user goes by it to find the
  terminal.
- **A hook's `cwd` can be a scratch path,** such as `tool-results`.
- **The registry's name can't be used after a resume,** as resuming resets it to a default (`nameSource: derived`).
- **The name is the title on the page,** as many sessions share a repo. A default name only repeats the repo or the worktree, so
  the builder blanks it and the page says *Unnamed session*. The id shows only where name and repo are the same
  as another session's.
- **`origin` is tied to the pid** because a resumed session may be in another app.
- **Pastes are cut out** because they may hold anything, such as a password.
- **Up to 25 characters keeps the previous prompt.** Of 146 typed prompts 39 were that short, mostly "yes", and a
  longer one was never more than two back.

### The page answers "does anything need me?" first

The headline, the tab's title and its icon all say it, then come the sessions: Waiting, Asked you, Running, Idle,
Left running, Ended. Within a state the newest comes first, except Running, which is sorted by repo: its `ts`
changes all the time and the cards would keep swapping places.

- **The first screen is for the sessions.** A tall headline with one large card hid all the others. So Running has a
  column of its own, beside the ones that need the user.
- **No repo's colour is amber,** or the artwork would look like a warning.
- **Solid amber is only for Waiting.** About 37% of turns end in a question, so it would be on most of the time if
  Asked you used it too, and stop being noticed. That one gets a pale tint.
- **The latest eight ended sessions show, whatever their age,** and one button shows the rest. They used to fold into
  their repo after 6h, which took a click per repo and an idea of which one to open. A limit by age hid all of
  yesterday's in the morning.
- **The filter looks through all the ended ones,** shown or not. It leaves out the step a session is at, which changes
  so often that cards would come and go while the user reads.
- **One left running says its state and its question,** as the user decides there whether to stop it. The headline
  doesn't count it, as there is no terminal to answer it in.
- **The theme is the system's unless the user chose one** in the app's Settings, for the page and the app alike. The page
  once had a button for it, which the app couldn't show and which stopped following the system once used.
- **The page reads its data once in the `<head>`,** only for the theme. Read later, the browser sometimes painted first,
  in the wrong one.
- **A hidden tab keeps refreshing,** as its title and icon are there for when nobody is looking at the page. Each
  refresh reads one small local file, and the browser slows the timer down by itself.

### Pinned sessions

A session the user wants to get back to in a few days was lost among the ended ones, and deleted with them.

- **They have a section above Ended,** as the panel folds that one. Pinned ones that still run stay with the others in their state.
- **Nothing but the user unpins one,** not even resuming it: the work may not be done yet.
- **An unpinned one is kept for the usual time from then on.** Counted from its end, one click could delete it at once.
- **If its conversation can't be found, the record stays for 30 days,** without a card. A folder can be gone for a moment, and a deleted
  record doesn't come back.
- **The warning isn't amber,** as no session needs the user. It goes by when the conversation last changed, as Claude Code does.
- **A browser only shows the pin,** as a page on disk can't save anything.
- **Pins have a file of their own,** `pins.json`. On the record, the hook had to carry the pin over each time it replaced it, and
  a pin it missed would have gone without a word. A pin is the user's choice, not something Claude Code reported.
- **A broken `pins.json` stops all deleting,** as read as empty it would delete every pinned session. A broken `settings.json`
  falls back to its defaults instead, which delete nothing early.

### The artwork

- **It identifies a session:** the repo picks the colour and the id the pattern. Two repos get the same colour
  only once all ten are in use, as one that looks like another is worse than none.
- **Little of it, and one colour each.** A mosaic of thirty tiles in three colours on every card, and a band of them
  along the top, drew the eye away from the text. Now it is large only where the user is needed, so it points there.
- **It never has the colour of the text beside it.** Cream tiles next to white text made the cards hard to read, so
  the pale tone is the repo's colour mixed into the card's, in either theme.
- **A subagent has a single tile,** so that one turns every time, and is never a dot, which hides it.
- **A background command has no tile,** as the mosaic stands for a Claude. It has a terminal's cursor that blinks, as
  the session is still doing something.

### Reading it without seeing it, or in another language

- **A click that failed is announced.** Screen readers heard "Opening iTerm", and then nothing.
- **There is a heading for the sessions that need the user,** which only screen readers get. The large headline already says it
  on the screen, but without one the cards skipped a level.
- **In forced colours the cards have an edge,** as those leave out every background.
- **Text from a session is in a `bdi`.** In Hebrew or Arabic it moved the punctuation, and the repo's name swapped places with the
  app's. `dir="auto"` on the whole line would also have put it at the other side of the card.

### Processor use

| what | share of a core |
|---|---|
| every tile moving all the time | 55% |
| now, for each running session | about 2% |
| now, for two sessions with three subagents | 6% |
| two cursors blinking as a CSS animation, which made Chrome draw every frame | 4.7% |
| two cursors blinked by the script, as now | 1.6% |
| a hidden tab | nothing |

Measure it on mains power: in Low Power Mode, Chrome draws a quarter of the frames.

### One card can't stop the others

A session without a field that the page expects stopped the drawing at that card, so all after it were missing. Now only
that one says that it can't be shown. It hasn't happened with the real engine.

### The page and its data are separate files

`web/index.html` is static. The builder copies it to the data folder when it changes, and each rebuild only
rewrites `sessions.js`. The data carries the page's version, so an open tab reloads itself after a plugin update.

A test rejects `innerHTML` and the like.

### The macOS app reads a file, not a socket

The app watches the data folder, so macOS tells it when `sessions.json` is replaced. A socket would save a few
milliseconds, while a hook takes about 0.26s. It would also need a file anyway, for an app that starts late,
and the hook would have to cope with an app that isn't running. Open Island uses one because its hooks wait for an answer.

The first version of the app read the hook's records and checked the pids itself, so it missed the engine's
corrections, such as a crash whose pid was reused.

Swift refuses a whole file for one lone surrogate (half an emoji), which browsers accept. So the engine
replaces those.

### The app shows the plugin's page

The first panel was a list in Swift. It repeated the page's order, headline, ages and titles, and looked like another
product. The app loads the page from the data folder rather than from its own bundle, so a plugin update changes
both at once.

- **The app passes the sessions in, and the page doesn't poll there.** macOS already tells the app when the file
  changes, so looking every 2 seconds would only be slower. A browser has nothing to tell the page, so it has to poll.
- **The page sends only an id.** The app looks the session up in its own data, so nothing in the page can choose
  what is run.
- **Stop runs the same command that a browser can only copy,** in a login shell, as an app's own PATH can lack the
  user's `python3`. Its exit status is the rebuild's, so the app looks whether the session is gone from the list.
  Stopping an idle one loses nothing. In the middle of a turn it would, so Stop asks once more, on the button itself.
- **The whole session is the button,** as in the design. It works because only sessions without a tab have buttons of
  their own.
- **The pin lies over the session, beside it in the page's code,** as a button can't be inside another. It is in the same corner of
  every session, above the arrow. The time stays at the edge, and slides aside only while the pin shows: under the pointer,
  or for good once pinned. Keeping room for the pin on every session pushed in the times of a list that has no pins. The
  title keeps a gap that the time can slide into, so nothing else moves.
- **Pointing at a session shows only an arrow and the pin.** "Open in Android Studio" was there first, and wrapped the place or the
  title onto another line, so the card grew under the pointer. The card names the app already.
  Every session is shaded alike, cards too: an outline on those looked like another kind of thing.
  There are no tooltips, as they covered the card and said something else at each spot of it.
  The arrow is at the bottom right of all of them, as the top right of a card says how long it has waited.
- **The app doesn't say when the last change was,** as the page does in a browser. It is told of every change, so the
  time only said that nothing had happened since. A line shows when the app can't read the sessions.
- **Settings is a window of its own.** The panel closes when you click anywhere else, such as on a question from macOS,
  and the dashboard's page is the browser's too. It is SwiftUI, as a form of macOS's own needs no drawing.
- **The theme and the time ended sessions are kept are saved by the plugin,** as they count without the app too. The app
  doesn't write the file itself, or there would be two writers. `sessions.json` has the command to run, as only the
  plugin knows where it is installed.
- **`settings.py` is apart from the engine,** which at first saved the time itself. With the theme it would have handled
  how things look. So it only uses the time, and passes the theme on without looking at it.
- **The page's data is made from `sessions.json`,** not beside it. There were two builders with the same data in memory,
  and a failure of the page's kept the app's file from being written. `rebuild.py` runs one after the other, so the
  engine doesn't know that there is a page. It isn't a process of its own: starting one takes about 27ms for 0.2ms of
  work, and two at once could leave the older data.
- **The app watches both files.** It once relied on the page being replaced before the sessions. When that order changed,
  it passed new sessions to the old page after a plugin update, and kept it until the next rebuild.
- **The app sends the notifications, not a hook.** A hook can only use `osascript`, whose notifications have the Script
  Editor's icon and open nothing. They also stay after you have answered. The app compares what `sessions.json` says, so
  they can't disagree with the cards.
- **`finished_ts` is there for them.** The record's event can't tell that a turn finished, as a notification or a late tool
  hook replaces it. Going from running to idle can't either: an interrupted turn does that too.
- **A notification only says who, and one of four fixed lines,** so that it is a clue while doing something else. The
  sound is the second clue: one for done, one for when the user is needed, and one for an error. It first had the
  reason, the question, the repo and the branch, which was too much to take in at a glance. The card has the rest.
- **The sounds were chosen by ear:** Glass for done, Blow for when the user is needed, Hero for an error. Basso, macOS's
  usual one for errors, is heard for only 0.1s.
- **Which ones are on is saved by the app,** as only the app sends them.
- **macOS refuses notifications from an app in a temporary folder** ("not allowed for this application"), however it is
  signed. The same build worked from this repo, signed only locally. Tried on macOS 26.
- **The app's code is in the plugin folder, and `/ambertile:app` builds it on the user's Mac.** It was outside, so an
  installed plugin didn't have it, and nothing in Claude Code said that there was an app. A ready-made one would need a
  paid Apple developer account, or macOS warns about it. It is built in a temporary folder, as a marketplace that is a
  local folder copies all that is in the plugin's.
- **`build.sh` copies the three sounds into the app,** as macOS documents only the app and the user's library as places it
  looks in. It draws the icon with the app's own code, so there is one drawing of the shapes.
- **The menu bar icon doesn't follow the theme.** It has to stand out on the menu bar, which has the system's.
- **`change_settings.py` is apart from `settings.py`,** as it rebuilds, and the engine that does so reads the settings.
- **A shorter time doesn't ask for confirmation.** The conversations stay, and `claude --resume` still finds them.
- **A broken `settings.json` keeps sessions for 30 days,** not 24h, as a deleted record doesn't come back. Longer isn't
  offered, as Claude Code deletes conversations after 30 days unless told otherwise.
- **The app's version is the plugin's at the time it was built,** copied by `build.sh`. It had a number of its own, which
  nobody raised. The plugin's current version would hide that the app itself is old.
- **The app has its own arrangement of a card,** as the browser's larger type doesn't fit a panel of 400px. The artwork,
  tasks, place, order and filter are shared.
- **The panel is an `NSPanel`, not SwiftUI's `MenuBarExtra`,** which can't be closed by the app, nor sized to a page.
  Its page stays loaded, so the panel opens at once.
- **The open panel never moves sideways.** It was placed under the icon again whenever its height changed. A click on a cup changes
  both the height and the icon's width, so the panel jumped away from under the pointer.
- **WebKit isn't Chrome.** It ignored `contain: size` on the mosaic, which made each card that needs the user 528px
  tall. So `test_page.py` runs in both. Playwright's WebKit is close to the Mac's own, but not the same one.

- **The install swaps folders by renaming.** It used to delete the old app and then move the new one in, so a failed move left
  none. `test_app_install.py` lets each move fail in turn.
- **`run` gives a program's output a file, not a pipe.** A pipe only ends when all that have it are gone, so a program that a login
  shell left running held the app up, whatever the time limit. A program that is too slow is killed with all it started.
- **Tabs are selected by `osascript`,** not in the app itself. AppleScript only runs on the main thread, where one that hangs
  would stop the whole app. The time limit is 30 seconds, as macOS asks the user for permission meanwhile.
- **A Ghostty tab is found by its terminal's device,** which AppleScript only gives since Ghostty 1.4. Older ones are just
  brought to the front: the folder or the title could be another tab's.
- **A click undoes the zoom of a Ghostty split only if it hides the session.** Ghostty's `focus` did nothing for a hidden split, yet
  gave no error, so the click went nowhere and the card said nothing.
- **Going to a tab can be refused by macOS,** and then the card says where to allow it. "Its tab wasn't found" sent the user the
  wrong way.
- **The bundle id is `com.roomelephant.ambertile`.** macOS keeps the app's settings and permissions under it,
  so changing it would lose them for every user.
- **Opening the app again shows the window,** as macOS hides menu bar icons that don't fit, such as behind the notch.
  A click on a notification makes macOS send the same event, so the window came up along with the session's tab. The sender tells
  them apart: macOS's own `usernoted`. If it can't be told, the window opens.
- **A click on a notification leaves the app's windows where they were.** macOS always makes the app active for it, which
  raised a dashboard left open behind other windows, before the event above arrived. Putting it back then was seen as a
  flicker, though it took 10 ms. So as the app becomes active, a window behind others gets a lower level, which keeps it
  there, until the event says why or 0.1 seconds have passed. That puts it under
  all windows, so one that shows above another app's is only put back afterwards, or it would blink out of sight. A window that refuses to be the key one was raised all the
  same, and AppKit does it without calling any method of the window. The app also gives the keyboard back at once, as
  finding the tab took a second, but only for a notification that goes to a tab: the dashboard needs it. It does so
  before the tab is opened, or the app before could come in front of the session's. Which app had it
  comes from macOS, as the frontmost window can be another app's, such as when the user is on the desktop.
- **`UserNotifications` is imported with `@preconcurrency`.** Without it Xcode 16.4 refuses to read the notification
  settings, though Swift 6.3.3 builds it. CI's Mac job stays on the older Xcode to find such things.
- **A method is never passed to `Binding(set:)` as it is.** With Swift 6.3.3 that crashed the compiler. A closure doesn't.

### Keeping the Mac awake

- **It is for each session, not for all.** Nothing tells a build from a dev server, but the user can. One setting for every session would
  have kept the Mac awake for each dev server.
- **A setting of its own, off at first,** so that nobody gets another icon on their sessions without asking. It is also where the limits are told.
- **Every session that hasn't ended has a cup,** also an idle one. It was first only on those at work, but then it couldn't be turned on
  before sending a prompt and walking away.
- **It stays on for the session, not for one command.** A session that waits, checks and waits again would need a click each time.
- **It waits for the process to exit,** which macOS reports for any process. Going by `shell` instead would hold on when a command
  ends without a hook, until some session does something. Rebuilding every 30 seconds would find that, but costs work all the while.
- **Holding for any child would never let go,** as MCP servers last as long as the session.
- **The time and the pid are both compared,** once macOS listens, as a command can exit just before that.
- **It holds for a minute after a command ends.** An idle Mac sleeps within seconds once nothing holds it, and did so just as Claude picked up again. A session
  that waits, checks and waits again would have stopped after its first command.
- **2 hours for each command, not for the session,** so that a dev server doesn't use up the time of a build beside it.
- **The line has a number, not which command was let go,** as nothing matches a process to its description.
- **The reason that macOS lists** (`pmset -g assertions`) says nothing about the session, as any user of the Mac can read it.
- **A text button under the command was drawn first.** It was easier to find, but was on every session with a command.
- **The cup is left of the pin,** so that the pin stays in its place on sessions without one. While the pin doesn't show, a cup that is on is at
  the edge instead, and slides aside with the time. It first kept the pin's place free, which looked like something was missing. In the window's wide list every idle row has room for it
  while the setting is on, or the places would not line up.

### Claude's limits are in the app, not in the plugin

They were in an app of their own, ClaudeRings, with a second icon in the menu bar.

- **They aren't in `sessions.json`.** They belong to the account, not to a session, and only the app shows them. So the
  plugin doesn't know about them, and a browser doesn't show them.
- **The page draws the circles,** as the panel's headline and buttons are the page's. The app passes what to draw.
- **It is off until the user turns it on,** as it changes a file of Claude Code's. The app never connects again by itself:
  the user may have changed the status line on purpose.
- **It isn't `ours && yours`.** Claude Code gives its data to the command once, on stdin, so the second would get nothing,
  and an error in the first would hide it.
- **The bridge is in Perl,** as it runs for each session at every refresh of the status line, and starts faster than Python.
- **Its folder isn't the plugin's data folder.** Deleting that one starts the sessions afresh. It would also have emptied the
  user's status line.
- **Only the text of `statusLine` is replaced,** so the rest of the file keeps its formatting. It follows a link, as the
  file can be one into a dotfiles folder.
- **Turning them off puts back only the command,** as the user may have changed the padding meanwhile.
- **The script says why it changed nothing with a status of its own.** Every failure was shown as "This needs Python 3.".
- **When a value was saved never decides which counts.** An idle session saves its old values again with every refresh.
- **The history was there before anything showed it,** as a week that wasn't recorded can't be recovered. It is meant for telling later whether
  the plan fits. It keeps what was heard and not a total for each window, so that what to make of it can still be decided.
- **The history has a window of its own, in SwiftUI.** The panel is too narrow and closes with a click elsewhere, and Settings is for changing
  things. A browser never shows the limits, so the page only has the button, which is one line high: the sessions come first.
- **It gives no score and no advice yet.** A high number isn't good and a low one isn't bad. Advice on the plan needs some weeks first.
- **The bridge writes the history, not the app,** which may be closed. It writes only what changed for the session, or every reply
  would add a line. The session's file has what was last written, as a save can come without a line, and a line can fail.
- **Within a window, the session that heard last counts, not the highest number.** When Anthropic reset the week's usage, it went
  from 99% to 1% with the same reset time, Thu 06:00. The idle sessions kept saving 99%, and the highest won.
- **A reply is told by the session's API time, not by a changed number.** The numbers are often whole, so most replies leave them
  as they were, and a fraction isn't always the same once saved. After `/clear` the new session is given the old numbers.
- **A number up to 5 points lower within 10 minutes is a late reply, not a reset.** Sessions that work at once can save in another
  order than Anthropic counted, and going from 90% to 89% and back would notify twice.
- **The circles have a part for each hour or day,** so they can be told apart without their colours.
- **A circle keeps its own colour until 90%, then it is red.** It was orange from 70%, next to the icon's amber, which says that
  a session needs the user. Red and the notification mean the same thing. "Runs out" isn't orange for the same reason.
- **Both times of a limit are written alike,** with the weekday and the date. "Runs out ~Mon 20:00" above "Resets Dec 24 06:00"
  took working out to see which comes first. "Tomorrow" isn't used, as it would mix them again.
- **The area is closed each time the panel opens,** as the sessions come first.
- **Settings has tabs.** With these it had become too tall for a laptop's screen.

### Usage credits are the one thing that goes online

They were left out at first, as they need the login from the Keychain and an undocumented address. Now the user can choose that.

- **Off at first, with an alert before it turns on,** as the app promised to make no requests at all.
- **The login is read with `security`,** which Claude Code saved it with, so macOS doesn't ask. With the app's own code macOS would ask
  again after every update, as the app is signed anew. Not with `run`, which writes the output to a file.
- **The app never renews the login.** The renewal would make the one that Claude Code has useless.
- **`CLAUDE_CONFIG_DIR` is refused.** The Keychain then has the login under a name with a suffix, and which belongs to which folder
  isn't known. The plain one could be another account's.
- **Not from a file of the user's status line script.** One can save the same answer, but only while there is no 5-hour limit.
- **The monthly limit is the total, not the prepaid balance.** That is at another address, has no total, and can differ.
- **A ring in one piece,** as parts mean hours or days. It also tells it apart without its colour. Green, as blue was disliked,
  and amber and red already mean something.
- **No notification at 90%,** as nothing tells when the credits reset, so it couldn't be shown only once.
- **After a failure the last answer stays for an hour.** It has its time beside it in the panel, but not in the menu bar.
- **Paths are compared, not `URL`s.** Two for the same folder differ by a slash at the end, which refused every user.

### The resume command

- **No flags:** Claude Code restores the model and permission mode from the saved conversation. The command used to
  turn every session into Opus in auto mode. Checked in real sessions on 2.1.351, after a clean exit and after a
  crash. Its docs list the exceptions, such as `bypassPermissions`, which is never restored; leave those to
  Claude Code.
- **No `[1m]` needed:** current models have the 1M window without it.
- **Not for a live session with a terminal,** because resuming it forks it or conflicts with it. For one left
  running, the old process has to be gone first.
