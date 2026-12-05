"""
Rebuild route -- what a refused turn leaves in the chat file (opus55bridge-d)
============================================================================
When a provider declines, the vendor says two things the chat file must obey
(Anthropic refusals + streaming-refusals pages, 2026-09-23):

1. "treat any partial output as incomplete and discard it" -- so the refused
   step's text, reasoning, notes and tool calls are dropped. Steps that
   FINISHED earlier in the same answer (a tool that already ran and returned)
   are kept: they happened, and revert needs them.
2. "you must reset the conversation context before continuing" -- so the
   refused ask and the refusal stay on screen but are flagged
   ``context_excluded``; ``chat_history_loader`` leaves them out of every
   later model request.

The saved ``refusal`` part carries the person's own words and attachments
(``resend``) so the card can send the same message again, as one action the
person takes. Nothing here retries or switches model.

refusalnotice RN-1: the part also keeps the model the request ran on, when
it stopped (before any output or mid-stream), the billing line, and the
unfinished text of a mid-stream refusal in ``partial_text`` -- inside the
refusal part, never as a reply ``text`` part, and flagged out of every later
model request with the rest of the refused exchange. ``retry`` is the send
body for "try again": the same agent, the same model and provider, the same
effort word the person picked, the same words and files. It never carries a
key. ``retry_of_refusal`` records where the refusal happened (provider, model,
and the endpoint address without any credential); ``check_retry_target``
refuses the retry plainly, before anything is sent, when the agent has since
moved to another provider or endpoint -- no fallback, and never one agent's
key sent to another provider (refusalnotice addendum F2).
"""

from __future__ import annotations

import logging
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from server.core.chat_io import load_chat_messages, save_chat_messages
from server.engine_rebuild.chat_file_lock import acquire as _acquire_chat_lock
from server.engine_rebuild.effort_system import EffortLevel
from server.engine_rebuild.provider_names import PROVIDER_NAMES  # re-exported: plain provider names
from server.engine_rebuild.stream_events import ModelRefusal

_log = logging.getLogger(__name__)


def trim_refused_output(parts: list[dict]) -> list[dict]:
    """Keep everything up to the last finished tool step; drop the rest."""
    last_result = -1
    for i, part in enumerate(parts):
        if isinstance(part, dict) and part.get("type") == "tool_result":
            last_result = i
    return list(parts[: last_result + 1])


def _last_user_entry(chat_path: Path | None) -> dict | None:
    if chat_path is None:
        return None
    try:
        _uuid, entries = load_chat_messages(chat_path)
    except Exception:
        _log.debug("refusal: chat read failed", exc_info=True)
        return None
    for entry in reversed(entries):
        if isinstance(entry, dict) and entry.get("sender") == "User":
            return entry
    return None


def endpoint_address(base_url: object) -> str:
    """A custom endpoint as a comparable address with no credential in it:
    user info, query and fragment dropped, host lower-cased, trailing slash
    removed. An empty string is the provider's own address."""
    raw = base_url.strip() if isinstance(base_url, str) else ""
    if not raw:
        return ""
    parts = urlsplit(raw)
    if not parts.netloc:
        return raw.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    host = parts.hostname or ""
    try:
        port = parts.port
    except ValueError:
        port = None
    netloc = f"{host}:{port}" if port else host
    return urlunsplit((parts.scheme.lower(), netloc, parts.path.rstrip("/"), "", ""))


def _where(provider: str, model: str, endpoint: str, show_endpoint: bool) -> str:
    """'Anthropic claude-opus-5-5', plus where it runs when that differs."""
    name = PROVIDER_NAMES.get(provider, provider or "no provider")
    words = f"{name} {model}".strip()
    if not show_endpoint:
        return words
    if not endpoint:
        return f"{words} at the provider's own address"
    return f"{words} at {urlsplit(endpoint).hostname or endpoint}"


def _asked_effort(config: object) -> str:
    """The effort word the person picked: the raw ask first (an OpenAI-only
    word such as ``minimal`` has no EffortLevel), else the resolved level."""
    asked = getattr(getattr(config, "model_config", None), "effort_asked", "")
    if isinstance(asked, str) and asked.strip():
        return asked.strip()
    effort = getattr(config, "effort_level", None)
    return effort.value if isinstance(effort, EffortLevel) else ""


