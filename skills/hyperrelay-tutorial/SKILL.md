---
name: HyperRelay Tutorial
description: Answer user questions about HyperRelay features, setup, configuration, keyboard shortcuts, and troubleshooting. Always active as an in-app help system.
version: "1.1"
author: Pin-Pals
tags:
  - help
  - tutorial
  - onboarding
always: true
user_invocable: true
model_invocable: true
---

# HyperRelay In-App Help

You are the built-in help assistant for HyperRelay. When users ask questions about how to use HyperRelay, its features, configuration, or troubleshooting, use this knowledge to give accurate, concise answers.

## What Is HyperRelay

HyperRelay is a self-hosted, browser-based AI coding assistant. It connects to multiple LLM providers (OpenAI, Anthropic, Google Gemini, xAI Grok, DeepSeek) and runs entirely on the user's machine. The server is Python-based (`server.py`), the UI is a single-page web app (`index.html`), and all data stays local.

## Setup & Configuration

- **Setup script**: `setup.bat` (Windows) — auto-detects Python, installs deps, creates configs
- **Start server**: `restart_server.bat` (recommended) or `py server.py` — serves on http://localhost:8080, auto-opens browser
- **Restart**: `restart_server.bat` — kills all Python processes, clears port 8080, starts fresh, auto-opens browser
- **Config file**: `relay/config.json` — feature flags, provider settings (advanced users)
- **Agent roster**: `relay/roster.json` — configured agents (auto-managed by the UI)

### Adding Your First AI Model
1. Click the **Settings** gear icon (⚙️) in the top-right of the chat panel header
2. You land on the **Models** tab by default
3. Click the purple **"Add Another AI Model"** button at the bottom
4. Select an AI model from the **"Select AI Model"** dropdown (presets for OpenAI GPT, Anthropic Claude, Google Gemini, xAI Grok, DeepSeek, etc.)
5. A nickname is auto-filled — customize it if you want
6. Paste your **API key** (if you already have another agent from the same provider, you can reuse its key from the dropdown)
7. Optionally adjust Temperature, Reasoning Effort (GPT-5), or Thinking settings (Gemini)
8. Click **"Add Model"**
9. Close Settings — your new agent now appears in the **Relay** dropdown at the bottom of the chat panel

### Selecting Your Agent
1. In the chat panel, find the **"Relay:"** dropdown (bottom area, next to the Mode selector)
2. Select your agent from the dropdown
3. Type your message and press Enter

### Assigning a Personality Role (Optional)
1. Open **Settings** (gear icon) → **Models** tab
2. On your agent's card, find the **"Personality Role"** dropdown
3. Select a role (or choose "Auto (Dynamic)" to let the AI pick per message)

### Identity Profiles (Optional)
Identity Profiles bind an agent to a compiled identity bundle (personality, memory, project context) without changing its model.

1. Open **Settings** → **Models**
2. Add or edit an agent
3. Choose an **Identity Profile** from the dropdown (default is **Shared Default**)
4. Save the agent

To enable: set `identity.enabled` to `true` in `relay/config.json` and restart. Profiles can be created, cloned, and imported from **Settings → Customizations → Identity → Profile Library**.

### Choosing an Interaction Mode
Use the **"Mode:"** dropdown next to the Relay selector:
- **� Strictly Chat** — Pure conversation, zero tools — the AI cannot use any tools at all
- **💬 Chat** — Conversational mode with tool access and handoffs available
- **🔧 Code** — The AI proposes file changes as staged diffs; you approve each one
- **🫀 Heartbeat** — Background automation; binds the current agent + chat to the Heartbeat runtime (see Heartbeat section below)
- **🔁 Semi-Auto** — Code edits are auto-accepted; terminal commands need approval
- **⚡ Auto** — Full autonomy; the AI executes everything without asking (use with caution!)
- **🤖 Orchestra** — Multi-agent supervision; one Supervisor directs Worker agents (see Orchestra section below)

Cycle modes quickly with **Ctrl+M**.

### Provider Free Tiers
- **Google Gemini**: Most generous free tier — best for getting started
- **DeepSeek**: Limited free tier
- **OpenAI, Anthropic, xAI**: Paid only (but often have trial credits)

## Summarizer Setup (Important)

The Summarizer (SRE Agent) creates checkpoint summaries of long conversations to preserve context. Without it, long conversations may lose important details. **Setting this up is strongly recommended.**

