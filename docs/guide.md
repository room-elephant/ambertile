# Guide

What Ambertile shows, and what you can do with it. To install it, see the [`README`](../README.md).

- [What a session shows](#what-a-session-shows)
- [The macOS app](#the-macos-app)
- [Claude's limits](#claudes-limits)
- [The page in your browser](#the-page-in-your-browser)
- [What is saved](#what-is-saved)
- [How accurate it is](#how-accurate-it-is)
- [When something doesn't work](#when-something-doesnt-work)

## What a session shows

The app and the page in your browser show the same sessions, and the ones that need you always come first.

Each has its name and where it is: the repo and app, the branch, and the worktree if it's in one. Most also show the last thing you
asked, unless there is something more useful to say, such as the step one is at. The app's panel leaves most prompts out. Short replies like “yes” don't replace the last prompt, and long pastes are left out.

- **One that needs you** shows Claude's question, or what it wants permission for, in large type. It is solid amber when it's
  *waiting*, since it can't go on without you. One with only a question has a pale amber label.
- **A running one** shows the step it's at, such as “Run the tests”, and how long it has been on this turn.
- **The others** show how long since they last did anything, or since they ended. If the last turn failed, a red label says
  why, such as *Stopped: rate limit*.
- **Unnamed session** means it has only Claude Code's default name, which just repeats the repo. Two sessions with the same name
  and repo also show their id.

**Every session has its own artwork.** The colour is the repo's and the pattern is the session's, so you can spot one before you
read it. Tiles turn while a session is running, and go grey once it has ended.

**Work in the background** has a line each:

- **A tile in the repo's colour** is a subagent. The session counts as running until its subagents finish.
- **A blinking cursor** is a command, such as tests or a dev server. It leaves the session idle: you can talk to it, but it may
  report back when the command ends.
- **Compacting the conversation** comes first among them while that runs. The session keeps its state meanwhile.

### Left running

Closing a terminal tab doesn't always stop Claude: IntelliJ leaves it running with no way back to it. Those sessions get their own
section.

- **Copy resume command** stops the old process and opens the session again in your terminal.
- **Stop** in the app, or **Copy stop command** in a browser, only stops it. The session moves to *Ended*, where you can still
  resume it. If it is in the middle of a turn, Stop takes a second click.

### Ended

Sessions stay for 24 hours, or up to 30 days if you choose so in the app's Settings. **Copy resume command** puts the way back on
your clipboard:

```
cd <cwd> && claude --resume <uuid>
```

Right directory, right session. Claude Code brings back the model and permission mode the session was using, with
[a few exceptions](https://code.claude.com/docs/en/sessions#permission-mode-on-resume): one that was bypassing permissions, for
example, starts in your default mode instead.

### Pinned

Pin a session that you want to get back to in a few days, and close its tab. Once it has ended, it stays in a section of its own
instead of going to *Ended*, whatever time you chose for those.

- **Point at any session in the app and click the pin,** right of the time. Click it again to unpin it. A browser shows which ones are
  pinned, but only the app can change that.
- **It stays pinned when you resume it,** until you unpin it. An ended one then goes to *Ended*, for the usual time from that moment.
- **Claude Code deletes a conversation after 30 days without a change,** and then there is nothing left to resume. From five days
  before, the session says so. Resume it and say something to start the 30 days again, or set
  [`cleanupPeriodDays`](https://code.claude.com/docs/en/settings) in `~/.claude/settings.json` to keep all of them for longer.

## The macOS app

- **The menu bar icon** is solid amber when a session waits for you, and outlined in amber when one asked you something. Both show
  how many. With nothing for you, it is faded unless a session is running.
- **Click it for the panel,** with every session. Its window button opens the whole dashboard in a window.
- **Click a session to go to its tab** in iTerm, Terminal, Ghostty (1.4 or later) or a JetBrains IDE, its window in
  VS Code, or its session in the Claude app. Other apps are only brought to the front. The first time, macOS asks whether the
  app may control iTerm, Terminal or Ghostty.
- **No icon?** macOS hides some when the menu bar is full. Open Ambertile again, from Applications or Spotlight, and the
  dashboard's window opens.
- **It notifies you** when a session waits for you, asks you something, finishes, or stops with an error. Click the notification,
  or its Open button, to go to the session's tab. It goes away by itself once you have dealt with it. macOS asks for your
  permission the first time.

The app is built on your Mac, so to macOS each update can look like another app. If notifications or going to a tab stop
working after one, allow Ambertile again in System Settings.

**Settings** opens from the panel's gear, with Cmd-comma, or by right-clicking the icon. There you choose:

- whether sessions can [keep your Mac awake](#keeping-your-mac-awake)
- whether the app opens at login, and whether it goes in the Dock while a window is open
- what the menu bar shows
- which notifications you get
- the theme, and how long ended sessions are kept. These two count for the page in your browser too, but only
  the app can change them.

### Keeping your Mac awake

Claude Code keeps your Mac awake while Claude works on a turn, but not while only a background command still runs, such as a long
build. The app can do that. Turn on "Let sessions keep the Mac awake" in Settings, under General. Nothing is kept awake yet: you
choose for which sessions.

- **Point at a session and click the cup,** left of the pin. You can do so before you even send the prompt, and it stays on
  for the session's next commands. Click it again to turn it off.
- **A full cup means that your Mac is being kept awake.** An empty one is on, but your Mac may sleep, and the line under the
  session's commands says why. The menu bar shows a cup too: full if any session keeps your Mac awake.
- **It goes on for a minute after a command ends,** so that Claude can pick up again before your Mac sleeps.
- **For at most 2 hours per command,** as some never end, such as a dev server. Turn the cup off and on for 2 more.
- **Not on battery below 20%.** It goes on once you plug in your Mac.
- **Closing the lid still puts your Mac to sleep.** The display can turn off too.
- **It is off again** once the session ends or the app restarts.
- **A command that puts itself in the background,** such as with `nohup … &`, can't be followed, so your Mac may sleep before it is done.

## Claude's limits

The app can show how much of Claude's 5-hour and 7-day limits you have used. Turn on "Read the 5-hour and 7-day limits" in
Settings, under Menu bar. It needs a Claude subscription that reports them.

- **The menu bar gets a circle for each,** next to the icon: one of five parts for the 5 hours, and one of seven for the 7 days.
  You can show one always, from 75%, or never.
- **Click the circles in the panel or the window** to see when each limit resets. "Runs out ~16:10" means that you would reach it
  before that, if you keep using Claude at the average rate so far. There is no estimate in the first tenth.
- **At 90% a circle turns red,** and you get a notification, once until the limit resets.
- **"–" means that there is no number yet.** They come with Claude's replies, so use on the web or a phone only shows after the
  next reply in Claude Code. A dimmed 0 means that the limit has reset since.

### Usage history

"History…" under the 7-day limit opens a window with a bar for each week, once one has ended. A week goes from one reset to the next.

- **Click a week** to see how much you used on each of its days. A day starts at the hour of the reset too.
- **A bar is red from 90%,** and the week says when the limit was reached.
- **"In part"** is the week in which the history starts. What you used before that day isn't split into days.
- **If Anthropic resets the limit early,** the days count on from there, and the week says when it was. A week that is over keeps the highest number.
- **Use on the web or a phone** counts on the day of the next reply in Claude Code, and is missing if none came before the reset.

"Usage history" in Settings, under Menu bar, opens it too. "Delete…" there removes it for good, and a new one starts as you use Claude.
It stays when you turn the limits off, but nothing is added meanwhile: what you used then counts on the day you turn them on again.

### Usage credits

Usage credits, once called extra usage, pay for what you use beyond the limits. "Show your usage credits" in Settings, under Menu bar,
adds them as a green circle in one piece, and as the outermost ring: "€4.00 of €10.00 used, as of 15:58". It needs the limits to be on.

- **This goes online, so it is off at first** and asks you before it turns on. Claude Code doesn't tell its status line about
  them, so the app sends your Claude Code login to Anthropic, which answers with your usage. Nothing about your sessions is sent.
- **It asks at most every 5 minutes.** With the circle in the menu bar, also one that shows from 75%, it keeps asking. If you set
  that to Never, it asks only while the panel or the window is open.
- **The total is your monthly limit,** not what is left of credits that you bought. Without a monthly limit there is no percentage, so
  the circle shows "–".
- **At 90% it turns red,** but there is no notification.
- **If it can't be read,** Settings says why. The last answer stays for an hour, with its time, and then the circle shows "–".
- **It can stop working,** as Anthropic doesn't document this. It also doesn't work with `CLAUDE_CONFIG_DIR`.

### What it changes in your settings

Claude Code only tells its [status line](https://code.claude.com/docs/en/statusline) about the limits. So this changes `statusLine`
in `~/.claude/settings.json` to a step of the app's, which saves the limits and then runs the command you had. Your status line
looks the same, and turning the setting off puts your command back. If you had no status line, Claude Code hides its hints below the
prompt, such as `? for shortcuts`, while this is on.

It also keeps a history of the limits in `~/.claude/ambertile-usage/history.jsonl`: the time, how much was used and when each limit
resets, and nothing about your sessions. It stays on your Mac, and you can [delete it](#usage-history) at any time.

Copies of `settings.json` from before the last five changes are in `~/.claude/ambertile-usage/backups`. They hold all that the file does, also a key if you keep one there. If you sync `settings.json`
between computers, the status line stays empty where this isn't turned on too.

## The page in your browser

`/ambertile:dashboard` prints its link. The page is rebuilt whenever a session does something, so you never have to run
anything to keep it up to date.

- **You don't have to look at it.** The tab's title counts the sessions that need you, as in *(2) Ambertile*, and its icon
  turns amber.
- **It refreshes every 2 seconds,** and the instant you switch back to it. In the background it's every 10 seconds, which the
  browser may slow down to about once a minute.
- **Find a session** by pressing <kbd>/</kbd> and typing part of its name, repo, branch, worktree, app, prompt or question.
  <kbd>Esc</kbd> clears the filter. This works in the app too.
- **The latest eight ended sessions are listed,** and a button under them shows the older ones. The filter finds those too.

## What is saved

Claude Code's hooks write one small file per session in `~/.claude/ambertile-data`, as it starts, works, asks, stops and
ends. They run `git` and Python: no model, no network, and nothing that keeps running. The app saves nothing about your usage
credits.

- **Of your prompts, up to 200 characters of the last one.** Anyone who can see the page can read that. A short paste looks like
  typing to the plugin, so it can show up too.
- **Of Claude's replies, only the question,** with the sentence before it if both are short.
- **Never a command.** A step or a permission shows Claude's own description of the command, or a few words such as
  “Editing app.py”.
- **Ended sessions are deleted** after 24 hours, or after the time you chose, the next time any session does something. A pinned one stays for as long as it can be resumed. Which ones you pinned is in `pins.json`. One that was closed before anything was said isn't
  shown, since there is nothing to resume.

Text from a session is never trusted: the page shows it as plain text, never as HTML. The only
part of a command that comes from one is its folder, and that is quoted.

## How accurate it is

A dashboard that lies is worse than no dashboard, so:

- **State is reported, not guessed from silence.** A failed turn says why, an interrupted one goes to *idle*, and a tool
  that runs for an hour still reads *running*.
- **Asked you is the one guess.** It looks for a question mark in the last paragraph of the reply, so “Tell me when it's done” still
  reads *idle*.
- **A card can be late.** Claude Code doesn't report when you approve a prompt, or when a session crashes. The card follows at the
  next event of any session, so it can stay amber while the approved tool runs.
- **Crashes get noticed.** A session that dies without a clean exit is spotted because its process is gone, and is marked ended.
  Where processes can't be checked reliably, that is ignored entirely rather than wrongly ending everything.

## When something doesn't work

- **There is no page, or no sessions.** Run `/reload-plugins` in an open session and send it a prompt, as the first event makes the
  page. If nothing appears, see whether `python3 --version` and `git --version` work in a terminal. If not, run
  `xcode-select --install`.
- **A session shows little.** It was open before you installed the plugin, so only its name and state are known. Run
  `/reload-plugins` in it.
- **The app says that it needs a newer version of the plugin.** [Update both](../README.md#update).
- **A click only opens the terminal, not its tab.** macOS asks once whether Ambertile may control iTerm, Terminal or Ghostty.
  Allow it in System Settings > Privacy & Security > Automation. Ghostty needs to be 1.4 or later, without
  `macos-applescript = false` in its config. In other terminals the tab can't be selected.
- **There are no notifications.** Allow them in System Settings > Notifications > Ambertile, and see that a Focus isn't on.
- **The icon isn't there.** macOS hides some when the menu bar is full. Open the app again, and its window shows.
- **Claude Code's status line is empty.** `~/.claude/ambertile-usage` was deleted while Claude's limits were on. In the app's
  Settings, under Menu bar, choose "Connect Again" or turn the limits off. If it can't tell what you had before, change `statusLine`
  in Claude Code's `settings.json` yourself.
