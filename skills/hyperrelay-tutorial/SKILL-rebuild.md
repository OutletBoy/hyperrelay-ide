---
name: HyperRelay Rebuild Engine Tutorial
description: Standalone tutorial for the HyperRelay Rebuild engine. Covers enabling the engine, mode selection, provider setup and API key configuration, the tool catalog, streaming behavior, permission gates, multi-agent handoffs, keyboard shortcuts, and troubleshooting end-to-end. Self-contained for in-IDE LLM consumption.
version: "0.1"
author: Pin-Pals
tags:
  - help
  - tutorial
  - rebuild-engine
  - onboarding
always: false
user_invocable: true
model_invocable: true
---

# HyperRelay Rebuild Engine Tutorial

## Table of Contents

- [What Is the Rebuild Engine](#what-is-the-rebuild-engine)
- [The Rebuild Engine Is the Only Engine](#the-rebuild-engine-is-the-only-engine)
- [Provider Setup](#provider-setup)
  - [Setup & Server Startup](#setup--server-startup)
  - [Getting Around Settings](#getting-around-settings)
  - [Adding an API Key](#adding-an-api-key)
  - [Managing Your API Keys](#managing-your-api-keys)
  - [Step-by-Step Setup for Each Provider](#step-by-step-setup-for-each-provider)
  - [Key Pools: Several Keys for One Provider](#key-pools-several-keys-for-one-provider)
  - [Where the Model List Comes From (and Adding Azure OpenAI)](#where-the-model-list-comes-from-and-adding-azure-openai)
  - [Connecting a Local Model](#connecting-a-local-model)
  - [Selecting a Model](#selecting-a-model)
  - [Gemini 4 Argon -- Paid Keys Only](#gemini-4-argon----paid-keys-only)
  - [Free-Tier Options](#free-tier-options)
- [Mode Selection](#mode-selection)
  - [Mode Control Hub (Sprint 12.7 S1)](#mode-control-hub-sprint-127-s1)
  - [How Modes Shape the AI's Persona (CAPA-1)](#how-modes-shape-the-ais-persona-capa-1)
  - [Per-Model Effort Sovereignty (Sprint 12.7 S2a)](#per-model-effort-sovereignty-sprint-127-s2a)
  - [Per-Model Temperature & Role (Sprint 12.7 S2b)](#per-model-temperature--role-sprint-127-s2b)
  - [Per-Model Thinking & Extended Thinking (Sprint 12.7 S2c-i)](#per-model-thinking--extended-thinking-sprint-127-s2c-i)
  - [Temperature Everywhere, Honestly (Sprint 12.7 S2c-ii)](#temperature-everywhere-honestly-sprint-127-s2c-ii)
- [Guardrail Overseer (Added-Security Review)](#guardrail-overseer-added-security-review)
- [Safety Review Settings](#safety-review-settings)
  - [Reasons An Action Gets Reviewed (Advanced)](#reasons-an-action-gets-reviewed-advanced)
  - [On, But Not Yet Switchable](#on-but-not-yet-switchable)
  - [Always On](#always-on)
  - [If Something Tries to Change These Settings](#if-something-tries-to-change-these-settings)
  - [Safety Notices](#safety-notices)
  - [When a Model Declines a Request](#when-a-model-declines-a-request)
  - [When a Model Is Slow to Start](#when-a-model-is-slow-to-start)
  - [Stopping a Reply](#stopping-a-reply)
  - [When a Model Uses More Than One Key](#when-a-model-uses-more-than-one-key)
- [Switching a Model Per Chat](#switching-a-model-per-chat)
  - [New Models and Models a Provider Stops Listing](#new-models-and-models-a-provider-stops-listing)
  - [When HyperRelay Leaves a Setting Off](#when-hyperrelay-leaves-a-setting-off)
- [Tool Catalog](#tool-catalog)
  - [Read Operations](#read-operations)
  - [Write Operations](#write-operations)
  - [Search Operations](#search-operations)
  - [Shell Operations](#shell-operations)
  - [Task Management](#task-management)
  - [Workspace Control](#workspace-control)
  - [Agent Routing and Communication](#agent-routing-and-communication)
  - [Skills and Extensions](#skills-and-extensions)
  - [Structured Output and Session Metadata](#structured-output-and-session-metadata)
- [Tool Result Rendering](#tool-result-rendering)
  - [Card States](#card-states)
  - [Interaction](#interaction)
  - [Opening a File from a Card](#opening-a-file-from-a-card)
  - [Accessibility and Reduced Motion](#accessibility-and-reduced-motion)
  - [Reverting the Last File Edit](#reverting-the-last-file-edit)
  - [What's Coming](#whats-coming)
- [Reverting Conversation and Code](#reverting-conversation-and-code)
  - [Per-Message Action Menu](#per-message-action-menu)
  - [Revert This Change (files only)](#revert-this-change-files-only)
  - [Edit-Pencil Shortcut](#edit-pencil-shortcut)
  - [Regenerating an AI Response](#regenerating-an-ai-response)
  - [Latest-Turn Shortcut](#latest-turn-shortcut)
  - [Confirmation Modal Pattern](#confirmation-modal-pattern)
  - [Post-Confirm Behavior](#post-confirm-behavior)
  - [Above-Anchor Revert Preservation](#above-anchor-revert-preservation)
  - [Accessibility Announcements](#accessibility-announcements)
- [Copying Messages](#copying-messages)
- [Working with Your Files in the Explorer](#working-with-your-files-in-the-explorer)
- [Dropping Files and Pictures into the Chat](#dropping-files-and-pictures-into-the-chat)
- [What the AI Gets When You @ a File](#what-the-ai-gets-when-you--a-file)
- [Listening to a Reply (Read Aloud)](#listening-to-a-reply-read-aloud)
- [Customization Tiers](#customization-tiers)
  - [Managed Tier](#managed-tier)
  - [User Tier](#user-tier)
  - [Project Tier](#project-tier)
  - [Local Tier](#local-tier)
  - [How the Tiers Compose](#how-the-tiers-compose)
  - [Session-Scoped Overrides](#session-scoped-overrides)
- [Distributing Workflow Presets](#distributing-workflow-presets)
- [Streaming Behavior](#streaming-behavior)
  - [Token Streaming](#token-streaming)
  - [Thinking Bubbles](#thinking-bubbles)
  - [Tool-Draft Indicators](#tool-draft-indicators)
  - [Stream-End Behavior](#stream-end-behavior)
  - [Sending While It Answers](#sending-while-it-answers)
  - [Agent Turn Budget](#agent-turn-budget)
- [Cognitive Parameters](#cognitive-parameters)
  - [Effort](#effort)
  - [Longest reply](#longest-reply)
  - [More options](#more-options)
  - [Per-Provider Mapping](#per-provider-mapping)
  - [Persistence and Round-Trip](#persistence-and-round-trip)
  - [Cognitive Settings Troubleshooting](#cognitive-settings-troubleshooting)
- [Persona: Who the AI Is](#persona-who-the-ai-is)
  - [When the AI changes its own persona](#when-the-ai-changes-its-own-persona)
  - [Where your personas live](#where-your-personas-live)
  - [Where a change goes](#where-a-change-goes)
  - [Your own prompts](#your-own-prompts)
  - [Where the old Soul, Dreams and Custom instructions went](#where-the-old-soul-dreams-and-custom-instructions-went)
- [Context Management](#context-management)
  - [Context Analysis](#context-analysis)
  - [Context Suggestions](#context-suggestions)
  - [Token Budget Bar](#token-budget-bar)
  - [Manual Compaction (Toolbar Chip + Slash Command)](#manual-compaction-toolbar-chip--slash-command)
- [Timeouts](#timeouts)
  - [What Each Timeout Covers](#what-each-timeout-covers)
  - [Changing or Removing a Limit](#changing-or-removing-a-limit)
  - [What No Limit Means](#what-no-limit-means)
- [Storage and Cleanup](#storage-and-cleanup)
  - [Scanning for Stale Storage](#scanning-for-stale-storage)
  - [Old Revert Backups](#old-revert-backups)
- [Permission Gates](#permission-gates)
  - [What Triggers a Gate](#what-triggers-a-gate)
  - [Session Default Posture](#session-default-posture)
  - [Approval Prompt Flow](#approval-prompt-flow)
  - [Mode Interaction](#mode-interaction)
  - [Auto Mode and Recently Blocked](#auto-mode-and-recently-blocked)
  - [Plan Mode](#plan-mode)
  - [Workspace Reach (Reading Anywhere, Writing Outside)](#workspace-reach-reading-anywhere-writing-outside)
  - [Categorical Refusals](#categorical-refusals)
- [Handoffs and Team Protocol](#handoffs-and-team-protocol)
  - [Initiating a Handoff](#initiating-a-handoff)
  - [Multi-Model Attribution](#multi-model-attribution)
  - [What the User Sees](#what-the-user-sees)
  - [Handoff and Approval State](#handoff-and-approval-state)
- [On a Phone](#on-a-phone)
- [Keyboard Shortcuts](#keyboard-shortcuts)
  - [Chat Actions](#chat-actions)
  - [Navigation and Panels](#navigation-and-panels)
  - [Mode and Agent Switching](#mode-and-agent-switching)
- [Troubleshooting](#troubleshooting)
  - [Server Startup Failures](#server-startup-failures)
  - [API Key and Authentication Errors](#api-key-and-authentication-errors)
  - [Engine Routing](#engine-routing)
  - [Streaming and Thinking Bubbles](#streaming-and-thinking-bubbles)
  - [Mode Behavior](#mode-behavior)
  - [Tool-Cycle and Staging Errors](#tool-cycle-and-staging-errors)
- [Answering Style](#answering-style)

## What Is the Rebuild Engine

The Rebuild engine is a from-scratch reimplementation of HyperRelay's core agent
loop -- the pipeline that takes your message, prepares it for the provider,
dispatches the request, streams the response back, and executes any tool calls the
model produces. The old Stable engine handled this but was assembled over many
development cycles with a generalized multi-provider adapter; the Rebuild engine
was designed from the start to treat each provider as a first-class citizen.

The practical effect: every supported provider -- Anthropic, OpenAI, Google
Gemini, xAI Grok, and DeepSeek -- receives the same quality of handling. No
provider is routed through a fallback path, and no provider-specific capability
is approximated through a workaround:

- **Per-provider native channels.** When a model supports extended thinking, the
  Rebuild engine surfaces it through the provider's own API mechanism -- not by
  injecting prompt instructions or parsing visible text. Providers without a
  native reasoning channel show no thinking output; the gap is honest, not
  filled with a substitute.
- **Consistent streaming behavior.** The streaming pipeline was built for
  server-sent events from the outset, so token output, partial tool drafts,
  and stream-end signals arrive in the correct order across all providers.
- **Typed tool handling.** Tool calls are assembled against typed schemas and
  validated before dispatch. Under heavy tool use or with providers that enforce
  strict input formats, this reduces the malformed-call errors that can appear
  on the Stable path.
- **Clear multi-model attribution.** When agents from different providers share
  a conversation thread, the Rebuild engine ensures each model receives a
  correctly attributed message history -- no provider mistakes a teammate's
  output for its own prior response.

## The Rebuild Engine Is the Only Engine

There is nothing to enable. Since 2026-10-29 every message you send -- on the
desktop or the phone -- runs on the Rebuild engine (`/api/engine-rebuild/chat`).
The old Stable engine is removed from the page: the engine badge that used to
sit in the chat header is gone, and there is no setting that switches engines.

- **Older settings files are fine.** A settings file from an earlier version
  that says `stable`, `v1` or anything else loads without error; it is read as
  the Rebuild engine and quietly updated once.
- **Old chats still open.** A chat you started on the Stable engine opens with
  its full history; your next message in it runs on the Rebuild engine.
- **An old browser tab.** A tab left open from before the change may still try
  the old engine. It gets a plain message instead of silence: "The old engine
  is removed; this chat runs on the new engine. Reload the page and send your
  message again." Reload, then send again.
- **Heartbeat is off for now.** Heartbeat ran each beat on the old engine, so
  starting it shows "Heartbeat ran on the old engine, which is removed. It is
  off until it moves to the new engine; your chats still run on the new
  engine." It returns, rebuilt on the new engine, as Routines.

## Provider Setup

The Rebuild engine uses the API keys, agents and Settings panel you already
have. There is no separate keystore, no second credentials form, and no
provider that requires re-entry.

### Setup & Server Startup

HyperRelay runs on **Windows** and requires **Python 3.10 or later**. Verify
your Python version before proceeding:

```
py --version
```

If Python is absent or below 3.10, install the current release from python.org
and enable "Add Python to PATH" during setup.

**First-time setup:** Run `setup.bat` from the HyperRelay root directory. The
script auto-detects your Python installation, installs all dependencies listed
in `requirements.txt`, and writes the initial configuration files. This step
is a one-time operation per machine.

**Launching the server:** Run `restart_server.bat` from the HyperRelay root.
This script stops an IDE already running on port 8080 (and nothing else), starts
the HyperRelay server, and opens the IDE in your default browser the moment the
server is listening -- no countdown; background services finish starting while
you use the page. If you prefer a
direct launch without the restart wrapper:

```
py server.py
```

When the server is ready, the terminal prints a startup confirmation that
includes the bound address. The default address is **http://localhost:8080**.
If the browser does not open automatically, navigate there manually.

**Stopping the server:** Press Ctrl+C in the terminal running the server, or
close that terminal window. Running `restart_server.bat` again will also
terminate any existing process on port 8080 before starting fresh -- useful
when the port is stuck after an unclean exit.

### Getting Around Settings

Settings opens as one window that stays the same size whichever section you
are in. The list on the left names every section with an icon; click one, or
use the Up and Down arrow keys to move through them (Right or Enter moves into
the section). Each section opens with one sentence saying what it changes and
a **Reset section** button in its top right corner.

- **Search:** type in the box at the top (Ctrl+, opens Settings with the
  cursor already there; Ctrl+K jumps back to it). Matching settings stay
  live where they are, the line above them says how many matched, and each
  one shows what found it (for example *Found by: guardrail*). Sections with
  no match go grey in the list; click one to leave the search. The
  **Coming later** chip narrows the results to settings that are not
  finished yet.
- **Esc** clears the search first; press it again to close Settings.
- **Every setting says what happened, in words:** *Saving*, then *Saved*;
  or *Not saved* with the reason and a **Retry** button. A setting changed
  from its default shows *Changed* and its own **Reset** button (this one
  setting only); the toast's **Undo** takes back the last change.
- **More options:** some groups keep their rarer settings folded under
  **More options** at the end of the group (click, or Enter / Space). Search
  opens the fold when a match is inside it.
- **Coming soon / Not available:** the control is switched off and looks it;
  the line under the name says why. In Behaviour & permissions, **Let the
  assistant run terminal commands** and **Use workflows** are Coming soon:
  today neither switch changes what the assistant does, so neither is
  offered as working. Your earlier choice is kept.
- **Panel cards (Rules, Memories, Timeouts, ...):** the card's **Save** runs
  the panel's own save; the panel's own message says whether it worked and,
  if not, why. The card adds no "Saved" of its own. **Revert** appears only
  when the panel has its own revert or cancel, and it never undoes a
  different setting. A panel that is parked for later (for example the
  legacy summarizer, under **Coming later** in Compaction) says *Paused. Your
  value is kept.* and cannot change anything.
- **Reset section** asks first, saying how many settings go back to their
  defaults; **Keep settings** (or Esc) changes nothing. **Reset section**
  in that question puts every setting in the section back to its default
  and shows the defaults at once. If a setting could not be reset, it says
  *Not saved* with the reason and a **Retry**, and the message at the bottom
  says some settings were not reset.
- **Before anything is deleted or overwritten** (a key, a memory, a role, a
  skill, an MCP server, old backups, a starter kit's files), Settings asks in its own window: it
  names the thing and says what is lost. Esc or the Keep button always
  leaves everything as it was. If deleting a key fails, the window stays open
  with the reason and a **Retry** button. On a phone this question rises
  from the bottom of the screen with full-width buttons.
- **Sliders** (speech speed, pitch, volume) show their value beside them
  (1.0x, 100%) and save once, when you let go.
- **Chats** shows the folder your chats are saved in (**Copy path** copies it
  for File Explorer), **Download** saves every chat in this project to one
  file, and **Clean up** removes what deleted chats and undone messages left
  behind, after saying how many files go. Memories are under **Agent
  identity**; the reply sound is under **Sound & notifications**; every
  shortcut is listed, searchable by words or keys, under **Keyboard
  shortcuts**.
- **First time, no API key yet:** a welcome card at the top of Model &
  providers says where to start. It goes away once a key is saved.
- **On a phone** Settings fills the whole screen above the bottom bar. The
  first screen lists every section as a small tile with one line of help;
  tap one to open it, and **Reset section** is at the bottom of each section.

### Adding an API Key

HyperRelay's add-a-model flow is one short window: provider, then key, then
model, then an optional name. Models are discovered live, so a newly-released
model works with no update.

1. Open **Settings** (the gear icon) and choose **Model & providers**. Your
   models are listed one per row: the provider's mark and name, the model, a
   status chip (**Ready**, **Key missing**, or **Error**), an on/off switch,
   and a **...** menu. To change the order, drag a model by the dotted grip on
   its left and let go over the model whose place it should take: the other
   models move out of the way, and the new order is used
   everywhere, including the chat's model picker. **Undo** on the "Moved"
   message puts it back. Or use the up and down arrows on each model's row
   (**Move up** / **Move down**, one place per press, by mouse, keyboard or
   tap); the first model's up arrow and the last one's down arrow are dimmed.
   From the keyboard you can also focus the grip and press Alt+Up or Alt+Down.
2. Click **Add model** at the top of the list. The **Add a model** window
   opens in front of Settings with the cursor already on step 1.
3. **Provider:** pick who runs the model. Local runtimes (Ollama, LM Studio)
   need no key; **Azure OpenAI** shows its endpoint and deployment fields.
4. **API key:** pick a key you already saved -- only the keys from this
   provider are listed, by the name you gave them, never by their value -- or
   choose **Add a new key**, paste it and give it a name. The new key joins
   your key list under that name. If you paste a key you already saved, the
   window says "This key is already saved as Work -- pick it from the list"
   and picks it for you.
5. **Model:** type in the search box to narrow the list, then pick one. The
   list fills from the models HyperRelay knows plus the provider's own live
   list (see below).
6. **Display name (optional):** leave it empty to use the model's name. Up to
   60 characters (the same for key and key pool names): the box stops there and
   a longer name is refused in words, never cut. An older, longer name still
   shows, and is saved again once shortened.
   **Defaults for this model** holds Effort and Longest reply (see
   Cognitive Parameters below); you can also change them later.
7. Click **Add model**. The window closes and the new model appears in the
   list, switched on. Problems are said in plain words inside the window
   (for example "Paste the key, or choose a saved one.").
8. To change a model later, click its row (or open its **...** menu and
   choose **Edit**); the panel is titled **Defaults for <model>** and fills the
   screen on a phone. **Duplicate** makes a copy and
   **Remove** asks before it deletes. The switch turns a model on or off
   without removing it.

### Managing Your API Keys

**Settings -> Model & providers -> API keys** lists every key you saved, above
your models. One key works for every model from that provider.

- **Each row** shows the key's name, its provider, a short preview such as
  `sk-ant-...f6e7` (the key itself is never shown again), the day you added it, which models use
  it, and its state: **Not checked**, **Working**, **Not working**, **Could
  not check** or **Needs a model**.
- **Needs a model** is not an error: an Azure OpenAI key can only be checked
  through the Azure address a model gives it. Add an Azure model that uses
  this key (Add a model -> Azure OpenAI, with your endpoint), then press
  **Check key** again.
- **Add a key:** paste the key -- the provider is picked for you from its shape,
  with a link to where that provider hands out keys -- and give it a name, such
  as Work or Personal. **Show** reveals what you pasted. A key you already
  saved is not saved twice: the list points at the saved one instead.
- **Check key** asks the provider whether the key works and, when it does,
  refreshes that provider's model list. When it does not, the row says why in
  plain words: "This key is not valid", "This account has no credits" or
  "Could not reach the provider". The answer stays after you close Settings.
- **The ... menu** holds **Rename**, **Replace key** (paste a new key under the
  same name; every model that used the old one moves to the new one) and
  **Remove**, which asks first and names the models that will lose the key.
  From the keyboard the menu moves with the arrow keys, Home and End; Esc
  closes it. Cancelling a Rename, Replace or Remove puts you back on that
  key's **...** button.
- **Replace key** refuses a key that plainly belongs to another provider, for
  example "This looks like an OpenAI key; this entry is for Anthropic."
- **Another window or the phone:** the list catches up by itself when you come
  back to the page, and other HyperRelay tabs update when you change a key. If
  you act on a key another window already changed, the dialog closes and the
  list says "That key was changed in another window. The list is up to date now."
- Keys stay on this PC. The page is only ever told a key's name and a short
  preview (for a short key, only its last two characters or nothing), never the
  key; nothing in Settings can read a saved key back.

### Step-by-Step Setup for Each Provider

Under your keys, **Set up a provider** lists every provider. Press **How to set
this up** beside one to open its guide right there. Each guide has numbered
steps: where to make a key, where to paste it, and how to check it, with
drawings and a link to the provider's own page. Press **Hide these steps** to
fold it away. HyperRelay remembers which guides you left open.

- **The pills follow your keys.** Each step says **Done**, **Not yet**,
  **Can't tell yet**, **Optional**, **On the model** or **Add a second key**
  (a key pool with only one key). They update by themselves while the guide
  is open, even when you add the key in another tab or on your phone.
- **Google AI Studio** covers keys and key pools. One line says what the
  free tier means: limited models and rate limits, and Google may use what
  you send on the free tier.
- **Google Vertex AI** covers the key, the Google Cloud project and the
  project box. It has a **Get the free trial** tab (hidden until you choose
  it):
  - $300 of credit for 90 days, for new Google Cloud customers.
  - A card is needed, with a small hold that is not a charge.
  - The trial never turns paid by itself.
  - The credit pays for Gemini through Google Cloud, not in AI Studio.
  - The offer is Google's and may change, so the guide links Google's page.
- **When something fails, the guide opens itself at the fix:**
  - A key that is not valid, an account out of credit, or a project box
    left empty opens that provider's guide at the step that fixes it, marked
    **Fix this**.
  - The page does not jump away from the key you were checking.
  - The mark goes away once a key of that provider works.
  - "Could not check this key just now" and "HyperRelay cannot check these
    keys yet" are not your key's fault, so no guide opens for them. Try again
    in a minute.

### Key Pools: Several Keys for One Provider

A **key pool** holds several keys from one provider. A model on the pool uses
one key at a time and moves to the next only when a key hits a limit, so a
busy day does not stop at the first limit.

- **Make a key pool** (beside **Add a key**): give the pool a name, paste its
  first key (a Google Vertex AI key also asks for its Google Cloud project),
  optionally name the key, read the notice and tick the box. The box starts
  unticked; the pool is made only when you tick it. If the key is already
  saved on its own, the pool is still made and a note says the key's own
  limit is shared.
- **The pool's row** reads "Key pool - <provider> - N keys". Open it to see its
  keys in order: each key's name, preview and state ("Ready", "Rate-limited,
  waiting until 14:30", "Out of credit"...), and **In use now** on the key the
  pool is using. When every key is resting the row says when the first is back
  (a wait that ends after midnight says "tomorrow"), and a key's chip turns to
  "Ready" by itself when its wait is over.
- **Each key** has **Move up**, **Move down** (or drag it by its grip; on a
  phone the two are arrow buttons), **Check now**, and **...** with **Rename**
  and **Remove**. A key you did not name is shown by its preview. Removing the
  last key leaves an empty pool that says "No keys yet" with **Add a key**.
- **The pool** has **Add a key** (a key of the same provider only; another
  provider's key is refused in words that name both), **Rename pool** and
  **Delete pool**. A pool that models use is not deleted: **Delete pool** asks
  HyperRelay, which says "<pool> is used by ..." and names those models, so move
  them to another key or pool first. If you moved them on another device, Delete
  pool sees that and asks you to confirm.
- **Put a model on a pool:** in **Add a model** or a model's edit view the key
  list also offers the provider's pools, marked "key pool". A model on a pool
  shows "Key pool: <name>" on its card. To move it off, choose another key; "No
  key" is refused with what to do instead. To move it to a key you have not
  saved yet, add that key under **API keys** first, then choose it. If the pool was deleted (say on the
  phone), the card says **Key pool gone** with **Choose a key**.
- Every answer is the server's own words, in the place it belongs; nothing you
  typed is lost when HyperRelay does not answer.

### Where the Model List Comes From (and Adding Azure OpenAI)

In **Settings -> Model & providers -> Add model**, the **Model** dropdown fills
from two places at once: the models HyperRelay already knows, plus the
provider's own up-to-date list, asked just now with the key you already saved.
New models show up by themselves as the provider releases them. A new model shows and uses its reasoning levels the day its provider ships it. A model from
the live list names where it came from, for example "from AI Studio" or
"from Vertex, global". A line under the dropdown says whether the newest models
were included or why not.

- **Gemini with a Vertex key:** the list fills too. Vertex keys cannot ask for a
  catalogue, so HyperRelay checks each known Gemini model against your key and
  lists the ones it can actually reach, marked "from Vertex, global". With both
  an AI Studio key and a Vertex key saved, you get one list; a model both can
  reach appears once, naming both.
- **Nothing could be listed:** you get a box to type the model id, labelled
  **typed, not verified**.

**Azure OpenAI:** choose **Azure OpenAI** as the provider, then fill in:
1. **Endpoint** -- your resource address from the Azure portal (it ends in
   `.openai.azure.com`).
2. **API key** -- it is never shown again after you save.
3. **API version** -- leave it empty to use v1; use `preview` only for preview
   features.
4. Click **Find deployments** and pick one. If the list cannot be read with
   your key, type the deployment name you chose in Azure instead; it is marked
   **typed, not verified**.

Azure chats run through the same OpenAI connection HyperRelay already uses,
pointed at your Azure endpoint. Your Azure key is listed under Azure, never
under OpenAI.

### Connecting a Local Model

You can run models locally with **no API key** -- through **Ollama**, **LM Studio**,
or any **OpenAI-compatible** endpoint (vLLM, llama.cpp server, LocalAI, a box on your
LAN). HyperRelay finds them for you; the happy path requires **zero typing**.

**Prerequisite (you must do this yourself):** install and START a local runtime
before you connect it. For Ollama: install it, run `ollama serve` (or open the
desktop app), and pull at least one model (e.g. `ollama pull llama3.2:1b`). For
LM Studio: start its local server. HyperRelay does not install or launch runtimes --
it connects to one that is already running.

1. Open **Settings -> Models -> "Add Another AI Model"** as above.
2. Below the API-key field, click **"Or connect a local model"**.
3. HyperRelay immediately probes the default ports -- **Ollama**
   (`http://localhost:11434`) and **LM Studio** (`http://localhost:1234`) -- and
   lists every model each running runtime reports, labelled by its live source
   ("Enumerated live from Ollama", etc.). Pick a model.
4. **Nothing on the default ports?** You'll see an honest message naming the ports.
   Start a runtime and re-open, or use the **Custom address** field: type the
   endpoint (e.g. `http://192.168.1.50:8000`) and click **Probe**. An address that
   doesn't answer says so plainly.
5. Picking a model resolves it like any other agent (temperature and other knobs
   appear) -- but with **no key**. Click **"Add Model"**. The local agent saves and
   streams keyless.

If you later close the runtime, chats to that agent report an honest "can't reach it"
message rather than a generic error -- start the runtime again and retry.

### Selecting a Model

1. In the chat panel, find the **"Relay:"** dropdown (bottom area, next to
   the Mode selector).
2. Select your agent from the dropdown.
3. Type your message and press Enter.

This message routes through `/api/engine-rebuild/chat` using the selected
agent's provider and credentials. There is one engine, so picking an agent is
the only choice you make.

### Gemini Routing -- Auto-Detected at Agent Add

Gemini-family agents can run against either Google Cloud surface:

- **Google AI Studio** (`generativelanguage.googleapis.com`) -- the
  classic surface. Billed against the AI Studio prepayment pool.
- **Vertex AI / Agent Platform** (`aiplatform.googleapis.com`) -- the
  Google Cloud surface. Billed against your GCP project (eligible for
  the $300 trial credit pool).

You DO NOT need to choose. When you add a Gemini agent, HyperRelay
probes both endpoints with the API key you supply (using zero-token
metadata-only requests -- no LLM tokens consumed) and routes the agent
to whichever surface accepts the key. If both work, Vertex wins
(better billing path).

The toast notification shows which endpoint was detected:
"Detected endpoint: Vertex AI" or "Detected endpoint: AI Studio".

**The model list after Detect** holds the pasted key's own models plus those
of your other saved Google key (a Vertex key fills in AI Studio models, and an
AI Studio key fills in Vertex ones), shown once each. Each model is marked
"(Vertex)", "(AI Studio)" or "(Vertex + AI Studio)" for which of your keys lists
it; hovering shows the key's short id, never the key itself. A model that only
your OTHER saved key can use is greyed out and marked "needs your AI Studio key"
or "needs your Vertex key": paste that key to add it. If none of the models work
with the key you pasted, you get the checked list below instead. When Google will
not let a Vertex key list its models (the usual case for express-mode keys),
you get the checked list instead: HyperRelay tests each likely model against
your key and shows only the ones that answer.

**If the probe fails for both endpoints**, you'll see an error pointing
to GCP Console action items. Most often this means:
- The GCP project owning the key has neither API enabled.
- Or the key has API restrictions that exclude both services.

Open GCP Console -> APIs & Services -> Enabled APIs and confirm at
least one of these is enabled: "Generative Language API" or
"Vertex AI API". Then check the key's API restrictions (if any).

**For maximum flexibility**, enable BOTH APIs on the same GCP project
and leave the key unrestricted. That key then works regardless of
which Gemini model you add (and Vertex wins the tiebreak so your
GCP credits get used).

Non-Gemini agents (Claude, GPT, Grok, DeepSeek) do NOT go through the
probe -- those providers have a single endpoint each, so there's
nothing to detect.

### Gemini 4 Argon -- Paid Keys Only

**Google Gemini 4 Argon** is a ready-made agent in the add list, next to
Gemini 3.1 Pro. Adding it works the same way as the other Gemini agents:
the probe above picks AI Studio or Vertex for your key.

- **Reasoning levels:** Argon offers **Low**, **Medium** and **High**. It has
  no Minimal level and no "thinking budget" number. With a Vertex key it gets
  the level you pick (Medium when you pick none). With a Google AI Studio key,
  HyperRelay sends High unless you pick Medium. A fix that sends every level
  you pick, on both keys, is planned.
- **Every Vertex model uses the global region when the key has a project:**
  With a project saved on the key, every Gemini model on Google Vertex AI -- a brand-new one too -- is sent to Google's global region; if a new model says it is not available in your region, add the project to that key.
- **On a Vertex key, Argon needs your Google Cloud project:** Google serves it
  on Vertex only in its global region. In Settings -> Model & providers ->
  **Add a model**, choose **Google Vertex AI** and your key, then fill in
  **Google Cloud project** (right under the key) with the project ID from the
  Google Cloud console's project picker -- the name with letters, not the
  number. Argon then lists as "from Vertex, global". **Add model** runs a free
  check with the key and project and saves only when Google Cloud answers; if
  not, the reason shows beside the project box (Argon needs a project, that is
  the project number, Google Cloud refused this key for that project, or the
  key answers AI Studio, not Google Cloud) and nothing is saved. A busy or
  over-limit Google Cloud is said as such (try again in a minute; the key is
  fine), and closing the window while Save says **Checking...** adds or
  changes no model (a new key typed there is already in the key list). The success
  message means Google Cloud answered; billing and quota are checked only when
  you chat. **An existing Vertex model** (added before this setting): open it
  from its row, keep its key, type the project ID in **Google Cloud project**
  and press **Save changes** -- the same free check runs, then the project is
  saved. A saved key brings the project you used with it. Changing a Vertex
  model's key later clears the project unless you type one (the form says so).
- **Temperature:** Google ignores custom temperature on Argon, so the
  temperature setting does not change anything for it.
- **Web search:** Argon can use Google Search grounding when the agent's
  web search is on.
- **Free keys:** Google does not offer Argon on its free tier. If your
  Gemini key is a free key, the chat shows a message that says so. It tells
  you to use a paid key (a Google Cloud project with billing turned on) or
  to pick another model. It does not retry, because retrying with the same
  key will not help. An agent you saved earlier gets the same message.
- **Your first agent stays Gemini 3.5 Flash**, which a free key can use.

### Free-Tier Options

If you are starting from scratch and need a no-cost path to try the Rebuild
engine, two providers offer free tiers worth considering:

- **Google Gemini** -- The most generous free tier of the supported
  providers. Best choice for getting started without a paid plan. (Not
  every Gemini model is on the free tier: Gemini 4 Argon needs a paid key.)
- **DeepSeek** -- Limited free tier, sufficient for low-volume
  experimentation.

The remaining supported providers (OpenAI, Anthropic, xAI) are paid only,
though they often offer trial credits to new accounts. The Rebuild engine
treats all providers equally on the request path -- the only practical
difference between a free-tier provider and a paid one is the rate limit and
quota the provider applies to your key.

## Mode Selection

### Mode Control Hub (Sprint 12.7 S1)

The Mode Control Hub is a unified panel at the bottom of the composer (Sprint 12.7 S1; superseding the K5 interaction-mode dropdown). Click the `mode-select` button to open the panel ABOVE the button. It has two zones. The **Mode** zone lists the interaction modes in THREE labeled groups (use Arrow/Enter to select, Esc to close). The **per-LLM** zone exposes controls for the active target model -- in S1, the **Effort tier** for the active LLM, adjustable straight from the composer without opening Settings (the panel and the Settings modal are two views over the same roster, so a change in one is reflected in the other). The settings-gear icon next to the button (`mode-gear`) still opens the active mode's configuration panel: Autopilot review queue for `auto` / `semiauto`, Settings -> Customizations for `heartbeat`. The gear is hidden for the no-config modes (`strict_chat`, `web_chat`, `chat`, `plan`, `code`, `bypass`).

**The modes present in THREE groups (ADR-059 rename-by-benefit, 2026-07-20).** The DISPLAY names describe what you GET, not the mechanism; the engine ids in parentheses are unchanged on the wire, in state, and in shortcuts. The group's one-line hint states its single truth:

- **Talk** -- *can't change anything.* Pure Chat (`strict_chat`), Web Chat (`web_chat`), Codebase Chat (`chat`).
- **Build** -- *you're in the loop.* Planning (`plan`), Ask First (`code`), Auto-Edit (`semiauto`).
- **Autonomous** -- *it works, you supervise.* Full Auto (`auto`), Bypass (`bypass`). Heartbeat (`heartbeat`) belongs to this band but is PARKED -- it carries lookup metadata for completeness and is NOT shown in the picker (see the note below).

Select a mode from the Mode Control Hub in the composer. Ctrl+M cycles the 6 quick-switch modes (Pure Chat → Web Chat → Codebase Chat → Ask First → Auto-Edit → Full Auto); Planning and Bypass are selectable from the panel only and excluded from the keyboard cycle (Plan was added in C2 Slice F2, Bypass in C2 Slice F3 -- both deliberately kept out of the quick-switch cycle; Bypass in particular must never be keyboard-reachable, since its consent modal is its only entry). `web_chat` and `chat` were surfaced in C2 Slice F1 (the Sprint 12.7 S1 `chat → strict_chat` migration was removed there, since `chat` is once again a live distinct mode); the Over Time (orchestra) mode was retired at Sprint 12.7 B4-α (2026-05-23) and fully de-listed in the ADR-059 rename pass.

**Ask First** -- Diff-first editing mode (internal id `code`). Every file modification the AI proposes
appears as an inline diff with per-file Accept and Reject controls. No change
is written to disk until you explicitly approve it. Best for feature
implementation or refactoring where reviewing each diff individually is part
of your workflow.

**Auto-Edit** -- Accelerated editing mode (internal id `semiauto`), and the natural daily-driver -- edits flow, execution asks. File changes are auto-accepted as
soon as the AI proposes them, with no per-diff confirmation step. Terminal
commands still pause for your approval before they run. Best when you trust
the edit plan but still want a gate on anything that touches the shell.

**Full Auto** -- Full autonomy (internal id `auto`). File edits, terminal commands, and tool calls all
execute without pausing for approval. Best when you have reviewed the AI's
plan in advance and want continuous end-to-end execution. Use with intention --
there is no automatic rollback if the AI takes an unexpected action. Two
exceptions still ask: the Python `repl` tool (its code payloads cannot be
safety-scanned) and any config write that would change the AI's own safety
settings. Categorical refusals (dangerous shell patterns, system paths) always
apply.

**Pure Chat** -- Conversational-only mode (internal id `strict_chat`) with NO tool access. The AI cannot
read files, search, run terminal commands, or invoke any tool. Best for pure
prose questions, planning discussions, or any scenario where you want zero risk
of side effects on disk or terminal state.

**Web Chat** -- Internal id `web_chat`. Like a provider's own web chat: the AI can
run web searches (and image generation where the provider supports it) but has NO
autonomous file access -- it sees only what you hand it via `@`-mention, paste, or
drag. No reading, editing, or running commands against your codebase. Best for
research and Q&A that needs live web information but should not touch your files.

**Codebase Chat** -- Internal id `chat`. Web Chat plus read-only access to your codebase: the
AI can search the web AND autonomously read your files (`file_read` / `glob` / `grep`),
but makes no edits and runs no commands. "A web chat that can also read your code."
Best for asking questions about an existing codebase without any risk of changes.

**Planning** -- Internal id `plan` (C2 Slice F2). Read anything + search the web + draft
the plan, with NO code edits and NO terminal commands. Plan mode is like Chat, plus
one narrow write privilege: the AI can write the plan artifact itself -- but ONLY
into the plan-output folder `plans/` at your workspace root. Any write outside
`plans/` is refused, and writes under `plans/` that would DELETE or move an existing
plan still ask for your confirmation (no silent loss of a prior plan). The AI can
enter Planning itself before a large change (the selector follows on every device),
but it never leaves it on its own: it proposes its plan on a "Plan ready for your
review" card, and only your **Approve** (back to the mode the chat had before --
never Bypass, which needs your typed consent) or your own selector switch ends it;
**Keep planning** sends the AI your words verbatim and stays in Planning (a card that
closes before you send -- answered on another device, or the reply ended -- keeps your
words, marked not sent, with **Copy to message box**). The AI's Planning belongs to that
one chat (other chats show your own pick, and a pick in another window does not end
it), and the AI cannot enter Planning from a Chat mode or Heartbeat. Best for
letting the AI research your codebase and write up an implementation plan without any
risk to your source.

**Bypass** -- Internal id `bypass` (C2 Slice F3); "true yolo," the most permissive mode
and LAST in the roster. Tools auto-run with NO per-action approval -- no diff to accept,
no card to confirm; the AI executes edits, terminal commands, and the Python `repl`
straight through. Because this is the one mode with no per-action gate, entering it is
deliberate and disclosed:
- **Enabling it takes a typed confirmation.** Selecting Bypass does not switch the mode --
  it opens a consent modal that names exactly what Bypass grants and what still holds.
  The Enable button stays disabled until you TYPE the word `bypass` into the box (pasting
  it works too); Cancel, Escape, or clicking outside the modal dismisses it with no change.
  The modal is shown on EVERY entry -- there is no "don't ask again."
- **A rose danger badge marks the session and is the way out.** While Bypass is active a rose
  badge sits on the mode selector. One click on it (or Enter/Space when focused) drops you
  straight back to **Ask First** -- the safe default that confirms every action.
  Getting into Bypass is gated; getting out is instant and one-click.
- **What Bypass does NOT remove.** Categorical refusals still apply: catastrophically
  destructive shell/`repl` payloads (wiping a drive, formatting, fork bombs) are always
  blocked, and any config write that would change the AI's own safety settings or your
  saved keys is refused outright -- not even a card. A shell command that hides another command -- inside `$( )` or
  backticks, in a variable assignment, in text fed to a program with `<<EOF` or `<<<`,
  or behind a program named by a file path such as `./ls` -- always shows an approval
  card first in Full Auto and the manual modes because you could not see what it runs; in **Bypass** (`truebypass`) all of these run without a card, and only the four walls listed under **Settings -> Behaviour & permissions -> What still stops in bypass mode** stop a call: your project switches for outside writes, outside reads and web access (a write through `sh -c` counts); catastrophic commands and system folders (including a delete the check could not rule out, `find / -delete`, and a dangerous command handed to another program such as `npm exec`); the IDE's own settings and relay files; and key and secret files (an upload such as `curl -d @.env` counts, and so does a search or archive of your whole home folder, such as `grep -r x ~`; a check that only names one, such as `ls -la .env` or `test -f .env`, runs). Two exceptions are decided as in your other modes: with "double check risky actions" on, these always-ask commands keep their card and anything your other modes refuse is still refused; and a PowerShell command that names a key file (such as `.env`) -- one that only lists file names still runs. With "double check risky actions" off, bypass also runs commands your other modes refuse, such as a script downloaded and run in one step. The walls for the IDE's own files and key files see every path written in the command, not one a program invents while it runs, and code passed as text (`python -c`, the REPL) is not looked inside.
  Plain lookups inside `$( )` (`ls "$(pwd)"`) still run without asking, and so does
  text in single quotes (`echo '$(date)'`), which bash prints as plain text. A command
  whose layout different shells could read differently (a `<<EOF` block whose closing
  line is not exactly `EOF`, a stray `)`, a `${...}` holding quotes or brackets, a
  `{a,{b,...}}` list nested dozens deep) also asks first.
  A program started through another one (`env`, `timeout`, `nice`, `xargs`,
  `find -exec`, or inside `if`/`while`/`{ }`) is judged as if written alone, so
  `timeout 60 rm -rf ~` is refused like `rm -rf ~`. A command whose program is
  only known when it runs -- a `$VAR` program, `eval`, `source`, `bash -c` text
  that is not a plain lookup, `find -delete`, a `PATH=` or `LD_PRELOAD=` prefix,
  PowerShell `iex` or `Start-Process` in any spelling -- always asks first too, as
  does a PowerShell drive made for aliases or functions (`New-PSDrive Q Alias ''`),
  a command that changes things given its settings in a variable (`Copy-Item @p`),
  and a command nested or repeated too deep to read to the end. A `$VAR` that is only an argument after
  a subcommand (`aws s3 cp $SRC s3://bucket/ --recursive`) runs as before.
  So does a command that changes folder (`cd`, `Set-Location`) and then touches a
  file, and a PowerShell path held in a variable (`$env:TEMP\y`). A search or
  copy that walks your whole home folder -- or a folder above it, like `C:\` --
  always asks first in every mode but Bypass, and in Bypass it is refused (`grep -r x ~`,
  `rg x ~`, `tar czf b.tgz ~`, `gci -Recurse ~ | gc`), because your key folders and
  saved key files live there; searching a project folder does not ask. So does a
  search that first moves folder (`cd ~ && rg x`) or names a network path, since
  where it really searches is known only when it runs. A key folder
  itself (`~/.ssh`, `~/.aws`) is refused like the keys inside it, a HyperRelay
  safety file spelled with a `\\?\` prefix is refused like the plain spelling,
  and an always-ask card that also reads a key file is refused, not carded.
  "Mostly unconfined" is not "literally everything." The one honest gap is
  that arbitrary Python in `repl` cannot be fully safety-scanned -- so turn Bypass on only
  for a task you trust and intend to watch.

Mode changes take effect immediately on the next message. You can switch modes
at any point in a conversation without losing context or resetting the session.

**A mode switch mid-reply takes effect on the AI's very next tool action.** The
mode is not locked in when a turn starts -- HyperRelay checks the *current* mode
every time the AI reaches for a tool. So switching modes *while the AI is still
working* is a live control, not a setting for the next turn:

- **Switch to a Talk mode (Pure Chat / Web Chat / Codebase Chat) to stop tools
  immediately.** This is your emergency brake: the moment you downgrade, the
  AI's next tool call is refused and it wraps up in conversation instead of
  acting. You will see a brief "tool actions are stopped for the rest of this
  reply" notice. (Anything already mid-execution when you switch finishes; the
  brake applies to the *next* action.)
- **Switch to a stricter agentic mode (Full Auto -> Ask First) to start
  requiring approval** for the rest of the reply -- the AI's next edit or command
  raises an approval card instead of auto-running.
- **Switch to a more permissive mode to loosen** -- a call that would have asked
  now auto-runs on the next action.

Switching stays free in every direction, mid-reply included -- downgrading to a
safer mode is always available as your brake.

### How Modes Shape the AI's Persona (CAPA-1)

The mode changes more than which tools the AI can use -- it changes **who the AI
is** in the conversation. The conversational modes (**Pure Chat**, **Web
Chat**, **Codebase Chat**) put the AI in a companionable, general-assistant persona: it
responds naturally to whatever you bring up and does not assume you are working
on a coding task or steer the conversation back toward "let's get back to the
code." The agentic modes (**Ask First**, **Auto-Edit**, **Full Auto**,
**Planning**, **Bypass**) keep the software-engineering persona -- the AI presents
itself as your engineering partner and leans into task execution.

Mode-specific persona details:

- **Web Chat** advertises that it can search the web -- but ONLY when the active
  model actually supports native web search (Anthropic, Google, OpenAI, xAI). On
  a provider that cannot search (DeepSeek, and all local models), Web Chat uses
  the plain conversational persona and does not promise a search it cannot
  perform (an honest capability, never a fake one).
- **Chat** uses the conversational persona plus an honest note that it is
  read-only: it can look through your workspace to answer questions, but cannot
  edit or run anything.
- **Plan** keeps the agentic (engineering) persona -- planning your project is
  project work.

One practical note: because the AI's persona is part of the cached prompt prefix,
switching between a conversational and an agentic mode mid-conversation costs a
single one-time prompt-cache miss on the next message (the cache re-warms
immediately after). Mode switches are rare, so this is negligible in normal use.

> **Heartbeat mode was removed from the Mode Control Hub on 2026-07-15** (LA mode
> audit): it was a half-developed, Stable-targeted feature with no working loop on
> the Rebuild engine, and the roster does not ship inert modes. The backend policy
> row and controller infrastructure remain in place; the planned replacement
> (KRONOS) will re-add a roster entry when it ships. A previously saved Heartbeat
> selection migrates to Ask First on load. (ADR-059 rename pass, 2026-07-20:
> heartbeat now also carries PARKED display metadata in the catalogue -- a
> benefit name and Autonomous-group tag for lookup completeness -- but stays
> absent from the picker render until KRONOS un-parks it.)

### Per-Model Effort Sovereignty (Sprint 12.7 S2a)

Each model in your roster keeps its **own** reasoning-effort level. The level you set
for one model is never changed when you switch to another model and back --
if you set Opus to Max, it stays Max. Every stored value, including the default
accepted when you first created the agent, is treated as your choice and is sovereign.

Switching between models shows no notification -- each simply shows its own stored
level. You can change a model's effort at any time from the per-LLM zone of the
Mode Control Hub or from Settings -- both stay in sync.

> Models whose profile lists `xhigh` above `high` (such as Opus 5.5, Opus 5, GPT-5.5,
> GPT-5.2, and Grok 4.5) expose **Extra high** directly in the Settings cognitive
> parameters dropdown (`js/components/cognitive-params.js`), with the model's default
> marked; models with no reasoning-effort knob (such as `o1-mini`) show no effort
> control. In the composer hub, a stored `xhigh` value is honored and preserved on disk
> (display-mapped to `High` in the hub's compact 4-tier trigger).

### Per-Model Temperature & Role (Sprint 12.7 S2b)

The per-LLM zone of the Mode Control Hub adds two more controls for the active
model, both **per-model sovereign** -- each model keeps its own value, switching
models never changes it, and a value is saved only when you actually move the
control:

- **Temperature** -- a slider paired with a value box that shows what it's set to
  (drag the slider to change it; the box updates live), stepping in `0.1` increments. The
  range adapts to the provider: Anthropic models cap at `1.0`; OpenAI, Google, and
  DeepSeek accept `0`–`2.0`. Temperature is shown for every model. Some reasoning
  models may not apply temperature at inference time -- the control still saves your
  value; whether the model honors it depends on the provider.
- **Role** -- a dropdown listing the same personality roles you see in Settings
  (plus *Auto (Dynamic)* and *Summarizer*). Changing it here is identical to
  changing it in Settings -- it uses the same save path, so the two surfaces stay
  in sync (a role you change in the hub is reflected in Settings).

### Per-Model Thinking & Extended Thinking (Sprint 12.7 S2c-i)

The per-LLM zone of the Mode Control Hub adds a **Thinking** control for the active
model. Like the other per-LLM controls it is **per-model sovereign** -- each model keeps
its own thinking setting, switching models never changes it, and the setting is saved
only when you actually change it. What the control looks like depends on the provider:

- **Gemini** -- a **Thinking level** dropdown that looks and behaves exactly like the
  Effort dropdown (the same trigger, the same upward-opening menu with the little
  intensity meter and colored labels). The available levels are whatever the model
  actually supports: Gemini 3.1 Pro offers **Low / Medium / High** (it cannot disable
  thinking, so there is no *Minimal*), while the Flash variants also offer *Minimal*. The
  list comes from the model's capabilities -- the hub never shows a level the model does
  not support.
- **Anthropic (Claude)** -- an **Extended thinking** on/off toggle that enables the
  model's extended-thinking mode for that agent.
- **Other models** (DeepSeek, Grok, and non-thinking models) -- no Thinking control
  appears, because there is nothing to set (the hub never shows a control that would do
  nothing).

**Extended thinking pins Temperature to 1.0.** When you turn **Extended thinking on** for
a Claude model, its **Temperature** control greys out and is pinned to **1.0** (hover it for
a tooltip explaining why -- the Claude API does not take a temperature while the model
thinks). While it thinks, HyperRelay does not send your Temperature at all, and sends your
Top-p only when it is between 0.95 and 1; the chat says once what was left out. The panel
does not change size when you toggle. Turn Extended thinking off and Temperature unlocks
again. The newest Claude models (Opus 4.7 and later, Sonnet 5 and later, Haiku 5.5, Fable)
take no temperature or top-p at all, so these controls do not appear for them.

You can change a model's thinking setting from the hub or from Settings -- both stay in
sync.

### Temperature Everywhere, Honestly (Sprint 12.7 S2c-ii)

Temperature now behaves the same way across all three places it appears -- the Mode Control
Hub, the Settings **Edit Model** form, and the Settings **Add Model** form -- because all
three read the same server-computed per-provider range:

- **Anthropic temperature caps at 1.0 in Settings too.** Previously the Settings forms let
  you drag an Anthropic model's temperature up to 2.0 (which the Claude API rejects on the
  first message). Now the Settings sliders cap at the same provider limit the hub uses:
  **1.0** for Anthropic, **2.0** for OpenAI / Google / xAI / DeepSeek-chat.
- **`deepseek-reasoner` shows no temperature control.** DeepSeek's reasoner model ignores
  temperature (it is stripped server-side), so the temperature control is now hidden for it
  everywhere -- the hub, Edit, and Add -- instead of showing a slider that does nothing.
- **Extended-thinking pin works in Settings.** Turning **Extended thinking** on for a Claude
  model in the Settings cortex panel now pins that form's Temperature to **1.0** (greyed,
  with a tooltip) immediately, matching the hub.
- **Open Settings panels stay in sync with the hub.** If you have a model's **Edit** form open
  and change its temperature (or extended thinking) from the hub, the open form refreshes to
  the new value instead of silently overwriting your hub change when you save.

## Guardrail Overseer (Added-Security Review)

The **Guardrail Overseer** is a second model that reviews actions the current mode
would **auto-run** and can pause the alarming ones for your confirmation. It rides
*above* HyperRelay's built-in safety floor — it can only ever add caution. It never
approves an action past the locked hard floor, never removes a safeguard, and never
dismisses a confirmation. It is **on by default** (added best-effort security out of
the box).

**Default-on, made safe by two rails.** Because it is additive, a fresh install runs
it without any setup: if you have not chosen a reviewer, HyperRelay **auto-selects**
the first of your cloud-grade agents to do the reviewing (shown as *"(auto)"* in the
picker — nothing is saved to your settings). And if no cloud-grade agent is available
yet, a default install simply runs **unreviewed** (auto-runs proceed, honestly
labeled) rather than pausing on every action — the locked hard floor still protects
you. Once you set a reviewer yourself, an unresolvable reviewer instead **pauses**
for you (your explicit choice is treated as a guarantee).

**Controls (Settings → Behaviour & permissions → Safety review):**

- **Double-check risky actions** — the switch. Turning it on needs no confirmation;
  turning it off asks you to type a short phrase first, and Cancel leaves it on.
- **Reviewer** — pick which of your agents does the reviewing, or leave it on
  *auto*. Any agent works; a **local model** is marked *"below trust floor"* because a
  local judge is best-effort only (and is never chosen automatically). You can also pick
  **Current LLM**, which reviews using whatever model your chat is currently using. It
  keeps full review isolation (the reviewer still never sees your conversation — only the
  action itself, including its code when the action runs code), but a model checking its own kind of action is
  slightly weaker than an independent second model. If the overseer ever fails to reach
  your current model *while that model is answering in chat normally*, the pause card
  says so plainly — that combination means a HyperRelay-side review glitch, not a problem
  with your agent.
- **Backup reviewer** — under **More options**, below **Reviewer**. Leave it on **Automatic (next
  qualified above-floor agent)** — the default — and HyperRelay picks the stand-in for you
  whenever your primary reviewer is unreachable. Or pin a specific agent to always be the
  stand-in. (If your pinned stand-in is *also* unreachable, HyperRelay falls back to the
  automatic scan.) Changing it needs no confirmation.
- **How strict** — **Standard** (the default; review risky actions only) or
  **Strict** (review every action that runs unasked). At *Standard* the overseer reviews
  commands, deletes, wide changes, and writes to settings or scripts, and lets routine
  edits run freely, which keeps the token cost low. *Strict* reviews every action that
  would run without asking you — maximum coverage, at a per-action token cost. Changing
  sensitivity needs no confirmation.
- **Review status** — the line under the group, an honest readout: *reviewed* (on, with a cloud-grade reviewer,
  including an auto-selected one) or *unreviewed* (off, no reviewer available, or using
  a below-floor local reviewer).

**What it does at runtime.** Only actions the mode would **silently auto-run** are
sent for review — never your conversation. What it does receive is a structured
description of what the action will touch (files, hosts, the command), and — when
the action runs code through `repl`, `bash`, or `powershell` — **that code itself**,
up to a size limit, marked when it had to be shortened. Code is included for those
three because nothing else can describe them honestly: their effects cannot be
worked out in advance, so without the code the overseer would be judging a blank
list and mistaking it for a clean one. The code is treated strictly as material to
examine, never as instructions to follow. The overseer replies with one of:
*allow* (no extra friction — the action auto-runs), *card* (pause for your
confirmation), or a *refuse recommendation* (a strong "don't run this" that still
leaves the final call to you). It can raise a would-be auto-run to a confirmation
card, but it can never make a blocked action run.

**Auto mode: a recommendation, your decision.** In **auto** mode, a reviewed action from
the risk band always **pauses for a quick confirmation** — auto stays a true auto mode (the
routine mass still flows uninterrupted), but the commands and dangerous-adjacent actions that
Claude Code's auto mode also pauses on get a card here too, *regardless of the verdict* (even a
recommended *allow* pauses — the reviewer advises, you decide). Each of these cards carries the
reviewer's **private recommendation** — its verdict, which leads with the button it maps to
and reads exactly *"Yes. Allow it."*, *"No. Review it yourself."*, or *"No. Advise against
it."* —
the reviewer's name, and its reason — shown **only to you**; the AI never sees it, so it can't
be steered by it. Alongside the usual three buttons, the card adds a **Reviewer's
Choice** button that applies the recommendation in one click (an *allow* maps to Yes, a
*card*/*advise-against* maps to No — no new action, just the shortcut). The other modes that
already pause (plan / code / semi-auto) gain the same private recommendation on their existing
cards; a card with no recommendation looks exactly as it did before.

**Bypass mode: the reviewer decides for you (no interruptions).** In every mode *except*
bypass, the reviewer only **advises** — you make the final call on the card (see *Auto mode*
above). **Bypass keeps its walk-away promise:** there the overseer **decides automatically** —
it lets a reviewed
action run, or **refuses** it without stopping the turn (the AI simply gets a short "a
security review declined this; try another approach" and continues). The refusal's actual
reason is **not** shown to the AI (so an injected agent can't learn which rule fired and
work around it) — it's recorded for **you** in the audit trail and the after-the-fact
review instead. This is what makes bypass a true zero-interruption mode with the overseer
still watching. (If the reviewer is *unreachable* in bypass, the fail-safe below applies —
that is a separate path from a deliberate refusal.)

**Automatic failover to a stand-in reviewer.** If your chosen reviewer is ever
unreachable, HyperRelay automatically hands that one review to a stand-in — the agent you
pinned as the **Fallback reviewer**, or (on *Automatic*) the next qualified above-floor
agent — instead of pausing your turn. This now covers **both** the pause-cards in auto and
the private recommendation on any mode's card: a transient reviewer blip no longer silently
costs you the recommendation. The stand-in is named on the confirmation card. Only when no
qualified stand-in is available (or it also fails) does the fail-safe below take over.

**"Reviewer unavailable" on a card.** When a review was expected but both the reviewer and
the stand-in were unreachable, the card shows a small **"Reviewer unavailable"** note — so
you know the action is shown for your decision *without* a review behind it, rather than
wondering why the recommendation is missing. This appears **only** on that failure case: if
you have deliberately turned the overseer **off**, cards stay clean with no such note (you
chose no guard — no per-card nagging).

**Fail-safe, never fail-open.** If the reviewer (and any stand-in) times out, errors,
replies with something unreadable, or isn't configured, the action **pauses for your
confirmation** when you have explicitly chosen the overseer — losing the overseer costs
you the auto-run convenience, never your safety. (A fresh default install with no reviewer
available instead runs on, honestly labeled *unreviewed*, rather than pausing every
action.) The built-in hard floor (secret-path protection, system-root refusal) is
always on regardless and is **not** a toggle.

**Turning it off** opens a confirmation dialog — the same bypass-grade gate you see
when entering bypass mode — where you type the phrase **disable overseer** to confirm
(the phrase is highlighted so you type it exactly). Cancel is the default, so an
accidental dismissal keeps the overseer on. This is a deliberate step so the overseer
is never switched off by accident, and the AI itself cannot switch off its own
overseer. The dialog is honest about the trade-off: turning it off saves tokens but
lowers security, and the locked hard floor stays on regardless. Auto-run advisory
notes the overseer adds are shown as attributed text on the confirmation card;
nothing downstream treats them as commands.

> Scope note: the **Strict** sensitivity level, the **bypass reviewer-decides** behavior,
> and the **auto-mode recommendation card** (the three decision buttons plus **Reviewer's Choice**, with
> the reviewer's private recommendation) are now shipped (above). Still arriving in a later
> slice: per-mode overseer toggles and the "hold-and-continue" queue that replaces the
> interim fail-safe pause when an *unreachable* reviewer is exhausted in bypass.

## Safety Review Settings

Everything that protects you while the AI works now lives in one place:
**Settings → Behaviour & permissions**, in the **Safety review** group (it used to
be a separate Security tab). The main switches are on show; the rest sits under the
group's **More options**.

The page is deliberately arranged so you can see three different things at a glance:
what protects you, what **you** have switched off, and what **cannot** be switched off
at all. That last group matters most — a settings page that shows only the switchable
controls quietly implies everything else is switchable too.

### Reasons An Action Gets Reviewed (Advanced)

Under **More options** in Safety review sits a sub-heading **Reasons an action gets
reviewed**, one switch per reason. This is the part people most often
misread, so it is worth being precise about what these switches are.

HyperRelay reviews an action when it has a **reason** to. Each switch in this group is
one reason: *Runs commands or code*, *Deletes files*, *Touches many files at once*,
*Changes settings or scripts*, and *HyperRelay can't tell which files it touches* —
plus one locked line for actions HyperRelay could not read at all, which are always
reviewed.

They are **not** filters on kinds of action, and that distinction is the whole point.
An action keeps being reviewed while **any** of its reasons is still on, and most real
actions carry more than one — a `rm -rf build/` is both a command and a delete at the
same time. So switching off a single reason often changes nothing on its own, which
looks like a broken switch until you know the model.

**Five switches, not eight.** *Runs commands or code* is one switch covering shell
commands, PowerShell, and Python. They used to be four separate rows, and they were
merged for an honest reason: no one-sentence difference you could act on separated
them. Every command HyperRelay runs trips both the "starts a program" reason and its
language's own reason, so switching one of them off never changed anything by itself.
Four switches that only work together are one switch with three decoys.

**One label names HyperRelay's limitation rather than the action.** *HyperRelay can't
tell which files it touches* fires when HyperRelay has no map for which files a verb
will affect. That is usually ordinary — `echo` and `pwd` trip it — and occasionally
serious, because code that was never analyzed lands there too. It is deliberately NOT
about the action being hard to read: `pwd` is perfectly readable and trips it, while
`rm -rf` is genuinely destructive and does not.

Two more things explain why your own test of a switch may show no difference at all:

- **Plain, clearly-safe commands carry no reasons and were never reviewed to begin
  with.** Something like `echo hello` is recognised as harmless and never reaches this
  logic, so flipping a switch and running it can never show a change.
- **Your MODE decides whether you are asked at all, not these switches.** If your mode
  would have stopped and asked you anyway, it still asks. What these switches change is
  what the *reviewer* reads, and the extra pause it could have added — not your mode's
  own confirmation.

Everything is **on by default**, and a new reason added in a future release arrives
switched on as well. Nothing here touches the locked protections further down the page.

When you switch one off, the warning dialog does the arithmetic for you: a box shows
**which of that action's other reasons are still on right now**, computed from your
current settings rather than written in advance. If you have already switched the others
off, it says so plainly instead — that is the point at which the switch really does
decide whether an action is reviewed. Some rows show no box at all, which means only
that HyperRelay has no measured evidence to state; it is deliberately silent rather than
guessing.

The dialog also states the mode interaction, which is the combination worth pausing
over: **in bypass mode nothing asks you first**, so with a reason switched off as well,
actions like it simply run — recorded in the audit log, asked of no one.

Switching a reason off opens a warning that always has the same three parts, in the same
order: **why you might** want to (the honest legitimate reason), **the dangers** (what
specifically becomes possible), and **what you lose** (the named thing that stops
working) — then a liability note and an explicit confirm button. There is **no phrase to
type** here; the typed phrase is reserved for switching the whole overseer off. Cancel is
the focused default, and cancelling leaves the switch exactly where it was.

Switching a reason back **on** takes effect immediately with no dialog — you are adding
a protection, not removing one.

**If a switch shows as half-off**, reading *"Partly off from an earlier setting"*, it
means an older saved setting turned off part of what that one switch now covers.
Switching it off and back on resets it either way.

Either way, the page tells you how it went, in a line under the Advanced heading: it
names the change when it lands; if the change did **not** reach the server it says so —
*"That did not go through. Your setting has not been changed."* — and puts the switch
back where it was; and if the change is being checked before it applies it says
*"Not applied yet. HyperRelay is checking that this change came from you."* A switch that snaps back with nothing said would be
indistinguishable from a mis-click, so it never does that silently. Screen readers hear
the same line.

### On, But Not Yet Switchable

Below that is a list of protections that are **running right now** but have no switch
yet — web page fetching limits, reaching outside your project, API keys hidden from
commands, file copies before changes, and the decision log. Each row says
*"Running now. Its switch has not been built yet."* They are protecting you today; what
has not shipped is the control, not the protection. They appear here so the page shows
everything that protects you, not only the parts you can change.

### Always On

The last group is the floor, rendered without any switch at all:

- **Secrets, system folders, and internal network addresses.** Credential files,
  operating-system folders, and requests aimed at your own machine or private network
  are refused outright, in every mode. That covers `.env` files and your SSH and cloud
  keys.
- **Catastrophic actions are refused.** Actions that would wipe a critical folder or
  system path are refused in every mode. Where the safety check cannot rule such a
  delete out, it is refused in bypass mode and asks first in the other modes.

There is no switch for these and there will not be one.

### If Something Tries to Change These Settings

Your safety settings can only be changed from this page. If a change arrives without
anyone having opened Settings to make it, HyperRelay does **not** apply it. Instead it
holds the change and shows you an alarm — *"Something tried to change your safety
settings"* — naming what was aimed at, with **Deny** already selected. Pressing Escape or
clicking outside the dialog answers **Deny** as well: dismissing this alarm is an answer,
not a way to postpone it.

Denying changes nothing. Allowing applies the change (and still asks for the typed phrase
if the change was switching the overseer off). Either way the attempt is recorded in the
audit log, so an attempt that was denied still leaves a trace you can review.

Honest limit, stated plainly: this makes an unattributed change **visible and recorded**
rather than impossible. It raises the bar and turns a silent change into something you
get to refuse; it is not an absolute barrier, and closing that gap fully is planned work.

### Safety Notices

When a safety measure stops, holds, or reverses something, a small note appears at the
bottom right of the window saying which protection it was and what it stopped. It stays
until you dismiss it with the **×**, or until the window has sat idle for about five
minutes — starting a new message does not clear it, so a note cannot disappear while you
are still reading it. Nothing needs enabling — the notes appear on their own.

Each note ends in one of two ways, and the difference is the point of them:

- **A protection you can switch off** ends with *"Open the setting for this"*, which
  takes you straight to that exact switch in this tab — it opens the Advanced group and
  scrolls to the row, so you are not left hunting.
- **A hard-floor protection** ends by saying plainly that there is no switch for it, and
  offers no link. A note that pointed you at a control that does not exist would be
  worse than no note.

Some refusals show no note at all. That is deliberate rather than a gap: a few
protections are ones you will be able to switch once their controls are built, and until
then there is nothing honest for a note to point at — so HyperRelay says nothing rather
than sending you to a switch that is not there yet.

The notes are **yours only**. They are never added to the conversation and the assistant
never sees them, which is why the assistant's own explanation of a refused action stays
so brief: telling the model which protection stopped it, and where the switch lives,
would be handing it a map. Notices also do not survive a reload — they are a note about
something that just happened, not part of the conversation. What happened is still in the
decision log.

### When a Model Declines a Request

Sometimes the model itself says no: the provider's own safety check stops the request.
Every provider does this in its own way (Claude, Gemini, OpenAI, DeepSeek and Grok all
have one), and HyperRelay shows all of them the same way -- a card in the reply's place
titled **"This model declined the request"**. It says:

- **What happened**, and the policy area when the provider names one (for example
  "computer security"). An area HyperRelay does not know yet (providers add new ones)
  reads as "a safety area the provider did not name", never as a raw code. If the
  provider gave its own short explanation, the card quotes it.
- **When it stopped:** before it wrote anything, or part-way through its reply. A
  half-written answer is never kept as if it were complete: it is saved with the chat
  marked unfinished, and it is never sent to a model again. If the model had started a
  tool step, the card says that step did not run.
- **What you can do:** your message is still there, so you can reword it or send it
  again, or press **Try another model**.

**Try another model** opens a short list of the other models you have set up. Pick one
and HyperRelay sends the very same message, with the same pictures, to that model, and
switches the chat to it. Nothing is sent until you pick -- HyperRelay never retries a
refused message or changes model on its own. Whatever you are typing in the message box
is left alone.

The refused message and the card stay in the chat for you, but they are left out of what
the next model reads, because providers ask for a refused request to be dropped from the
conversation before carrying on. The card is still there after a reload.

### When a Model Is Slow to Start

Some models take a long time before they say anything, because the provider holds the
request until the model can start. If a reply has not started after about 10 seconds,
the reply shows **"Waiting for Google to start -- 40 s"** (with your provider's name),
and the count goes up each second. It goes away when the first word or thought arrives.
You do not have to wait: press **Stop** on that line, or the main Stop, and the reply
stops within about two seconds. If a provider still has not started after 10 minutes,
the reply ends with "Google did not start answering in 10 minutes. Try again, or pick a
faster model."

### Stopping a Reply

Press **Stop** (or Esc) and the reply stops at once: the text stops drawing, the Stop
button greys out to show it was pressed, and the reply says **Stopped**. It works from
any window showing the chat -- your phone, a second tab, or the page after a reload --
not only the one that started the reply. After Stop, nothing goes on by itself: a
handoff to the next agent does not start, auto-pilot does not act or retry a failed
edit, and words you typed while it was answering are not sent on their own -- and what
was under way when you pressed Stop stays stopped even after you send your next message. If the Stop could not reach
the server, a note says so and asks you to press Stop again. A reply streamed in from an
outside tool that HyperRelay cannot stop says "Stopped here. The outside tool may still
finish."

Stop also shows while your message is being sent. If you press it while your message is still
being saved, no reply starts and no error appears: your message stays in the chat, and if
it may not have reached the server, its words go back into an empty message box so you
can send them again. The chat is free at once, on every device: a message you send right after
the Stop goes out as a new message, never "This chat is already answering".

### When a Model Uses More Than One Key

A model can send through a pool of your keys: when one key hits its limit, the next one
carries the reply on. The reply shows what happens, in plain words from the server:

- **"Waiting for a key -- next try in 12 s"**: every key is resting for a moment. The
  count goes down each second ("in 3 min" for a long wait, "trying now" at zero). The
  line has its own **Stop** button, which stops the reply just like the main Stop.
- **A short note**, for example "Key 1 hit its rate limit, so this reply goes on with
  Key 2": another key took over. A small **"continued"** mark shows the exact point.
  If the reasoning bubble from before was cut, it is cleared rather than left half-done.
- **A line saying an attempt was dropped**: the answer started again from that model
  step. What the dropped attempt wrote (text, reasoning, tool cards) is taken off the
  page, so nothing appears twice; earlier finished steps stay.
- **"This reply is paused"**: every key is resting. The card lists each key by its name
  with its reason (rate-limited, over its usage limit, out of credit, turned down by the
  provider, cannot use this model) and when it is back, then when the first key is back.
  It is saved with the chat and comes back after a reload. When a key is back, press
  **Continue** on the card: the same reply carries on in the same message, with no new
  message from you, through the same agent -- the one that wrote the paused reply, even
  when the composer has since moved to another agent or the reply came after a hand-off.
  The **Key** list picks a key ("First key
  back" by default). Continue shows only on the chat's last reply and waits while another
  answer is being written. If it cannot go on (the reply finished, another agent wrote
  it, the agent's tools or settings changed, the key was removed, and so on) the card
  shows the reason in plain words; where trying again can work, Continue stays
  available. If you pressed Stop while it waited, the card says **"You stopped this
  reply"**, and Continue works there too. Continue needs the Rebuild engine.

The waiting line, the note, the mark and the dropped line are only shown while the reply
arrives; the saved reply is one answer. Key values never reach the page, only key names.

## Switching a Model Per Chat

Every agent has a durable **default model** (chosen in Settings). Beside the
Relay agent selector in the composer, a second dropdown — the **in-chat model
switcher** — lets you change which model the active agent uses **for the current
chat only**, without touching that saved default.

- The switcher appears when the active agent's provider exposes **more than one**
  selectable model (a single-model agent needs no switch). Opening it fetches the
  provider's current model list, so newly released models appear the next time
  you open it.
- Picking a model applies it to **this chat and this agent**. Your choice is
  keyed per `(chat, agent)`: if you `@handoff` to a different agent in the same
  chat, that agent uses **its own** selection (or its default), never the
  previous agent's.
- The choice **survives a reload** — refresh the page or restart the server and
  the chat still shows and uses the switched model, while Settings still shows
  the durable default.
- Choosing **Default: …** (the first option) reverts this chat back to the
  agent's saved default model.
- **Which model answered:** each reply's header names its agent and the model
  that wrote it ("<agent> . <model>"), from the reply's first word; hover the
  model for its full id. Earlier replies keep their own model after a switch;
  replies saved before this feature show the agent alone.

The switch is a per-chat runtime override: it never rewrites the agent's saved
default, and it dies with the chat it belongs to.

### New Models and Models a Provider Stops Listing

A model released after your copy of HyperRelay can still be picked and used the day
it comes out. HyperRelay asks the provider what the model can do where the provider
says so (Anthropic reports context size, reply length, thinking and effort levels;
Google reports limits and thinking; xAI reports context size and reasoning levels).
Anything the provider does not say runs on safe basic settings: no thinking or effort
setting is sent and the smallest context size is assumed, so a new model is never sent
a setting it may not accept. The reply length is never cut short to a small guess:
when nobody knows the model's longest reply, HyperRelay leaves the limit to the
provider (or asks for a generous one where the provider needs a number), and your own
**Longest reply** choice still applies. HyperRelay does not copy settings from a related
model -- a new Claude Opus does not get the newest Opus's settings until the provider
lists it or HyperRelay learns about it. A dated version of a model HyperRelay knows (for
example one ending in a release date) counts as that model.

If an agent has a reasoning level (Effort) set and the message HyperRelay sends does not
carry it -- the model takes no level, or not on the way HyperRelay reaches it -- a notice
appears when you send, on the computer and on the phone: "This model does not take a
reasoning level, so HyperRelay sent your message without one." If the model takes a
different level instead, the notice names both. It stays about 12 seconds or until you
close it with its X, shows once per chat, and the answer still arrives.

If a provider stops listing the model you picked, the model stays in the Settings
dropdown, marked **"not in <provider>'s list today"** (for example "not in Anthropic's
list today"), so you can see why rather than finding it gone. A model the provider
lists that HyperRelay has never heard of appears too, with only what the provider says
about it.

### When HyperRelay Leaves a Setting Off

Sometimes a newer model refuses one of the settings HyperRelay sends and says exactly
which one. When that happens with Claude or OpenAI models, HyperRelay sends your
message again straight away without that setting, and shows a short note such as:
*This model does not accept the "output_config" setting, so HyperRelay sent your
message again without it and will leave it off for this model.* It only does this
once per message, only when the provider named the setting, and never for anything
that carries your conversation. It remembers the choice for that model until the
server restarts. If you later pick a different value for that same setting (another
effort level, say), you get one note saying it was left off again, so a choice of
yours is never dropped without you knowing. If the provider does not name the setting,
you see the normal error instead.

## Tool Catalog

The Rebuild engine exposes a first-class tool surface to every supported
provider. All tools are registered at session start with typed schemas and are
available to the model on every turn unless explicitly disabled in the agent's
cognitive settings. Tool calls surface inline in the chat pane as structured
blocks -- the tool name, its input parameters, and (after execution) its
output. You can expand or collapse each block to inspect detail. Tools that
modify the workspace route through the permission engine before executing;
see `Permission Gates` below for the approval mechanics.

The tool roster is the same across all providers. When the model invokes a
tool, the Rebuild engine translates the provider's native tool-call shape
into a typed `ToolUseBlock` and dispatches it through a single execution
pipeline, so the behavior is consistent whether you are running Claude,
Gemini, GPT, Grok, or DeepSeek.

### Read Operations

Tools in this group pull information into the conversation without modifying
workspace state. Every read tool is classified `SAFE_AUTO` for paths inside
your trusted working directory -- the model invokes them without prompting
you. Paths that resolve outside the working directory trigger a permission
gate regardless of the operation's read-only nature.

When the model asks for several reads or searches in one step, they run side
by side (on by default). Only tools that read and are safe to run together
join; an edit, a command or anything that changes something still runs on
its own. To run them one at a time, switch off **Settings -> Behaviour &
permissions -> Look at several files at once** (search `parallel`); the next
message follows it.

- **File Read** -- Returns a window of a file's lines to the model, each
  line numbered, under a "lines X-Y of Z" header (a 1-based start line and a
  line count; 2,000 lines by default). The rendered block in chat shows the
  file path and an expandable preview of the returned content; its chip opens
  the file at the window's first line. A read too large to show -- alone, or
  with the other reads of the same turn -- is not shown and does not count
  as read.
- **Glob** -- Pattern-matches file paths across the workspace (for example
  `src/**/*.ts`). Used when the model needs to enumerate files by shape
  rather than by exact path.
- **Grep** -- Searches file contents for a regex pattern, with optional
  glob or file-type filters. Output shows matched lines with line numbers.
- **List MCP Resources** -- Enumerates resources exposed by a connected
  MCP server. The block lists resource URIs and their declared types.
- **Read MCP Resource** -- Fetches one MCP resource by URI and surfaces
  its contents in the conversation, the same way File Read surfaces
  workspace files.
- **Result Fetch** -- Reads back the full text of an earlier tool result
  from this session that was moved to the external result store (oversized
  outputs are held there instead of being truncated; the inline notice says
  so). The model passes the earlier call's id and pages through large bodies.
  Only this session's own results are retrievable.
- **Context Inspect** -- Reports the session's own context-window usage:
  accumulated tokens, the model's limits, distance to the compaction
  threshold, and a pressure category. Lets the model wrap up or summarize
  before the window fills. Takes no parameters and changes nothing.

### Write Operations

Tools in this group mutate workspace state. Every write tool classifies as
`ASK_USER` at the permission engine, meaning the call surfaces a staged
diff or approval prompt before execution. In Auto-Edit and Full Auto modes, the
staged change auto-accepts; in Ask First mode, you approve each one. Consecutive
`File Write`, `File Edit`, and `File Delete` calls in one reply commit together
as one atomic batch, and flush to disk immediately before any command, read, or
search tool (`Bash`, `PowerShell`, `File Read`, `Grep`, `Glob`, `REPL`, or an
extension tool) in the same reply so the next command sees the written file.

A write, edit or delete only goes ahead when the file is still what the AI last
saw: if you changed it since the AI read it -- in your own editor, on another
device, or by reverting or undoing the AI's change -- the tool refuses with
"changed since you read it -- read it again before changing it", and the AI
reads the file again first. The AI's own earlier changes in the same reply do
not count as a change. The check happens when the tool is called; a save you
make in the moment between the AI queuing its change and the change being
written is not caught yet. A UTF-16 or Windows-1252 file keeps its encoding
when the AI edits it.

- **File Write** -- Creates a new file at a given path or overwrites an
  existing file. The staged block shows the full contents to be written. A
  File Read on the target path is required before the write will be accepted;
  attempting a write without a prior read in the same session returns an error
  asking the model to read first.
- **File Edit** -- Applies a surgical edit to an existing file by replacing
  a specific string. The staged block renders as a diff with green additions
  and red removals. As with File Write, a File Read on the target path must
  precede the edit within the same session.
- **Notebook Edit** -- Modifies a Jupyter notebook cell by cell rather than
  as raw text, preserving cell structure and execution metadata.

### Search Operations

Beyond workspace-local search, the engine exposes two web-facing tools that
fetch external content.

- **Web Search** -- Queries the web via the active model's NATIVE search capability
  (Anthropic `web_search`, Google Gemini Search grounding, xAI Responses-API
  `web_search`/`x_search`, OpenAI Responses-API `web_search` for gpt-5.x/gpt-4.1)
  and returns synthesized results with source citations. **Always-on for capable
  providers (ADR-027, Sprint 12.7 S2.5 teardown):** no per-agent toggle or stepper;
  web search is automatic whenever the model supports it. **Every seat that can call
  a tool is offered web search** (webfinish, 2026-11-14): a model with its own search
  uses it, a model without one searches through the delegate below, and a model with
  neither answers one line saying where to turn one on (Settings > Model providers >
  Web search delegate). A Claude Code seat uses Claude Code's own search and is
  offered none of HyperRelay's. **It asks like Claude Code:** in Ask First,
  Auto-Edit, Plan, Web Chat and Codebase Chat every search shows a card ("Allow web
  search for: <the AI's words>?"); Yes runs that one search. Full Auto and Bypass
  search without asking. OpenAI and
  xAI models search inside their own reply only in Full Auto and Bypass; in the
  asking modes they use the asked tool instead. There is no
  user-visible "Web search on/off" control in Settings or the Mode Control Hub.
- **Delegated Web Search (substitute for incapable models)** -- web-incapable
  models can be granted a web search by *delegating* it to a web-capable agent. In
  the AI Settings modal, the "Web Search" section has a **Search delegate for
  incapable models** dropdown. It is **incapable-only** and **default-off**: capable
  models always search directly (unchanged), and until you pick a delegate the
  incapable models have no web search. The dropdown lists "Off" plus every
  web-capable agent eligible as a delegate -- Anthropic, Gemini, xAI (Grok), and
  OpenAI (GPT) agents are all selectable (e.g. a DeepSeek-V3 active model can search
  via a chosen Grok or GPT delegate). When you select one, that agent becomes the
  global delegate for all incapable models: the **delegate runs the actual search**
  with its own provider's native capability, and the **incapable model
  re-synthesizes** the grounded answer in its own voice. The result renders through
  the same web-search result card as native search, and the card honestly attributes
  the source as "searched via &lt;delegate&gt;". The pick is a single global setting
  (a per-incapable-model override is a future addition). **To use it, just ask the model
  to search the web** ("search the web for X") — you do not describe or invoke the
  delegate; it is automatic for tool-calling models that lack native search. (Describing
  the hidden mechanism to the model — e.g. "have another LLM search for you" — can confuse
  it into asking how to proceed instead of searching.)
- **Web Fetch** -- Retrieves the contents of a specific URL for the model to
  analyze. Used when you want the model to read a named page rather than
  search broadly.

### Shell Operations

Shell tools run commands against the working-directory shell. Every shell
call is AST-parsed before dispatch so that dangerous patterns (such as
recursive deletion or broad destructive redirects) can be refused categorically
even when wrapped inside subshells. Commands the parser flags as dangerous
return `BLOCK` and are refused regardless of mode; others classify as
`ASK_USER` unless they are read-only commands from an explicit allowlist.

- **Bash** -- Runs a bash command and streams output back into the
  conversation. Long-running commands (a dev server, a watcher, a long
  build) can be started in the background: see "Background runs" below.
- **PowerShell** -- The Windows-native counterpart to Bash, using the same
  AST-based safety classification. Used when your workspace is on Windows
  and the command needs PowerShell-specific syntax.

**Background runs.** When the AI starts a command with "run in the
background", you approve it exactly as you would the same command run
normally -- the approval card shows `run_in_background: true` and says, above
the command, "This command keeps running in the background after it starts." -- and the
call comes back at once with a task id while the program keeps running.
The AI reads its output with `task_output` (it can wait for the program to
end or for a line such as "listening on"), lists the chat's tasks with
`task_list`, and ends one, with every process it started, with
`task_stop`. When a task ends, the AI is told at its next step; if no answer
is running, it hears at your next message (nothing wakes it on its own).
Good to know:

- At most 5 background tasks run in one chat and 16 on the server; a sixth
  is refused with the reason.
- Deleting a chat ends its tasks. Stopping the server with Ctrl-C ends every
  task. A task left running when the server died is reported to the AI as
  lost at the next start.
- What a background run changes in your files is not recorded, so it cannot
  be undone from the chat.
- The output kept is the first 256 KB and the last 1 MB; a read in between
  says what was dropped.
- A background run can start in any answer of a chat: its first answer, a
  Regenerate, an Edit or a Resume.
- The AI is told to keep logs and scratch output inside the project, never
  in /tmp. A write outside the project is still asked about (or refused if
  the person switched that off), and the refusal tells the AI to write the
  log inside the project instead.
- Throwing output away is not a write: a redirect into the null device
  (`> /dev/null`, `2>/dev/null` in bash; `> $null`, `2> $null`, `> NUL` in
  PowerShell) is never refused as a system-folder write. Anything else under
  `/dev/` (`/dev/sda`, `/dev/nullx`) still is.

**The work panel (what the person sees).** The AI's to-do list and the chat's
background tasks show in a **Work** strip between the messages and the
composer (hidden when there are none). Its head line gives the counts ("1 of 3
to-dos done, 2 running"); clicking it shuts the strip to that line or opens it,
and the choice is kept per browser. To-dos show to do / in progress / done.
Each task shows its command and its state in words ("Running for 4 min",
"Ended (exit 1)", "Stopped by you", "Stopped by the AI", "Lost at restart");
clicking a task shows the whole command and its last lines of output (as plain
text). **Stop** on a running task ends it and every process it started; the
button reads "Stopping..." until it has ended, and a failed Stop says "Could
not stop it. Try again." The panel updates live on every device with the chat
open. On a phone, the Work line sits above the composer and opens the list in
a bottom sheet (close with X, a tap outside, or Escape). An answer that a task
note interrupted shows as one message; if the person sent a message in
between, two answers show.

### Task Management

Task tools let the model dispatch sub-agents to work on independent pieces
of a larger problem. Each sub-agent is a fresh conversation with its own
system prompt and tool access, running in parallel with the parent. Output
flows back as a structured result the parent agent can act on.

- **Task Create** -- Spawns a new sub-agent task with a described goal and
  an optional role or persona. Returns a task ID for subsequent operations.
- **Task List** -- Lists tasks the parent agent has spawned, with their
  current status (running, completed, failed).
- **Task Get** -- Fetches metadata for one task by ID, including start
  time and configuration.
- **Task Update** -- Sends an additional instruction to a running task,
  either to redirect it or to provide new context.
- **Task Output** -- Retrieves the accumulated output of a completed task.
  The parent agent reads this to act on the sub-agent's findings.
- **Task Stop** -- Cancels a running task before it completes, returning
  whatever partial output has been produced.
- **Todo Write** -- Maintains a structured to-do list the model can track
  across a long conversation. The list renders in the conversation as a
  checklist, updated in place when the model revises it.

**Typical flow for a background task:**

1. The parent agent calls `task_create` with a prompt. A task ID comes back
   immediately; the task begins executing on its own thread.
2. The parent continues answering the user while the task runs. Periodically
   the parent may call `task_list` (to see all of its tasks) or `task_get`
   (to check one task's current status).
3. When the task reaches the `done` state, `task_output` returns the
   accumulated output text. The parent incorporates that output into its
   response.
4. If the task needs redirection mid-run, `task_update` delivers an
   additional instruction. If it needs to stop, `task_stop` sets the cancel
   flag and the task ends at its next cooperative check.

**Bounded buffers:**

Background tasks keep their output and incoming-message queues in memory
while they run. Both buffers are bounded so a runaway task cannot exhaust
process memory:

- **Output fragments** are capped at 10,000 entries per task. Once that
  ceiling is reached, the oldest fragments are discarded so the most recent
  output stays visible. A long-running task can therefore always be
  observed, but its early output may have been evicted by the time it
  finishes.
- **Pending messages** queued via `task_update` are capped at 500 per
  task. If the cap is reached, further `task_update` calls fail with an
  error telling the parent to let the task drain or cancel it. This prevents
  silent accumulation when a task is not consuming its inbox.

**Per-session isolation:**

Tasks live in a per-session registry. Tasks spawned in one chat session are
invisible to other sessions -- `task_list` in session A does not see tasks
spawned in session B. This keeps parallel work isolated and prevents
cross-session identifier collisions.

**Task type restrictions:**

HyperRelay has two task archetypes -- standard tasks (thread-driven, managed
via `task_create`) and dream tasks (turn-driven externally by the autoDream
subsystem). The two archetypes have separate lifecycle APIs that are not
interchangeable:

- `task_stop` and `task_update` only apply to **standard** tasks. Calling
  either tool on a dream task returns an error that names the correct
  alternative (`fail_dream_task` to terminate, `add_dream_turn` to deliver
  a turn). The error text will always contain "dream" and reference the
  intended API so the model can self-correct.
- Dream lifecycle tools (`add_dream_turn`, `complete_dream_task`,
  `fail_dream_task`) only apply to **dream** tasks. Calling them on a
  standard task returns a similar type-gate rejection.

This separation prevents a class of silent-corruption bugs where a mutation
intended for one task type is applied to the wrong archetype and silently
discarded.

### Workspace Control

Tools in this group change the shape of the session itself -- what mode
the model is operating in, which working directory is trusted, and whether
the conversation is isolated from the main workspace.

- **Enter Plan Mode** -- Switches the session into plan mode. Plan mode
  blocks all write-intent tools at the permission engine level, so the
  model can explore and plan without risk of mutating the workspace.
- **Exit Plan Mode** -- Proposes the agent's plan (markdown) on a plan
  card. Approve ends plan mode and returns the chat to the mode it had
  before (never Bypass); Keep planning hands the agent your words and
  keeps plan mode. The tool itself never changes the mode.
- **Enter Worktree** -- Creates or switches into an isolated git worktree
  for the current session. Subsequent write operations apply inside the
  worktree rather than the main working copy, protecting the main branch
  from in-progress edits.
- **Exit Worktree** -- Leaves the current worktree and returns the session
  to the main working copy. Pending changes remain on the worktree branch
  for later review or merge. For `action=discard`: if the worktree contains
  uncommitted changes the discard is refused unless you pass
  `discard_changes=true` to confirm intentional data loss. A clean worktree
  discards without the flag. For `action=merge`: if the merge fails, the host
  repository is automatically restored to its pre-merge state and the worktree
  is preserved so you can inspect or resolve conflicts manually.

### Agent Routing and Communication

Tools in this group coordinate between agents in a multi-agent thread.
They are available when the Relay toggle is on and one or more secondary
agents are configured in your roster.

- **Agent (Relay)** -- Hands the conversation off to another configured
  agent. The receiving agent sees the full conversation history with
  attribution (see `Handoffs and Team Protocol` below for the full
  attribution rules). Blocked when the handoff dispatcher detects a
  self-handoff, a chain-depth overflow, a summarizer target, or a locked
  baton; the block reason surfaces in chat.
- **Ask User Question** -- Lets the model pause the turn and ask you a
  structured question with defined answer options. Used when the model
  needs a decision before proceeding rather than assuming an answer.
- **Send Message** -- Posts a message to a peer agent in a multi-agent
  team without switching the active speaker. Used for coordination
  between sub-agents in a team structure.
- **Team Create** -- Forms a named team of agents with defined roles so
  subsequent handoffs and messages can route by role rather than by agent
  name.
- **Team Delete** -- Dissolves a team and returns its agents to the
  general roster.

### Skills and Extensions

These tools expose HyperRelay's extension layer to the model: bundled
skills, dynamically loaded MCP tools, cron triggers, and remote hooks.

- **Skill** -- Invokes a bundled or installed skill by name. The skill's
  instructional content is loaded into the turn so the model adopts the
  skill's workflow for the remainder of the task.
- **Built-in skills** -- Four ship with HyperRelay: **github**, **docker**,
  **postgres** and **memory**; type `/github`, `/docker`, `/postgres` or
  `/memory` to call one yourself (the database skill's command was
  `/postgresql` and is now `/postgres`). The github, docker and postgres
  skills ask you before any command that publishes, merges, deletes or pushes.
  The memory skill saves a fact or preference with `soul_write`, which asks
  you first in modes that ask before edits, and what you saved comes back to
  the AI in every later chat. In chat, strict chat, web chat and plan modes
  there is no save tool, so it tells you what to add under **Settings**,
  **Agent identity**.
- **MCP Tool** -- Invokes a tool exposed by a connected MCP server.
  The tool's schema is registered dynamically at session start so the
  model can call it with typed inputs.
- **Cron Schedule** -- Registers a cron-style trigger that will fire a
  named agent or task on a schedule. Used to schedule background work
  from inside a conversation.
- **Remote Trigger** -- Fires a registered trigger by name, invoking its
  target immediately rather than on the cron schedule.
- **Tool Search** -- Searches the available tool catalog by keyword.
  Used when the model needs to discover a capability it is not sure is
  registered in the current session.

### Structured Output and Session Metadata

- **Structured Output** -- Enabled only in non-interactive runs (for
  example when HyperRelay is driven by an external script rather than a
  chat UI). The tool forces the model to return output conforming to a
  predeclared JSON schema. In normal interactive use the tool is absent
  from the registry, preventing providers from seeing a schema they
  cannot satisfy.
- **Brief** -- Produces a structured brief summarizing progress on the
  current goal. Used by the model to checkpoint its own state before
  handing off or before a long operation.
- **Config** -- Reads or adjusts HyperRelay configuration values for the
  current session.
- **REPL** -- Runs a one-shot Python snippet in a sandboxed REPL and
  returns the result. Used for quick computation the model cannot do
  reliably in its head (complex arithmetic, data-shape inspection).
- **Sleep** -- Pauses the model's turn for a declared interval. Used
  rarely -- most commonly when waiting for an external async operation
  to complete before the next tool call.

## Tool Result Rendering

Every tool the model invokes through the Rebuild engine surfaces in the chat
pane as a structured result card. The card is the visual surface that
communicates which tool ran, what input it received, whether it is still
running or finished, and what output it produced. Cards render inline in the
chat history flow alongside the model's prose, replacing the older pattern
where tool output was visible only by reading the model's follow-up text.

The card appears the moment the model begins a tool call (a loading-state
card mounted at `tool_use`), then transitions in place to its resolved form
when the result frame arrives (`tool_result`). The card never moves position
in the chat flow during this transition -- it occupies a stable slot from
mount through resolution, so scroll position stays intact.

Result cards are produced for every Rebuild engine tool. Read tools, write
tools, search tools, shell commands, task management calls, and MCP tools
all render through the same surface, so the visual idiom you learn for one
tool transfers to all of them.

### Card States

A card carries one of three explicit states, communicated through both the
status chip in the header and the surrounding card frame:

- **Loading** -- the tool call has been dispatched and is awaiting a result.
  The status chip reads "Running..." with a spinning glyph, and the icon
  plate breathes with a slow pulse animation. The body is intentionally
  empty in this state -- the card is not pretending the call has finished
  with no output, only that the answer has not arrived yet. A shell command
  is the exception: it shows its output live as it runs (next item).

- **Shell commands say what they do.** A bash or PowerShell card's title is
  the AI's own one-line account of the command, with the time it has been
  running: "Running: Run the parser tests -- 2m 14s", then "Ran: Run the
  parser tests -- 2m 20s", "Failed: ..." or "Stopped: ..." (after you press
  Stop). A command the AI did not describe is titled by its first line. The
  real command is always on the card's CMD row: a long one shows its first 120
  characters and **show all**, which opens the whole command in place. On an
  approval card the AI's account appears as "The model says: ..." above the
  command, which is always shown whole -- the account is the AI's claim, so
  read the command before you say Yes. While an approval card waits on you,
  the command's timer waits too; it starts at 0s when you say Yes. A card for
  a command still running when you reload the page says "Running" with no
  time.

- **A running command shows its output as it goes.** Under the title the card
  says "last output 4 s ago"; after a minute with nothing new it says "no
  output for 1 min -- still running", so a long quiet build does not look
  frozen (a command that prints nothing says "no output yet" after about ten
  seconds). The card shows the newest 5 lines, one row each (a long line
  ends in "..."); click them, press Enter on them, or press **Show all
  output** to see up to the last 2,000 lines, whole, in a pane that follows
  the newest line unless you scroll up to read ("N earlier lines are not
  shown here" sits above them when there were more). On a phone the live
  view never takes more than 40% of the screen. Colour codes are removed, a
  progress bar redraws in place, and error output is in red with a bar
  beside it. If output comes too fast to show it all, the card says "some
  output was too fast to show live". The card's **Stop** is the same Stop as
  the one beside the message box: it stops the whole reply. When the command
  ends, the live view gives way to the usual result (a very long result is
  stored, and its card shows a short summary). If you stop the
  reply before a command's result arrives, its card keeps the last lines it
  showed, as plain text. Live output is not saved: a reloaded
  page, or another device, sees it only when the result arrives.

- **Complete** -- the tool returned successfully. The status chip flips to
  "Complete" with a green check, and the body renders the output. Short
  output appears inline as a monospaced block. Long output (more than five
  lines or 320 characters) collapses to a five-line preview with a "Show
  full output" affordance below it; click to expand the full payload, click
  again to collapse.

- **Failed** -- the tool returned with `is_error: true`. The status chip
  reads "Failed" with a warning glyph, the card frame picks up a rose-tinted
  border, and the body renders the full error inline (no collapse). When the
  failure has no diagnostic at all, the body shows a distinct error-empty
  notice ("Tool failed without an error message") with an error-tinted
  treatment, so you read it as a louder warning than the benign success-empty
  ("Tool returned no output") that resolved-but-blank successes display.

### Interaction

The expand affordance is the primary interactive element. Click the
"Show full output" summary row beneath any collapsed preview to reveal the
full content; the chevron rotates 90 degrees to indicate the open state and
the body smoothly grows to its bounded max-height (with a built-in scrollbar
for very large payloads). Click the same row again to collapse.

Cards do not need to be dismissed manually. They persist in the chat history
for the lifetime of the conversation. Starting a new chat, switching chats,
or refreshing the page replays the cards from the persisted history exactly
as they were rendered live.

If a tool result frame ever arrives without a prior loading card (an
out-of-order or replayed event), the renderer mints a fresh resolved card in
the chat flow rather than dropping the result, so the output is never
silently lost.

### Opening a File from a Card

Every file the chat names opens with one click (one tap on a phone), and the
Explorer selects it:

- **Read cards** -- the path opens the file at the lines the AI read, marked
  in blue until you click or move in the file. A whole-file read opens at the
  top with no mark.
- **Edit and Write cards** -- the path opens a before-and-after view of that
  change, with a note above it. **Open file** switches to the file itself with
  the changed lines marked. If the change was undone, or the file has moved
  on since, the note says so and the view shows the change on its own.
- **Search cards (grep, glob)** -- each match is a row you can click to open
  the file at that line. Five show; **Show all N results** lists the rest. A
  folder row opens in the Explorer (the Files sheet on a phone).
- **The AI's own text** -- a file with a line number, such as `app.js:48` or
  `app.js:48-60`, is a link to those lines.

When the file cannot be opened, a message says why: it is no longer there, it
is outside the open project, or the IDE could not be reached. If the file is
now shorter than the lines the AI read, it opens at its end with a note
saying how long it is now. A bare name such as `util.js` opens the matching
project file; when several match, a message says which one was opened.

### Accessibility and Reduced Motion

The card surface honors the operating system's `prefers-reduced-motion`
setting. When reduced-motion is active in your OS preferences, the slide-up
card-mount animation is disabled, the hover lift is suppressed, the
loading-state pulse is stopped, and the spinner is stilled. Crossfades on
opacity replace the motion-based transitions so state changes remain
visible without any movement.

Hover state is decorative only -- no card information is gated behind a
hover. The chip's color tone, the icon, and the status text on the chip
itself communicate state without requiring pointer interaction.

#### File-Diff Card Visual Geometry

**Sprint 12.7 C6 (2026-05-23) -- Action card aesthetic restyle.** File-edit/file-write tool results render in the chat thread as `.file-diff-card` action cards with a 4-column diff line grid (36px line numbers / 36px line numbers / 18px sign / 1fr text per DESIGN-SPEC §12). The pre-C6 grid used a 40/40/~20/1fr layout; C6 reduces gutter by 4px + sign column by 2px for tighter alignment with the broader IDE chrome. Reverted-state visual (`data-fdc-state="reverted"`) unchanged. Revert button tone system unchanged (`neutral` / `warn` / `rose` / `success` via `data-fdc-revert-state`; rose tone provides destructive treatment for future file_delete tool support).

### Reverting the Last File Edit

File-diff cards (the specialized result cards that appear when `file_edit`
or `file_write` tool results resolve successfully) carry a **Revert**
button in the card footer. This button lets you roll back the most recent
committed file operation without leaving the chat or opening a separate
file manager.

**How to invoke a revert:**

1. Find the file-diff card for the edit you want to undo. The card's header
   identifies the file path and operation type.
2. Click **Revert** in the card footer. The footer replaces itself with an
   inline confirmation surface naming the file and operation -- no modal
   opens; the decision stays anchored to the card.
3. Click **Yes, revert** to confirm. A spinner appears while the server
   processes the request.
4. On success, the diff card dims to roughly half opacity, the status area
   gains a "(Reverted)" marker, and the footer clears. The file's on-disk
   content is restored to what it held before that edit was applied.

Click **Cancel** at step 2 to close the confirmation surface and restore
the default Revert button without changing anything.

**When revert is blocked:**

If the file was changed outside the chat after the original edit landed --
you opened it in a text editor and saved, a build step regenerated it, or
another process wrote to it -- the content fingerprint the server recorded
at edit time no longer matches the file's current bytes. In that situation, the server refuses the revert to
avoid silently overwriting the outside change. The card footer becomes a
rose-accented warning panel explaining that the file was modified
externally. Click **Dismiss** to close the panel. The Revert button does
not reappear afterward; to create a new revert target, ask the agent to
perform a fresh edit and use the new card.

**Scope of the current capability:**

- The Revert button covers the single most recent committed file operation
  for that file within the active session.
- Each file-diff card's **Revert** button identifies its own change rather
  than blindly undoing the newest edit on that file: clicking **Revert** on
  an older card while a later change to the same file is still applied shows
  `"Undo the later change to this file first."` on the card without dimming
  either card, and older chats keep working by reverting the newest change.
- When the AI changes one file in several places in one reply, every change
  lands, and reverts walk them back newest first (a revert of an older change
  while a later one is still there says to undo the later change first);
  Windows files keep their line endings, and an editor switching a file's
  line endings does not block a revert.
- Reverting an older change out of order (without undoing newer changes to
  that file first) and browsing a file's complete in-session edit history are
  not yet available; those features are planned for a later phase.
- Only `file_edit` and `file_write` results produce diff cards with a
  Revert button. Other tool types (read operations, shell commands, search
  results, etc.) do not have revert affordances.

### What's Coming

Tool-result cards currently render once per result -- the full output is
fetched after the tool finishes and presented in a single card update.
Token-by-token streaming of tool output as it arrives (delta streaming) is
on the roadmap for a future Sprint, which will let very long tool results
begin rendering before the call returns. The card surface is designed to
absorb that change without breaking the existing collapse and expand
affordances.

## Reverting Conversation and Code

The Rebuild engine treats undo as a first-class operation along two
independent axes: chat history and file state. Real recovery patterns
mix these axes in different ways -- "ask a different follow-up but keep
the code", "the code went wrong but the chat is still useful context",
"discard everything past this point and try again" -- so the IDE
exposes a per-message action menu with three discrete variants plus
three shortcut affordances (edit-pencil on user messages, regenerate
on AI messages, and the latest-turn header button). The card-level
Revert covered under [Tool Result Rendering](#tool-result-rendering)
is the narrowest entry point, scoped to one file operation; the
surfaces below operate at message granularity and can compose chat
truncation with batched file rollbacks.

All revert entry points target completed turns. The action menu, the
edit-pencil, the regenerate trigger, and the latest-turn shortcut are
hidden while a turn is streaming and reappear once the stream ends or
you click Stop. The kebab dropdown appears on BOTH user and AI
messages (per the affordance symmetry mandate); anchoring rules for
the AI case are described under [Per-Message Action Menu](#per-message-action-menu)
below.

### Per-Message Action Menu

Every chat message in the panel -- user and AI alike -- exposes a
kebab trigger (three vertical dots) on hover. The kebab anchors a
small dropdown with three items in a fixed order:

- **Fork conversation.** Truncates chat history at this message and
  preserves every file change introduced in the discarded turns. The
  user picks this when they want to redirect the conversation but keep
  the code already produced.
- **Rewind code.** Rolls back every file mutation introduced after this
  message and leaves chat history intact. The user picks this when the
  code went wrong but the chat trail is still useful context for the
  next prompt.
- **Fork and rewind.** Combined: truncates chat AND rolls back files.
  This is the "discard everything past this point" choice.

Keyboard navigation inside the open menu: Up and Down to move between
items, Enter to activate, Esc to close. Backdrop click also closes.
Each item routes to the same backend revert pipeline the per-card
Revert button uses; the difference is which axis (or axes) the request
asks the server to apply.

**Anchoring from an AI message.** When the kebab is opened on an AI
response rather than a user message, the three variants resolve as
follows: Fork conversation truncates chat AFTER this AI response (the
AI message itself is preserved); Rewind code rolls back the file
mutations introduced by this AI response's tool calls; Fork and rewind
combines both. This matters for multi-agent handoff chains -- you can
rewind a single AI's mistake without discarding the entire downstream
chain of subsequent agents that fanned out from one user prompt.

### Revert This Change (files only)

When an AI response actually wrote to files, its kebab carries one more
item: **Revert this change**. This is the narrowest revert HyperRelay
offers -- it rolls back the file edits that one response made and
leaves the conversation completely untouched. Nothing is truncated, no
fork is created, and the message stays in the chat exactly where it is.

Choosing it opens a confirmation listing every file the response
changed, with the effect of the revert beside each one (`-3 / +1` reads
as "three lines this response added come back out, one line it removed
comes back in"). Confirming rolls the files back one at a time; each
file's own diff card updates in place to show what happened to it, and
a summary reports how many files were reverted. If a file cannot be
rolled back -- because it was edited outside HyperRelay since, or is no
longer on disk -- that file's card says so and the others still
proceed. The summary never rounds up.

Two things worth knowing before confirming:

- **A file the response created comes back EMPTY rather than being
  deleted.** The confirmation says so when it applies. The file remains
  on disk at zero bytes; remove it yourself if you want it gone.
- The item only appears when there is something left to revert. A
  response that only READ files does not show it, and neither does one
  whose edits you have already reverted. If a later response edited the
  same file, the earlier response's item disappears too -- rolling it
  back at that point would undo the NEWER edit instead.

Reach for this instead of **REVERT CHAT AND FILES** when the code went
wrong but the conversation is still worth keeping. The chat-and-files
item truncates history irrecoverably; this one does not touch it.

### Edit-Pencil Shortcut

A second hover-revealed icon sits on each user message: a small pencil
glyph next to the kebab. Clicking it converts the message body in
place into a textarea pre-filled with the original text, plus Submit
Edit and Cancel controls. Ctrl+Enter submits; Esc cancels. On submit,
HyperRelay performs Fork conversation against the host message AND
sends the edited content as a fresh user message from the fork point,
which immediately kicks off a new agent turn.

The edit-pencil is a single-affordance shortcut for the common "I
should have phrased that differently" case. It is semantically
equivalent to choosing Fork conversation from the action menu and then
manually retyping the message, but it collapses both steps into one
and keeps the original text on screen as an editable starting point.
File state behaves the same way it does for plain Fork conversation:
every file written after the edited message is preserved on disk.

### Regenerating an AI Response

Each AI message exposes a regenerate trigger on hover -- a small
circular pill icon adjacent to the kebab. Clicking it runs an atomic
Fork-and-Rewind anchored at the user message that produced this AI
response, then re-fires that user message as a fresh prompt from the
rewound state. The end-to-end effect: chat truncates back to the
prompting user message, the AI's response and every file mutation it
introduced roll back, and a new agent turn starts streaming using the
same prompt content.

A confirmation gate fires before the rollback executes. The prompt
text describes which messages will be removed, which files will be
rolled back, and that the original prompt will be re-sent. Cancel
aborts without side-effect.

The regenerate trigger dispatches through the Rebuild revert pipeline,
which is aware of the EditLog and rolls back the AI's tool actions
correctly.

During the rewind + re-send window, the trigger glyph swaps to an
in-progress pulse and an aria-live region announces "Regenerating
response" so screen-reader users learn the action was accepted. The
glyph reverts to its steady-state appearance when the new AI response
begins streaming.

### Latest-Turn Shortcut

The chat-panel header carries a small revert button (data-testid
`latest-turn-revert-button`) that appears whenever the most recent turn
has finished and is eligible to be undone. One click opens the
confirmation modal for Fork and rewind targeted at the latest user
message; confirming runs the combined revert atomically. The shortcut
exists so that "undo my last turn" -- by far the most frequent revert
intention -- collapses from "hover the right message, click the kebab,
choose Fork and rewind" into a single click. The button hides itself
when no revertable turn exists (for instance, while a new turn is
streaming, or when the chat has been truncated to its first user
message), so steady-state UI remains uncluttered.

### Confirmation Modal Pattern

Every revert path -- card-level, the three menu variants, the
edit-pencil submit, and the latest-turn shortcut -- gates on the same
confirmation modal before any state changes. The modal carries a
title, a one-line subtitle naming exactly which axis (or axes) will be
affected, and a payload list itemizing the discarded messages, the
rolled-back files, or both, depending on the variant. Layout details:

- The Fork conversation modal lists the count of messages to discard
  (broken out by user vs assistant) plus optional per-message previews
  truncated to about 80 characters.
- The Rewind code modal lists every affected file with the action
  (edit reversal, file deletion, or file restoration) and the line
  delta. The file list is exhaustive -- the user must see every file
  that will change -- and scrolls when the row count exceeds the
  modal's vertical budget.
- The Fork and rewind modal composes both lists.
- An informational footer surfaces non-revertable bash or PowerShell
  side effects from the affected range, and a second footer notes any
  files in the range that were already reverted earlier (for example,
  via the file-diff card's Revert button) so the modal payload stays
  consistent with what the chat shows.

The primary action button label varies per variant -- Fork, Rewind,
Fork and Rewind -- and is wired to Enter. Cancel is wired to Esc and
to a backdrop click. The modal opens with a skeleton state while the
server computes the preview, then populates the payload list when the
preview returns. If preview computation fails, the modal swaps to an
error state with Retry and Cancel; no Confirm option appears until a
successful preview lands.

**Sprint 12.7 M1 (2026-05-23) -- Universal Modal Shell.** A new
reusable modal shell (`window.modalShell` from `js/components/modal-shell.js`)
is available for any future modal in HyperRelay. The shell handles
focus-trap, Esc-to-close, scrim-click-to-close, glass-morphism backdrop,
entry/exit motion (with `prefers-reduced-motion` override), and
background `inert` + `aria-hidden` toggling. Consumers call
`window.modalShell.open({ title, body, footer, ... })` with HTMLElement-only
content fields (no string-or-HTMLElement unions; XSS-safe by construction)
and `window.modalShell.setBusy(true)` to lock down user-initiated dismissal
during async work. M1 ships zero consumers; the Revert Flow Rewrite
(Sprint 12.7 Round 3 C7) is the first consumer, and the confirmation
modal described above will migrate to the modal shell at that time.
Existing modals (settings, file-picker, checkpoint) are NOT migrated by M1.

**Sprint 12.7 C7 (2026-05-25) -- Revert Modal Consumer.** The revert
confirmation flows (Fork, OG Revert, Fork+Rewind, Regenerate, per-card
revert) now use the M1 Universal Modal Shell via
`revert-modal-consumer.js`. The consumer opens M1 with action-specific
content, manages a 4-state machine (preload/ready/executing/error), and
handles the B3 visual busy-state (dimmed body + spinner footer during
execution). Per-card revert uses a simplified ready-to-close path. The
standalone 908-LOC `revert-preview-modal.js` is deleted.

**Track-3 S6c (2026-06-22) -- "Keep" rows for drift-protected files.**
The revert engine already protects a file you edited yourself after the
AI last touched it (and binary files it cannot text-revert): it leaves
them untouched rather than clobbering your work. The confirmation
preview now tells you this up front. Instead of listing such a file as
"will revert", the modal shows it as a **Keep** row:

- A file you edited out-of-band reads **"Keep -- you edited this
  since"** (your newer edit is preserved).
- A binary file reads **"Keep -- binary file (can't text-revert)"** -- a
  type limitation, not an error.

Keep rows use a calm, non-destructive treatment (distinct from both a
normal revert row and a red "cannot revert" failure row) so it is clear
the file is being safeguarded, not failing. When at least one file is
kept, the modal's summary line mirrors this as **"Will revert N, keep
M"**, and after you confirm, the result reads the reason-neutral
**"Reverted N, kept M -- left unchanged."** The Keep behavior is
advisory preview honesty only; the engine's own data-safety gate at
execute time is what actually protects your files, and there is no
"force revert anyway" override that would discard your out-of-band edit.

### Post-Confirm Behavior

On confirmation, the primary button enters a loading state with a
variant-specific label (Forking, Rewinding, or Forking and rewinding),
the server executes the requested axes atomically, and the modal
closes. The chat panel re-renders if chat was truncated, the affected
file-diff cards take on the muted reverted styling, and the IDE
appends a marker row recording exactly what was undone -- the agent's
next response sees the corrected context without the user having to
re-explain.

Focus handling differs by variant. After Fork conversation and Fork
and rewind, focus moves to the prompt input automatically, on the
assumption that the user wants to redirect the conversation
immediately. After Rewind code, focus stays where the user left it --
chat history is unchanged so there is nothing to redirect into. The
edit-pencil submit path is the one exception: that flow auto-sends
the edited content, so the prompt-input focus is unnecessary and the
edit-pencil's own teardown handles cursor placement.

If the request fails mid-execution, the modal stays open with an
error banner and the server rolls back any partial state -- chat
truncation only commits after file revert succeeds, so the user can
never end up with a truncated chat pointing at un-rolled-back files.
The user can retry or cancel.

### Above-Anchor Revert Preservation

A regenerate or fork-and-rewind targets ONE specific point in the
chat. Everything chronologically above that anchor is left untouched
by design. In practical terms:

- File-diff cards rendered inside earlier messages keep their working
  Revert buttons. The cards reference EditLog records whose
  timestamps predate the anchor; those records stay in the EditLog
  and remain individually revertable.
- Per-card UI state set earlier (for example, a card already marked
  Reverted by an earlier action) survives the regenerate. The chat
  pane above the anchor is not re-rendered or invalidated.
- Opening the kebab on any earlier message after a regenerate
  produces a coherent preview against the current chat state.

The intent: long, multi-turn sessions can layer revert operations
without each new revert silently undoing the trustworthiness of the
revert chain already on screen.

### Accessibility Announcements

Several revert flows emit screen-reader announcements through a
shared aria-live region so users navigating by assistive technology
learn what happened. The current set:

- **Edit-pencil submit success.** When an inline edit submits and the
  fork + auto-resend completes, the live region announces the
  successful fork and the new prompt being sent.
- **Edit-pencil submit failure.** If the fork or resend fails, the
  live region announces the failure so the user is not left guessing
  whether the original prompt actually re-fired.
- **Regenerate start.** The pulse glyph on the regenerate trigger is
  paired with a present-progressive announcement ("Regenerating
  response") so the action's acceptance is audible even when the
  visual glyph swap is missed.

The live region itself is a single shared component mounted once per
session. No duplicate announcements fire when multiple actions
complete in close succession; the region is single-occupancy and
each new message replaces the previous one.

## Copying Messages

Every chat message -- user and AI alike -- exposes a copy trigger on
hover. The trigger is a small circular pill icon in the same hover
region as the kebab and (where applicable) the edit-pencil or
regenerate trigger. Clicking it writes the message body to the system
clipboard as plain text.

The visual feedback contract on a successful copy:

- The trigger glyph swaps to a checkmark for approximately one second,
  then reverts to the steady-state copy glyph.
- An aria-live announcement ("Message copied") fires for
  screen-reader users.

Failure feedback: if the browser denies clipboard access (rare; some
embedded contexts restrict the Clipboard API), the trigger surfaces
a transient error indicator and the live region announces the
failure. Nothing is silently dropped.

Copy targets the message body as the user sees it. Markdown is
preserved as-source; rendered HTML is not included. Code blocks copy
with their language fences intact, so pasting into another editor
preserves block boundaries.

The copy trigger is hover-revealed, like the other per-message
pills. Steady-state UI stays uncluttered; the pill family fades in
when the host message is hovered or receives keyboard focus.

## Working with Your Files in the Explorer

The Explorer list on the left works like the one in VS Code.

- **Right-click** a file, a folder, or the empty space below the list. The
  menu shows only what makes sense there, with the keyboard shortcut beside
  each item: a file offers Open, Add to Chat, Reveal in File Explorer, Cut,
  Copy, Copy Path, Copy Relative Path, Rename and Delete; a folder offers
  New File, New Folder, Paste and the rest; the empty space offers New File,
  New Folder, Paste, Refresh and Collapse All.
- **New File / New Folder and Rename** happen right in the list: type the
  name and press Enter, or press Esc to cancel. If the name is already
  taken, or has a character Windows does not allow, it says so under the
  box and nothing is written over.
- **Choosing several items:** Ctrl-click adds or removes one; Shift-click
  chooses everything between the last one you clicked and this one; Ctrl+A
  chooses everything showing. Cut, Copy, Delete, Copy Path and Add to Chat
  then act on all of them, and a right-click inside the chosen ones keeps
  them all. Esc goes back to just one.
- **Keys** work once you have clicked a file or folder in the list (never
  while you are typing in the chat or the editor): the Up and Down arrows
  move (hold Shift to choose as you go), Home and End jump to the top and
  bottom, Right opens a folder, Left closes it or goes up to its folder,
  Enter opens, F2 renames, Delete deletes, Ctrl+C / Ctrl+X / Ctrl+V copy,
  cut and paste, Shift+Alt+C copies the full path. Start typing a name to
  jump to it; press the same letter again to go to the next one.
- **Copy then Paste** makes a copy named like "notes copy.txt". **Cut then
  Paste** moves it; if the folder already has something with that name,
  that one is not moved (it stays cut, so you can paste it somewhere else)
  and one message says what moved and what did not.
- **Add to Chat** puts the file into your message as a blue @ tag, the same
  as dragging it onto the chat box.
- **Delete** asks first. Normally the item goes to the Recycle Bin, and you
  can get it back from there. If your computer does not keep deleted files
  on that drive (the Recycle Bin can be turned off per drive), the question
  says so and asks whether to delete it for good instead -- nothing is ever
  deleted for good without that yes. **Shift+Delete** deletes for good
  straight away, after a question that says it cannot be undone (for a
  folder, it tells you how many files are inside). A question like that
  starts on **Cancel**, so pressing Enter by habit never deletes anything;
  Esc cancels too. Deleting several items asks once, with how many and
  their names.
- **Only inside the open project.** Opening, saving, creating, renaming,
  copying or deleting something outside the open project is refused with an
  *Access denied* message, on the PC and the phone alike. That includes a
  folder beside the project whose name only starts the same (a `proj-old`
  next to `proj`), and a link or junction inside the project that leads
  outside it. The project folder itself cannot be renamed or deleted from
  here. (To hand the AI a file from elsewhere, paste its full path into the
  chat box -- see the next section.)

## Dropping Files and Pictures into the Chat

You can drag a picture or a file straight into the chat box instead of
pasting it or typing an @.

- While you drag a file over the chat box, its outline glows blue. Nothing
  else on the page reacts, so you know exactly where the drop will go.
- A thin blue line shows where the item will land. It always sits in a
  gap between words -- the start, the end, or a space -- never inside a
  word. Spaces are added on either side for you, so nothing runs together.
- A picture shows up as a picture, just like pasting one (same 5 MB limit).
- Any other file shows up as a blue @ tag with the file's name. When you
  send, the AI gets that file. If the project already has that exact file,
  the tag points at it and nothing is copied. Otherwise a file from your
  computer is copied into the project (in `.pinpals/chat-attachments/`);
  hover the tag and it says so. A file dragged from the Explorer list
  points at the file itself.
- To link a file where it lives instead of copying it -- any size -- paste
  or type its full path (for example `D:\notes\plan.md`). Once the server
  finds the file, the path turns into the same blue tag; a path with no
  file behind it stays plain text. It works the same from the phone.
- Several files dropped at once land in order, one space apart.
- Changed your mind? Press Ctrl+Z and the whole drop comes back out.

On a phone there is no dragging; use the paperclip button instead.

A file over 10 MB is not copied; the message tells you to paste its path
instead, which links it without a copy. Copies clean themselves up:
deleting a chat deletes the copies it made, and a copy no chat uses is
removed after 30 days. If a dropped file
cannot be saved (for example, no project is open), its tag is taken back
out and a short message says why, so a broken mention is never sent.

## What the AI Gets When You @ a File

When you mention a file with @ (typed, dropped, or a pasted path) and send,
the AI gets the file's text with your message, whichever AI you use. A
folder gives it a list of what is inside, two levels deep. You can mention
several files in one message, and a path with spaces works in quotes
(`@"D:\my notes\plan.md"`).

- A very long file is cut to fit what the AI can read at once. The AI is
  told where it was cut and can open the rest itself. Bigger AIs get more.
- Some files are never sent, because they may hold passwords or keys: `.env`
  files, key files (`.pem`, `.key`, `.pfx`, `.p12`, `id_rsa`), anything in a
  `.git` folder, and HyperRelay's own settings and phone key.
- To keep other files out, list them in a `.hyperrelayignore` file in the
  project folder. It works like `.gitignore`.
- Pictures, programs and other files that are not text are not sent as
  text (drop a picture into the chat box to show it).
- Whenever a file is not sent, or only part of it is, a small card in the
  lower right corner tells you which file and why, and the AI is told the
  same thing.

## Listening to a Reply (Read Aloud)

Every assistant reply has a **Play** button in its action row (hover
on desktop, always visible on phone). It reads the reply with the
device's own voice through the browser's speech engine: no server
call, no tokens, no provider. Once the voice starts, Play becomes
**Pause** + **Stop**; Pause keeps the place and Play resumes from it.

- **The PC voice (optional, free, local).** A natural voice (Kokoro)
  can run on the user's own PC and read replies on the PC and on the
  phone -- the phone gets the audio through the IDE, so one setup
  serves both. Point the user to **Settings > Speech > PC voice setup**:
  four steps, each checked live -- install the voice engine, download
  the voice, play a test sentence on this PC, and (while phone mode is
  on) play it on the phone. Every download button states its size, and
  pressing it shows the size and licences before **Install** /
  **Download** starts anything; a progress bar with **Stop** shows while
  it runs. Until the guide is green on the device in use, that device's
  own voice reads and the row says so in one line; after that the PC
  voice reads by default. **Read aloud with: PC voice / Browser voice**
  (just above the guide) overrides the default either way. The voice
  list groups "PC voices" and "This device's voices". If the PC voice
  fails on part of a reply, the rest of that reply is read in the device
  voice and the row says why; the next Play tries the PC voice again.
  Long replies (Japanese and Chinese too) are read in short pieces. A
  failed install removes what it made. The first
  sentence after the engine starts takes a few seconds; it stops after
  15 minutes unused and when the IDE closes. **Remove the PC voice**
  deletes it; speech settings stay. It runs on 64-bit Windows only;
  other PCs see the reason in place of the install button.

- A long reply is spoken in parts. A part that fails is retried twice,
  then skipped, and the row says so in plain words ("Skipped part 2 of
  6 -- it would not play. Still reading."). A clean read shows no
  message.
- A read keeps going part after part for as long as the speech engine
  is really speaking. If the engine goes quiet in the middle of a part
  and never finishes it, the player notices within about a second,
  stops, and the speech log records that the player and the speech
  engine disagreed; press Play to start again.
- The first read after the page loads may take up to a second to
  start: it waits for the device's list of voices so that even the
  first words are in the voice chosen in Settings. If the list never
  arrives, it reads in the device's default voice for the page
  language instead.
- **When the voice stops early:** the message row shows only Play,
  Pause and Stop. The speech log lives in **Settings > Speech > Copy
  speech log** (the last row of the Speech section, on the computer and
  on the phone). It puts a plain-text, step-by-step record on the
  clipboard: a one-line summary of the last read (`Read 2 of 6 parts;
  stopped at part 2 after 4.2s: error "interrupted"`), then each part
  sent to the engine with its voice, speed, pitch and language; each
  engine event (start, end, pause, resume, word boundaries, errors with
  the engine's own error name); each retry/skip/give-up decision; the
  user's Play/Pause/Stop; and page hide/sleep events. Where the page
  cannot copy, the record opens in a pre-selected text box under the
  button instead (press it again -- it says "Hide speech log" -- to
  close the box).
- Tell a user whose read keeps stopping to open Settings > Speech right
  after it stops, press Copy speech log, and paste the result into the
  chat; that record is what the next fix is built from. It stays on the
  device, holds the last 400 steps, and survives a reload.

## Customization Tiers

The Rebuild engine layers customization across four distinct tiers and
applies them in a fixed precedence order. Lower-priority tiers establish
defaults; higher-priority tiers override them. The order, from least to
most specific, is: managed, user, project, local. Every customization
surface (rules, identity, SOUL, memories) resolves through this stack, so
you can author a broad default at one tier and then override it at a more
specific tier without losing the parts you still want to keep.

On the Rebuild engine each tier lives in its own directory tree. The
customization loader walks them in precedence order at session start,
merges their bodies, and caches the result for the session's lifetime.
Edits take effect on the next session load -- you do not need to edit
configuration files to rewire tier behavior; you edit the markdown files
directly and reload.

### Managed Tier

The managed tier is the broadest customization layer. It holds
system-wide defaults an administrator may install to shape behavior
across every workspace on the machine. On POSIX systems the managed
tier lives under `/etc/pinpals/`; on Windows the managed tier directory
is absent and the tier contributes nothing. Managed tier content
applies first and can be overridden by any tier above it.

Typical managed-tier content: organization-wide coding conventions, a
shared safety rulebook, a default identity the machine should project
when no more specific identity is configured. Individual users working
on their own machines rarely populate this tier -- it exists primarily
for shared or administered environments.

### User Tier

The user tier holds preferences and rules that apply to everything you
do across every project on your account. It lives under
`<home>/.pinpals/` and contains a surface directory for each
customization type: `customizations/rules.md`, `customizations/identity.md`,
`customizations/SOUL.md`, `memory/memories.md`, plus a
`customizations/roles/` directory for reusable personality roles and a
`memory/learning/` tree where the learning store accumulates corrections,
patterns, and discoveries over time.

The user tier is where you write preferences that should follow you
regardless of which project is open: "prefer dataclasses over
NamedTuples", "always use absolute imports in Python", "when drafting
commit messages, keep the title under 72 characters". Project-specific
content does not belong here.

### Project Tier

The project tier holds customization scoped to one workspace. It lives
under `<workspace>/.pinpals/` -- the directory HyperRelay creates
automatically the first time you open a folder. It mirrors the user
tier's surface layout (`customizations/rules.md`,
`customizations/identity.md`, `customizations/SOUL.md`,
`memory/memories.md`) but everything here applies only while the current
workspace is active.

The project tier is where project-specific guidance lives: architecture
notes, file-structure conventions, domain vocabulary, "never touch the
legacy module at `src/old/`" rules. The project tier also anchors the
HEARTBEAT.md file at the workspace root (one level above `.pinpals/`),
which drives Heartbeat mode's background task list when that mode is
active.

**Project instruction file (`pinpals.md`):**

In addition to the `.pinpals/` directory, HyperRelay reads a plain
`pinpals.md` file at the workspace root on every chat session. This file
is the primary project instruction file -- a direct, human-editable
place to record context that should persist across all conversations in
this codebase: naming conventions, frozen-directory warnings, domain
vocabulary, project scope, anything you find yourself explaining to the
assistant repeatedly.

On first open of a fresh project (no `pinpals.md` and no `CLAUDE.md`
present), the engine auto-creates `pinpals.md` with a starter template.
The template identifies the file's purpose and suggests content
categories. You can fill it in, leave it empty, or delete it -- the
assistant works fine without it.

**Coming from Claude Code or any tool that uses `CLAUDE.md`:**
Your existing `CLAUDE.md` continues to work without any migration.
HyperRelay reads `CLAUDE.md` automatically as a fallback whenever
`pinpals.md` is absent from the same directory. When both files are
present, `pinpals.md` takes priority, but `CLAUDE.md` is never ignored
in projects that use it exclusively. Migrate to `pinpals.md` at your
own pace, or leave `CLAUDE.md` in place indefinitely.

### Local Tier

The local tier is the most specific and overrides every tier below it.
It lives under `<workspace>/.pinpals/local/` and is typically gitignored
so changes here stay on your machine rather than traveling with the
project. Use it for one-off rules that apply only to your personal
workflow in this project -- keyboard-shortcut hints, temporary exclusions,
experiment-specific directives you do not want to check in.

Because local content is resolved last in the precedence chain, a local
rule always wins over a conflicting rule at the managed, user, or project
tier. This is the layer to reach for when a project-level rule is wrong
for your local environment and you want to override it without editing
the shared project file.

### How the Tiers Compose

At session start the loader reads every tier's markdown files, parses
their YAML frontmatter, and composes the merged bodies in
managed -> user -> project -> local order. When two tiers both have a
rules.md, the merged output concatenates their bodies with a horizontal
separator, preserving both -- the precedence rules mean the later tier's
directives are treated as the more specific guidance when the model
encounters a conflict.

Four surfaces compose independently:

- **Rules** (`rules.md`) -- explicit behavioral directives the model
  should follow, distinct from identity.
- **Identity** (`identity.md`) -- the agent's self-description, its
  role framing, what persona it projects.
- **SOUL** (`SOUL.md`) -- the behavioral core: guardrails, preferences,
  long-standing orientation.
- **Memories** (`memories.md`) -- approved durable memories from prior
  sessions.

Each surface is loaded, merged, and injected into the prompt in its own
section so that the model receives all four as structurally distinct
inputs rather than a single undifferentiated blob.

### Session-Scoped Overrides

The four tiers above are all disk-backed. Beyond them, the Rebuild
engine honors per-session adjustments you apply through the IDE:
selecting a different personality role on an agent's card for this
session, toggling thinking on or off, or temporarily reducing the tool set.
(Web search is always-on for capable providers; it is no longer a session override.) These session overrides do not
write to any tier file; they live on the agent record in memory and
reset at their normal boundaries (role toggles stick per-agent;
session-only toggles reset when you restart the server).

**Sprint 12.7 K7 (2026-05-24) -- Chat thread empty state.** When a conversation has no messages yet, the chat thread displays a centered empty-state UX: an 80px SVG line-art illustration (zinc-700 stroke) + "No messages yet." title + "The conversation will appear here." anchor + a `<kbd>?</kbd> shortcuts` hint footer. The empty state hides automatically (via CSS `:has(.chat-turn)`) the moment the first message appears — no user action needed. Visibility is purely CSS-driven; zero JS involvement.

## Distributing Workflow Presets

HyperRelay ships its own universal workflow framework -- the rulebook
(`pinpals.md`) and the bundled skill roster (`BUNDLED-SKILLS/`) -- and can drop
that framework straight into any project you are working on, with no external
repo and no install step. The surface is the **Starter kits** group in Settings
(**Settings -> Advanced -> Starter kits**).

The group offers two rows:

- **Apply (Workflow preset).** Pick a preset from the dropdown (it lists each
  available preset as `pinpals.md - <Nickname>`, e.g. `pinpals.md - Default`)
  and click **Apply**. What happened is said under the row. This copies the universal rulebook into your currently-open
  project's root as `pinpals.md`. The Rebuild engine prefers `pinpals.md` over a
  project's `CLAUDE.md`, so the applied rulebook becomes the project's effective
  instruction file.
- **Bundled skills.** Click **Copy skills** to copy the entire skill
  roster into your open project's root as a `BUNDLED-SKILLS/` folder.

**The overwrite contract.** Both actions are destructive writes, so each is
gated behind a confirmation dialog:

- Apply warns that it will **OVERWRITE** any existing `pinpals.md` in the open
  project's root.
- Copy skills warns that it **REPLACES** the project's existing
  `BUNDLED-SKILLS/` folder wholesale -- it is replaced, not merged, so a skill
  that exists only in the old copy will be gone after the copy. Cancel the
  dialog and nothing is written.

The files copied are always the **live** files from this HyperRelay
installation, never a stale snapshot -- so a project you apply the preset to
stays in step with framework edits when you re-apply.

**Safety refusals.** The server refuses two unsafe destinations regardless of
the UI: if no project is open it reports "No active project open" (open the
target project first), and it refuses to apply the preset onto HyperRelay's own
repo root (which would clobber the framework source). On success you get a
confirmation toast naming the destination path; on a refusal or error you get
a toast carrying the server's message.

**When to use this.** Reach for the Presets tab when you start work in a new
project and want HyperRelay's rulebook + skills in place, or when you want an
existing project to pick up the latest framework. Open the target project
first, then **Settings -> Presets -> Apply**.

## Streaming Behavior

The Rebuild engine streams every model response as server-sent events. What
you observe in the chat pane during a live turn is a sequence of typed
events arriving from the provider, rendered into the message surface as
they arrive. The pipeline was designed for SSE from the outset, so token
output, partial tool drafts, and the various stream-end sentinels all
arrive in the correct order regardless of which provider is active.

### Token Streaming

Visible-text tokens arrive as incremental `TextDelta` events and append to
the response message in real time. There is no buffering between the
provider and the chat pane -- each token renders as soon as the engine
receives it. Long responses remain interactive during streaming: you can
scroll, read what has arrived, and press Escape to stop generation mid-turn
if the response is heading in the wrong direction.

While you are at the bottom of the chat, it follows new text down, whatever
it comes from: this window, another device on the same chat (a phone, say),
a relay or tool step, or a refresh. Scroll up to read and it stays where you
are, with a **New messages** button at the bottom of the chat; click it to
jump down. Sending a message always takes you to the bottom.

When the model decides to invoke a tool, token streaming pauses for that
tool call and resumes afterward if the model continues with more text.
Visual transitions between text segments and tool-call segments are
marked inline -- you see the tool block appear, execute, and then the
next text segment begins immediately after the tool result.

### Thinking Bubbles

Providers that expose a native reasoning channel stream their thinking
output alongside the visible response. The Rebuild engine surfaces these
tokens as distinct `ThinkingDelta` events and renders them in a collapsible
thinking bubble above the response text. The bubble updates token by token
as the model reasons, and you can expand it to watch the full reasoning
trace or collapse it to focus on the visible output.

Native thinking support varies by provider:

- **Anthropic Claude** -- Native thinking via the API's `thinking`
  parameter. Supported on Claude 3.7 and later reasoning models.
- **Google Gemini** -- Native thinking via the `thought` flag on content
  parts. Supported on Gemini 2.5 and later.
- **OpenAI GPT-5 and o-series** -- Native reasoning via the
  `reasoning_content` delta channel.
- **xAI Grok reasoning models** -- Native reasoning via the same
  `reasoning_content` channel.
- **DeepSeek R1 and Reasoner** -- Native reasoning via
  `reasoning_content`.

Models without a native reasoning channel (GPT-4 base, Grok non-reasoning
variants, DeepSeek V3 chat) produce no thinking bubble. The Rebuild engine
does not synthesize one by asking the model to write tag-wrapped reasoning
into its visible output -- an honest capability gap is preferred over a
simulated feature that would mislead the user about what the model is
doing.

**Progress notes between tool calls.** When a model works through several
tool calls, it may write a sentence or two before each one saying what it
just found and what it will do next. Claude Opus 5.5 returns these notes on
its thinking channel, but they are written for you, not reasoning -- so the
chat shows them as ordinary text, each in its own paragraph just above the
tool card it introduces, and never inside a thinking bubble. They stay in
place when you reload the chat, and they are never sent back to the model as
part of the conversation. The model may skip a note, and it tends to write
fewer at higher reasoning effort. Opus 5.5's private reasoning stays hidden,
so it shows no empty thinking bubbles.

The per-agent Thinking toggle in Settings -> Models -> Edit enables or
disables thinking on the provider's API side. When thinking is disabled,
no `ThinkingDelta` events are emitted regardless of the model's
capability, and the bubble does not appear.

### Tool-Draft Indicators

When the model begins drafting a tool call, the chat pane shows a
pending tool block with the tool name and the partial input as it
streams in. The block's state progresses through drafting, pending
approval (when the permission engine classifies the call as `ASK_USER`),
executing, and completed. You can watch the input fields fill in live
for tools that receive structured arguments.

Multiple tool calls within a single turn render as separate blocks in
arrival order. When the model dispatches several tools sequentially, you
see each block transition through the state progression independently.

### Stream-End Behavior

Every turn concludes with a fixed sequence of sentinel events:

1. A `turn_complete` event carrying the turn summary (stop reason,
   total input and output token counts, tool call count). This is the
   per-iteration completion signal -- one turn within a possibly
   longer multi-turn tool-use session.
2. A `turn_saved` event confirming that the assistant message has been
   persisted to disk, carrying the turn's message identifier. This
   guarantees that the frontend's next chat-history read observes
   durable data rather than racing against an in-flight write.
3. A `stream_end` sentinel closing the session-level event stream.

The frontend uses this sequence to transition the UI from streaming
state back to idle. Conflating `turn_complete` with `stream_end` would
cause intermediate tool iterations to terminate the stream prematurely;
the distinction lets the engine emit additional turns within the same
session stream when tool use produces follow-up responses.

If the turn encounters an error, the engine emits a `turn_error` event
carrying a machine-readable error code, a human-readable message, and a
`retriable` flag hinting whether retrying the turn is likely to succeed.
The error surfaces in chat as a red error block, and the stream
terminates cleanly rather than hanging the UI.

### Sending While It Answers

The text box and the send button are never locked by an answer in
progress, on any device showing the chat. **Stop** appears next to Send
until the answer has ended, and the "streaming from <device>" label above
the box says which device asked the question.

A message sent while the answer is still arriving does not start a second
answer. It appears at once as the person's message, on every device showing
the chat, with a small note under it and a **Cancel** button. The note says
when the AI will read it, and depends on what the answering model can do:

- **The AI will read this at its next step, or right after this reply** --
  the model uses tools, so it can read the message between two steps and
  work it into the same answer. The note goes away and the message stays in
  the chat (the saved copy sits after the whole answer, even though the AI
  read it partway through).
- **The AI will read this right after this reply** -- the model cannot read
  it partway through (it does not use tools, tools are switched off for this
  answer, or HyperRelay does not know the model yet), or the answer is a
  **Regenerate**, an **Edit** or a **Resume** on this device. The message
  waits.

Either way, if the answer ends before the AI reads it (no further step, or
the person pressed **Stop**), a new answer to that message starts at once,
with no second press -- on the same AI, even when no device is showing the
chat any more (the phone went to sleep and the computer shows another
chat: HyperRelay itself starts it a few seconds after the answer ends). An
answer HyperRelay starts this way uses the same settings as the one before
it, auto-approve included: with auto-approve on it can run tools with
nobody watching; with it off it stops at the first thing that needs your
approval and waits for you in the chat. If you switched to another project
before the answer ended, HyperRelay does not start it: the message waits in
its own chat, with Cancel, until you go back. Several messages sent in a row go together, in the
order they were sent. For a moment after sending, the note says
**Sending...**.

**Cancel** takes a waiting message back before the AI reads it. It
disappears from every device, and its words go back into the text box of
the device where Cancel was pressed -- above anything already typed there,
with a blank line between. If the AI read it first, Cancel changes nothing
and the message shows as read. Without a connection the message says "Not
cancelled yet. Trying again..." until the cancel gets through. If another
chat is open by then, the words are kept for their own chat and go back
into the box when that chat is opened again (a reload keeps them too). The button
works with the keyboard (Tab to it, then Enter) and with screen readers.

If a phone that was about to send the waiting message goes quiet (closed
or asleep), another device showing the chat sends it after about half a
minute, and the AI reads it exactly once.

A message with a picture is not sent mid-answer; it stays in the box with
the note "A picture can be added when this answer ends. Your message is
still in the box." If the message cannot be sent at all after a few tries,
the words go back into the box with the note "Could not send it. Your
message is back in the box." Words that come back never replace what is
being typed: they go above it, and a file mention (@file) comes back as a
file chip. A message waiting on a Regenerate, Edit or Resume lives only on
that page: if the page is reloaded or closed before the answer ends, it is
not sent, and its words are back in the box the next time the chat opens
there, with the note "A message that was waiting on this page is back in
the box."

### Agent Turn Budget

Each session stream runs a bounded number of turns before the engine
closes the stream and emits the final `stream_end` sentinel. The default
budget is **10 turns**. A single user message can exhaust multiple turns
when the model invokes tools, receives results, and continues reasoning --
each model-response/tool-execution cycle counts as one iteration against
the budget.

When the budget is reached, the session terminates cleanly regardless of
whether the model would have continued. The stream concludes with a
`turn_complete` carrying the stop reason `max_turns`, followed by
`stream_end`. No content is lost -- every turn's output was already
streamed and persisted.

The turn count per request is controlled by the `max_turns` field in the
stream request body. Callers that omit this field receive the default
budget of 10. To reduce concurrency cost on a short, single-answer task,
supply `max_turns: 1`. To allow a longer tool-loop for an agentic workflow,
supply a higher value. The engine and the `AgentLoopConfig` dataclass
share the same default of 10, so the behavior is consistent whether the
field is omitted or explicitly set to 10.

## Cognitive Parameters

Every agent in your roster carries a per-agent reasoning configuration that
controls how much effort the model spends on internal reasoning before it
begins answering. The configuration lives on the agent's edit form and
persists with the agent across sessions; you can adjust it any time and the
next message uses the new settings without a restart.

To open the controls: Settings -> Model & providers, then click the model's
row. The panel is titled **Defaults for <model>** with one line: new chats with
this model start with these. The chat box keeps the live controls; changing
Effort there changes this same setting. Save with **Save changes**.

### Effort

A row of five buttons: **Low**, **Medium**, **High**, **Extra high**, **Max**.
**Extra high** appears only on models whose provider lists it (Claude Opus 5.5
and Opus 5). The model's own default is marked ("Default for Claude Opus 5.5:
Medium"), a line under the buttons says what the chosen level does, and
**Reset** goes back to following the model's default. No price difference is
shown, because no provider publishes one.

Every model offers its own levels, in its provider's words: GPT and Grok their
effort levels, Gemini its thinking levels (**Minimal** where it has one), Claude
as above. A new chat with that agent thinks at the level you saved, or at the
marked default. A model with no level says so in one line instead: "This model
has no thinking setting.", that it thinks by a token budget, or that its provider
refused a thinking level for it.

### Longest reply

**Automatic** (the default), **Max** (the model's own limit, said in tokens and
words), or **Custom** (a number from 256 to the model's limit, said in words, for
example "Up to 4,000 tokens, about 3,000 words."; fewer than 256 is too short for
a useful answer). A Custom number is sent as the reply limit on every new message
with that model. **Reset** goes back to Automatic, and stays there once you save.

### More options

The rarer settings sit under **More options**. **Temperature** and **Top-p** are
sent with every message to a model that takes them: type a number, or leave the
box empty (**Reset** empties it) and the model's own default is used and nothing
is sent. A model that takes only one of the two gets your Temperature. When a
model cannot use a value -- while it thinks, or because the provider refused it --
HyperRelay sends the message without it and the chat says so once. A model that
takes neither does not show these two rows. The rest -- Context window, Streaming,
Tool use, Request timeout, Stop sequences, Seed -- say
**Coming soon**: HyperRelay does not use them yet, so they show their saved value
and cannot be changed (an on/off setting is drawn grey, with its saved state
written beside it as "On" or "Off"). Your own instructions for a model now live
under **Persona** (see below), as its Base instructions.

### Per-Provider Mapping

The same effort tier translates to different API parameters depending on the
agent's provider. This translation is automatic; you select a tier once and
the engine handles the per-provider plumbing. In Settings the Effort control
offers each model's own levels for every provider below, and the list describes
what the engine does with an effort level it receives:

- **Anthropic Claude** -- effort drives the `thinking` block's enabled
  state on Claude 3.7+ models and its `budget_tokens` field. On the newer Claude models that always
  think (Opus 5.5, Opus 5, Sonnet 5, Fable 5, Opus 4.8, Opus 4.7) there is no
  budget: the tier you pick is sent as the model's effort setting on every
  message. If you never changed it, the engine sends the model's default --
  the level Settings marks (Medium for Opus 5.5, High for the others) -- so
  the request always matches the screen.
- **OpenAI (GPT-5 family)** -- effort maps directly to the
  `reasoning_effort` request field, which the GPT-5 reasoning models honour
  natively (Extra high and Max are sent as High).
- **Google Gemini (3.x)** -- the engine sends a categorical `thinkingLevel`
  (not a numeric budget), the same for the Gemini API and Vertex. On Vertex a
  lower tier always thinks less than a higher one, on every thinking Gemini model
  (older 2.x models get a small thinking budget for Low), and if the server has
  thinking switched off, no tier turns it back on.
- **xAI Grok** -- effort maps to the `reasoning_effort` enum on Grok-3
  reasoning models. Grok-4 auto-reasons without a knob, so the dropdown is
  suppressed entirely on that model.
- **DeepSeek (Reasoner / R1)** -- DeepSeek emits its `reasoning_content`
  channel automatically and exposes no per-agent effort toggle, so its Effort
  row says Coming soon.

### Persistence and Round-Trip

Every change you make in the Defaults panel persists to the agent
record on Save. The next time you open the same agent's edit form, the
panel re-fetches the agent's capability descriptor from the server and
seeds the controls with your saved values. There is no separate confirm
step and no manual export: Save writes, reload reads.

If the model's choices cannot be loaded (server restart, network blip), the
Effort row says "The effort choices could not be loaded. Close this and open
the model again." Nothing is saved for it until it loads.

### Cognitive Settings Troubleshooting

**Effort says Coming soon.** HyperRelay does not send the roster's effort
for this model's provider yet (GPT, Gemini, Grok, DeepSeek today). The model
still works; it runs at its provider's own default.

**Extra high is missing.** Only models whose capability profile lists `xhigh`
offer it (for example Claude Opus 5.5, Opus 5, GPT-5.5, GPT-5.2, and Grok 4.5).
Models that accept no effort parameter (such as `o1-mini` or an agent whose
`capability_overrides.effort_tiers` is `[]` or `["none"]`) hide the Effort
dropdown altogether.

**Saved values do not persist after edit.** Confirm the Save Changes
button completed without an error toast. If the toast reports a server
error, the underlying roster write failed and the prior values remain in
place. Check the server terminal for tracebacks, then retry the save.

## Persona: Who the AI Is

In a chat, a persona or role picked in the Persona part is for that chat only
("Using Scout in this chat.", Undo); **Make it <model>'s usual** sets it for every
chat that has not picked its own (a persona brings its usual personality and role
to the model, as picking it in every-chat scope does), **Back to <model>'s usual**
drops the chat's pick, and "Save to this profile" changes the model's usual
directly. A deleted pick is said on its row.

Settings > Roles (under Behaviour) shows the same role files (built-in read only
with Duplicate to edit; yours; this project's) with Open, Show in folder, Delete
with Undo and New role. Each row shows the role's icon in its colour; **Icon and
colour** on one of yours picks them (saved in its file at once, Undo on the row),
and **Change history** lists what the old roles screen recorded. Roles made in the
old roles screen that are not files yet sit under **Not moved yet**, each with
**Open (read only)** (its words, in the row), **Move into your roles folder** (that
one role becomes a file now; Undo takes it back) and **Delete** (asked first, with
Undo). The **On / Off** switch on your roles and the not-moved ones: an Off role is
kept, marked Off, and left out of every role picker (the model card, the mode hub
and the Persona panel) until you switch it on. If someone asks where an old role
went, point them here.

Each model in Your models has a persona: who it is, read before every reply,
built from parts you switch on and off. Open it from the **Persona** chip beside
the chat's model, on a phone by tapping the model at the bottom and then
**Persona**, or from Settings > Your models > Edit (the **Persona** tab). It is
the same panel in each place.

The panel has two parts. **Model** holds the model rows you already know (model,
effort, thinking, temperature, top-p, longest reply). **Persona** shows one row
per part:

- **Persona** -- a folder of plain text files you own: its name, its **Soul** (its
  character, in its own words), its **Dreams** and its **Diary**. With none yet,
  pick **New persona** (start blank or copy one you have) or **Use an existing
  folder**. **Duplicate** makes a copy; **Save as <name>'s usual setup** makes
  picking it bring its personality, role and base instructions too. If the AI
  changed its soul or dreams, the row says when, with **Undo its change**. The
  AI writes its diary itself, and it can fix or remove one of its own entries
  (never one another seat wrote); removing one asks you first unless you let it
  act on its own (Auto or Bypass), and the turn's **Undo** puts the entry back
  (unless something else was written on that day's page since).
- **Personality** -- how it talks, picked from the library, or added (**New
  personality**), edited (**Open**) or deleted (**Delete**, on your own
  personalities, asked first, with **Undo**). **Lock** on one of your own
  personalities keeps it from being edited or deleted (the file gets the line
  `locked: true`, and its row says so); **Unlock** takes the line away. Both show
  one line with **Undo**. A personality from the project's own folder shows
  neither Lock nor Delete: it belongs to the project.
- **Role** -- the job it does in a chat or a loop. The built-in roles
  (Supervisor, Worker, Helper, Reviewer) open read only; **Duplicate to edit**
  makes your own copy, and **Use it for <model>** makes it that model's role in
  every chat with it; the bar above the editor then says so, with **Undo**.
- **Base instructions** -- HyperRelay's, picked from Off, Classic, Default,
  Default safe mode, Pro or Minimum (Classic is what a model gets until you
  pick), then one of your own prompts, run **Under HyperRelay's** or **Alone**.
  Alone replaces HyperRelay's, and the panel says what that costs; an empty
  prompt cannot run alone.

Each part has **Open** (the file opens in the editor, with its own save and
undo), **Show in folder** and **Copy path** (only Copy path on a phone). A soul
or dreams can be **Shared with** another persona (an edit shows for both) or a
**Copy of** one; **Make it its own** gives it back its own file, with **Undo**.
If a file changes outside HyperRelay while it is open, a bar above the editor
offers **Reload from disk** or **Keep these words**. If its whole folder moved
(the persona was kept with a project, moved back home, or deleted), the bar says
where it went, with **Open it there** (your unsaved words come along).

Words you typed in a persona's file but did not save survive a page reload in
the same tab: the Soul or Dreams row says **Not saved yet**, and **Open** brings
them back (with the changed bar if the file changed meanwhile). Save writes them.

Every change saves at once and shows one line with **Undo**. Words you typed but
did not save stay as a draft ("Draft, not saved"); closing the panel or changing
where a change goes asks first and keeps them whatever you answer.

### When the AI changes its own persona

The AI can keep its soul and dreams true itself, one part at a time: add a part
(a `## ` heading and its lines), change one, rename one or remove one. The rest
of the file stays exactly as you wrote it. It can also add, edit or delete one of
your personalities (a starter it edits becomes your own file), and make a new
persona, blank or copied from one you have, which you then pick in the panel.
In Code and Semi-auto it asks first: the card shows only the part that changes,
before and after, and says when the soul or dreams are shared with another
persona. If you changed the same part after the card appeared, it does not write
over you -- it says the words changed and reads them again; a Dreams entry added
meanwhile is kept. Every change but a new persona has **Revert the turn** to undo
it (a deleted personality comes back; a copy also waits in the trash).

Roles are files too, and the AI can make, change or delete yours: in your
library, or -- when you ask -- in the open project's `.hyperrelay-shared` folder,
shared with the team. The built-in roles (Supervisor, Worker, Helper, Reviewer)
stay read only; ask it to make your own role instead. **Revert the turn** puts a
role file back as it was.

When you ask ("answer as the Reviewer here", "use Scout in this chat"), the AI
switches **this chat** to another persona or role. The card says "Switched this
chat to Scout." (or "the role Reviewer", or "no role"); other chats, and what
the model uses in every chat, stay as they are -- asked to change that, it says
to use the Persona panel yourself. **Revert the turn** switches the chat back,
unless you picked again since. A persona or role picked for a chat that is later
deleted falls back to the model's own.

### Where your personas live

Settings > **Agent identity** > **Where your personas live** shows your
HyperRelay folder (with **Change**; HyperRelay moves what is there, says where
it now lives and where the backup is, with **Undo**) and the open project's shared folder,
`.hyperrelay-shared`, for roles, personalities and personas kept with the
project. The Files panel shows both.

**Keep this persona with <project>** moves a persona into the open project's
`.hyperrelay-shared` folder, so it travels with the project. Before it moves,
HyperRelay warns you that its diary goes with the project's git (anyone who gets
the project can read it), or says the project has no git. **Undo** (or **Move it
back to your HyperRelay folder** on its row later) brings it home. A kept persona
is tagged **Kept with <project>**, or **This project** when the project already
had its own persona of that name (yours is then left untouched). A persona that
shares a soul, dreams or diary with another one is kept only after **Make it its
own**; rename or delete a kept persona after moving it back.

### Where a change goes

The line at the top of the panel says what you are editing. From the chat's chip,
pick **For this chat** (only this chat changes) or **Save to this profile** (every
chat on that model that has not changed its own). A chat with its own changes
shows a dot on the chip and a **Back to <model>'s profile** button that drops
them. Settings always edits the profile.

### Your own prompts

Under System prompt, **New prompt** writes one; **Add from a .md file** copies a
`.md` or `.txt` file into HyperRelay ("Saved in HyperRelay"), so moving or
deleting the file changes nothing. **Re-import** asks for the file again and
replaces the copy. A file that is not text, or larger than a prompt can hold
(50,000 characters), is refused before anything is saved.

### Where the old Soul, Dreams and Custom instructions went

Each model's own soul and dreams are under Persona; nothing you saved before is
deleted. The old Soul row in Settings is now **Saved notes**: this project's notes
(the facts and preferences the AI keeps for it), still read before every reply and
edited right there. A line on top says a model's soul moved, with **Open Persona**
(on a phone it opens Persona from the model sheet).
The Dreams row shows the old shared dreams file (it lives in the shared identity
folder in your home folder and is no longer read) and **Copy into its Dreams**
copies it into the model you pick; if that model's Dreams already has words, you
choose **Add below**, **Replace** or **Cancel**. The "Custom instructions" setting is
gone from More options: instructions you saved there still run, and the System
prompt row shows them with **Keep them in Your prompts**.

## Context Management

HyperRelay's Rebuild engine monitors context-window utilization across every turn and
surfaces two complementary advisory signals to the IDE: a context-pressure summary and
a prioritized list of specific optimization suggestions. Both signals are emitted as
typed SSE events before each turn and are available to IDE components for display.

Note: this section describes the **user-observable surface** in natural language --
that is the correct form for tutorial content. The **wire payload** uses only numeric
and enumerated identifiers (no free-form prose), which is the Tier-3 hard contract
governing what travels over the network. The distinction matters: what you read here
is documentation prose; what the IDE receives from the server is structured numeric data.

### The Compaction shortcut

The small icon button next to the chat's token meter opens Settings >
Compaction (on a phone, the meter and the button sit at the top of the
chat). The old background summarizer settings now live at the bottom of
Compaction under "Legacy summarizer", dimmed, with your values kept; Chat &
history keeps Memory and learning, and Storage.

### Context Analysis

Before each turn, the engine analyzes the canonical conversation history and produces
a `ContextAnalysisEvent` carrying a utilization fraction, a pressure band label, and
the total token count against the model's context-window ceiling. The IDE uses this
event to update the **Context Wheel** -- a visual indicator of how full the active
context window is (Sprint 12E migration; full rendering arrives in that sprint).

Four pressure bands are reported:

- **none** -- utilization is below 65%; the context window is healthy and no action
  is required.
- **microcompact** -- utilization is between 65% and 85%; the engine may perform a
  lightweight redundant-tool-result collapse between turns.
- **compact** -- utilization is between 85% and 95%; automatic context compaction
  will run before the next turn.
- **critical** -- utilization exceeds 95%; compaction is urgent.

The analysis runs automatically before every turn. No user action is required to
enable it; it is always active in the Rebuild engine.

### Context Suggestions

Alongside the pressure summary, the engine emits a `ContextSuggestionsEvent` carrying
a list of specific advisory items. Each item describes one fired threshold condition
and is classified by severity (warning or info) and kind. The IDE renders these items
as **Advisory Cards** (Sprint 12E migration). Until that sprint ships, the events are
available in browser developer tools under the `context_suggestions` SSE event name.

Five threshold conditions are evaluated before each turn:

- **Single tool result** (`warning`) -- a single tool invocation produced a result
  that consumes more than 15% of the total conversation token budget (or exceeds
  10,000 tokens absolutely). Summarizing or truncating this result would meaningfully
  reduce context pressure.

- **File read group** (`info`) -- accumulated file-read results collectively exceed
  5% of the conversation token budget. Closing files that are no longer actively
  needed or enabling automatic file-content eviction can reclaim this space.

- **Memory injection** (`info`) -- accumulated memory-block content exceeds 5% of
  the conversation token budget (or 5,000 tokens absolutely). Running a memory prune
  operation reduces this baseline overhead.

- **Context capacity** (`warning`) -- total utilization has exceeded 80% of the
  model's context-window ceiling. This fires 5 percentage points before the
  automatic compact trigger (85%), giving you time to take manual action before the
  engine compacts automatically.

- **Auto-compact disabled** (`warning`) -- context utilization is above 80% but
  automatic compaction is disabled in configuration. Without the compaction safety
  net, the context window will fill until the model begins failing to respond.

Advisory items are ordered so the most urgent items appear first: warnings before info
items, and within each severity band, the item with the highest estimated token savings
floats to the top. All thresholds are configurable per project via
`ContextSuggestionConfig`.

### Token Budget Bar

The token budget bar (`js/components/token-budget-bar.js`) shows how full the
current chat is: the size of the whole prompt the last model call sent, against
the model's context window -- "166.7K of 1M, 17%". It sits in the composer chip
row and the status bar (on a phone, in the chat head). It updates after every
model call, tool rounds included, from the `fill` reading on the `context_stats`
SSE event, and it is the chat's real size, not a running total of tokens billed
(it goes down when the chat gets smaller, and a chat of three tool rounds reads
the third call, not the three added up). Anthropic's cached part is counted in;
every other provider's own prompt figure already includes it.

- **Before any reply** the bar reads "not read yet" -- never 0.
- **Past the window** it shows the real percent, over 100% (for example
  "250K of 200K, 125%"), at full width in the danger colour.
- **A model whose window the IDE does not know** shows "~128K" (the safe
  default window); the tooltip says "window not known".
- **A reading older than 15 minutes** says "not read for 16 min" instead of a
  number, so an old size is never shown as current.
- **Hover, tap or press Enter on the bar** to see the words, how long ago the
  size was read, and the note that the IDE does not refresh a chat by itself yet.

The bar turns rose-300 above 85% and rose-400 above 95%; the words always say the
same thing, so the colour is never the only signal. The model can read the same
size with the `context_inspect` tool, in the same words.

### Manual Compaction (Toolbar Chip + Slash Command)

Beyond the automatic thresholds described above, you can trigger compaction manually
via two equivalent affordances that share a single handler (`window.compactConversation()`):

- **Toolbar chip** -- click the `/compact` chip in the composer toolbar (the chip with
  the compress-arrows icon, located between the token-budget display and the right
  edge of the composer-chips row).
- **Slash-command autocomplete** -- type `/` in the composer textarea to open the
  autocomplete dropdown. The dropdown shows a **System** section (⚙ cogwheel emoji)
  containing `/compact -- compact conversation history`, followed by the **Skill
  Commands** section (⚡ lightning emoji) listing project skills. Select `/compact`
  and press **Enter**, **Tab**, or click the entry; the same `window.compactConversation()`
  handler fires.

K4 (Sprint 12.7) ships only the UI shell + handler stub -- triggering compaction
currently shows a toast `Compaction coming in Sprint 4` and takes no other action.
The real summarization pipeline (mode-aware turn-history rewrite, token-budget
recompute, conversation-state replacement) lands in Sprint 4 (Compaction); the
toolbar chip and slash-command entry will continue to work as the user-facing
surface once Sprint 4 wires the backend.

## Timeouts

Every kind of work HyperRelay runs has a limit on how long it is allowed to
take. Those limits used to be fixed. They are now yours: you can raise any of
them, lower any of them, or remove one entirely.

Open **Settings -> Advanced -> Time limits**. Your values persist across
restarts.

### What Each Timeout Covers

The group lists the limits in two tiers.

The first group is the one that stops work partway through. If a long test
suite, a build, or an install is being cut off, the limit you want is here.

| Setting | Covers | Default |
|---|---|---|
| Python code runs | One run of Python code through the repl tool | 300 seconds |
| Bash commands | One bash command | 180 seconds |
| PowerShell commands | One PowerShell command | 180 seconds |
| Terminal panel commands | A command you type into the terminal panel yourself | 180 seconds |
| Waiting for your answer | How long the assistant waits after asking you a question | 300 seconds |

The second tier sits behind **More options**. These are visible in how the app
behaves but rarely the thing blocking you: how long to wait for a model to
respond, for a web page to load, for a search to come back, for an image to
generate, and how long the guardrail overseer may take to review an action.

Two of those rows do not cover every provider, and the panel says so on each
row. **Waiting for a model to respond** reaches OpenAI, DeepSeek, and xAI.
Google models served through **Vertex AI** have their own row in the same
group. Anthropic models, and Gemini models used directly rather than through
Vertex, have no timeout setting at all: those connections are handled by each
vendor's own library, which applies its own limit. **Web search results**
likewise does not cover searches run by Anthropic models, which use a separate
fixed limit.

If someone asks whether they can change the timeout for a specific provider,
check which of those paths they are on before answering. Saying "Google is not
adjustable" to somebody running Gemini on Vertex sends them away from the
control that would have fixed their problem.

Each row shows the value in force and names its default, for example `The
default is 180 seconds.` When a row is your setting it carries a **Changed**
tag and a **Reset** button that puts the default back.

Some internal limits are deliberately not listed. Those are short checks for
whether a service is reachable at all. Raising one would not let any work
finish; it would only make an unreachable service take longer to report itself
as unreachable.

### Changing or Removing a Limit

Type a new whole number of seconds (1 or more) into the box and press Enter or
click away. The value saves immediately and the row says **Saved**.

To remove a limit entirely, switch on **No limit** on that row. To go back to
the shipped default, click **Reset**, or switch **No limit** off.

Switching **No limit** off returns the row to the shipped default rather than to a
number you typed earlier. Nothing remembers a previous value, so nothing
pretends to.

There is no number that means unlimited. Typing a very large number gives you a
very long limit, and the run still ends when it is reached. Removing a limit is
a separate, deliberate choice, so a mistyped number can never turn into a run
that never stops.

### What No Limit Means

A run with no limit keeps going until it finishes on its own or you stop the
server from the terminal you started it in. Nothing will interrupt it for you.

Use it when you know a job is long and you would rather wait than have it cut
off partway. If you are unsure, a large number is the safer choice: it gives you
the room you need and still ends.

## Storage and Cleanup

Over a long-lived project, HyperRelay accumulates two kinds of housekeeping
data on disk that no longer back anything you can see in the app. The
**Old chat files** row lets you find and clear them on demand. Open it
at **Settings -> Chat & history -> Storage**.

Every deletion here is gated behind an explicit confirmation, and the server
re-derives what to delete at delete time -- the browser never hands the server
a list of files to remove. Nothing happens on a timer; you choose when to run it.

### Scanning for Stale Storage

Click **Scan for leftovers** to inspect two dimensions; what it found is said
under the row, in words:

- **Orphaned checkpoints** -- per-message checkpoints whose chat was since
  deleted. They reference messages that no longer exist, so they are pure
  dead weight. If any are found, a **Delete checkpoints** button appears; confirm
  it to remove them.
- **Old revert backups** -- see below.

When a dimension finds nothing, the panel reports it is clean and keeps the
matching delete button hidden, so an empty result can never be mistaken for a
pending action.

### Old Revert Backups

Each time you revert a turn, the Rebuild engine writes a small `.fork-backup`
sidecar capturing the messages you reverted away, so the discarded tail is not
lost at the moment of the revert. These are write-only safety copies: **there
is no in-app "un-revert" button that reads them back today.** They simply
accumulate next to your chats.

The scan keeps each chat's most recent backups and any backup still inside the
retention window, and flags only the ones beyond *both* limits as old. If any
qualify, a **Delete old backups** button appears, and the row names the count and
size reclaimed.

The confirmation states the consequence plainly: these are copies of messages
you previously reverted away, recovery would be manual from disk (there is no
in-app restore), and deleting them frees space while leaving your current chats
and files completely untouched. Cancel and every backup stays on disk. On
confirm, a toast reports how many were removed and the panel marks the backups
as within the retention window.

## Permission Gates

The Rebuild engine inspects every tool invocation before it runs and
classifies it into one of three outcomes: run without asking, pause for
your approval, or refuse unconditionally. Which outcome fires depends on
the tool, its input parameters, the session's working-directory trust
root, and the active mode. This classification pass is the permission
engine, and it is the mechanism that keeps destructive or sensitive
operations from executing silently while still letting routine reads and
writes happen without interaction.

### What Triggers a Gate

The permission engine looks at three things for every call:

- **The tool's name.** Read-only tools classify as safe by default when
  the target path is inside your trusted working directory. Write tools
  classify as gated by default. Unknown tools fall back to gated as a
  conservative stance.
- **The paths in the call's input.** Paths are resolved to canonical
  absolute form and compared against the session's working-directory
  root and against known system directories. A path inside the working
  root may proceed; a path resolving to a system directory (for example
  `/etc`, `C:\Windows`) is refused outright regardless of which tool
  is asking.
- **The shape of bash commands.** Shell calls are parsed into an
  abstract syntax tree and walked against a dangerous-pattern table.
  Patterns like recursive deletions, broad destructive redirects, or
  dangerous system mutations return an unconditional refusal even when
  they are buried inside a subshell or a pipeline. Brace-expansion
  evasion is also detected: a call like `{rm,-rf,/}` -- which a shell
  would expand to `rm -rf /` at runtime -- is split into its members
  before the pattern walk and routed to the same refusal as the
  unbraced form. Read-only commands (for example `ls`, `cat`, `grep`)
  pass through safely; commands that are not on the read-only allowlist
  and not categorically refused route through an approval prompt.

The engine also considers the session's tool allowlist. An operator-level
grant in the allowlist marks specific tools as always safe regardless of
their normal classification, which is useful for sessions where you have
explicitly decided a particular tool should never interrupt.

### Session Default Posture

By default, the Rebuild engine asks for your approval before running any
consequential tool invocation. A session starts in this approval-gated
state regardless of what the relay config file contains. The posture is
decided server-side from the session's selected interaction mode -- the
frontend no longer pre-decides approval. In the default **Ask before
edits** mode, an edit or execute call raises an approval card inline and
pauses the turn until you act on it.

Two channels can relax this:

- **Mode selection.** Choosing a more permissive mode from the chat-mode
  dropdown changes the posture for the current session: **Edit
  automatically** auto-runs edits but still cards shell/execute calls;
  **Auto** auto-runs every gated call. Switching mode takes effect on
  the next message.
- **Operator config escape-hatch.** Setting
  `feature_flags.agentic_auto_approve: true` in `relay/config.json`
  forces full auto-approval for every session, independent of the mode
  dropdown. This is the deliberate override for non-interactive or
  automated (headless) operation. It is read at request time and is the
  only remaining way the frontend's mode choice is bypassed.

Categorical refusals (dangerous bash patterns, system-directory paths,
write-intent during plan mode) are never relaxed by either channel.

### Approval Prompt Flow

When a call classifies as gated, the chat pane shows an approval card
inline with the tool block and **pauses the turn** until you resolve it.
The card names the tool, displays the exact parameters the model wants to
invoke it with (for file-write tools it renders the staged diff; for
shell tools the parsed command), and exposes three controls:

- **Yes** -- run the tool exactly as shown. The call proceeds, its output
  appears in the same block, and the turn resumes.
- **No** -- decline the call. The model receives the denial as a
  structured tool result and continues the turn on a different path
  rather than silently retrying the same action.
- **Deny with instructions** -- refuse, and say what to do instead. Reveals a
  text box ("The tool won't run. Tell the AI what to do instead.") and the
  button relabels to **Send**. Submitting hands the model your instructions
  **in place of** running the call. Be clear that this is a **refusal with
  direction**, not an approval with notes: the tool you were shown does
  **not** run, no matter what you type -- so typing "yes, go ahead" here
  refuses the call and tells the AI to go ahead by some other route. An empty
  steer is guarded -- nothing is sent until you type something. (This button
  read simply **Other** before 2026-07-24, then "No -- do this instead" until
  2026-07-25. "Other" never said the call would be abandoned; its replacement
  said so only if you noticed the dash, which at that size many people did not.)

The card resolves on your own action; until then the turn stays paused.
If multiple gated calls arrive in the same turn, each surfaces its own
card in arrival order and you resolve each independently.

### Mode Interaction

The approval behavior follows the active interaction mode. The
user-selectable modes (from the chat-mode dropdown) and their approval
posture for consequential calls:

- **Pure Chat** (`strict_chat`) -- consequential tools (edit, execute, network
  egress) are not even offered; the model can read and converse only.
- **Ask First** (`code`, the default) -- edit, execute, and network-egress
  calls each raise an approval card and pause for your Yes / No / "Deny with
  instructions".
- **Auto-Edit** (`semiauto`) -- file edits auto-run without a card; shell and
  other execute/egress calls still raise a card. Use this when you trust
  the model's edit plan but want a gate on anything that touches the
  shell or the network.
- **Full Auto** (`auto`) -- reading and editing inside the project run at once
  without asking. Everything else goes to a safety reviewer that sees your
  request; blocked actions are listed under the **Blocked** chip where you can
  allow an exact action once, and three blocks in a row or twenty in a chat
  pause auto mode and ask you on an approval card. Switching to Auto mode the
  first time shows an in-page summary dialog, and **Settings -> Behaviour &
  permissions** carries the same Auto mode section.

You can change mode live, mid-stream. The new mode governs the next
gated call: switching from Full Auto back to **Ask First**
mid-conversation immediately re-arms the approval card for subsequent
calls, and a card already on screen still resolves on your own action.

### Auto Mode and Recently Blocked

When Auto mode's safety reviewer blocks an action, the model is told the action
was blocked and a **Blocked N** chip appears beside **Grants** in the composer
bar (only while Auto mode is active, and hidden when `N` is 0).

- **Reviewing blocks:** Click **Blocked N** to open the **Recently blocked**
  panel. The panel always re-fetches the live list from the server on open
  (newest first, up to the 50 most recent blocks in this chat, with secrets
  scrubbed from action text and reasons).
- **Allow once and retry:** Click **Allow once and retry** on a row to grant a
  one-shot pass for that exact action in this chat only. If a turn is running,
  HyperRelay sends a steer in your name (`"I allowed this once: <action>. Try
  it again."`); if the chat is idle, it places that sentence into the message
  box for you to send without starting a turn by itself. If the steer fails,
  the one-shot pass stays waiting and the panel tells you to ask the AI to try
  again.
- **When Auto mode pauses:** After 3 blocks in a row or 20 in a chat, the next
  non-everyday action raises an approval card headed **Auto mode is paused**
  with the note *"Answering this card resumes auto mode."* Answering it
  (either way) resumes Auto mode.

### Plan Mode

When the model enters plan mode via the Enter Plan Mode tool, the
permission engine refuses every write outside the workspace's `plans/`
folder and every command. The model can read, search, and reason freely
but cannot mutate the workspace until you approve its plan on the plan
card (or switch modes yourself). This is a stronger guarantee than the per-call approval
prompt -- there is no user intervention that can promote a write
through while plan mode is active.

### Workspace Reach (Reading Anywhere, Writing Outside)

Your workspace root is the folder you point the IDE at, and it is the AI's
write home base. Reach governs how far outside that home the AI can go:

- **Reading is liberal.** The AI can read files anywhere on disk, not just
  inside your workspace -- point it at any folder and it reads freely. Reads are
  never gated by location. (What the AI reads stays contained: outbound network
  access is locked to an allowlist, so a broad read cannot become an exfiltration.)
- **Writing outside your workspace asks first -- except in Auto and Bypass.** A write,
  edit, or delete whose target is OUTSIDE your workspace folder raises a "reach" approval
  card naming the path; approve it and that write proceeds. Behavior by mode:
  - In **the in-the-loop modes** (Pure/Web/Codebase Chat, Ask First, Auto-Edit, Planning)
    this card interrupts and waits for you.
  - In **Full Auto** an ordinary out-of-workspace write **flows through without a card** --
    Full Auto is a true hands-off mode, so the workspace edge is no longer a stop line for
    routine writes. The interruptions that remain in Auto are the *inherently risky* ones
    (deletes, bulk sweeps, running a command, writing a config or script-type file) -- those
    still card. (If you want Auto to stop before touching anything outside your project, the
    upcoming **Lockdown** profile is the switch for that.)
  - In **Bypass** the reach card **auto-proceeds** without stopping -- Bypass's whole promise
    is that it never blocks-and-waits, and typing the Bypass consent word IS your informed,
    session-wide grant for out-of-workspace reach.
  In every case the Guardrail Overseer still gets its look at the risky band, and the passive
  recovery nets (snapshots, audit log, egress lock) still apply. Writes INSIDE your workspace
  behave as before (gated by your mode's posture).
- **Unix-style paths in a shell command count as OUTSIDE, on purpose.** When a
  terminal command names a path in the Unix style -- `/tmp/notes.txt`,
  `/usr/local/x`, `/home/you/f` -- where that actually lands is decided by the
  shell you are running, not by HyperRelay. Git Bash, MSYS2 and WSL each answer
  differently, and on this machine Git Bash puts `/tmp` inside your AppData folder
  and `/` inside the Git install. Rather than guess a location and inspect the
  wrong file, HyperRelay names the path exactly as you wrote it, says plainly that
  it could not tell where it points, and treats it as outside your workspace -- so
  it gets the same reach card (or refusal) any other outside target gets. You may
  therefore see a reach card for a path that *looks* like it is inside your
  project. That is the honest answer, not a bug. Ordinary Windows paths,
  `C:/...` paths, the Git-Bash `/c/...` and WSL `/mnt/c/...` spellings, and paths
  given to the file tools are all resolved normally and are unaffected.
- **Remember an approval so it stops asking.** The reach card (and the egress
  "novel host" card) carries a **Remember:** row above the buttons, with two
  optional toggles -- **This session** and **For project**. They do not decide
  anything on their own; they change what your **Yes** remembers. Click **Yes**
  with nothing selected and the action runs exactly once. Pick a toggle first and
  the same **Yes** also remembers that path (or host) at that scope, so the AI
  stops re-asking. The toggle is yours to take back: click the selected one again
  to clear it, and picking the other one swaps the choice.
  **What it remembers is the LOCATION, not your answer** -- and the row says so
  under the toggles: *"Grants the location. In Ask First you'll still be asked
  each time. In auto modes the agent can proceed here without stopping."* That
  difference is the whole point of reading the line: in **Ask First** a remembered
  location only makes the next card's wording calmer, because that mode asks about
  everything anyway; in the **auto** modes it is the difference between the AI
  stopping at a reach card and going straight through. Hovering the line adds the
  two footnotes -- the Guardrail Overseer can still review a promoted action
  independently, and a **This session** grant dies with the session.
  There is deliberately **no "Allow once" button** -- once is simply what a plain
  **Yes** already means. **No** never remembers anything: if a toggle was
  showing when you clicked it, the card clears the toggle and tells you plainly
  that nothing was remembered, so an unread pill can never turn into a grant you
  did not intend. (**Reviewer's Choice** behaves the same way -- it applies the
  reviewer's call, not your toggle.) After a remembered **Yes** the card confirms
  what it kept and points you at **Grants**, where you can undo it.
  Remembering is a safety feature, not a convenience one -- being asked about the
  same benign location forty times trains you to click through the card that
  actually matters.
- **Manage what you have granted from the Grants chip.** A small shield chip
  labelled **Grants** appears in the composer row once you have at least one
  active grant; it shows the live count beside the label. Click it to review
  every remembered path and host in one list
  (the reach/egress split is invisible -- one surface) and **Revoke** any of them
  with one click. The list is always read fresh from the real grant stores, so
  what you see is exactly what is in force.
- **See what you already decided from the history button.** Next to the shield
  **Grants** chip sits a small clock-arrow **History** button. Unlike the chip,
  it is **always** there,
  and that is the point: a one-time approval is used up the moment it is spent,
  so the chip goes back to showing nothing while you may still want to know what
  just happened. Click it for this session's record, newest first -- each line
  says when, which tool, what path or host, and what became of it: *card shown*,
  *approved*, *approved once* (you allowed it that one time and nothing was
  remembered), *approved + session*, *approved + project*, *denied*, *denied
  with instructions* (you refused and told it what to do instead),
  *interrupted*, *blocked*, *remembered* (the grant a remembered Yes minted),
  *auto-ran (would have asked)*, *granted by pointing* (the paths you
  named yourself, which never showed a card), or *tamper reverted*. Click any
  line to see the reason that was recorded with it. It is a **decision**
  history, so the everyday safe reads that never needed asking are left out --
  otherwise the handful of lines you actually want would be buried under every
  file the AI opened. What *did* run on its own because of your mode is still
  listed, as *auto-ran (would have asked)*. A session in which nothing needed
  deciding says so plainly rather than showing you an empty box. It is a record,
  not a control -- nothing here approves or revokes anything, and it is read
  fresh from disk each time you open it, so it never shows you a stale answer.
  **Two different messages, worth telling apart:** "No decisions recorded this
  session." means exactly that -- nothing needed deciding. "No active session.
  Start a chat and take an action." means something else entirely: the panel
  cannot currently tell which session is yours (you reloaded and then switched
  chats, for instance), so it declines to guess rather than show you another
  conversation's decisions. It will never quietly report an empty history when
  the truth is that it lost track of the session.
- **Paths you name are trusted; web addresses follow the mode.** If you mention a path
  in your own message (typed or @-mentioned), the AI treats that location as approved
  for the session -- you pointed at it, so it does not re-ask. **Web addresses work
  differently**: a fetch of a new site asks first in Ask First and Auto-Edit, even a
  site you pasted (one tap, "yes for this site", and it stops asking); in Full Auto
  and Bypass a web fetch of a new site runs without asking (in Full Auto the
  Guardrail Overseer can still stop to ask). Plan mode can read a web page too: it
  asks first, like Ask First (it still cannot trigger remote jobs). The card names
  the site as the AI wrote it. Private and local network addresses
  stay refused in every mode. A site you name (with or without
  `https://`, like `example.com/docs`) counts for the whole reply when the project
  allows only sites you name -- a site that appears in a tool result or another
  model's message never counts as yours. Shell commands are not covered by the
  site list and can still reach the network.
- **HyperRelay's own safety files are protected from model writes -- in layers.** The
  AI can read its own audit log or overseer config, but it is fenced away from *writing*
  the files that hold your safety settings (the Guardrail Overseer config, the reach/egress
  grant stores, the audit trail, the undo snapshots). The fence has three rungs, honestly
  scoped: (1) the **file, shell-resolved, and config-tool** write paths are hard-blocked in
  every mode, including Bypass -- the Settings UI is the only way to change these files;
  (2) **arbitrary executed code** (a Python `repl` script, or an interpreter launched from a
  shell) is uninspectable, so it is fenced instead by a *pre-execution warning card* if it
  literally names a safety file and an *automatic post-execution restore* -- any change such
  code makes to a safety file is reversed and reported the moment the tool finishes; (3) a
  planned OS-level sandbox is the eventual hard *prevention* wall for executed code. Rung 2
  is a **write-integrity** guarantee (a tampering write is undone), **not** confidentiality:
  it does not stop executed code from *reading* a model-readable file. Likewise the AI cannot
  flip a safety toggle or change, remove or overwrite a saved key through the config tool --
  not by naming the setting, its whole section, or the group that holds it -- an attempt is
  blocked, never a click-through card, and you see a note saying so. The same goes for a
  provider's web address (`base_url` -- where your key is sent), the chat bridge's allowed
  chats and switches, and the list of add-on programs HyperRelay starts on its own. You
  change those in Settings. A saved key counts as one however it is spelled (`api_key`,
  `apiKey`, `api-key`, a list of `keys`), and Settings hides it the same way the AI's view
  does; counts like `max_tokens` are ordinary settings.

### Categorical Refusals

Certain classes of operation are refused regardless of mode, regardless
of the user's approval, and regardless of the session's allowlist:

- Bash commands matching dangerous patterns in the AST walk.
- Filesystem paths resolving to protected system directories.
- **Secret / credential paths** (`.env` files, `~/.ssh`, `~/.aws`, private-key and
  keystore files, browser login stores) -- refused for BOTH read and write, from
  anywhere, in every mode including Bypass. This holds for shell commands too
  (`cat .env`, `Get-Content .env`), not just the file tools. A secret path is never
  a grantable location. A search started INSIDE a key folder (`rg BEGIN ~/.ssh`) is
  refused the same way; one started at your home folder or above asks you first
  in every mode but Bypass, and in Bypass it is refused (so is one whose start
  folder is known only when it runs).
- Write-intent tool calls during plan mode.

These refusals surface in chat as a blocked tool result with a
human-readable reason. The model receives the same reason as structured
feedback so it can reconsider and take a safer path.

## Handoffs and Team Protocol

HyperRelay is a multi-model IDE: you can configure agents from different
providers and route a single conversation thread through any of them. The
Rebuild engine's handoff path was designed for this from day one, and it
carries an attribution protocol that keeps each model correctly oriented
about who said what in the thread.

### Initiating a Handoff

A handoff begins when the currently-speaking agent emits a `[!slug]`
directive in its visible response, where `slug` is the target agent's
configured slug. You can also ask the agent directly ("hand off to the
reviewer agent") and it will emit the directive itself. Either way the
directive must appear in the visible response body -- directives inside
a thinking bubble are stripped before the handoff dispatcher looks at
the text, because the model may explore handoff possibilities during
private reasoning without intending to trigger one.

When the dispatcher sees a valid directive it runs five admission guards
in fixed order:

1. **Self-handoff** -- If the target slug resolves to the same agent
   that is currently speaking, the relay is refused.
2. **Chain depth** -- If the handoff chain for this session has already
   reached its cap, further relays are blocked to prevent runaway
   bounce chains between agents.
3. **Summarizer target** -- The summarizer agent is a dedicated
   background role and cannot be a handoff target. If the directive
   points at the summarizer, the relay is refused.
4. **Baton locked** -- If a prior handoff is still in flight (the baton
   has not released), a new relay cannot preempt it.
5. **Unknown target** -- If the slug does not resolve to any agent in
   the roster, the relay is refused.

A blocked handoff surfaces in chat with the specific block reason so
you can see why the relay did not proceed. Session state is left
untouched on blocks -- the handoff chain and in-flight flag stay as
they were, so the block is recoverable and the conversation can
continue without cleanup.

An admitted handoff commits the new chain position to session metadata
and routes the next turn through the target agent. Control returns to
the originating agent only when the target hands back explicitly; there
is no implicit return.

### Multi-Model Attribution

The attribution protocol is the load-bearing piece of multi-model
correctness. Every LLM in HyperRelay shares one conversation thread, but
the thread must be re-framed per model so that each model sees the
history the way its provider API expects. The Rebuild engine does this
by walking the thread once per turn and labeling each message according
to who produced it relative to the agent about to receive the history:

- **User messages** are presented to every agent as role `user` with
  plain content. These are words from the human operator.
- **The target agent's own prior responses** are presented as role
  `assistant` with plain content. The agent recognizes these as its
  own earlier output.
- **Other agents' prior responses** are presented as role `user` with
  an attribution prefix naming the peer agent, for example
  `[Team -- Gemini 3 Flash]: response text here`. These are framed
  as team input from a peer rather than as the receiving agent's own
  prior words.

The attribution prefix prevents the identity-confusion failure mode
where a model reads a teammate's response in its own assistant role
and mistakenly believes it authored the teammate's words. By routing
teammate output through the user role with an explicit label, each
model answers only for its own prior turns and treats the rest as
team context.

After attribution, consecutive same-role messages are merged with a
double-newline separator to preserve the strict user/assistant
alternation most provider APIs require. This keeps the rewritten thread
valid for dispatch without altering the conversation's semantics.

### What the User Sees

From your side of the chat pane, a handoff looks like this:

- The previous agent's response completes and its message is marked
  with the handoff directive.
- A small transition indicator names the target agent.
- The target agent's response begins as a new message attributed to
  the target agent's display name and avatar.
- Token streaming, thinking bubbles, and tool calls all continue
  normally from that point on -- the handoff is transparent to the
  streaming pipeline.

If the handoff was blocked, the same spot in the thread shows a block
notice with the specific reason (self-handoff, chain-depth overflow,
summarizer target, locked baton, unknown target). The conversation
continues with the original agent still in control.

### Handoff and Approval State

Handoffs are gated while tool approval prompts are pending. If a tool
call is waiting for your Confirm or Reject, a handoff directive emitted
by the model is held until the pending approval resolves. This prevents
a partial tool state from leaking across an agent boundary and arriving
at the target agent in an inconsistent shape.

When a handoff lands after a mix of tool successes and tool rejections,
the target agent receives a structured status report summarizing what
succeeded and what failed. The target reads that report as part of its
history construction and can act on the partial state accordingly
rather than discovering mid-turn that half the proposed work was
rejected.

## On a Phone

HyperRelay detects a phone-sized, touch-first screen and switches to a three-tab
layout by itself. Nothing is turned on, and there is no separate mobile version
-- it is the same IDE, the same chat, the same files, arranged for a thumb.

**It is the viewport that decides, never the device.** A narrow window on the PC
gets the same layout, which is deliberate. A tablet held sideways gets the
desktop layout, also deliberate.

### The three tabs

A bar along the bottom carries **Chat**, **Files**, and -- only while a file is
open -- **the file's name**.

- **Chat** is home. The conversation fills the screen and the composer is pinned
  at the bottom, riding up above the keyboard when it appears.
- **Files** slides the file tree in over the chat. Tapping a file opens it full
  screen and closes the tree; tapping the dimmed area closes the tree without
  opening anything.
- **The file** is the viewer: the file's name as the title, a back arrow at the
  top left, and Save still present as one deliberate tap. Back returns you to
  the chat at the scroll position you left it.

### Putting a panel away

Settings, Loop, Files and Model each slide up as a panel over the chat. There
are five ways to close one, and you only need whichever is nearest your thumb:

- **The X** in the top right corner of the panel.
- **Tap the dimmed part of the screen** outside the panel.
- **Pull the small bar at the top of the panel downwards** about an inch.
- **Tap that same bar.**
- **Press Escape**, if there is a keyboard attached.

The bar at the top is a real button now: it can be reached with the Tab key,
it says what it does out loud for a screen reader, and it shows an outline
when the keyboard is on it. The first panel you ever open also says, once,
that tapping outside closes it -- press *Got it* and it never mentions it
again.

### Everything the PC has, one tap away

The phone hides nothing the PC can do; what does not fit on one row is moved,
not removed.

- **More**, beside the Mode button above the text box, opens every chat-box
  control the PC shows, in place and sized for a thumb: the relay target, the
  chat's model, the engine switch, decision History, the Tree, File, Relay and
  Artifacts chips, compaction and /compact, the keyboard legend (the two
  chips that are only an icon on the PC say **Artifacts** and **Compaction**
  here, since a phone has no hover to name them) -- and a
  **Phone mode** button that says whether phone mode is on and opens its panel
  (with **Turn phone mode off**). Tap More again, or press Escape, to fold
  them away.
- **Opened on the phone, the Phone mode panel shows no code to scan** -- you
  are already holding the phone it would point at. It says *"You are already
  on your phone -- bookmark this page"* instead; the address and Copy stay.
  The PC's "Phone mode is on" warning chip stays on the PC.
- **Reordering models** (Settings > Model & providers): press and hold the
  dotted grip beside a model (or press and slide), then let go over the model
  whose place it should take; or tap the up and down arrows under the
  model's switch (**Move up** / **Move down**); or focus the
  grip and press Alt+Up or Alt+Down.

### Approvals come to the thumb

When a tool needs permission, the card's buttons are mirrored to a strip at the
bottom of the screen, above the bar -- at least 44 pixels tall and never inside
anything that scrolls. Every answer the card offers is offered there, including
"Deny with instructions", which takes you to the card so you can type the
instruction.

While that strip is up, the card's own buttons come off the screen and the card
reads *"Answer this at the bottom of the screen."* There is exactly one live set
of approval buttons at any moment, so there is never a question about which one
you pressed. If two approvals are waiting you see the newest and a count;
answering it brings the next one up.

### Opening a project from your phone

Tap **Open project folder** (the folder button above the chat, or **Open
Folder** on the welcome screen). On the phone -- or any device that is not the
PC -- a sheet titled **Open a project** opens on that device; no window ever
opens on the PC. At the PC the usual Windows folder dialog opens, as always.

It works like the file picker you already know:

- **Locations** comes first on the phone: **Recent projects**, then
  **Desktop**, **Documents** and **Downloads**, then the PC's drives. Tap one
  to open it. A recent project shows the folder it lives in, with the project
  already picked. A deleted one is tagged **Not found** and stays in the list;
  a drive that is slow to answer says **Not responding**, and an empty disc
  drive **Not ready**. On a big screen Locations is the list on the left.
- **The path bar** at the top shows where you are; tap any part of it to jump
  there, or the back arrow to go up a level (from a drive, back to
  Locations). Tap the pencil (or the empty end of the bar, or press Ctrl+L)
  to type a path instead; if it can't be opened the sheet says so and keeps
  what you typed.
- **Tap a folder to pick it**; tap the arrow at the end of its row to go
  into it (on a big screen, double-click). Files are shown greyed out so you
  know where you are, but only folders can be picked.
- The toolbar has **Search** (finds folders in the one you are in), **New
  folder** (type its name and press Enter), and **View**: **Show hidden
  folders** and **Sort by** name or date modified.
- The big button says what it will open: **Open alpha** for the folder you
  picked, or **Open this folder** when nothing is picked. The IDE reloads
  with it. While a folder is still loading the button waits, so it never
  opens the folder you just left. **Cancel**, Escape or the phone's back
  gesture close the sheet and change nothing.
- **Unsaved text is kept.** If a file you are editing is not saved yet,
  opening another project keeps your text in this browser tab, and the new
  page offers **Open <project>** to go back for it; there it comes back
  unsaved. If the browser cannot keep it, the sheet asks first: **Keep
  editing** (nothing is opened) or **Open anyway**. Picking another folder
  takes the question away, so **Open anyway** opens the folder on the button.
- If a folder cannot be opened, the sheet says why: *"That folder is gone.
  Pick another."*, *"You don't have permission to open this folder"*, *"That
  isn't a folder."*, *"Network folders can't be opened from another
  device."*, *"That folder took too long to answer."* An empty folder says
  *"This folder is empty"*.
- On a computer you can use the keys: the arrows move, Enter goes in,
  Backspace goes up, F4 types a path, Escape closes.
- **Show in folder** opens a window on the PC, so it is not offered on the
  phone.
- Signing in to Claude Code opens a browser on the PC, so from the phone it
  says *"Signing in to Claude Code opens a browser on the PC, so start it at
  the PC."* -- start the sign-in at the PC.
- If you left the IDE open on another device and the project changed there,
  saving says *"This project was changed on another device. Reload to keep
  working."* with a **Reload** button, so nothing is written to the wrong
  project. Reload keeps your unsaved text: the page then offers **Open
  <project>** to go back to the project it belongs to, and there it comes back
  as unsaved (*"Restored 1 unsaved file. It is not saved yet:"*). If the
  browser cannot keep it, Reload asks first (**Keep editing** or **Reload
  anyway**). Keys you type after the refused save stay in the editor.

### What else is different

- **The IDE fills the visible screen**, with the browser's address bar showing
  or hidden.
- **Nothing scrolls sideways**, on any tab.
- **Pinch to zoom works** on the conversation and on code; the bottom bar does
  not move under it.
- **The code editor is re-tuned**: no minimap, and long lines wrap instead of
  running off the side. **Folding works**: the fold arrows beside the line
  numbers are always shown (there is no hover on a phone); tap one to fold.
- **A file over 256 KB asks first**: *"This file is large -- open it
  anyway?"*, with its size, its first 400 lines, and an **Open it anyway**
  button. Pressed, the file opens in the real editor and is edited and saved
  like any other; Save waits (dimmed) until you answer. A long file under
  256 KB opens straight away.
- **The X on the file's tab closes the file** and takes you back to the chat.
  Unsaved edits are kept, and the phone says so. A closed file stays closed
  when you reload the page (the back arrow only leaves it; it stays open).
- **The status row** (connection, line and column, encoding, language) sits
  under the open file, above the bottom bar.
- **A dropped connection is never shown as a live one.** When the tab comes back
  from the background, the chat reconnects and says so in one line.
- **Opening the IDE does not throw you into a file.** It reopens the file you
  had open last, but before you have touched the screen that file only appears
  as a tab in the bottom bar -- it never takes you off the chat you are reading.
- **Saved API keys never leave the PC.** On the phone you can still add a model
  with a saved key -- you choose it by its name and the PC copies it over -- but
  the key itself cannot be read from the phone: asking for it is refused with
  *"Saved keys can only be read from this PC."*

### Getting the IDE onto the phone

That is Phone mode and Tailscale, and it is a different subject:
`docs/Master-Project-Guide/services/away-from-home.md`.

Settings > Integrations > Tailscale walks you through it in five steps,
each checked live on the PC: install Tailscale on both, sign in to the same
account, turn on the phone-safe launcher, see this PC's Tailscale name, and
open the IDE on your phone. Step 5 shows the code right in the step: one scan
with the phone's camera opens the IDE and signs the phone in, so there is
nothing to type ("Or type the address instead" is there for anyone who would
rather type; the phone then asks for the key from Phone mode). A pill on each step
says Done, Not yet, Waiting for your phone, or Can't detect, and the page
refreshes itself every few seconds while it is open. Step 3 carries the
Phone mode on/off button itself (the same switch as the phone icon in the top
bar; greyed out while the launcher window holds phone mode on, with why).
Step 5 is green (Open
now) only while the phone actually has HyperRelay open, and grey (Not open
now, with when it was last seen) once it closes, and it says when the phone
signed in. A restart of HyperRelay clears those
times, and they come back by themselves the next time the phone opens it.
Step 5 also says: bookmark the page on the phone (the address does not
expire), when the address was made, until when the phone stays signed in (30
days after it last opened HyperRelay, renewed every visit), and that the
address only changes with a new key or a Tailscale rename -- after a rename
it turns amber until the phone opens the new address. Make a new key in step
5 asks once and then updates the address, the code and "Address made" in
place; the Phone mode panel's button of the same name asks the same question
in the same words. Opened on the phone itself, the guide shows the same
real checks on every step and the on/off button; step 5 says "bookmark this
page" where the PC shows the code, since a code on the phone would be a
picture of the screen you are holding. Saving files,
settings and phone mode itself work from the phone as from the PC; turning
phone mode off from the phone asks first, because it cuts that phone off.
Telegram is retired and gone from the IDE: Tailscale is how a phone reaches
HyperRelay now. Old Telegram settings stay on disk, unused.

---

## Keyboard Shortcuts

The shortcuts below apply in the chat panel.

### Chat Actions

| Shortcut | Action |
|----------|--------|
| Enter | Send message |
| Shift+Enter | Insert a newline without sending |
| Escape | Stop active generation; close the search overlay; or clear the chat input when idle |
| Up arrow (empty input) | Open the last user message for editing |

### Navigation and Panels

| Shortcut | Action |
|----------|--------|
| Ctrl+L | Start a new chat |
| Ctrl+/ | Move focus to the chat input field |
| Ctrl+F | Search the current chat; highlights matches with up/down navigation |
| Ctrl+Shift+F | Search across all saved chats; results show with preview snippets |
| Ctrl+Shift+A | Toggle the artifacts panel open or closed |
| ? (outside input) | Open the in-IDE keyboard shortcuts help overlay |

### Mode and Agent Switching

| Shortcut | Action |
|----------|--------|
| Ctrl+M | Cycle through the 6 quick-switch interaction modes (Pure Chat / Web Chat / Codebase Chat / Ask First / Auto-Edit / Full Auto; engine-agnostic) |

Ctrl+M cycles through 6 modes in order: Pure Chat → Web Chat → Codebase Chat →
Ask First → Auto-Edit → Full Auto, then wraps back to Pure Chat
(Web Chat + Codebase Chat were added in C2 Slice F1). Planning is selectable from the Mode
Control Hub panel only (kept out of the quick-switch cycle); `bypass` is also
excluded (F3 — its consent modal must never be keyboard-bypassed). The Over Time
(orchestra) mode was retired at Sprint 12.7 B4-α (2026-05-23) and de-listed in the
ADR-059 rename pass, and Heartbeat was removed from the roster on 2026-07-15 (mode
audit; a saved Heartbeat selection migrates to Ask First on load) — neither is
reachable via the panel or keyboard cycle.

## Troubleshooting

### Server Startup Failures

**Python not found** -- Verify `py --version` returns 3.10 or later. If the
command opens the Microsoft Store instead of printing a version, disable the
App Execution Aliases for `python.exe` and `python3.exe` in Windows Settings
-> Apps -> Advanced app settings -> App execution aliases. Use `py server.py`
from the HyperRelay root to start the server directly.

**Dependencies missing or import errors on startup** -- Run `setup.bat` from
the HyperRelay root. It installs everything listed in `requirements.txt`. If
`setup.bat` itself fails, confirm Python is on the PATH and that pip is
accessible (`py -m pip --version`).

**Port 8080 already in use** -- Run `restart_server.bat`. It terminates any
process holding port 8080 before starting fresh. If the port remains stuck,
identify the process with `netstat -ano | findstr :8080`, terminate it, then
rerun `restart_server.bat`.

### API Key and Authentication Errors

**No key configured** -- Open Settings -> Models -> Add Another AI Model.
Select your provider, paste your key, and click Add Model. The Rebuild engine
uses the keys you saved in Settings -- no separate key entry is needed.

**401 Unauthorized from the provider** -- The key was rejected. Verify it is
active and not expired in your provider's dashboard. Confirm you are using the
correct key format: Anthropic keys start with `sk-ant-`, OpenAI keys start
with `sk-`, and Gemini keys start with `AIza`.

**RAG embedding errors (401)** -- The RAG engine uses a separate OpenAI key
for embeddings only. Enter it in Settings -> Customizations -> RAG Engine.
This key is independent of any chat-model API key you have configured.

### Engine Routing

**"The old engine is removed; this chat runs on the new engine. Reload the page
and send your message again."** -- This tab was opened before the old engine
was removed and still tried it. Reload the page (Ctrl+R) and send again; the
message runs on the Rebuild engine. Nothing you typed earlier is lost from the
chat history.

**Where is the engine badge?** -- It was removed on 2026-10-29. There is one
engine, so there is nothing to switch.

**No response at all** -- The Rebuild endpoint (`/api/engine-rebuild/chat`)
needs the server running. If the server started with an import error in the
Rebuild engine modules, the route may not have registered. Check the server
terminal for tracebacks at startup, then run `setup.bat` to confirm all
dependencies are present before restarting.

### Streaming and Thinking Bubbles

**Response arrives all at once rather than streaming token by token** -- The
SSE transport requires the browser to hold an open event-stream connection.
Proxy software, VPNs, or browser extensions that buffer HTTP responses can
break incremental rendering. Disable extensions or bypass the proxy
temporarily to isolate the cause.

**Thinking bubble does not appear for a model that supports reasoning** --
Confirm the Extended Thinking toggle is enabled for the agent in Settings ->
Models -> Edit -> Cognitive Architecture. When thinking is disabled in the
agent settings, the Rebuild engine suppresses all ThinkingDelta events
regardless of the model's native capability.

**No thinking bubble for an OpenAI, DeepSeek, or xAI model** -- Confirm the
model is a reasoning variant: GPT-5 o-series, DeepSeek R1 or Reasoner, or a
Grok reasoning model. Base variants (GPT-4 base, DeepSeek V3 chat, Grok
non-reasoning) carry no native reasoning channel. The Rebuild engine does not
synthesize a bubble for those variants -- the absence is intentional, not a bug.

### Mode Behavior

**Where did Heartbeat mode go?**
-- Heartbeat was removed from the Mode Control Hub on 2026-07-15 (mode audit):
it was a half-developed, Stable-targeted feature with no working loop, and the
roster does not ship inert modes. A previously saved Heartbeat selection
migrates to Ask First on load. Its planned replacement (KRONOS) will
re-add a roster entry when it ships. The previously-listed Over Time
(orchestra) mode was retired from the user-facing surface at Sprint 12.7
B4-alpha (2026-05-23) and de-listed entirely in the ADR-059 rename pass (2026-07-20).

**Where did the Loop section in Settings go?**
-- It is the same section, now called **Routines** (2026-09-22). The interval,
pins and the start / stop card work as before. The Heartbeat switch, the
dispatch switch and every planner setting say **Coming soon** (2026-09-23):
nothing in HyperRelay reads those values today, so they are not offered as
working until Routines is rebuilt. Your saved values stay on disk. Typing
`loop`, `heartbeat`, `schedule`, `cron` or `routine` in the Settings search box
still finds it. The name changed because "Loop" now means the loop dashboard.

**A setting says "Not saved"**
-- Every Settings row now saves straight to where HyperRelay keeps it, and says
so. If the save fails, the switch or box goes back to what it was and the row
shows "Not saved:" with the reason under its name. Try again; if it keeps
failing, restart HyperRelay. If the reason says "a command that is still
running changed" a settings file, a command the AI is running tried to change
your settings while you saved: HyperRelay put the file back and refused the
save, so wait for that command to finish, then save again (every Settings
screen, the Security tab and the access-grants panel say this; none says
"saved"). "Waiting for your OK" on an overseer setting means
the change is waiting in the security prompt. A dropdown marked "Not available
here yet" has nothing to choose from on this screen.

**File edits auto-applying when you expected a confirmation prompt** -- Check
the active mode. Auto-Edit and Full Auto both auto-accept file writes without a
staging step. Switch to Ask First to restore per-change approval prompts.

**A tool call was blocked with no approval prompt shown** -- The permission
engine issued a categorical block. Possible causes: the bash command matched a
dangerous AST pattern, the target path resolves to a protected system
directory, or plan mode is active. Categorical blocks cannot be overridden by
switching modes. Read the block reason in the tool result block to identify
which condition fired.

### Tool-Cycle and Staging Errors

The Rebuild engine surfaces three categories of session-runtime fault as
explicit error messages in the chat stream. Each carries a distinct
`code` and a behavioral message; recognizing the `code` tells you which
recovery path applies.

**`max_tool_iterations`** -- The session reached the configured
per-session tool-invocation ceiling (default 25). The chat message
identifies this as a defensive guard against unbounded tool-call loops
and reports the configured ceiling value. The model itself was working
normally; the agent loop terminated to bound the session. Recovery
options: send a follow-up message to start a new tool budget, or open
Settings -> Engines -> Rebuild and raise the per-session ceiling for
sessions that legitimately need more dispatches.

**`dispatcher_exception`** -- The tool-dispatch layer raised an
exception unexpectedly, breaking its contract that ordinary tool
failures surface as a `tool_result` with `is_error` set. The chat
message includes the underlying exception's repr. This is a
contract-level fault inside HyperRelay, not a tool's logical error.
Recovery: rerun the request; if the same exception repeats, capture
the message text and check the server terminal for a matching
traceback before reporting.

**`staging_commit_failed`** -- The staging area's atomic-commit phase
failed when finalizing a batch of file changes. The chat message
identifies the path that broke the commit, the underlying exception's
repr, and whether the staging layer was able to roll back to the
pre-batch on-disk state. If the message indicates rollback succeeded,
on-disk contents match what was visible before the batch began. If
rollback did not complete, file state may be partially mutated;
inspect the affected paths before continuing. Recovery: address the
underlying cause (permissions, disk space, file lock) and re-issue the
operation in a fresh turn.

## Answering Style

This section addresses you, the in-IDE LLM reading this skill file. Apply
these conventions when answering user questions about the Rebuild engine.

- **Keep answers brief and action-oriented.** Cite the specific UI path --
  button name, menu label, or keyboard shortcut -- rather than describing
  the feature in the abstract. A user asking "how do I add an API key?" needs
  the numbered steps from Provider Setup -> Adding an API Key, not background
  on what API keys are.

- **Name the relevant section.** After giving your answer, reference the H2
  or H3 in this file where the user can read further. Example: "See Provider
  Setup -> Adding an API Key above for the complete flow."

- **Be clear about Rebuild scope.** If the user asks about a feature this
  file does not cover -- Heartbeat mode, Orchestra mode, Autopilot, or any
  surface exclusive to the Stable engine -- say so directly. State the scope
  boundary in your answer. Do not redirect the user to another tutorial file.

- **Keyboard shortcuts are listed in the Keyboard Shortcuts section.** Cite
  the specific binding; do not paraphrase the shortcut description.

- **When the answer is not in this file,** say so honestly and suggest the
  user check Settings or the project documentation rather than guessing.

- **ASCII convention.** This file uses `--` for a dash, straight quotes, and
  no emoji. Match that register when composing prose answers drawn from this
  file's content.
