"""
SRE Agent (Site Reliability Engineer Agent)
============================================
Specialized cheap model for summarization tasks.
Uses Gemini Flash for cost-effective, high-fidelity manifest generation.

Phase: 9.3
Author: HyperRelay Architect

Key Features:
- State Accumulation (UPDATE manifest, don't summarize)
- Rule of Immutability (preserve anchor points)
- Ghost Logic (delete thoughts, compress tools)
- 8000 token manifest cap with Tier 3 archival
"""

import asyncio
import os
import re
import json
from typing import Callable, Dict, List, Optional, Set
from datetime import datetime
from pathlib import Path

import google.generativeai as genai


# ════════════════════════════════════════════════════════════════
# SRE AGENT CONFIGURATION
# ════════════════════════════════════════════════════════════════

# Default SRE Model (cheapest, fastest for summarization)
DEFAULT_SRE_MODEL = "gemini-3-flash-preview"

# Available SRE models (for reference/validation)
AVAILABLE_SRE_MODELS = {
    "gemini-3-flash-preview": {
        "name": "Gemini 3 Flash Preview",
        "context": "1M",
        "price": "$0.50 / $3",
        "default": True
    },
    "gemini-3-pro-preview": {
        "name": "Gemini 3 Pro Preview",
        "context": "1M",
        "price": "$2-4 / $12-18"
    },
    "gemini-2.5-flash": {
        "name": "Gemini 2.5 Flash",
        "context": "1M",
        "price": "~$0.075/1M"
    },
    "gemini-2.0-flash": {
        "name": "Gemini 2.0 Flash",
        "context": "1M",
        "price": "~$0.075/1M"
    }
}


def _get_gemini_api_key() -> str:
    """Get Gemini API key from roster.json, config.json, or fallback sources.

    Key resolution order:
    1. roster.json → agent with is_summarizer flag (role-based selection from UI)
    2. roster.json → first Google-provider agent with a key
    3. config.json → external_ai.providers (legacy backward compat)
    4. TEMP/G.txt file fallback
    5. GOOGLE_API_KEY environment variable
    """
    relay_dir = Path(__file__).parent.parent.parent / "relay"
    config_path = relay_dir / "config.json"
    roster_path = relay_dir / "roster.json"

    if roster_path.exists():
        try:
            roster = json.loads(roster_path.read_text(encoding='utf-8-sig'))
            agents = roster.get("agents", [])

            # ── Priority 1: Agent designated as summarizer via role UI ──
            for agent in agents:
                if agent.get("is_summarizer") and agent.get("api_key") and agent.get("enabled", True):
                    print(f"🔑 [SRE Agent] Using API key from summarizer agent: {agent.get('name', agent.get('id'))}")
                    return agent["api_key"]

            # ── Priority 2: First Google-provider agent with a key ──
            for agent in agents:
                if agent.get("provider") == "google" and agent.get("api_key") and agent.get("enabled", True):
                    print(f"🔑 [SRE Agent] Using API key from roster agent: {agent.get('name', agent.get('id'))}")
                    return agent["api_key"]
        except Exception:
            pass

    # ── Priority 3: Legacy config.json → external_ai.providers ──
    if config_path.exists():
        try:
            config = json.loads(config_path.read_text(encoding='utf-8-sig'))
            providers = config.get("external_ai", {}).get("providers", {})
            for provider_key in ["gemini-3-pro", "gemini-2.5-flash", "gemini-2.5-pro"]:
                if provider_key in providers:
                    key = providers[provider_key].get("api_key", "")
                    if key:
                        print(f"🔑 [SRE Agent] Using API key from legacy config provider: {provider_key}")
                        return key
        except Exception:
            pass

    # ── Priority 4: TEMP/G.txt file fallback ──
    key_path = Path(__file__).parent.parent.parent / "TEMP" / "G.txt"
    if key_path.exists():
        return key_path.read_text().strip()

    # ── Priority 5: Environment variable ──
    return os.environ.get("GOOGLE_API_KEY", "")


