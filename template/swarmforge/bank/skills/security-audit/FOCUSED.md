# Focused review

The `focused` mode of a feature: one pass, by yourself, over the diff since the feature's base commit and the entry points and data it directly touches. No phases, no audit artifacts. Read only the companion files that match the diff.

## Project profile

When `.swarmforge/security/profile.md` exists (master checkout), read it first: it says what this project trusts, exposes and protects. It narrows where to look; it never turns a proven flaw into a safe one.

## What to check

- **Entry points**: input from a user, network, file, environment or another process reaches a query, command, path, template, URL or deserializer only validated or escaped.
- **Authorization**: each new operation checks who asks and whose data it touches.
- **Secrets**: none in the code, logs, errors or command lines.
- **Credentials and destinations**: a key or token is only sent to the destination it belongs to. A configurable base URL, a redirect or a proxy must not receive it.
- **Slow regexes**: no pattern with nested or overlapping repetition on input someone else controls. Time it with a long non-matching string.
- **Untrusted content on screen**: text from outside printed to a terminal or log has control and escape sequences removed.
- **Size limits**: reads, uploads, responses, decompression, collections and recursion driven by outside input are bounded.
- **Dependencies**: a new one is needed, maintained and pinned.

## Proving a finding

Confirm it against the source and, when you can, reproduce it with dummy data against local services only. The sandbox rules of `SKILL.md` govern hostile target code and the full audit: they do not stop you from running the project's own code and tests as you do in the rest of the review.
