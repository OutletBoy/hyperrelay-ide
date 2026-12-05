---
name: full-skill
description: Turns a request -> a checked result when a < b holds. Use when the full shape is wanted.
license: Apache-2.0
compatibility: Needs git and Python 3.10 or newer.
metadata:
  version: "1.0"
  authored: "2026-06-10"
  composes-with: "plain-skill"
allowed-tools: Bash Read
---

# Full skill

Use Bash to run the script and Read to open the guide.

The guide is [here](references/guide.md); the same file as code: `references/guide.md`.
Run `./scripts/run.sh` to fetch the data. A script must never call input( itself.
Prose may mention a bare `scripts/` folder without naming a file.