def _get_sre_provider_from_config() -> str:
    """Read sre_provider from config.json summarizer block.

    Values:
      "auto"    — use active llm_callback if provided, else fall back to Gemini (default)
      "gemini"  — always use Gemini (legacy behavior)
      "active"  — always use llm_callback; fail loudly if not provided
    """
    config_path = Path(__file__).parent.parent.parent / "relay" / "config.json"
    try:
        if config_path.exists():
            config = json.loads(config_path.read_text(encoding='utf-8-sig'))
            return config.get("summarizer", {}).get("sre_provider", "auto")
    except Exception:
        pass
    return "auto"


def _get_sre_model_from_config() -> str:
    """Read SRE model from roster.json summarizer agent, then config.json fallback.

    Resolution order:
    1. roster.json → agent with is_summarizer flag → use that agent's model
    2. config.json → summarizer.model (legacy manual selection)
    3. DEFAULT_SRE_MODEL constant
    """
    relay_dir = Path(__file__).parent.parent.parent / "relay"
    roster_path = relay_dir / "roster.json"
    config_path = relay_dir / "config.json"

    # Priority 1: Summarizer agent's model from roster
    if roster_path.exists():
        try:
            roster = json.loads(roster_path.read_text(encoding='utf-8-sig'))
            for agent in roster.get("agents", []):
                if agent.get("is_summarizer") and agent.get("enabled", True):
                    model = agent.get("model", "")
                    if model:
                        print(f"🏛️ [SRE Config] Using model from summarizer agent: {model}")
                        return model
        except Exception:
            pass

    # Priority 2: Legacy config.json summarizer.model
    try:
        if config_path.exists():
            config = json.loads(config_path.read_text(encoding='utf-8-sig'))
            summarizer = config.get("summarizer", {})
            if summarizer.get("enabled", True):
                model = summarizer.get("model", DEFAULT_SRE_MODEL)
                if model in AVAILABLE_SRE_MODELS:
                    return model
    except Exception as e:
        print(f"⚠️ [SRE Config] Error reading config: {e}")
    
    return DEFAULT_SRE_MODEL


def is_summarizer_enabled() -> bool:
    """Check if summarizer is enabled in config."""
    config_path = Path(__file__).parent.parent.parent / "relay" / "config.json"
    try:
        if config_path.exists():
            config = json.loads(config_path.read_text())
            return config.get("summarizer", {}).get("enabled", True)
    except:
        pass
    return True


# Manifest size cap (8000 tokens ≈ 32000 chars)
MAX_MANIFEST_TOKENS = 8000
MAX_MANIFEST_CHARS = MAX_MANIFEST_TOKENS * 4

# Anchor Point patterns (MUST be preserved in manifest)
ANCHOR_PATTERNS = [
    r'[\w/\\]+\.(py|js|ts|html|css|json|md)',  # File paths
    r'#[0-9a-fA-F]{6}',                         # Hex colors
    r'[a-f0-9-]{36}',                           # UUIDs
    r'lines? \d+(-\d+)?',                       # Line ranges
    r'localhost:\d+',                           # Ports
    r'/api/[\w/]+',                             # API endpoints
    r'https?://[\S]+',                          # URLs
    r'\b[A-Z_]{3,}=\S+',                        # ENV vars
]


