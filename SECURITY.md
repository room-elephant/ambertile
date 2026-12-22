# Security

**Report a problem in private,** with "Report a vulnerability" under this repo's Security tab. Please don't open an issue for it.
Only the latest version gets fixes.

What is worth knowing when you look for one:

- **It makes no network requests, except one that you turn on.** The hooks run Python and `git`, and the app shows a page from
  your disk. With "Show your usage credits" on, the app reads Claude Code's login from the Keychain and sends it to
  `https://api.anthropic.com/api/oauth/usage`, at most every 5 minutes. It follows no redirect, never saves the login, and sends
  nothing else.
- **It saves part of your prompts and of Claude's questions** in `~/.claude/ambertile-data`, readable only by your user.
  [What is saved](docs/guide.md#what-is-saved) has the list.
- **It can stop a Claude Code session,** but only one without a terminal, when you click Stop or paste the command. It compares
  the start time of the process first, so that it never stops another program.
- **It changes Claude Code's `settings.json`** only if you turn on Claude's limits, and only the `statusLine` in it.
- **Text from a session is never trusted.** The page shows it as plain text, and what goes into a command is quoted.
