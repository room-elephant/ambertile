<h1 align="center">Ambertile</h1>

<p align="center">
  <strong>Know which Claude Code session needs you.</strong><br>
  All the sessions on your Mac, in the menu bar or on a page in your browser.<br>
  <a href="https://roomelephant.com/projects/ambertile/">Ambertile on roomelephant.com</a>
</p>

<p align="center">
  <img src="docs/demo.gif" width="860" alt="The menu bar icon turns amber with the number 2, and two notifications say which sessions need you. A click on Open in the first goes to its tab in iTerm, where you approve a command, and the icon counts 1. A click on the icon opens the panel with Claude's limits and the other session, which has a question. A click on it opens its tab, you answer, and the icon goes back to plain.">
</p>

- **See who is waiting.** The icon turns amber and counts the sessions that need you. Click it to read what each one asks.
- **Get notified** when a session needs you, finishes, or stops with an error.
- **Go straight to it.** Click a session to open its tab in iTerm, Terminal, Ghostty or a JetBrains IDE, or its window in VS Code.
  Other apps are brought to the front.
- **Pick up where you left off.** Ended sessions stay for 24 hours, with the command that resumes them.
- **Watch Claude's limits.** If you want, see how much of the 5-hour and 7-day ones you have used, and of your
  usage credits.

**The app is optional.** Ambertile also runs without it, directly in your browser: the same sessions on a page that
updates itself. Notifications, going to a session's tab and Claude's limits need the app.

## Get started

You need a Mac, Claude Code 2.1.335 or later, and Apple's command line tools, which bring `python3` and `git`. If you don't have
the tools, run `xcode-select --install` in a terminal. Linux and Windows aren't supported.

**1. Install the plugin,** in Claude Code:

```
/plugin marketplace add room-elephant/ambertile
```

```
/plugin install ambertile@ambertile-marketplace
```

Then run `/reload-plugins` there, and in every other session that is open.

**2. Put it in your menu bar.** This builds the app on your Mac and opens it. It needs macOS 14.5 or later.

```
/ambertile:app
```

<p align="center">
  <img src="docs/app.png" width="860" alt="The menu bar icon, solid amber with the number 2. Its panel says that two sessions need you, and lists them first, above the running ones. Beside it are three notifications: one session needs your permission, one needs your answer, and one has finished.">
</p>

That's it. Every session shows up by itself, also those that were already open.

**Without the app:** skip step 2 and run `/ambertile:dashboard`. It gives you the link to the page. Keep it open in a tab,
as the tab's title counts the sessions that need you.

<p align="center">
  <img src="docs/dashboard.png" width="760" alt="The page in a browser. The headline says that two sessions need you, and lists them first and largest. Running and idle sessions follow, and one that was left running.">
</p>

## What a session can be

| | |
|---|---|
| **Waiting** | it can't go on without you, such as when it needs your permission |
| **Asked you** | it finished its turn with a question, such as “Want me to open the pull request?” |
| **Running** | it is working right now |
| **Idle** | it is at its prompt, and nothing is pending. If its last turn failed, it says why |
| **Ended** | it was quit, cleared or crashed, and you can resume it |

Closing a terminal tab doesn't always stop Claude. A session that still runs without one is listed under **Left running**,
where you can stop it or resume it.

[The guide](docs/guide.md) explains the rest: what each card shows, the app and its settings, Claude's limits, and
[what to do when something doesn't work](docs/guide.md#when-something-doesnt-work).

## Your data

- **Everything stays on your Mac.** The plugin and the app make no network requests, unless you turn on
  [usage credits](docs/guide.md#usage-credits) in the app. That sends your Claude Code login to Anthropic, and nothing about your sessions.
- **Watching your sessions uses no tokens.** Claude Code's hooks run small scripts, and never a model.
- **It saves** each session's name, folder and branch, what it is doing, the start of your last prompt, and the question
  Claude asked. All of that is in `~/.claude/ambertile-data`.
- **It never shows a command,** only Claude's description of it, as a command may hold a secret.

[More about what is saved](docs/guide.md#what-is-saved), and [how it knows what a session is doing](docs/guide.md#how-accurate-it-is).

## Update

In a terminal:

```bash
claude plugin marketplace update ambertile-marketplace
claude plugin update ambertile@ambertile-marketplace
```

Then run `/reload-plugins` in every open session. If you use the app, run `/ambertile:app` again too, as it isn't
updated with the plugin. The [changelog](CHANGELOG.md) says what is new.

## Uninstall

**1. The app,** if you use it. In its Settings, turn off "Open at login" and "Read the 5-hour and 7-day limits" first. The second puts
your own status line back, which would stay empty otherwise. Then quit the app and move it to the Trash. It is in Applications, or
in the Applications folder inside your home folder.

**2. The plugin.** This removes it along with its marketplace:

```bash
claude plugin marketplace remove ambertile-marketplace
```

Then run `/reload-plugins` in every open session, or close it. Until then it still writes its data.

**3. Your data,** if you want that gone too:

```bash
rm -rf ~/.claude/ambertile-data ~/.claude/ambertile-usage
defaults delete com.roomelephant.ambertile
```

## Working on it

[How it works](docs/how-it-works.md) has the flow and the states, [`CLAUDE.md`](CLAUDE.md) the rules to keep, and the
[design notes](docs/design-notes.md) the reasons for them. To help, see [Contributing](CONTRIBUTING.md), and for a
security problem, [Security](SECURITY.md).

## Licence

[MIT](LICENSE). Ambertile isn't made by Anthropic.