class SREAgent:
    """
    SRE Agent for background summarization tasks.
    Uses Gemini Flash to generate and update XML manifests.
    
    Implements:
    - State Accumulation (update, not recursive summarization)
    - Rule of Immutability (preserve technical identifiers)
    - 8000 token cap with Tier 3 archival
    - Configurable model selection via relay/config.json
    """
    
    def __init__(self):
        api_key = _get_gemini_api_key()
        if api_key:
            genai.configure(api_key=api_key)
        
        # Read model from config
        self.model_name = _get_sre_model_from_config()
        self.model = genai.GenerativeModel(self.model_name)
        
        model_info = AVAILABLE_SRE_MODELS.get(self.model_name, {})
        print(f"🏛️ [SRE Agent] Initialized with {self.model_name} ({model_info.get('price', 'unknown pricing')})")
    
    def _load_soul_data(self):
        """Load user profile from soul.json"""
        try:
            soul_path = Path('.pinpals/soul.json')
            if soul_path.exists():
                return json.loads(soul_path.read_text())
            return {}
        except Exception:
            return {}
    
    def _load_custom_sre_prompt(self) -> Optional[str]:
        """
        Load the user's selected custom SRE prompt from .pinpals/sre_prompts/.
        Returns the prompt content, or None if using default behavior.
        """
        try:
            # Get server root (where server.py lives)
            server_root = Path(__file__).parent.parent.parent
            pinpals_dir = server_root / '.pinpals'
            settings_path = pinpals_dir / 'settings.json'
            
            # Read selected prompt name from settings
            selected_prompt = 'default-1'
            if settings_path.exists():
                settings = json.loads(settings_path.read_text())
                selected_prompt = settings.get('selected_sre_prompt', 'default-1')
            
            # Load the prompt file
            prompts_dir = pinpals_dir / 'sre_prompts'
            prompt_path = prompts_dir / f"{selected_prompt}.txt"
            
            if prompt_path.exists():
                content = prompt_path.read_text(encoding='utf-8')
                print(f"📝 [SRE Agent] Using custom prompt: {selected_prompt}")
                return content
            else:
                print(f"⚠️ [SRE Agent] Prompt file not found: {prompt_path}")
                return None
                
        except Exception as e:
            print(f"⚠️ [SRE Agent] Error loading custom prompt: {e}")
            return None
    
    async def generate_manifest(
        self,
        old_messages: List[Dict],
        previous_manifest: Optional[str],
        goal: str,
        extracted_facts: List[str],
        checkpoint_number: int,
        active_model_name: Optional[str] = None,
        llm_callback: Optional[Callable] = None,
    ) -> str:
        """
        Generate or UPDATE a SESSION_MANIFEST.

        Uses State Accumulation: Updates the manifest, never summarizes it.

        CW-2: Model-agnostic routing.  sre_provider config controls which model runs:
          "auto"   — use llm_callback (active model) if provided, else Gemini
          "active" — always use llm_callback (raises if not provided)
          "gemini" — always use Gemini (legacy)

        CW-1: Gemini call is wrapped in asyncio.to_thread so it never blocks the
              event loop.

        CW-3: On ANY failure, re-raise immediately.  The orchestrator catches and
              returns CompactionResult(compacted=False, messages=original) so the
              user's context is never silently discarded.

        Args:
            old_messages: Messages to incorporate into manifest
            previous_manifest: Previous manifest to UPDATE (not replace)
            goal: User's original objective (immutable)
            extracted_facts: Technical facts to preserve (anchor points)
            checkpoint_number: Current checkpoint number
            active_model_name: The LLM model that wrote the assistant messages
            llm_callback: Optional async (prompt, context) -> str for active-model routing

        Returns:
            XML SESSION_MANIFEST string

        Raises:
            Exception: On any generation failure — caller must handle gracefully.
        """
        # Build the SRE prompt
        prompt = self._build_sre_prompt(
            old_messages,
            previous_manifest,
            goal,
            extracted_facts,
            checkpoint_number,
            active_model_name=active_model_name,
        )

        # ── CW-2: Resolve which model to use ─────────────────────────────
        sre_provider = _get_sre_provider_from_config()
        use_active = (
            sre_provider == "active"
            or (sre_provider == "auto" and llm_callback is not None)
        )

        if use_active and llm_callback is None:
            raise RuntimeError(
                "[SRE Agent] sre_provider='active' but no llm_callback was provided. "
                "Set sre_provider='gemini' or pass llm_callback from the request context."
            )

        try:
            if use_active:
                # Route through the active session model (same model as the conversation).
                # Produces higher-fidelity summaries — the model summarises its own output.
                print(f"🏛️ [SRE Agent] Using active model for manifest (checkpoint {checkpoint_number})")
                manifest = await llm_callback(prompt, {"type": "sre_compaction"})
            else:
                # CW-1: Run synchronous Gemini SDK in a thread — never block the event loop.
                print(f"🏛️ [SRE Agent] Using Gemini ({self.model_name}) for manifest (checkpoint {checkpoint_number})")
                response = await asyncio.to_thread(self.model.generate_content, prompt)
                manifest = response.text

            # Validate immutability (ensure no anchor points were lost)
            if previous_manifest:
                self._validate_immutability(previous_manifest, manifest, extracted_facts)

            # Check manifest size and trigger archival if needed
            manifest = self._manage_manifest_size(manifest, checkpoint_number)

            return manifest

        except Exception as e:
            # CW-3: Re-raise — never silently replace failed summary with a stub.
            # The orchestrator returns CompactionResult(compacted=False) so the
            # full original message history is preserved untouched.
            print(f"❌ [SRE Agent] generate_manifest failed (checkpoint {checkpoint_number}): {e}")
            raise
    
    def _build_sre_prompt(
        self,
        messages: List[Dict],
        previous_manifest: Optional[str],
        goal: str,
        facts: List[str],
        checkpoint_number: int,
        active_model_name: Optional[str] = None
    ) -> str:
        """Build the SRE prompt for manifest generation."""
        
        timestamp = datetime.now().isoformat()
        formatted_messages = self._format_messages_for_sre(messages)
        model_display = active_model_name or 'unknown model'
        
        # Load user profile from soul.json
        soul = self._load_soul_data()
        user_name = soul.get('name', 'User')
        preferences = soul.get('preferences', [])
        anti_patterns = soul.get('anti_patterns', [])
        
        # ══════════════════════════════════════════════════════════════
        # CUSTOM PROMPT SUPPORT: Check if user has selected a custom prompt
        # ══════════════════════════════════════════════════════════════
        custom_prompt = self._load_custom_sre_prompt()
        if custom_prompt:
            # Perform template variable substitution
            custom_prompt = custom_prompt.replace('{previous_manifest}', previous_manifest or '(No previous manifest)')
            custom_prompt = custom_prompt.replace('{formatted_messages}', formatted_messages)
            custom_prompt = custom_prompt.replace('{goal}', goal)
            custom_prompt = custom_prompt.replace('{extracted_facts}', json.dumps(facts[:20], indent=2))
            custom_prompt = custom_prompt.replace('{checkpoint_number}', str(checkpoint_number))
            custom_prompt = custom_prompt.replace('{timestamp}', timestamp)
            custom_prompt = custom_prompt.replace('{user_name}', user_name)
            custom_prompt = custom_prompt.replace('{soul_data}', json.dumps(soul, indent=2))
            custom_prompt = custom_prompt.replace('${user_profile_data}', json.dumps(soul, indent=2))
            custom_prompt = custom_prompt.replace('${goal}', goal)
            custom_prompt = custom_prompt.replace('${extracted_facts}', json.dumps(facts[:20], indent=2))
            custom_prompt = custom_prompt.replace('{active_model}', model_display)
            return custom_prompt
        
        # ══════════════════════════════════════════════════════════════
        # DEFAULT HARDCODED PROMPT (fallback when no custom prompt)
        # ══════════════════════════════════════════════════════════════
        
        # Build user profile section
        user_profile_section = f"""
## USER PROFILE
- Name: {user_name}
- Preferences: {', '.join(preferences) if preferences else 'None specified'}
- Anti-patterns (avoid): {', '.join(anti_patterns) if anti_patterns else 'None specified'}
"""

        # Build model identity section so SRE doesn't confuse discussed models with the active one
        model_identity_section = f"""
## CONTEXT METADATA
- Active AI model: {model_display}
- All messages with role "assistant" in the conversation below were written by **{model_display}**.
- IMPORTANT: The conversation may DISCUSS other AI models by name (e.g., "Grok", "GPT", "Claude"). Do NOT confuse models mentioned in conversation CONTENT with the model that WROTE the messages. The author is always {model_display}.
"""

        
        if previous_manifest:
            # STATE ACCUMULATION: Update existing manifest
            return f"""You are a Session Restoration Engineer (SRE). A NEW AI instance will read ONLY your manifest to resume this conversation. If you drop a detail, it is permanently lost. Write the manifest as if the reader has ZERO prior context.
{user_profile_section}
{model_identity_section}
## PREVIOUS MANIFEST (to MERGE INTO):
{previous_manifest}

## NEW CONVERSATION DATA (to incorporate):
{formatted_messages}

## GOAL (IMMUTABLE — preserve exactly as written):
{goal}

## ANCHOR POINTS (MUST appear verbatim in output):
{json.dumps(facts[:20], indent=2)}

## YOUR TASK
Merge the new conversation data into the existing manifest. The output must be a single updated manifest that a new AI can use to continue the session with full context.

## WHAT TO PRESERVE (ranked by priority)
1. **User's exact requests and instructions** — quote the user directly when possible
2. **All file paths, line numbers, function names, class names, variable names** — these are the AI's working memory
3. **Decisions made and WHY** — "We chose X over Y because Z"
4. **Error messages and how they were resolved** — exact error text, which fix worked
5. **Current task state** — what is done, what is in progress, what is next
6. **User preferences and corrections** — "user said always use tabs", "user wants TypeScript strict mode"
7. **Code changes** — which files were modified, what changed, current status
8. **Pending items** — anything mentioned but not yet addressed
9. **Blockers and failed approaches** — what was tried and didn't work (prevents repeating mistakes)

## COMPRESSION RULES
- **KEEP exact**: file paths, line numbers, error messages, function/variable names, user quotes, API endpoints, config values, command outputs that led to decisions
- **COMPRESS**: Long AI explanations → one-line summary of the conclusion. Tool call results → outcome only (e.g., "file written successfully", "test passed")
- **DROP**: AI thinking/reasoning blocks, pleasantries ("Sure, I'll help"), repeated information already in the manifest, verbose code listings (keep only the relevant lines with file:line references)
- **NEVER DROP**: Anything the user explicitly asked to remember, any "remember that..." requests, any user corrections

## MERGE RULES
1. **APPEND** new decisions to <LOGIC_LOG> — never remove old ones
2. **APPEND** new files to <CODE_STATE> — update status of existing files (e.g., "created" → "modified")
3. **REPLACE** <CURRENT_STATE> with the latest state from the new conversation data
4. **REPLACE** <ACTIVE_PULSE> with the current working context
5. **KEEP** all anchor points from both manifest and new data
6. The <GOAL> section is IMMUTABLE — copy it exactly from the previous manifest

## OUTPUT FORMAT
Return ONLY the updated XML manifest wrapped in <SESSION_MANIFEST> tags. No explanations, no preamble.

<SESSION_MANIFEST checkpoint="{checkpoint_number}" timestamp="{timestamp}">
  <USER_PROFILE>...</USER_PROFILE>
  <GOAL>exact user goal</GOAL>
  <CURRENT_STATE>
    <focus>current task</focus>
    <pending>items not yet done</pending>
    <last_action>last concrete thing completed</last_action>
  </CURRENT_STATE>
  <CODE_STATE>
    <file path="..." status="created|modified|deleted">what changed</file>
  </CODE_STATE>
  <LOGIC_LOG>
    <decision turn="N">decision and rationale</decision>
  </LOGIC_LOG>
  <ACTIVE_PULSE>
    <focus>exact current problem</focus>
    <context>key details the AI needs to know right now</context>
    <blocked_by>failed approaches (strikethrough resolved ones)</blocked_by>
  </ACTIVE_PULSE>
  <USER_REQUESTS>
    <request>things user explicitly asked to remember or always do</request>
  </USER_REQUESTS>
</SESSION_MANIFEST>
"""
        else:
            # INITIAL CREATION: First manifest
            return f"""You are a Session Restoration Engineer (SRE). A NEW AI instance will read ONLY your manifest to resume this conversation. If you drop a detail, it is permanently lost. Write the manifest as if the reader has ZERO prior context.
{user_profile_section}
{model_identity_section}
## GOAL
{goal if goal else 'Analyze the conversation to determine the user objective — quote the user directly'}

## CONVERSATION DATA:
{formatted_messages}

## ANCHOR POINTS (MUST appear verbatim in output):
{json.dumps(facts[:20], indent=2)}

## YOUR TASK
Read the entire conversation and create a manifest that captures everything a new AI would need to continue this session seamlessly. The new AI will see ONLY this manifest and the most recent messages — everything else is gone.

## WHAT TO EXTRACT (ranked by priority)
1. **User's exact goal** — what are they trying to accomplish? Quote them directly.
2. **All file paths, line numbers, function names, class names** — the AI's working memory
3. **Every decision made and why** — "Chose X over Y because Z"
4. **Every error encountered and its resolution** — exact error text + fix
5. **Current state** — what's done, what's in progress, what's next
6. **User preferences and corrections** — coding style, format preferences, explicit instructions
7. **All code changes** — which files, what changed, why
8. **Pending items** — anything mentioned but not yet done
9. **Failed approaches** — what was tried and didn't work (prevents repeating mistakes)
10. **Explicit user requests** — anything the user said to "remember", "always do", or "never do"

## COMPRESSION RULES
- **KEEP exact**: file paths, line numbers, error messages, function/variable names, user quotes, API endpoints, config values
- **COMPRESS**: Long AI explanations → one-line conclusion. Tool results → outcome only.
- **DROP**: AI reasoning/thinking blocks, pleasantries, repeated info, verbose code (keep file:line refs only)
- **NEVER DROP**: User instructions, corrections, "remember that" requests, explicit preferences

## OUTPUT FORMAT
Return ONLY the XML manifest. No explanations, no preamble, no markdown fencing.

<SESSION_MANIFEST checkpoint="{checkpoint_number}" timestamp="{timestamp}">
  <USER_PROFILE>
    <name>{user_name}</name>
    <preferences>{', '.join(preferences) if preferences else 'None specified'}</preferences>
    <anti_patterns>{', '.join(anti_patterns) if anti_patterns else 'None specified'}</anti_patterns>
  </USER_PROFILE>

  <GOAL>
    {goal if goal else '[Extract from conversation]'}
  </GOAL>

  <CURRENT_STATE>
    <focus>[Current task being worked on]</focus>
    <pending>[Items not yet addressed]</pending>
    <last_action>[Last concrete thing completed]</last_action>
  </CURRENT_STATE>

  <CODE_STATE>
    <file path="[path]" status="created|modified|deleted">[what changed and why]</file>
  </CODE_STATE>

  <LOGIC_LOG>
    <decision turn="[N]">[What was decided and the rationale]</decision>
  </LOGIC_LOG>

  <ACTIVE_PULSE>
    <focus>[Exact current problem being solved]</focus>
    <context>[Key technical details the AI needs right now]</context>
    <blocked_by>[Failed attempts — strikethrough resolved ones]</blocked_by>
  </ACTIVE_PULSE>

  <USER_REQUESTS>
    <request>[Things user explicitly asked to remember or always/never do]</request>
  </USER_REQUESTS>
</SESSION_MANIFEST>
"""
    
    def _format_messages_for_sre(self, messages: List[Dict]) -> str:
        """Format messages for SRE consumption, applying Ghost Logic."""
        formatted = []
        
        for i, msg in enumerate(messages):
            role = msg.get("role", "unknown")
            content = msg.get("content", "")
            msg_type = msg.get("type", "text")
            
            # GHOST LOGIC: Skip thought blocks
            if msg_type == "thought":
                continue
            
            # Convert content to string if it's a dict
            if isinstance(content, dict):
                content = json.dumps(content)
            elif not isinstance(content, str):
                content = str(content)
            
            # GHOST LOGIC: Compress tool results
            if msg_type == "tool_result":
                # Extract just the key outcome
                if len(content) > 500:
                    content = content[:500] + "... [truncated]"
            
            # Truncate content for prompt
            display_content = content[:1000] if len(content) > 1000 else content
            formatted.append(f"[Turn {i+1}] {role}: {display_content}")
        
        return "\n\n".join(formatted)
    
    def _validate_immutability(
        self,
        old_manifest: str,
        new_manifest: str,
        facts: List[str]
    ) -> None:
        """Ensure no anchor points were lost in update."""
        old_anchors = self._extract_anchors(old_manifest)
        new_anchors = self._extract_anchors(new_manifest)
        
        # Also check explicitly provided facts
        for fact in facts:
            if fact not in new_manifest:
                print(f"⚠️ [SRE Agent] Anchor point missing: {fact[:50]}...")
        
        removed = old_anchors - new_anchors
        if removed:
            print(f"⚠️ [SRE Agent] Anchor points removed (immutability violation): {len(removed)}")
            for anchor in list(removed)[:5]:
                print(f"   - {anchor}")
    
    def _extract_anchors(self, text: str) -> Set[str]:
        """Extract all anchor points from text."""
        anchors = set()
        for pattern in ANCHOR_PATTERNS:
            matches = re.findall(pattern, text)
            anchors.update(matches)
        return anchors
    
    def _manage_manifest_size(self, manifest: str, checkpoint_number: int) -> str:
        """
        Manage manifest size with 8000 token cap.
        If exceeded, archive old decisions to Tier 3.
        """
        if len(manifest) <= MAX_MANIFEST_CHARS:
            return manifest
        
        print(f"🔶 [SRE Agent] Manifest exceeds {MAX_MANIFEST_TOKENS} tokens, archiving old decisions...")
        
        # Extract and archive old decision entries
        decision_pattern = r'<decision turn="(\d+)"[^>]*>.*?</decision>'
        decisions = re.findall(decision_pattern, manifest, re.DOTALL)
        
        if len(decisions) > 20:
            # Keep only last 20 decisions
            old_decisions = decisions[:-20]
            
            # Add archive reference
            archive_ref = f'\n    <!-- Older decisions archived to checkpoint_{checkpoint_number - 1}.json -->\n'
            
            # Remove old decisions from manifest (simplified - in production, use proper XML parsing)
            for i, turn in enumerate(old_decisions):
                if i < len(old_decisions) - 20:
                    # Remove this decision
                    manifest = re.sub(
                        f'<decision turn="{turn}"[^>]*>.*?</decision>\n?',
                        '',
                        manifest,
                        count=1,
                        flags=re.DOTALL
                    )
            
            # Insert archive reference
            manifest = manifest.replace('<LOGIC_LOG>', f'<LOGIC_LOG>{archive_ref}')
        
        return manifest
    
    def _generate_fallback_manifest(
        self,
        goal: str,
        messages: List[Dict],
        checkpoint_number: int
    ) -> str:
        """Generate a basic fallback manifest if API call fails."""
        timestamp = datetime.now().isoformat()
        
        # Extract basic info
        file_mentions = set()
        for msg in messages:
            content = str(msg.get("content", ""))
            for pattern in [r'[\w/\\]+\.(py|js|ts|html|css|json)']:
                file_mentions.update(re.findall(pattern, content))
        
        files_xml = "\n    ".join([
            f'<file path="{f}" status="unknown">Mentioned in conversation</file>'
            for f in list(file_mentions)[:10]
        ])
        
        return f"""<SESSION_MANIFEST checkpoint="{checkpoint_number}" timestamp="{timestamp}">
  <GOAL>
    {goal}
  </GOAL>
  
  <CODE_STATE>
    {files_xml}
  </CODE_STATE>
  
  <LOGIC_LOG>
    <decision turn="0">Fallback manifest generated due to SRE error</decision>
  </LOGIC_LOG>
  
  <ACTIVE_PULSE>
    <focus>Continue with user's task</focus>
    <blocked_by></blocked_by>
  </ACTIVE_PULSE>
</SESSION_MANIFEST>"""


