<p align="center"><img src="assets/logo.png" alt="HyperRelay" width="120"></p>

<h1 align="center">HyperRelay</h1>

<p align="center"><b>A self-hosted AI coding IDE that works with every major model provider, from your desktop or your phone.</b></p>

---

HyperRelay is a full coding IDE that runs in your browser and on your own machine. You get one editor and one chat for
Anthropic, Google, OpenAI, xAI, DeepSeek, Azure OpenAI and local models, so you can pick the right model for each task
without switching tools. Your phone works as a remote control: start a task on the desktop, check it from the couch,
and both screens stay in step.

It is built for two kinds of people at once: a beginner who wants good defaults and plain words, and a professional who
wants full control.

## What it does

**Many providers, one IDE**
- Anthropic, Google (Gemini and Vertex AI), OpenAI, Azure OpenAI, xAI, DeepSeek, and local models through Ollama.
- Each model's abilities (reasoning, tool use, caching, image input) come from a capability profile, never a
  hard-coded list of names. A model released tomorrow works safely on day one.
- **Team chat:** several models can work in one conversation, each seeing what the others said, with turns labelled.
- **Key pools:** add several keys for one provider and HyperRelay rotates between them when one hits its limit.
- Prompt caching is on by default, with per-provider cache reporting so you can see what it saves.

**An agent you can trust with your machine**
- The AI edits files, runs commands and searches your code, inside a **safety layer** of about 40 modules:
  - permission walls, protected and secret paths, and outbound-network checks;
  - a shell command parser for both Bash and PowerShell that works out what a command will actually do before it runs.
- **Plan mode, staged edits and revert:** see what the AI will change, take back any turn, and undo a compaction.
- **Long sessions:** automatic compaction and micro-compaction keep long conversations inside the model's context window
  without losing the thread.

**Desktop and phone, as one**
- A chat-first phone layout like a native app: the conversation fills the screen, with the files, models and settings
  in a bottom bar.
- **Live sync:** the same chat open on the phone and the desktop shows the same state, including a reply as it streams.
- Safe phone access: a phone pairing flow, and a folder picker that opens on the device you are holding.

**Make it yours**
- Personas and roles: give each model a role and a working style, and change them in the app.
- MCP support for external tool servers, built-in skills, and a codebase index (RAG) for questions about large projects.

## Under the hood

| | |
|---|---|
| Server | Python: one rebuilt engine (`server/engine_rebuild/`, about 190 modules) and HTTP routes |
| Front end | Plain JavaScript components and CSS, no framework, built so phone and desktop share one code base |
| Tests | About 13,900 automated tests: unit tests, plus browser tests that drive the real app at desktop and phone widths |
| Size | About 350,000 lines of application code |

Every change is checked against the edge cases a real user would hit before it ships: two devices, a page left open
overnight, an unknown model, a failure halfway through, an undo.

## Running it

You need Python 3.10 or newer.

1. Install the dependencies: `pip install -r requirements.txt`. On Windows, `setup.bat` does this for you.
2. Start the server: run `restart_server.bat` on Windows, or `python server.py` on any system.
3. Open http://localhost:8080.
4. Bring your own keys: open **Settings → API keys** and add a key for each provider you use. Keys stay on your machine.

### Using it from your phone

`Start_IDE_For_Phone_EXPOSED.bat` opens the server to your local network so a phone on the same wifi can reach it.
Anyone on that network can then reach it too, so use it only on a network you trust.

## Project status

HyperRelay is in active development, mostly in a private repository. This public repository mirrors it and is
refreshed from time to time. Some developer tooling and internal tests are not mirrored, so a few tests here need
files that are not included.

## License

GNU Affero General Public License v3.0 (AGPL-3.0). See [LICENSE](LICENSE).