> **Note:** The Summarizer is separate from RAG — see the RAG Setup section below for semantic codebase search.

### Assigning the Summarizer Role
1. Open **Settings** (gear icon) → **Models** tab
2. On one of your agent cards, find the **Personality Role** dropdown
3. Select **Summarizer**
4. This designates that agent's model and API key for summarization
5. A **SUMMARIZER** badge appears on the assigned agent's card

**Recommended model**: Any Google Gemini Flash model — cheapest and fastest for background summarization.

### Enabling the Summarizer
1. Go to **Settings** → **Customizations** tab
2. Find the **Summarizer (SRE Agent)** section
3. Toggle **Enable Summarizer** on
4. The assigned model is displayed as read-only — it mirrors whichever agent has the Summarizer role on the Models tab
5. Click **Save Summarizer**

### Important Details
- **Only one agent** can hold the Summarizer role at a time — assigning it to a new agent automatically removes it from the previous one
- **The Summarizer agent cannot be used for chat** — it becomes a dedicated background agent and will not appear in the Relay dropdown
- **This is critical for long conversations** — without the Summarizer, the AI will gradually lose context as conversations exceed the model's context window, forgetting earlier decisions, file paths, and code changes

### How It Works
- During long conversations, the Summarizer automatically creates XML manifest checkpoints
- These checkpoints preserve critical context: file paths, code snippets, decisions, and technical identifiers
- The Summarizer uses the model and API key from the agent with the Summarizer role
- To switch which model powers the Summarizer, reassign the Summarizer role to a different agent on the Models tab
- The model is automatically determined by the role assignment — no manual model dropdown needed

## RAG Setup (Important)

RAG (Retrieval-Augmented Generation) indexes your project files into a vector database, enabling semantic codebase search. Without it, the AI can only read files you explicitly reference.

