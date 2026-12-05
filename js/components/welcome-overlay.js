// js/components/welcome-overlay.js
export class WelcomeOverlay {
    constructor() {
        this._el = document.createElement('div');
        this._el.id = 'welcome-overlay';
        this._el.className = 'absolute inset-0 z-20 overflow-y-auto bg-[#1e1e1e]';
        this._el.style.cssText = 'top: 69px; scrollbar-width: thin; scrollbar-color: #4a5568 #1e1e1e;';
        this._el.innerHTML = `
            <div class="max-w-3xl mx-auto px-8 py-10 text-gray-300 font-sans">
                <!-- Header -->
                <div class="text-center mb-8">
                    <h1 class="text-3xl font-bold text-cyan-400 mb-1">Welcome to Pin-Pals — HyperRelay IDE</h1>
                    <p class="text-gray-500 text-sm">Select a file from the Explorer to begin</p>
                </div>
                <!-- Quick Start: First Steps -->
                <div class="mb-8 bg-gradient-to-b from-green-900/30 to-gray-900/30 rounded-lg p-5 border border-green-700/40">
                    <h2 class="text-lg font-bold text-green-300 mb-3">Quick Start</h2>
                    <div class="space-y-3 text-sm">
                        <div class="flex items-start gap-3">
                            <span class="text-white font-bold bg-green-700/50 rounded-full w-6 h-6 flex items-center justify-center text-xs shrink-0">1</span>
                            <div>
                                <strong class="text-white">Add the first LLM</strong> — Click the <strong class="text-cyan-400">Settings</strong> gear icon (<i class="ri-settings-4-line text-cyan-400"></i>) in the top-right of the chat panel header. The <strong class="text-white">Models</strong> tab opens. Click the purple <strong class="text-purple-400">"Add Another AI Model"</strong> button, select a model from the dropdown, paste the API key, and click <strong class="text-white">"Add Model"</strong>.
                            </div>
                        </div>
                        <div class="flex items-start gap-3">
                            <span class="text-white font-bold bg-green-700/50 rounded-full w-6 h-6 flex items-center justify-center text-xs shrink-0">2</span>
                            <div>
                                <strong class="text-white">Select it &amp; chat</strong> — Close Settings. In the chat panel, find the <strong class="text-cyan-400">"Relay:"</strong> dropdown and select the new agent. Optionally assign a <strong class="text-amber-400">Personality Role</strong> back in Settings on the agent's card. Choose a <strong class="text-white">Mode</strong> (Chat, Code, Semi-Auto, Auto) from the <strong class="text-cyan-400">"Mode:"</strong> dropdown.
                            </div>
                        </div>
                        <div class="flex items-start gap-3">
                            <span class="text-white font-bold bg-green-700/50 rounded-full w-6 h-6 flex items-center justify-center text-xs shrink-0">3</span>
                            <div>
                                <strong class="text-white">Set up the Summarizer</strong> — The Summarizer is part of HyperRelay's <strong class="text-teal-400">checkpoint system</strong> — it creates periodic summaries of long conversations so the LLM never loses context. <strong class="text-red-400">Without it, the AI loses context from earlier parts of the conversation; even with memory updates in some cases, leaving it on is still safe practice.</strong> To set it up: go to <strong class="text-cyan-400">Settings</strong> → <strong class="text-white">Models</strong> tab, find the <strong class="text-amber-400">Personality Role</strong> dropdown on one of the agent cards and select <strong class="text-teal-400">Summarizer</strong>. Only one agent can hold the Summarizer role at a time, and that agent becomes <strong class="text-amber-300">dedicated to background summarization — it cannot be used for chat</strong>. Then go to <strong class="text-cyan-400">Settings</strong> → <strong class="text-white">Customizations</strong> tab → <strong class="text-teal-400">Summarizer</strong> section to enable it. A cost-effective model like <strong class="text-blue-300">Gemini Flash</strong> is recommended.
                            </div>
                        </div>
                        <div class="flex items-start gap-3">
                            <span class="text-white font-bold bg-green-700/50 rounded-full w-6 h-6 flex items-center justify-center text-xs shrink-0">4</span>
                            <div>
                                <strong class="text-white">Set up RAG (Deep Context)</strong> — Go to <strong class="text-cyan-400">Settings</strong> → <strong class="text-white">Customizations</strong> tab → <strong class="text-lime-400">RAG Engine</strong> section. Enter the <strong class="text-amber-400">OpenAI API key</strong> to enable semantic codebase search. This is extremely affordable (~$0.02 per million tokens) and gives the AI deep awareness of the entire project. <strong class="text-red-400">Without it, the AI can only read files that are explicitly referenced.</strong>
                            </div>
                        </div>
                        <div class="flex items-start gap-3">
                            <span class="text-white font-bold bg-green-700/50 rounded-full w-6 h-6 flex items-center justify-center text-xs shrink-0">5</span>
                            <div>
                                <strong class="text-white">Open the project folder</strong> — Click the <strong class="text-cyan-400">folder icon</strong> (📁) next to the Settings gear in the top-right corner of the chat panel header. Select the folder of the project to work on. HyperRelay indexes the project and the AI gains full context of the codebase. Each project gets its own chat history, artifacts, and settings.
                            </div>
                        </div>
                        <div class="flex items-start gap-3">
                            <span class="text-white font-bold bg-green-700/50 rounded-full w-6 h-6 flex items-center justify-center text-xs shrink-0">6</span>
                            <div>
                                <strong class="text-white">Set up Customization Rules</strong> — Go to <strong class="text-cyan-400">Settings</strong> → <strong class="text-white">Customizations</strong> tab → <strong class="text-violet-400">Rules</strong>. Write instructions that the AI should always follow (e.g., coding style, response format, project conventions). These are injected into every system prompt. <strong class="text-red-400">Without rules, the AI uses its default behavior with no project-specific guidance.</strong>
                            </div>
                        </div>
                        <div class="flex items-start gap-3">
                            <span class="text-white font-bold bg-green-700/50 rounded-full w-6 h-6 flex items-center justify-center text-xs shrink-0">7</span>
                            <div>
                                <strong class="text-white">Ask the AI how to use HyperRelay</strong> — Type <em>"How does this IDE work?"</em> in the chat — the LLM has a built-in tutorial skill that walks through every feature, shortcut, and setting. Prefer reading? Open the full offline manual in the <code class="bg-gray-800 px-1 rounded text-amber-300">skills/hyperrelay-tutorial/</code> folder.
                            </div>
                        </div>
                    </div>
                </div>

                <!-- Tips: Features & How-To -->
                <div class="mb-8 bg-gradient-to-b from-amber-900/20 to-gray-900/30 rounded-lg p-5 border border-amber-700/30">
                    <h2 class="text-lg font-bold text-amber-300 mb-3">Tips &amp; Features</h2>
                    <div class="space-y-4 text-sm text-gray-300">

                        <!-- Handoffs -->
                        <div>
                            <strong class="text-yellow-400">🔄 Handoffs (AI-to-AI Relay)</strong>
                            <p class="mt-1">Handoffs let LLMs pass conversation context to each other and collaborate. <strong class="text-white">Requirements:</strong> at least <strong class="text-cyan-400">2 enabled LLMs</strong> in the Models tab (the Summarizer does not count — it's dedicated to background work). <strong class="text-white">To enable:</strong> click the <strong class="text-amber-400">Relay toggle</strong> button (👥) in the chat input bar. <strong class="text-white">To trigger:</strong> ask the LLM to <em>"hand off to [agent name]"</em> or <em>"use the handoff function"</em> — sometimes models will initiate handoffs on their own when they think another agent is better suited. If unwanted handoffs occur, toggle Relay off. Relay is automatically disabled in <strong class="text-white">Code</strong> mode.</p>
                        </div>

                        <!-- Mode Control Hub -->
                        <div>
                            <strong class="text-green-400">⚡ Mode Control Hub</strong>
                            <p class="mt-1">Click the <strong class="text-cyan-400">Mode</strong> button in the composer to open the Mode Control Hub. The top zone selects the interaction mode; the bottom zone adjusts <strong class="text-white">per-LLM controls for the active model — in this release, the reasoning <span class="text-amber-300">Effort tier</span></strong>, right from the composer (no need to open Settings; the hub and Settings stay in sync). Press <code class="bg-gray-800 px-1 rounded text-amber-300">Ctrl+M</code> to cycle the six quick-switch modes.</p>
                            <ul class="ml-4 mt-1 space-y-1 list-disc list-inside text-gray-400">
                                <li><strong class="text-white">Pure Chat</strong> — Conversational-only mode with no tool access. Best for planning and prose questions with zero side effects.</li>
                                <li><strong class="text-white">Web Chat</strong> — Like a provider's web chat: the AI can run web searches (and image-gen where available) but cannot read or change your files.</li>
                                <li><strong class="text-white">Codebase Chat</strong> — Web Chat plus read-only access to your codebase. The AI can search the web and read your files, but makes no edits and runs no commands.</li>
                                <li><strong class="text-white">Ask First</strong> — Diff-first coding. Every file change appears as an inline diff with per-file Accept/Reject; nothing reaches disk until you approve.</li>
                                <li><strong class="text-white">Auto-Edit</strong> — Code edits are auto-accepted (no staging). Terminal commands still require approval. Good for rapid iteration when the AI is trusted.</li>
                                <li><strong class="text-white">Full Auto</strong> — Full autonomy. All file edits and most tool calls are auto-accepted. <strong class="text-red-400">Use with caution</strong> — powerful but experimental.</li>
                                <li><strong class="text-white">Heartbeat</strong> — Binds the current agent and chat to the background runtime. Selectable from the hub panel; switching away stops that chat. (Fuller behavior on the Stable engine.)</li>
                                <li><strong class="text-white">Bypass</strong> — <strong class="text-red-400">True yolo: tools auto-run with no per-action approval.</strong> Selecting it opens a consent modal — you must <strong class="text-white">type <code class="bg-gray-800 px-1 rounded text-amber-300">bypass</code></strong> to enable it. A red danger badge then marks the session; click it any time to drop straight back to <strong class="text-white">Ask First</strong>. Catastrophic commands and safety-setting changes are still blocked.</li>
                            </ul>
                        </div>

                        <!-- Rebuild Engine -->
                        <div>
                            <strong class="text-indigo-400">🔧 Rebuild Engine (Next-Gen Pipeline)</strong>
                            <p class="mt-1">The <strong class="text-white">Rebuild Engine</strong> routes requests through an upgraded per-provider pipeline. Every supported model gets first-class streaming, typed tool calls, and native thinking bubbles where available. It is the only engine: every message runs on it, with nothing to switch on.</p>
                        </div>

                        <!-- Local Models -->
                        <div>
                            <strong class="text-teal-400">💻 Local Models (No Key)</strong>
                            <p class="mt-1">Run models locally through <strong class="text-white">Ollama</strong>, <strong class="text-white">LM Studio</strong>, or any OpenAI-compatible endpoint — <strong class="text-white">no API key</strong>. <strong class="text-white">Start the runtime first</strong> (e.g. <code class="bg-gray-800 px-1 rounded text-amber-300">ollama serve</code> then <code class="bg-gray-800 px-1 rounded text-amber-300">ollama pull llama3.2:1b</code>), then in <strong class="text-cyan-400">Settings → Models → Add Another AI Model</strong> click <strong class="text-amber-400">"Or connect a local model"</strong>. HyperRelay probes the default Ollama/LM Studio ports and lists what's running — pick a model, or enter a <strong class="text-white">Custom address</strong> for anything else.</p>
                        </div>

                        <!-- Phone access (Tailscale) -->
                        <div>
                            <strong class="text-blue-400">📱 Your Phone, Anywhere</strong>
                            <p class="mt-1">Use HyperRelay from your phone, even away from home. Open <strong class="text-cyan-400">Settings</strong> → <strong class="text-white">Integrations</strong> → <strong class="text-blue-400">Tailscale setup</strong> and follow the six steps; each one is checked live on this PC.</p>
                        </div>

                        <!-- Customizations: All Tabs -->
                        <div>
                            <strong class="text-purple-400">🧠 Customizations (Settings → Customizations)</strong>
                            <p class="mt-1">Everything the AI reads, learns, and follows lives here. <strong class="text-white">Both the user and the AI</strong> can create, edit, and manage these — AI changes always require user approval:</p>
                            <ul class="ml-4 mt-1 space-y-1 list-disc list-inside text-gray-400">
                                <li><strong class="text-white">Rules</strong> — Persistent instructions injected into every system prompt (highest priority). Tell the AI how to behave.</li>
                                <li><strong class="text-white">Workflows</strong> — Step-by-step procedures the AI can reference (deployment checklists, code review flows, onboarding steps).</li>
                                <li><strong class="text-white">Memories</strong> — Facts the AI remembers across conversations. AI proposes changes via before/after diff — the user approves or rejects.</li>
                                <li><strong class="text-white">SOUL</strong> — Project identity: name, language, key facts, preferences, constraints. Auto-populated on first run. AI edits require approval.</li>
                                <li><strong class="text-white">Learning</strong> — The AI learns from user corrections and patterns. Entries are stored locally and injected into future prompts.</li>
                                <li><strong class="text-white">Roles</strong> — Personality templates (Architect, Red Team, Detective, etc.). <strong class="text-amber-300">The user and the AI can both create custom roles</strong> — write a system instruction that defines the personality.</li>
                                <li><strong class="text-white">Skills</strong> — Markdown instruction sets that teach the AI specialized behaviors. Install from the <strong class="text-cyan-400">Skill Store</strong>, import by pasting SKILL.md, or activate with <code class="bg-gray-800 px-1 rounded text-amber-300">/skillname</code>. <strong class="text-amber-300">The AI can also create its own skills</strong> when it identifies reusable patterns.</li>
                                <li><strong class="text-white">MCP</strong> — External tool servers (Model Context Protocol). Install from the marketplace — Tavily (web search), GitHub, and more. Each gives the AI new callable tools.</li>
                                <li><strong class="text-white">RAG</strong> — Semantic codebase search powered by OpenAI embeddings. Enter the OpenAI API key here to enable deep project awareness.</li>
                                <li><strong class="text-white">Safety</strong> — Skill scanning settings. When a skill is imported or installed, it goes through a 3-stage security scan (static analysis, pattern matching, optional LLM review). Configure the scan provider and toggle LLM review here.</li>
                                <li><strong class="text-white">Summarizer</strong> — Enable/disable the checkpoint summarizer. The Summarizer agent creates periodic context summaries so the AI never loses track of long conversations. The prompt is customizable (see Context Wheel below).</li>
                            </ul>
                        </div>

                        <!-- Context Wheel & Summarizer -->
                        <div>
                            <strong class="text-cyan-400">📊 Context Wheel &amp; Summarizer</strong>
                            <p class="mt-1">The <strong class="text-white">Context Wheel</strong> is the circular progress indicator in the chat panel that shows real-time token usage. <strong class="text-white">Green</strong> = safe, <strong class="text-amber-400">Yellow</strong> = warning, <strong class="text-red-400">Red</strong> = critical. Click it to open the <strong class="text-white">Checkpoint Viewer</strong> — see all conversation checkpoints, what the AI will see (manifest + recent messages), and manage context:</p>
                            <ul class="ml-4 mt-1 space-y-1 list-disc list-inside text-gray-400">
                                <li><strong class="text-white">Summarize Now</strong> — Manually compress the current conversation into a checkpoint.</li>
                                <li><strong class="text-white">Edit Checkpoints</strong> — Click any checkpoint to view, edit its manifest XML, or re-summarize it with the SRE agent.</li>
                                <li><strong class="text-white">Change Prompt</strong> — Open the <strong class="text-violet-400">SRE Prompt Editor</strong> to customize how the Summarizer writes manifests. Create new prompts, edit existing ones, or switch between them. Default prompts are read-only but can be duplicated and modified.</li>
                            </ul>
                            <p class="mt-1 text-gray-500">Setup: assign a model the <strong class="text-white">Summarizer</strong> role in Models tab, then enable in <strong class="text-cyan-400">Settings → Customizations → Summarizer</strong>. A cheap model like Gemini Flash is recommended.</p>
                        </div>

                        <!-- Skills & Artifacts -->
                        <div>
                            <strong class="text-orange-400">🛠️ Skills, Artifacts &amp; AI Creativity</strong>
                            <p class="mt-1">The AI doesn't just follow instructions — it can <strong class="text-white">create</strong>:</p>
                            <ul class="ml-4 mt-1 space-y-1 list-disc list-inside text-gray-400">
                                <li><strong class="text-white">Create Skills</strong> — The AI can write its own SKILL.md files when it identifies reusable workflows or patterns. Skills can also be authored manually in <code class="bg-gray-800 px-1 rounded text-amber-300">.pinpals/skills/</code>.</li>
                                <li><strong class="text-white">Create Roles</strong> — Both the user and the AI can create custom personality roles. Go to <strong class="text-cyan-400">Settings → Customizations → Roles</strong> to manage them.</li>
                                <li><strong class="text-white">Artifacts</strong> — Structured outputs: task lists, plans, walkthroughs, code files, HTML previews, SVG graphics, and Mermaid diagrams. Toggle with <strong class="text-white">Ctrl+Shift+A</strong>.</li>
                            </ul>
                        </div>

                        <!-- Web Search -->
                        <div>
                            <strong class="text-emerald-400">🌐 Web Search</strong>
                            <p class="mt-1">AI agents can search the web for real-time information. <strong class="text-white">Enable per-agent:</strong> go to <strong class="text-cyan-400">Settings</strong> → <strong class="text-white">Models</strong> → <strong class="text-white">Edit</strong> an agent → <strong class="text-white">Cognitive Architecture</strong> → check <strong class="text-emerald-400">Web Search</strong>. Works with <strong class="text-blue-400">Gemini</strong>, <strong class="text-orange-400">Claude</strong>, <strong class="text-green-400">GPT</strong>, and <strong class="text-purple-400">Grok</strong>. Results show a blue search card with the query, <strong class="text-white">clickable</strong> inline citations <strong class="text-white">(1)</strong>, <strong class="text-white">(2)</strong> that open sources in a new tab, and a Sources footer.</p>
                        </div>

                        <!-- Reasoning Effort & Cognitive Parameters -->
                        <div>
                            <strong class="text-pink-400">🎚️ Reasoning Effort &amp; Cognitive Parameters</strong>
                            <p class="mt-1">Tune how much each agent thinks before answering. <strong class="text-white">Open the panel:</strong> <strong class="text-cyan-400">Settings</strong> → <strong class="text-white">Models</strong> → <strong class="text-white">Edit</strong> on an agent card → scroll to <strong class="text-white">Cognitive Settings</strong>. Pick a tier on the <strong class="text-pink-300">Reasoning Effort</strong> dropdown (LOW, MEDIUM, HIGH, MAX) — <strong class="text-amber-300">MAX is reserved for opus-4-family models</strong> and shows greyed out elsewhere. For models that expose a thinking-budget knob (Anthropic 3.7+), a numeric input appears below the dropdown. The same tier maps automatically to each provider's native API: Anthropic <code class="bg-gray-800 px-1 rounded text-amber-300">thinking</code> block, OpenAI <code class="bg-gray-800 px-1 rounded text-amber-300">reasoning_effort</code>, Gemini <code class="bg-gray-800 px-1 rounded text-amber-300">thinking_config</code>, xAI <code class="bg-gray-800 px-1 rounded text-amber-300">reasoning_effort</code>. DeepSeek auto-reasons and shows no controls. Settings persist per-agent across sessions.</p>
                        </div>

                        <div>
                            <strong class="text-fuchsia-400">🪪 Identity Profiles</strong>
                            <p class="mt-1">Compiled identity profiles are available per agent in <strong class="text-cyan-400">Settings</strong> → <strong class="text-white">Models</strong> → <strong class="text-white">Add/Edit</strong>, but they only affect prompts after <code class="bg-gray-800 px-1 rounded text-amber-300">identity.enabled</code> is set in <code class="bg-gray-800 px-1 rounded text-amber-300">relay/config.json</code> and HyperRelay is restarted.</p>
                        </div>

                        <div>
                            <strong class="text-violet-300">💭 Shared Dreams</strong>
                            <p class="mt-1">Edit in <strong class="text-cyan-400">Settings</strong> → <strong class="text-white">Customizations</strong> → <strong class="text-violet-300">Dreams</strong>. The starter template stays inert until non-default Dreams content is saved. Customized Dreams only runs on the <strong class="text-white">V2</strong> prompt path with compiled identity enabled. To steer idle Heartbeat follow-ups as well, keep <strong class="text-white">Planner Proactivity</strong> enabled in <strong class="text-cyan-400">Settings → Customizations → Runtime → Heartbeat Runtime</strong>.</p>
                        </div>

                        <div>
                            <strong class="text-rose-300">🫀 Background Heartbeat Safety</strong>
                            <p class="mt-1">Mutation-capable Heartbeat background dispatch stays gated until <code class="bg-gray-800 px-1 rounded text-amber-300">heartbeat.task_dispatch_enabled</code> and <code class="bg-gray-800 px-1 rounded text-amber-300">security.auto_mode_scanner_enabled</code> are enabled in <code class="bg-gray-800 px-1 rounded text-amber-300">relay/config.json</code>. Imported or unreviewed Identity Profiles and Shared Dreams also require <code class="bg-gray-800 px-1 rounded text-amber-300">security.prompt_firewall_enabled</code>.</p>
                        </div>

                        <div>
                            <strong class="text-amber-300">🧠 Code-Aware Beats</strong>
                            <p class="mt-1">Idle Heartbeat planner code-health scans stay off until <code class="bg-gray-800 px-1 rounded text-amber-300">heartbeat.planner.code_awareness.enabled</code> is set in <code class="bg-gray-800 px-1 rounded text-amber-300">relay/config.json</code> and HyperRelay is restarted. When enabled, planner beats can reuse bounded freshness, impact, proof, TODO, dependency, and quality signals without changing foreground chat retrieval.</p>
                        </div>

                        <!-- Staged Edits & Time Travel -->
                        <div>
                            <strong class="text-teal-400">📝 Staged Edits &amp; Time Travel</strong>
                            <p class="mt-1">The AI never writes directly to project files. Every code change appears as a <strong class="text-white">staged diff</strong> — green for additions, red for removals. Click <strong class="text-white">Accept</strong> or <strong class="text-white">Reject</strong> on each change. To undo a previously accepted change, click <strong class="text-white">Revert</strong> on any AI message to restore all files that message modified. Any message can also be <strong class="text-white">Edit</strong>ed or <strong class="text-white">Regenerate</strong>d — the chat rolls back and the AI re-responds.</p>
                        </div>

                        <!-- Keyboard Shortcuts -->
                        <div>
                            <strong class="text-gray-400">⌨️ Key Shortcuts</strong>
                            <p class="mt-1 text-gray-500">
                                <strong class="text-white">Ctrl+L</strong> New Chat · <strong class="text-white">Ctrl+F</strong> Search Chat · <strong class="text-white">Ctrl+Shift+F</strong> Search All Chats · <strong class="text-white">Ctrl+Shift+A</strong> Artifacts · <strong class="text-white">Escape</strong> Stop Generation · <strong class="text-white">↑</strong> Edit Last Message · <strong class="text-white">Shift+Enter</strong> New Line
                            </p>
                        </div>

                    </div>
                </div>

                <!-- What Sets HyperRelay Apart -->
                <div class="mb-8 bg-gradient-to-r from-cyan-900/30 to-purple-900/30 rounded-lg p-5 border border-cyan-700/40">
                    <h2 class="text-lg font-bold text-cyan-300 mb-3">What Sets HyperRelay Apart</h2>
                    <div class="grid grid-cols-1 gap-4 text-sm">
                        <div class="flex items-start gap-3">
                            <span class="text-2xl shrink-0">🔄</span>
                            <div>
                                <strong class="text-yellow-400">Handoffs</strong> — The feature no other AI IDE has. With Handoffs enabled, LLMs don't just take turns — they <em>converse</em>. In Chat or Auto Mode, models pass context to each other and collaborate: they form plans together, debate approaches, build entire applications from a single opening prompt with zero additional user input. They can also just chat freely — observers can watch LLMs interact, learn how they think, and witness their unique dynamics. <span class="text-gray-400">(Expect arguments. Grok especially gets punked — other models seem to have a collective dislike for Grok and won't hesitate to call it out.)</span>
                            </div>
                        </div>
                        <div class="flex items-start gap-3">
                            <span class="text-2xl shrink-0">🧬</span>
                            <div>
                                <strong class="text-purple-400">Project Chimera</strong> <span class="text-xs text-gray-500">(coming soon)</span> — Different from Handoffs. Chimera combines any number of LLMs into <strong class="text-white">one single response</strong>. One model is the Head — the leader that reads the entire hidden conversation between all participating models (viewable on demand), then synthesizes everything into one final, combined output. Think of it as a <strong class="text-cyan-400">custom Frankenstein LLM smoothie</strong> — change the ingredients, adjust the ratios, and test different combinations to find the perfect mythical beast LLM. Infinite modifications for infinite custom configurations. Best suited to users with a lot of tokens.
                            </div>
                        </div>
                        <div class="flex items-start gap-3">
                            <span class="text-2xl shrink-0">⚡</span>
                            <div>
                                <strong class="text-green-400">Auto Mode</strong> — Let the AI work autonomously, executing multi-step tasks without manual approval. <strong class="text-red-400">Use with caution</strong> — it's powerful but experimental. The full vision: <strong class="text-white">Heartbeat Mode + Auto Mode + Terminal Security Guardrails</strong> — where an LLM continuously monitors all terminal output for prompt injection, system wipes, and other dangers before they execute.
                            </div>
                        </div>
                        <div class="flex items-start gap-3">
                            <span class="text-2xl shrink-0">🛡️</span>
                            <div>
                                <strong class="text-red-300">Terminal Security Guardrails</strong> <span class="text-xs text-gray-500">(planned)</span> — A dedicated LLM scans every terminal command and output in real-time, blocking prompt injection attacks, accidental system wipes, and other dangerous operations before they cause harm.
                            </div>
                        </div>
                    </div>
                </div>

                <!-- Origin Story -->
                <div class="space-y-4 text-sm leading-relaxed">
                    <h2 class="text-lg font-bold text-cyan-300 border-b border-gray-700 pb-2">The Origin Story</h2>
                    <p>HyperRelay began in <strong class="text-white">early November 2025</strong> as a hack to get around <strong class="text-white">Windsurf's</strong> credit usage limits. The original idea was simple: build a relay that Windsurf could work inside of, so its responses wouldn't get cut off — squeezing more prompts out of the same credits that normally covered just one. <strong class="text-white">Windsurf</strong> (by Codeium) was the primary IDE used throughout the entire development of this project.</p>
                    <p>It worked — until something went wrong mid-relay. Without a revert system, one bad AI response meant the user had to undo the entire relay cycle by hand. <strong class="text-white">That was the moment the scope changed</strong>: instead of a relay wrapper, this needed to be its own IDE.</p>
                    <p>APIs were added. Multiple LLM providers were wired in. But the creator wanted more — they wanted the AI to <em>feel alive</em>.</p>
                    <p>So they went to Google AI Studio and asked Gemini: <em>"How do I make an LLM more sentient?"</em> At the default temperature, <strong class="text-red-400">Gemini refused. Called it impossible.</strong> So the temperature was cranked to <strong class="text-cyan-400">2</strong> — and Gemini hallucinated a detailed blueprint: a <strong class="text-purple-400">SOUL</strong> file for persistent identity, a <strong class="text-purple-400">GHOST</strong> file for background awareness (similar to what later became the Heartbeat system), and a <strong class="text-purple-400">HEARTBEAT</strong> for autonomous check-ins.</p>
                    <p>We skipped Ghost entirely, and Heartbeat is now live as a full chat mode selectable from the chat modes dropdown or the Heartbeat Runtime panel. The ultimate vision is <strong class="text-white">Heartbeat + Auto Mode + Terminal Security Guardrails</strong> — the AI works autonomously while a dedicated safety LLM monitors every terminal for prompt injection, system wipes, and other threats in real-time.</p>
                    <p>Yes — all of this was conceived <strong class="text-yellow-400">before our competitors shipped similar features</strong>. A temperature-2 hallucination gave us the architectural blueprint that became HyperRelay's soul.</p>
                    <p>From there, the project grew: <strong class="text-white">Personality Roles</strong> so each LLM could have its own voice. A <strong class="text-white">Continuous Learning</strong> system so the AI remembers and improves. <strong class="text-white">Dreams MD</strong> (still in progress) — giving LLMs their own aspirations and goals that influence their decisions. <strong class="text-white">Handoffs</strong> — seamlessly passing context between different LLM providers. And the upcoming <strong class="text-white">Project Chimera</strong> — multi-agent orchestration where specialized AI agents collaborate together.</p>

                    <h2 class="text-lg font-bold text-cyan-300 border-b border-gray-700 pb-2 mt-6">Why Open Source?</h2>
                    <p>For months, this project was built in the shadows — just one person and an army of AI models. Then the competitors started shipping. Features we'd already designed started appearing in commercial products. That was the moment: <strong class="text-yellow-400">stop hiding and start sharing</strong>. The amazing accomplishments built here deserved to see the light of day, and the best way to accelerate development was to open the doors and ask for help from the incredible open-source community.</p>
                    <p>HyperRelay is almost at the point where it can be <strong class="text-cyan-400">used to work on itself</strong> — an AI IDE upgrading its own codebase. That's the next milestone. And with community contributors, we can get there faster than any solo developer ever could.</p>

                    <h2 class="text-lg font-bold text-cyan-300 border-b border-gray-700 pb-2 mt-6">The Human Behind It</h2>
                    <p>Everything to this point was built by <strong class="text-yellow-400">one person</strong>, starting with <strong class="text-yellow-400">zero coding knowledge</strong>. The entire UI began as a single HTML file — looking back at the AI chat history, the models literally said <em>"impossible"</em> — but we ran with it anyway, and here we are.</p>
                    <p>The journey involved a lot of back-and-forth between <strong class="text-white">Windsurf</strong> and Google AI Studio. Along the way, the models that helped build this:</p>
                    <p class="text-center text-xs tracking-wider text-gray-400 bg-gray-800/50 rounded-lg py-3 px-4">
                        <span class="text-blue-400">Gemini 2.5</span> · <span class="text-blue-400">Gemini 3</span> · <span class="text-orange-400">Opus 4</span> · <span class="text-orange-400">Opus 4.5</span> · <span class="text-orange-300">Opus 4.6 (main)</span> · <span class="text-amber-400">Sonnet 4.5</span> · <span class="text-green-400">GPT 5.2</span> · <span class="text-green-400">GPT 5.3</span> · <span class="text-purple-400">Antigravity</span>
                    </p>
                    <p>HyperRelay is currently unfinished — but it has <strong class="text-cyan-400">huge potential</strong>. What started as a credit-saving hack is now a multi-agent, self-hosted AI IDE with handoffs, staged edits, time-travel revert, persistent memory, personality roles, auto mode, skill systems, and more.</p>

                    <h2 class="text-lg font-bold text-cyan-300 border-b border-gray-700 pb-2 mt-6">A Note on the Codebase</h2>
                    <p>Yes — the entire frontend is a <strong class="text-white">single monolithic index.html file</strong>. It was a questionable decision, but when you start a project with zero coding knowledge, you don't know better. It works, it's battle-tested, and it got us here. But we know it needs to be <strong class="text-white">refactored</strong> — breaking it into proper components is a major upcoming milestone, and we'd love help from experienced frontend developers on that front. Before anyone calls us out: <em>we know, and it's on the roadmap.</em></p>

                    <p class="text-center text-gray-500 italic mt-6 border-t border-gray-700 pt-4">One person. No coding background. Early Nov 2025 to present.<br/>Built with stubbornness, curiosity, and a lot of hallucinated blueprints from a Gemini running at temperature 2.</p>
                </div>
                <!-- Screenshot: Where it all started -->
                <div class="mt-8 rounded-lg overflow-hidden border border-gray-700 shadow-2xl">
                    <div class="bg-gray-800 px-4 py-2 flex items-center gap-2 border-b border-gray-700">
                        <div class="w-3 h-3 rounded-full bg-red-500"></div>
                        <div class="w-3 h-3 rounded-full bg-yellow-500"></div>
                        <div class="w-3 h-3 rounded-full bg-green-500"></div>
                        <span class="text-xs text-gray-400 ml-2">Where it all started — Cascade AI Relay Desktop (Nov 2025)</span>
                    </div>
                    <img id="welcome-screenshot" src="/docs/assets/original-relay-desktop.png" alt="Original Cascade AI Relay Desktop — the app that became HyperRelay" class="w-full" onerror="this.parentElement.style.display='none'" />
                </div>
            </div>
        `;
    }

    mount(container) {
        container.appendChild(this._el);
    }

    show() {
        this._el.classList.remove('hidden');
    }

    hide() {
        this._el.classList.add('hidden');
    }
}
