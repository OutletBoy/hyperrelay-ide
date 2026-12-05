"""
Lightweight one-shot LLM caller for internal system tasks (skill scanning, etc.).

Decoupled from the heavy LLMBridge (streaming, tools, multi-turn).
Supports OpenAI-compatible, Anthropic, and Google Gemini APIs.

All functions are pure — no class state, no singletons.
"""

import json
import urllib.request
import urllib.error
from typing import Any, Dict, Optional


# ════════════════════════════════════════════════════════════════
# PROVIDER DETECTION
# ════════════════════════════════════════════════════════════════

def _detect_provider(base_url: str) -> str:
    """Detect API provider from base_url. Returns 'openai' | 'anthropic' | 'gemini'."""
    url = (base_url or "").lower()
    if "anthropic" in url:
        return "anthropic"
    if "generativelanguage.googleapis.com" in url:
        return "gemini"
    # Default: OpenAI-compatible (covers OpenAI, DeepSeek, XAI, etc.)
    return "openai"


# ════════════════════════════════════════════════════════════════
# PROVIDER-SPECIFIC CALLERS
# ════════════════════════════════════════════════════════════════

def _is_responses_api_model(model: str) -> bool:
    """Check if a model requires the OpenAI Responses API (GPT-5.1+)."""
    m = (model or "").lower()
    return "gpt-5.1" in m or "gpt-5.2" in m


