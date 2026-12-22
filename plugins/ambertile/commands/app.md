---
description: Put Ambertile in the macOS menu bar, or update it there.
allowed-tools: Bash(bash "${CLAUDE_PLUGIN_ROOT}/app/install.sh")
disable-model-invocation: true
---

Run this exactly as it is, with a timeout of 10 minutes. It builds the app, quits an older one and opens the new one:

```bash
bash "${CLAUDE_PLUGIN_ROOT}/app/install.sh"
```

If it worked, reply with its last line, then say that the icon is in the menu bar, that macOS may ask whether the app can
send notifications, and that the gear in its panel has the settings, such as opening at login.

If it failed, say why in a sentence or two, and what the user can do about it. Don't install, change or retry anything yourself.
