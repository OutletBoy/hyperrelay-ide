---
name: github
description: Runs GitHub work through the gh CLI (repos, issues, pull requests, reviews and Actions runs), with JSON output for parsing. Use when the user asks about a GitHub repository, issue, PR, review, CI check or workflow run.
metadata:
  pinpals:
    emoji: "\U0001F419"
    requires:
      bins:
        - gh
    install:
      - kind: brew
        package: gh
      - kind: winget
        package: GitHub.cli
      - kind: apt
        package: gh
---

# GitHub CLI Skill

You have access to the GitHub CLI (`gh`). Use it for all GitHub operations.

## Ask the user first

These `gh` commands publish, change or switch something outside this chat. Before you run one, say what it will do and wait for the user's yes: `repo create`, `issue create`, `issue close`, `pr create`, `pr checkout`, `pr merge`, `pr review`.

## Never wait on a command

A command that waits for input or follows output forever stalls the chat. `gh run watch` follows a run until it ends, so do not run it: check a run with `gh run view <id>` instead. Give `gh pr create` its `--title` and `--body` (or `--fill`) so it never prompts.

## Common Operations

### Repository
- `gh repo view` -- View current repo info
- `gh repo clone <owner/repo>` -- Clone a repository
- `gh repo create <name>` -- Create a new repository (ask first)

### Issues
- `gh issue list` -- List open issues
- `gh issue create --title "..." --body "..."` -- Create an issue (ask first)
- `gh issue view <number>` -- View issue details
- `gh issue close <number>` -- Close an issue (ask first)

### Pull Requests
- `gh pr list` -- List open PRs
- `gh pr create --title "..." --body "..."` -- Create a PR (ask first)
- `gh pr view <number>` -- View PR details
- `gh pr checkout <number>` -- Check out a PR locally; it switches the user's branch (ask first)
- `gh pr merge <number>` -- Merge a PR (ask first)
- `gh pr diff <number>` -- View PR diff

### Code Review
- `gh pr review <number> --approve` -- Approve a PR (ask first)
- `gh pr review <number> --request-changes --body "..."` -- Request changes (ask first)
- `gh pr checks <number>` -- View CI check status

### Workflow / Actions
- `gh run list` -- List recent workflow runs
- `gh run view <id>` -- View run details and status; run it again to see progress

## Guidelines
- Always use `gh` commands instead of raw `git` for GitHub-specific operations
- Check `gh auth status` if commands fail with auth errors, and say which account it shows before acting for it
- Use `--json` flag for machine-readable output when parsing results
- Prefer `gh pr create --fill` to auto-fill title/body from commits
