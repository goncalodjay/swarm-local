# Inspect a lane in the terminal

Select a lane from the menu to focus its coder. Use the arrow keys to move between the coder and reviewer. Press **Enter** to open the selected role's terminal. The plan summary shows the slice stage separately from the terminal's activity: a finished turn does not imply a merged PR.

| Key | Action |
| --- | --- |
| `p` | Read the active plan's general Markdown. |
| `o` | Read the slice assigned to the selected lane. |
| `h` | Open the selected role's message history. |
| `j` / `k` or arrows | Scroll the document. |
| `g` / `G` | Jump to the beginning or end. |
| `Esc` | Return to the dashboard. |

You can also click the document in the plan summary. The viewer is read-only. It reads Markdown under `.swarmforge/plan/` and refuses symlinks and parent-directory paths. If a document is missing, check that the specifier has written the plan and its slice files.