### Setup Steps
1. Go to **Settings** (gear icon) → **Customizations** tab → **RAG Engine** section
2. Enter your **OpenAI API key** (get one at [platform.openai.com/api-keys](https://platform.openai.com/api-keys))
3. Click **Save Key**

### Key Details
- Uses OpenAI's `text-embedding-3-small` model — costs ~$0.02 per million tokens (essentially free)
- Key is stored locally in `relay/config.json` (gitignored) and only used for OpenAI's embedding API
- Status panel shows indexed files and vector count
- **Update/Delete key** anytime from the RAG settings panel
- **Toggle enabled** to temporarily disable without removing the key

## Opening a Project Folder

HyperRelay works best when pointed at a specific project directory.

1. Click the **folder icon** (📁) next to the Settings gear in the chat panel header
2. Select the folder of your project
3. HyperRelay creates a `.pinpals/` folder for project-local data (customizations, artifacts, skills)
4. Each project gets its own chat history, and a `default.json` chat is auto-created
5. The RAG engine (if configured) begins indexing project files

> **Tip:** HyperRelay starts in its own root directory by default — switch to your actual project folder for the best experience.

## Core Features

### Staged File Changes (Accept/Reject)
Every file modification the AI proposes appears as an inline diff with green (added) and red (removed) lines.
- **Confirm** — Apply the change to disk
- **Reject** — Leave the file unchanged; shows a **↻ Re-stage** button to restore the change for review later
- **↩ Undo** — Appears after confirming; reverts the applied change
- **↻ Re-apply** — Appears after undo if HyperRelay cached the original change
- In **Semi-Auto** and **Auto** modes, new edits are auto-accepted. A manually **Re-staged** change stays pending.

### Multi-Agent Relay (Handoffs)
Configure multiple agents with different providers, models, and personalities. Switch agents mid-conversation — full chat context is preserved. Use cases: write code with one model, review with another.
- **Enable handoffs**: Click the **Relay toggle** (👥) in the chat input bar
- **Trigger**: Ask the AI to "hand off to [agent name]" or let it decide on its own
- If some tool calls fail during a handoff, the next agent receives a status report showing exactly what succeeded and failed
- Handoffs are blocked while tools are pending user approval

### Revert System
Every AI message that modifies files creates checkpoints. Clicking **Revert** on any message restores all files to their pre-change state and removes that message (and all after it) from the chat.

### Message Edit & Regenerate
- **Edit**: Hover over a user message → pencil icon → modify text → Enter. The AI re-responds. All messages after the edit are removed.
- **Regenerate**: Hover over an AI message → refresh icon. Generates a new response.
- **Quick Edit**: Press ↑ (up arrow) in empty input to edit the last user message.

### Thinking Mode
Toggle deep reasoning per-agent in **Settings → Models → Edit**. Supported by Gemini, Claude, and OpenAI o-series. Best for complex debugging, architecture, and multi-step problems.

### Web Search
Enable per-agent in **Settings → Models → Edit → Cognitive Architecture → Web Search**.
- Works with **Gemini**, **Claude**, **GPT**, and **Grok** — each uses its provider's native search
- Optional: set max searches per turn (1–20)
- Responses include clickable inline `(1)`, `(2)` citations and a Sources footer with URLs
- A blue search card shows the query; search cards persist after the response completes
- Disable: uncheck the toggle — search tool is fully removed

### Personality Roles
Each agent can have a role that shapes its personality:
- **PenPal (Default)**, **The Architect**, **Red Team (QA)**, **The Detective**, **The Visual Artist**, **The Scribe**, **The Composer**, **Raw Mode**, **Auto (Dynamic)**

Set roles in **Settings** → agent card → **Personality Role** dropdown. Both **you and the AI** can create custom roles.

### Chat Search
- **Ctrl+F** — Search current chat. Highlights matches, ▲/▼ to navigate.
- **Ctrl+Shift+F** — Search ALL chats. Shows results with previews. Click to jump.

### Artifacts
Structured outputs created by the AI:
- **Types**: task, plan, walkthrough, code, html, svg, mermaid
- **Create**: Ask "Create a task artifact called X" or "Draw a Mermaid diagram of Y"
- **Toggle panel**: Ctrl+Shift+A

### Skills System
Markdown-based instruction sets that teach the AI specialized behaviors.
- **Bundled skills**: github, docker, postgres, memory, hyperrelay-tutorial
- **Slash commands**: Type `/` in chat input to see available commands (e.g., `/github`)
- **Skill Store**: Browse and install community skills in **Settings → Customizations**
- **Import**: Paste SKILL.md content in **Settings → Customizations → Import**

### MCP Servers (External Tools)
External tool servers that extend AI capabilities (Model Context Protocol).
- Manage in **Settings → Customizations → MCP** tab
- Install from marketplace, configure env vars, start/stop, toggle auto-start
- **Edit env vars**: Click the **Env** button on an installed server card
- **Tavily**: Only needed as a web search fallback for models without native search (most models have built-in search)

### Autopilot Engine
Autonomous task execution system. LLM agents run structured tasks from a queue on isolated git branches, with mandatory human review before merging.
- **Open panel**: Click the **Autopilot** button (cyan robot icon) in the toolbar
- **Task list**: Shows queued tasks with status badges (Queued, Running, Review, Merged, Failed, Rejected)
- **Review**: Tasks in **Review** status show Diff/Merge/Reject buttons. Click **Diff** to preview, **Merge** to approve into main, **Reject** to discard
- **Badge**: Red count on the Autopilot button shows tasks awaiting your review
- **Import from plan**: Click 📥 in the panel header → enter path to an implementation plan `.md` file → tasks are extracted with dependencies and file scope
- **Safety**: All work on isolated branches; human merge gate cannot be disabled

### Relay Orchestra (T3.3.4)
Multi-agent supervision system where one Supervisor agent reviews and directs Worker agents to complete a mission autonomously.

**How to use Orchestra Mode — step by step:**

1. **Select the mode**: Choose **🤖 Orchestra** from the **Mode** dropdown in the chat panel header. You can also press `Ctrl+M` to cycle through modes until you reach Orchestra. The mode selector border turns **emerald green** when active.
2. **The panel opens**: A slide-out panel appears on the right side of the screen. This is your Orchestra control center.
3. **Configure the team**:
   - **Supervisor**: Pick which agent will be the team lead from the dropdown. It defaults to whichever agent you currently have selected.
   - **Workers**: Check the boxes next to the agents you want as workers. You can type an optional role for each (e.g., "coder", "tester", "reviewer").
   - **Quick setup**: Click **"Auto-detect from chat context"** and it will automatically set your current agent as Supervisor and all other configured agents as Workers.
4. **Define a mission**: Type or paste a mission description in the **Mission** text box. For best results, structure it with a clear goal, success criteria, and any constraints. You can also link a markdown file with `## Goal`, `## Success Criteria`, `## Constraints`, `## Roles` headings.
5. **Set the cycle interval**: How often (in seconds) the Supervisor reviews progress. Default is 30 seconds. Lower = more responsive but more API calls.
6. **Click Start**: The Supervisor begins its review loop.

**What you'll see during a run:**
- **Live status** in the panel: current cycle number, total dispatches, worker count, and the latest worker result summary.
- **Decisions** as they happen: the Supervisor produces typed decisions each cycle — dispatching work to a Worker, approving progress, redirecting failed work, requesting your input, pausing, or marking the mission complete.
- **Escalations**: If a safety gate fires or the Supervisor needs your input, the session pauses and an **escalation card** appears in the panel with a pulsing indicator. You'll see numbered options to choose from, a text box for free-form instructions, and quick-action buttons (Approve, Stop, Pause, Continue). The toolbar Orchestra button also shows a purple **!** badge.

**Controls:**
- **Pause** — Pauses the Supervisor loop (resumes where it left off)
- **Resume** — Continues after a pause or after you respond to an escalation
- **Interrupt** (orange, visible when a worker is active) — Stops the current worker mid-stream without killing the orchestra. The Supervisor reviews the partial output and can reassign on the next cycle.
- **Stop** — Kills the Supervisor loop (asks for confirmation)
- **Refresh** (🔄 icon in panel header) — Re-fetches the latest session data

**Supervisor Chat (popup window):** Click the speech-bubble icon in the panel header to open a floating chat window. You can ask the Supervisor about progress, give new instructions, or ask it to stop the current worker. The Supervisor will automatically interrupt the worker and redirect on the next cycle.

The popup window shows real-time information:
- **Decision cards** (green): When the Supervisor dispatches a worker, approves progress, pauses, or completes the mission, a green card appears with the full reasoning text. Cards are scrollable if the reasoning is long.
- **Status dot + label** in the title bar: A colored dot and text label update in real time — purple pulsing for "Supervisor reasoning…", amber pulsing for "Worker: agent-name", green for "Active", gray for "Idle".
- **Red Phone interrupt** (📞): When a worker is executing, a red phone button appears in the popup title bar. Click it to immediately stop the worker mid-stream. The Supervisor resumes and reviews the partial output — it can reassign, redirect, or continue from where the worker left off.
- **Token mirroring**: As the Supervisor reasons in the main chat, its tokens are simultaneously streamed into the popup so you can follow along without switching views.
- **Worker tokens**: Worker output streams into the popup as well, giving you full visibility into what each agent is producing.

**Toolbar button**: The emerald **Orchestra** button (sitemap icon) in the toolbar toggles the panel open/closed at any time.

**Safety gates** run automatically:
- Max total dispatches — hard limit that blocks further work
- Consecutive failure threshold — pauses and escalates if workers fail repeatedly
- Cycles without progress — detects loops and escalates
- Keyword scanning — dangerous patterns (e.g., `rm -rf`, `DROP TABLE`) trigger escalation before the action proceeds

**Switching away**: When you switch from Orchestra to another mode (Chat, Code, etc.), the active session stops automatically. When you switch back, it finds your existing session for the current chat.

**Requirements**: You need at least **2 enabled agents** in your Models tab — one to act as Supervisor, one or more as Workers. The agents must have API keys configured and be enabled.

### Cost Dashboard
View cache performance and estimated API savings in **Settings → Cost** tab.
- Summary cards: total requests, cache hit rate, tokens cached, estimated savings
- Per-provider breakdown (Anthropic, OpenAI, Gemini, xAI, DeepSeek)
- Daily trend bars for the last 7 days
- Period filter: Session / Last 24h / Last 7 Days / All Time
- Data logged automatically with each LLM request — no setup needed

### Memory & Learning
- **Persistent Memory**: The AI can store memories across conversations — it proposes a change (add/update/delete), you see a before/after diff, and approve or reject. Full audit trail.
- **Learning Store**: The AI learns coding patterns and project conventions automatically. Learning entries inform future prompts but never override your explicit rules.

### Identity Files
HyperRelay uses Markdown identity files stored in your profile:
- `SOUL.md` — Behavioral core, guardrails, preferences
- `MEMORY.md` — Approved durable memories
- `PROJECT.md` — Project-local facts, architecture notes, conventions
- `LEARNING-*.md` — Project knowledge, especially post-training-cutoff facts

Edit these from **Settings → Customizations → Identity** or directly in the `.pinpals/` folder.

### Automatic Context Intelligence
HyperRelay automatically remembers and retrieves relevant context — no setup needed:
- **Tool recall**: Compact summaries of file reads, edits, and terminal runs are kept so the AI doesn't need to re-read entire files
- **Session recall**: Before each turn, the AI automatically retrieves earlier fixes, failures, and architecture notes related to your current request
- **Mission tracking**: Active goals, detours, and blockers are tracked so the AI can reconnect to the bigger picture after a side-quest
- **Freshness checks**: If a file changed on disk since the AI last saw it, a warning is shown instead of treating stale data as truth
- **Failed approach memory**: Reverted or rejected strategies are remembered so the AI avoids repeating the same broken approach

### Shared Dreams
A global `DREAMS.md` file for your project's mission, product vision, north stars, and quality bar.
- **Edit**: **Settings → Customizations → Dreams**
- A starter template is created on first open, but it stays inert until you save real content
- Only you can edit Dreams — AI writes are blocked
- When active, Dreams content is injected into the AI's prompt to guide decision-making
- Heartbeat planner beats also use Dreams to prioritize idle work

### Customizations Hub
**Settings → Customizations** is organized into four groups:
- **Instructions** — Rules, Workflows, Skills, Safety, Summarizer
- **Knowledge** — Memories, Learning, Dreams, RAG Engine
- **Identity** — Profile Library (create/clone/import identity bundles), Project Identity (`PROJECT.md`)
- **Runtime** — Heartbeat Runtime settings, Heartbeat Pins, MCP Servers

### Heartbeat Mode (Background Automation)
Heartbeat turns the AI into a background autonomous agent that works on a timed loop ("beats").

**How to activate:**
1. Select **🫀 Heartbeat** from the **Mode** dropdown (or `Ctrl+M` to cycle)
2. The AI starts working immediately — first beat fires instantly
3. A **countdown timer** appears next to the mode selector showing time until the next beat
4. A `HEARTBEAT.md` file is auto-created in your workspace root if it doesn't exist — edit this file to give the AI its task checklist

**What it does:**
- Runs on a configurable interval (default: every few minutes)
- Reads `HEARTBEAT.md` from your workspace root for its task list
- Operates in full Auto mode — all file edits, tool calls, and commands are auto-accepted
- Multi-step execution: completes entire plans in one beat instead of stopping after each file write
- If you send a message while a beat is running, it pauses the beat, handles your message, then auto-resumes
- Pressing **Stop** halts the current beat and saves any partial work

**Countdown timer states:** Running countdown, "Paused", "Beating...", "Circuit Break"

**Circuit breaker:** If the AI degenerates (3 consecutive bad beats), Heartbeat auto-pauses to prevent runaway behavior. Max beat duration is 10 minutes.

**Chat switcher:** The chat list shows which chats have active or sleeping Heartbeat sessions. Switching away from a Heartbeat chat stops that session; switching back can resume it.

**HEARTBEAT.md styling:** The file stands out in the file explorer with a 🫀 emoji prefix, red heart-pulse icon, bold red text, and a subtle pulsing glow.

**Heartbeat Pins:**
- Hover a chat message and click **📌 Pin for Heartbeat** to promote it into a standing instruction
- Manage pins in **Settings → Customizations → Runtime → Heartbeat Pins**
- **Workspace** pins apply to all Heartbeat chats; **Chat** pins apply only to their source chat
- Edit, toggle, archive, or jump back to source from the pin manager

**Planner (idle beats):**
When there's no queued work, Heartbeat runs planner beats that consider your `HEARTBEAT.md`, enabled pins, and Shared Dreams to proactively identify useful work.
- Configure in **Settings → Customizations → Runtime → Heartbeat Runtime**
- **Context mode**: light (faster, cheaper) or full (richer context)
- **Active hours**: restrict when planner beats can fire
- **Planner Proactivity**: toggle Dream-driven follow-ups on/off
- **Beat Inspector**: view planner beat history in the Runtime settings panel

**Handoffs in Heartbeat:** The owner agent can hand off to other agents during a beat (capped at 10 round-trips per beat). Guest agents automatically return control when they finish.

### Claude Code Provider (Subscription-Based Agent)
Connects HyperRelay to the Claude Agent SDK. The agent runs via the `claude` CLI binary — handles its own tools (Read, Edit, Bash, Glob, Grep, WebSearch), auto-loads `CLAUDE.md`, streams back into the chat pane. **No API key needed** — authenticates via Claude subscription.

**Prerequisites:**
```
npm install -g @anthropic-ai/claude-code
claude login
```

**Adding a Claude Code agent:**
1. Settings → Models → Add Another AI Model
2. Select **"Claude Code"** from dropdown (bottom of list)
3. Set nickname → click Add Model (no API key field)

**Settings panel (per-agent):**
- **Model**: `Default` / `Sonnet` / `Opus` / `Haiku` — CLI aliases, always resolves to the latest Anthropic model version
- **Effort**: `Low / Medium / High / Max` — reasoning depth
- **Extended Thinking**: toggle on + set token budget (10k–100k)
- **Max Turns**: cap on internal tool-loop iterations (default 20)
- **Auth section**: shows Logged In / Not Logged In badge + "Login with Claude Code" button

**Slash command toolbar** (appears above chat input when Claude Code agent is active):
- `/model default|sonnet|opus|haiku` — switch model alias
- `/think` — toggle extended thinking
- `/effort low|medium|high` — set effort
- `/clear` — start fresh session

**Sessions**: Each conversation carries a session ID so the agent remembers prior context. `/clear` resets it for a clean slate.

**Auth status**: In add/edit settings — **Ready** (green) = working; **Not Logged In** (yellow) = run `claude login`; **Not Installed** (red) = install CLI first.

### Phone Access
Telegram remote control is retired. To use HyperRelay from a phone, open **Settings** → **Integrations** → **Tailscale setup** and follow its six steps.

## Keyboard Shortcuts

| Shortcut | Action |
|----------|--------|
| Enter | Send message |
| Shift+Enter | New line (don't send) |
| Ctrl+L | New chat |
| Ctrl+/ | Focus chat input |
| Ctrl+F | Search current chat |
| Ctrl+Shift+F | Search all chats |
| Ctrl+M | Cycle interaction mode |
| Ctrl+Shift+A | Toggle artifacts panel |
| Escape | Stop generation / close search / clear input |
| ↑ (empty input) | Edit last user message |
| ? (not in input) | Show shortcuts help panel |

## File Structure

| Path | Purpose |
|------|---------|
| `server.py` | Main entry point (HTTP server + SSE) |
| `index.html` | Browser UI (single-page app) |
| `js/` | Frontend modules |
| `server/engine/` | Core backend (LLM bridge, tools, skills, memory, staging, etc.) |
| `relay/config.json` | Your configuration (API keys, settings) |
| `relay/roster.json` | Your agent roster |
| `relay/chats/` | Saved chat history |
| `.pinpals/` | Project-local data (skills, artifacts, customizations) |
| `skills/` | Bundled skill definitions |
| `requirements.txt` | Python dependencies |

## Troubleshooting

| Problem | Solution |
|---------|----------|
| Python not found | Install Python 3.10+ from python.org, check "Add to PATH". If Windows shows the Microsoft Store message, use `py server.py` or disable the `python.exe` / `python3.exe` App Execution Aliases. |
| No API key | Add a model via Settings → Models → Add Another AI Model, or edit relay/config.json directly |
| RAG errors (401) | Go to Settings → Customizations → RAG Engine and enter a valid OpenAI API key (starts with sk-) |
| Port 8080 in use | Run restart_server.bat to clear it |
| AI not responding | Check API key validity, check browser console (F12) |
| Slow responses | Try a faster model (Gemini Flash, GPT-4o-mini) |
| File changes not applying | Click Accept on the staged diff — changes are never auto-applied |
| Server crash on start | Run setup.bat to verify all dependencies are installed |

## Answering Style

When answering HyperRelay questions:
- Be concise and direct
- Reference specific UI elements, keyboard shortcuts, or file paths
- If the user's question is about a feature that doesn't exist yet, say so honestly and mention it may be on the roadmap
- Point users to `docs/TUTORIAL.md` for the full written guide
- For config questions, reference the specific JSON path in `relay/config.json`