def extract_facts(messages: List[Dict]) -> List[str]:
    """
    Extract technical facts (anchor points) from messages.
    These MUST be preserved in all manifests.
    """
    facts = set()
    
    for msg in messages:
        content = msg.get("content", "")
        
        # Convert dict content to string
        if isinstance(content, dict):
            content = json.dumps(content)
        elif not isinstance(content, str):
            content = str(content)
        
        # Use finditer for all patterns to get full matches
        for pattern in ANCHOR_PATTERNS:
            for match in re.finditer(pattern, content):
                facts.add(match.group())
    
    return list(facts)


def apply_ghost_logic(messages: List[Dict]) -> List[Dict]:
    """
    Apply Ghost Logic filtering to messages.
    
    - DELETE: thought blocks (internal reasoning not needed)
    - COMPRESS: tool results (keep only outcomes)
    - KEEP: text blocks as "Decision Logs"
    """
    filtered = []
    
    for msg in messages:
        msg_type = msg.get("type", "text")
        
        # DELETE thoughts
        if msg_type == "thought":
            continue
        
        # COMPRESS tool results
        if msg_type == "tool_result":
            content = msg.get("content", "")
            if isinstance(content, str) and len(content) > 500:
                msg = msg.copy()
                msg["content"] = content[:500] + "\n... [output truncated for manifest]"
        
        filtered.append(msg)
    
    return filtered
