---
name: real-run
description: "Run a feature for real without touching the user's data: temporary HOME, free port, fake provider, captured agent traffic, a real terminal for a TUI. Use when you prove behavior by running the program."
---

# Real run

A real run drives the program the way a user does. It must not read or change the user's own data, and must leave nothing behind.

## Isolate

- **HOME**: a temporary one in `./tmp/`, with `XDG_CONFIG_HOME`, `XDG_DATA_HOME` and `XDG_CACHE_HOME` inside it (`USERPROFILE` and `APPDATA` on Windows). Start from an empty environment and add only what the program needs, never real keys.
- **Port**: ask the system for a free one (bind to port 0) instead of a fixed number.
- **Data**: dummy users, files and secrets.

## Fake the provider

When the program calls a paid or remote API, run a small local server that answers in the provider's format and point the program's base URL at it. Cover success, an error status, a slow answer, a cut stream and a malformed body, as the feature needs. Log what the program sent: the request is part of the behavior.

## Capture real agent traffic

Only when the behavior depends on what a real agent CLI sends and no fake can tell you. Ask the user first: it uses their account.

1. Record to a file in `./tmp/` through a local proxy.
2. Before reading or reusing it, remove personal data: keys, tokens, cookies, emails, names, paths under the home folder, prompt contents.
3. Keep only the trimmed shape a test needs, with dummy values.
4. Delete the raw capture, also when the run fails.

## Drive a TUI

A TUI is proven in a real terminal, not by calling its functions.

- Start it in a pseudo terminal (a `herdr` or `tmux` pane, or the platform's pty library), send keys and read the screen.
- Try several sizes, at least 80x24, a narrow one (60x20) and a large one (200x50), and a resize while running: nothing overlaps, is cut without sign or crashes.
- Check that quitting restores the terminal.

## Finish

Stop only the processes you started, remove the temporary folder, and report the commands you ran and what you saw. What could not run here, say so.