def retry_request(event: ModelRefusal, message: str, attachments: list[dict],
                  agent_id: str, config: object = None) -> dict:
    """The send body that tries the refused ask again on the SAME model.

    Model and provider are pinned so a roster change since the refusal does
    not move the retry to another model; an unrecorded model (never filled
    by the turn handler) pins nothing rather than guess. The pin names the
    provider the request's agent record used (else the notice's) and the
    endpoint the request went to. The effort word is the one the person
    picked, when there was one.
    """
    body: dict = {"message": message, "attachments": attachments}
    if agent_id:
        body["agent_id"] = agent_id
    if event.model:
        used = getattr(getattr(config, "compilation_config", None), "provider", None)
        provider = used if isinstance(used, str) and used else event.provider
        body["model"] = event.model
        body["provider"] = provider
        body["retry_of_refusal"] = {
            "provider": provider, "model": event.model,
            "endpoint": endpoint_address(getattr(config, "base_url", "")),
        }
    effort = _asked_effort(config)
    if effort:
        body["effort_level"] = effort
    return body


def check_retry_target(data: dict, agent_cfg: dict | None) -> dict | None:
    """``None`` when a "try again" may run, else the plain 400 body.

    Only a body carrying ``retry_of_refusal`` is checked. The retry must go
    to the provider and endpoint that refused; if the agent now points
    elsewhere, its key and address belong to that other place, so nothing
    is sent and the person is told what changed.
    """
    if "retry_of_refusal" not in data:
        return None
    pin = data.get("retry_of_refusal")
    if (not isinstance(pin, dict)
            or not all(isinstance(pin.get(f, ""), str)
                       for f in ("provider", "model", "endpoint"))
            or not pin.get("provider") or not pin.get("model")):
        return {"error": "invalid_field", "field": "retry_of_refusal", "message": (
            "This retry does not say which model it was for, so it was not "
            "sent. Type your message and send the message again.")}
    want = (pin["provider"], endpoint_address(pin.get("endpoint", "")))
    if not agent_cfg:
        needs = _where(pin["provider"], pin["model"], want[1], False)
        return {"error": "retry_target_changed", "field": "agent_id", "message": (
            f"This agent is no longer set up; the retry needs {needs}. "
            "Nothing was sent.")}
    now_provider = str(agent_cfg.get("provider") or "")
    now_endpoint = endpoint_address(data.get("base_url") or agent_cfg.get("base_url"))
    if (now_provider, now_endpoint) == want:
        return None
    moved = now_endpoint != want[1]
    now = _where(now_provider, str(agent_cfg.get("model") or ""), now_endpoint, moved)
    needs = _where(pin["provider"], pin["model"], want[1], moved)
    return {"error": "retry_target_changed", "field": "provider", "message": (
        f"This agent now uses {now}; the retry needs {needs}. Nothing was "
        "sent, so no other model answered. Set this agent back to try again "
        "on the same model.")}


def refusal_part(
    event: ModelRefusal,
    chat_path: Path | None,
    *,
    agent_id: str = "",
    config: object = None,
) -> tuple[dict, str]:
    """Build the saved part and return it with the refused ask's entry id.
    ``config`` is the request's AgentLoopConfig (provider, endpoint, effort)."""
    ask = _last_user_entry(chat_path) or {}
    attachments = [
        {k: a.get(k) for k in ("type", "path", "filename", "mime") if a.get(k)}
        for a in (ask.get("attachments") or [])
        if isinstance(a, dict) and a.get("path")
    ]
    words = ask.get("message", "")
    part = {
        "type": "refusal",
        "provider": event.provider,
        "model": event.model,
        "category": event.category,
        "area": event.area,
        "explanation": event.explanation,
        "message": event.message,
        "vendor_signal": event.vendor_signal,
        "stage": event.stage,
        "after_tool_call": event.after_tool_call,
        "partial_text": event.partial_text,
        "billing": event.billing,
        "billing_rule": event.billing_rule,
        "input_tokens": event.input_tokens,
        "output_tokens": event.output_tokens,
        "resend": {"message": words, "attachments": attachments},
        "retry": retry_request(event, words, [dict(a) for a in attachments],
                               agent_id, config),
    }
    return part, str(ask.get("id") or "")


def mark_refused_exchange(chat_path: Path | None, entry_id: str, user_id: str) -> None:
    """Flag the refused ask and the refusal entry out of future model context."""
    if chat_path is None:
        return
    wanted = {i for i in (entry_id, user_id) if i}
    try:
        with _acquire_chat_lock(str(chat_path)):
            chat_uuid, entries = load_chat_messages(chat_path)
            hit = False
            for entry in entries:
                if isinstance(entry, dict) and entry.get("id") in wanted:
                    entry["context_excluded"] = True
                    hit = True
            if hit:
                save_chat_messages(chat_path, chat_uuid, entries)
    except Exception:
        _log.error("refusal: could not flag the refused exchange", exc_info=True)