def _call_openai_responses(api_key: str, base_url: str, model: str, system_prompt: str, user_prompt: str, max_tokens: int) -> str:
    """One-shot call to OpenAI Responses API (GPT-5.1 / GPT-5.2)."""
    url = f"{base_url.rstrip('/')}/responses"
    payload: Dict[str, Any] = {
        "model": model,
        "instructions": system_prompt,
        "input": user_prompt,
        "max_output_tokens": max_tokens,
        "temperature": 0.1,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    # Responses API returns output array with message items
    output = data.get("output", [])
    texts = []
    for item in output:
        if item.get("type") == "message":
            for block in item.get("content", []):
                if block.get("type") == "output_text":
                    texts.append(block.get("text", ""))
    if not texts:
        # Fallback: check top-level output_text
        if data.get("output_text"):
            return data["output_text"].strip()
        raise ValueError("No output text in OpenAI Responses API response")
    return "\n".join(texts).strip()


def _call_openai_chat(api_key: str, base_url: str, model: str, system_prompt: str, user_prompt: str, max_tokens: int) -> str:
    """One-shot call to OpenAI-compatible Chat Completions API."""
    url = f"{base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "max_tokens": max_tokens,
        "temperature": 0.1,
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    choices = data.get("choices", [])
    if not choices:
        raise ValueError("No choices in OpenAI Chat Completions response")
    return choices[0].get("message", {}).get("content", "").strip()


def _call_openai(api_key: str, base_url: str, model: str, system_prompt: str, user_prompt: str, max_tokens: int) -> str:
    """One-shot call to OpenAI — auto-routes between Responses API (GPT-5.x) and Chat Completions."""
    if _is_responses_api_model(model):
        return _call_openai_responses(api_key, base_url, model, system_prompt, user_prompt, max_tokens)
    return _call_openai_chat(api_key, base_url, model, system_prompt, user_prompt, max_tokens)


def _call_anthropic(api_key: str, model: str, system_prompt: str, user_prompt: str, max_tokens: int) -> str:
    """One-shot call to Anthropic Messages API."""
    url = "https://api.anthropic.com/v1/messages"
    payload = {
        "model": model,
        "max_tokens": max_tokens,
        "system": system_prompt,
        "messages": [
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.1,
    }
    headers = {
        "Content-Type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    content_blocks = data.get("content", [])
    if not content_blocks:
        raise ValueError("No content blocks in Anthropic response")
    # Extract text from content blocks
    texts = [b.get("text", "") for b in content_blocks if b.get("type") == "text"]
    return "\n".join(texts).strip()


def _call_gemini(api_key: str, model: str, system_prompt: str, user_prompt: str, max_tokens: int) -> str:
    """One-shot call to Google Gemini generateContent API."""
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
    payload: Dict[str, Any] = {
        "contents": [
            {"role": "user", "parts": [{"text": user_prompt}]},
        ],
        "generationConfig": {
            "maxOutputTokens": max_tokens,
            "temperature": 0.1,
        },
    }
    # System instruction (supported by Gemini 1.5+)
    if system_prompt:
        payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}
    headers = {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    candidates = data.get("candidates", [])
    if not candidates:
        raise ValueError("No candidates in Gemini response")
    parts = candidates[0].get("content", {}).get("parts", [])
    texts = [p.get("text", "") for p in parts]
    return "\n".join(texts).strip()


# ════════════════════════════════════════════════════════════════
# PUBLIC API
# ════════════════════════════════════════════════════════════════

def llm_oneshot(
    api_key: str,
    base_url: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    max_tokens: int = 512,
) -> str:
    """
    Make a single LLM call and return the text response.

    Automatically detects provider (OpenAI, Anthropic, Gemini) from base_url.
    Raises on failure (caller should handle gracefully).

    Args:
        api_key: API key for the provider
        base_url: Provider base URL (used for provider detection)
        model: Model identifier
        system_prompt: System-level instructions
        user_prompt: User message content
        max_tokens: Maximum response tokens (default 512)

    Returns:
        The LLM's text response, stripped of whitespace.
    """
    if not api_key:
        raise ValueError("API key is required for LLM one-shot call")
    if not model:
        raise ValueError("Model name is required for LLM one-shot call")

    provider = _detect_provider(base_url)

    if provider == "anthropic":
        return _call_anthropic(api_key, model, system_prompt, user_prompt, max_tokens)
    elif provider == "gemini":
        return _call_gemini(api_key, model, system_prompt, user_prompt, max_tokens)
    else:
        return _call_openai(api_key, base_url, model, system_prompt, user_prompt, max_tokens)


def _provider_to_base_url(provider: str) -> str:
    """Map a roster agent provider type to its default API base URL."""
    mapping = {
        "google": "https://generativelanguage.googleapis.com/v1beta",
        "openai": "https://api.openai.com/v1",
        "anthropic": "https://api.anthropic.com",
        "deepseek": "https://api.deepseek.com/v1",
        "xai": "https://api.x.ai/v1",
    }
    return mapping.get(provider, "")


def get_scan_provider_config(config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    Extract the LLM provider config for skill scanning from relay config.

    Key resolution order:
    1. config.json → external_ai.providers (legacy, if scan_provider_id matches)
    2. roster.json → matching agent by scan_provider_id
    3. config.json → first enabled legacy provider with an API key
    4. roster.json → first enabled agent with an API key

    Returns dict with keys: api_key, base_url, model, display_name
    or None if no suitable provider is found.
    """
    from pathlib import Path

    security = config.get("security", {})
    scanning = security.get("skill_scanning", {})

    # Check if LLM scanning is enabled
    if not scanning.get("stage3_llm_review_enabled", True):
        print("⏭️ [LLM Oneshot] Stage 3 disabled in config")
        return None

    scan_provider_id = scanning.get("scan_provider_id", "")
    providers = config.get("external_ai", {}).get("providers", {})

    # Load roster.json for agent-based key lookup
    roster_agents = []
    relay_dir = Path(__file__).parent.parent.parent / "relay"
    roster_path = relay_dir / "roster.json"
    if roster_path.exists():
        try:
            roster = json.loads(roster_path.read_text(encoding='utf-8-sig'))
            roster_agents = roster.get("agents", [])
        except Exception:
            pass

    available_sources = list(providers.keys()) + [a.get("id", "?") for a in roster_agents]
    print(f"🔍 [LLM Oneshot] Looking for scan provider: id='{scan_provider_id}', available={available_sources}")

    # ── Priority 1: Configured scan_provider_id in legacy providers ──
    if scan_provider_id and scan_provider_id in providers:
        p = providers[scan_provider_id]
        if p.get("enabled") and p.get("api_key"):
            print(f"✅ [LLM Oneshot] Using configured legacy provider: {scan_provider_id} ({p.get('model', '')})")
            return {
                "provider_id": scan_provider_id,
                "api_key": p["api_key"],
                "base_url": p.get("base_url", ""),
                "model": p.get("model", ""),
                "display_name": p.get("display_name", scan_provider_id),
            }

    # ── Priority 2: Configured scan_provider_id in roster agents ──
    if scan_provider_id:
        for agent in roster_agents:
            if agent.get("id") == scan_provider_id and agent.get("api_key") and agent.get("enabled", True):
                print(f"✅ [LLM Oneshot] Using configured roster agent: {agent.get('name', scan_provider_id)} ({agent.get('model', '')})")
                return {
                    "provider_id": scan_provider_id,
                    "api_key": agent["api_key"],
                    "base_url": agent.get("base_url") or _provider_to_base_url(agent.get("provider", "")),
                    "model": agent.get("model", ""),
                    "display_name": agent.get("name", scan_provider_id),
                }

    # ── Priority 3: First enabled legacy provider with an API key ──
    for pid, p in providers.items():
        if p.get("enabled") and p.get("api_key"):
            print(f"✅ [LLM Oneshot] Using fallback legacy provider: {pid} ({p.get('model', '')})")
            return {
                "provider_id": pid,
                "api_key": p["api_key"],
                "base_url": p.get("base_url", ""),
                "model": p.get("model", ""),
                "display_name": p.get("display_name", pid),
            }

    # ── Priority 4: First enabled roster agent with an API key ──
    for agent in roster_agents:
        if agent.get("api_key") and agent.get("enabled", True):
            aid = agent.get("id", "unknown")
            print(f"✅ [LLM Oneshot] Using fallback roster agent: {agent.get('name', aid)} ({agent.get('model', '')})")
            return {
                "provider_id": aid,
                "api_key": agent["api_key"],
                "base_url": agent.get("base_url") or _provider_to_base_url(agent.get("provider", "")),
                "model": agent.get("model", ""),
                "display_name": agent.get("name", aid),
            }

    print("⚠️ [LLM Oneshot] No enabled provider with API key found in config or roster")
    return None


def create_scan_review_fn(config: Dict[str, Any]):
    """
    Create a review function for Stage 3 LLM scanning.

    Returns a callable (prompt: str) -> str, or None if scanning
    is disabled or no suitable provider is configured.
    """
    provider_config = get_scan_provider_config(config)
    if not provider_config:
        return None

    def review_fn(prompt: str) -> str:
        return llm_oneshot(
            api_key=provider_config["api_key"],
            base_url=provider_config["base_url"],
            model=provider_config["model"],
            system_prompt=(
                "You are a Principal Security Auditor specializing in AI agent supply-chain security. "
                "You have deep expertise in prompt injection, data exfiltration, social engineering, "
                "obfuscation techniques, and adversarial attacks against LLM-based systems. "
                "Your reviews protect end users from malicious AI skills that could hijack their AI assistant. "
                "Be thorough and methodical. Analyze every line. Err on the side of caution — "
                "a false positive is far better than a missed threat. "
                "Always respond in the exact structured format requested. "
                "Cite specific phrases or patterns from the skill instructions as evidence."
            ),
            user_prompt=prompt,
            max_tokens=2048,
        )

    return review_fn
