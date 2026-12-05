"""Roster live model listing (sf-1b) -- the Settings roster's LIVE source.

The redesigned roster (sf-1) populated its Model dropdown from the keyless
known-models catalog only (manifest + the L2 cache of PAST discoveries), so a
model a provider released today never appeared until some other surface ran a
live discovery. This module restores the live half: for a provider, it asks
the provider itself, using the credentials ALREADY SAVED in the roster, and
returns the union with a source tag per entry. The client merges it with the
catalog; neither source replaces the other.

Gemini is credential-aware (plan decision 12). Google serves the Gemini family
on two surfaces with two key kinds:

* an AI Studio key LISTS through ``GET /v1beta/models`` (unchanged path);
* a Vertex key is an express-mode API key -- the only Vertex credential the
  roster stores and the Vertex bridge (``vertex_stream``) can chat with. Its
  REST surface is ``countTokens`` / ``generateContent`` /
  ``streamGenerateContent`` only (express-mode REST reference, read
  2026-09-22), so the publisher-models listing is NOT callable with it. Its
  list is therefore the countTokens-VERIFIED candidate set
  (``vertex_verify.verify_models``, B5-ii-d): every entry is a model this key
  was just proven to reach. Tagged "from Vertex, global" -- the bridge calls
  the global host.

Both kinds present -> one list, de-duplicated by model id, each entry carrying
every source that served it. A ``provider: "google"`` record can hold a
Vertex-class key (observed on the operator roster 2026-07-12); key class is
proven by evidence, never by prefix, so a google-record key that fails the AI
Studio enumeration is tried on the Vertex verify path next.

Key hygiene (spec Sec 9.3): keys are read server-side with
``redact_keys=False``, transit only inside the adapters' auth headers to each
provider's pinned host, and never enter the returned payload, a log line, or
an error string (errors carry the exception CLASS only). Cloud adapters are
called WITHOUT the record's ``base_url``: ``agent_manager`` defaults an
unlisted provider's base_url to the OpenAI host, so forwarding it could send an
xAI key to OpenAI. Keyless local classes need their base_url (it IS the
runtime address) and get it.

Pure over its injected seams (``adapters`` / ``verify``) so the tests drive
every branch with fixtures and no network.
"""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable
from urllib.parse import urlsplit

from server.engine_rebuild.capabilities.adapters import ADAPTERS
from server.engine_rebuild.capabilities.cache_writer import sanitize_display_name
from server.engine_rebuild.model_router import Provider, detect_provider

SOURCE_AI_STUDIO = "from AI Studio"
SOURCE_VERTEX = "from Vertex, global"
GEMINI_PROVIDERS = ("google", "vertex")
_VERTEX_PREFIX = "publishers/google/models/"
_KEYLESS = ("ollama", "lmstudio", "openai_compat")

# Roster provider id -> (ADAPTERS key, source label). Gemini is handled apart.
# claude_code has no discovery adapter (the SDK owns its catalog): it lists
# from the catalog alone, and says so via an empty ``sources`` list.
_PROVIDER_SURFACES: dict[str, tuple[str, str]] = {
    "anthropic": ("anthropic", "from Anthropic"),
    "openai": ("openai", "from OpenAI"),
    "xai": ("xai", "from xAI"),
    "deepseek": ("deepseek", "from DeepSeek"),
    "ollama": ("ollama", "from Ollama"),
    "lmstudio": ("lmstudio", "from LM Studio"),
    "openai_compat": ("openai_compat", "from your endpoint"),
}

AZURE_HOST_SUFFIXES = (
    ".openai.azure.com",
    ".cognitiveservices.azure.com",
    ".services.ai.azure.com",
)


def is_azure_openai_record(record: dict[str, Any]) -> bool:
    """An Azure OpenAI agent rides provider ``openai`` with an Azure base URL.
    Its key is an Azure key, so it must never be offered to OpenAI's listing."""
    host = (urlsplit(str(record.get("base_url") or "")).hostname or "").lower()
    return any(host.endswith(sfx) for sfx in AZURE_HOST_SUFFIXES)


def _surface(record: dict[str, Any]) -> str:
    """Which listing surface a saved record's credential belongs to."""
    provider = (record.get("provider") or "").strip().lower()
    model = record.get("model") or ""
    if (provider == "vertex" or model.startswith(_VERTEX_PREFIX)
            or detect_provider(model) is Provider.VERTEX):
        return "vertex"
    if provider in ("google", "google_ai_studio"):
        return "google_ai_studio"
    if provider == "openai" and is_azure_openai_record(record):
        return "azure_openai"
    return provider


def record_surface(record: dict[str, Any]) -> str:
    """Public name for :func:`_surface` -- the listing surface a saved
    record's credential belongs to (the model list store groups keys by it)."""
    return _surface(record)


def listable_providers() -> tuple[str, ...]:
    """Every roster provider id this module can list live, Gemini included."""
    return tuple(_PROVIDER_SURFACES) + GEMINI_PROVIDERS


def _credentials(records: list[dict], surface: str) -> list[tuple[str, str]]:
    """Distinct (api_key, base_url) pairs saved for *surface*, roster order."""
    out: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    keyless = surface in _KEYLESS
    for rec in records:
        if not isinstance(rec, dict) or _surface(rec) != surface:
            continue
        key = rec.get("api_key") or ""
        base = (rec.get("base_url") or "") if keyless else ""
        if not isinstance(key, str) or (not key and not keyless):
            continue
        if keyless and not base:
            continue
        pair = (key, base)
        if pair in seen:
            continue
        seen.add(pair)
        out.append(pair)
    return out


def _bare(model_id: str) -> str:
    return model_id[len(_VERTEX_PREFIX):] if model_id.startswith(_VERTEX_PREFIX) else model_id


class _Union:
    """Model-id-keyed union; each entry keeps every source that served it."""

    def __init__(self) -> None:
        self._by_id: dict[str, dict[str, Any]] = {}

    def add(self, model_id: str, display_name: str, source: str) -> None:
        mid = _bare((model_id or "").strip())
        if not mid:
            return
        entry = self._by_id.setdefault(
            mid, {"model_id": mid, "display_name": "", "sources": []})
        if display_name and not entry["display_name"]:
            # R11-2: adapters pass display names through RAW; this payload goes
            # to the browser, so it is sanitized here with the ONE sanitizer.
            entry["display_name"] = sanitize_display_name(display_name)
        if source not in entry["sources"]:
            entry["sources"].append(source)

    def models(self) -> list[dict[str, Any]]:
        return [self._by_id[k] for k in sorted(self._by_id)]


def not_listed_label(label: str) -> str:
    """'from Anthropic' -> "not in Anthropic's list today"."""
    name = label[len("from "):] if label.startswith("from ") else label
    return f"not in {name}'s list today"


_PICK_MARKS = frozenset(not_listed_label(lbl) for _, lbl in _PROVIDER_SURFACES.values())


def only_marks_a_pick(row: dict[str, Any]) -> bool:
    """True for a row that exists only because :func:`_keep_picked` kept the
    person's model -- no provider returned it. The picker shows it; the saved
    model list must never record it as discovered (nightly-a group A)."""
    sources = row.get("sources") if isinstance(row, dict) else None
    return bool(sources) and all(s in _PICK_MARKS for s in sources)


def _keep_picked(records: list[dict], surface: str, label: str,
                 listed: set[str], union: _Union) -> None:
    """Never drop the model a person picked (opus55bridge D7). When the
    provider answered but its list lacks a saved record's model (and no alias
    names it), the model stays in the dropdown, tagged so the person can see
    the provider no longer lists it. Only called when a source answered: a
    provider that could not be asked says nothing about what it lists."""
    mark = not_listed_label(label)
    for rec in records:
        if not isinstance(rec, dict) or _surface(rec) != surface:
            continue
        picked = _bare(str(rec.get("model") or "").strip())
        if picked and picked not in listed:
            union.add(picked, "", mark)


async def _run_adapter(discover: Callable[..., Awaitable[list]], key: str,
                       base: str) -> tuple[list, str]:
    try:
        return list(await discover(key, base)), ""
    except Exception as exc:  # noqa: BLE001 -- class name only, never the message
        return [], type(exc).__name__


async def _gemini(records: list[dict], adapters: dict, verify, sources: list,
                  union: _Union, on_discovered) -> None:
    studio = adapters.get("google_ai_studio")
    vertex_keys: list[str] = [k for k, _ in _credentials(records, "vertex")]

    for key, _ in _credentials(records, "google_ai_studio"):
        models, err = await _run_adapter(studio, key, "") if studio else ([], "NoAdapter")
        sources.append({"label": SOURCE_AI_STUDIO, "ok": not err,
                        "count": len(models), "error": err})
        if err:
            if key not in vertex_keys:
                vertex_keys.append(key)  # key class by evidence, not prefix
            continue
        on_discovered(models)
        for m in models:
            union.add(m.model_id, m.display_name, SOURCE_AI_STUDIO)

    projects = _vertex_projects(records)
    for key in vertex_keys:
        try:
            # argonglobal: the key's own record's project rides with it, only
            # when there is one (a verify seam that predates it keeps working).
            project = projects.get(key, "")
            payload = await (verify(key, project) if project else verify(key))
            verified = [m for m in payload.get("models", []) if m.get("verified")]
            err = ""
        except Exception as exc:  # noqa: BLE001
            verified, err = [], type(exc).__name__
        sources.append({"label": SOURCE_VERTEX, "ok": not err,
                        "count": len(verified), "error": err})
        for m in verified:
            union.add(m.get("model_id", ""), m.get("display_name", ""), SOURCE_VERTEX)


async def list_live_models(provider: str, records: list[dict], *,
                           adapters: dict | None = None,
                           verify: Callable[[str], Awaitable[dict]] | None = None,
                           on_discovered: Callable[[list], None] | None = None,
                           ) -> dict[str, Any]:
    """The live model list for *provider* from every saved credential.

    Returns ``{"provider", "models": [{"model_id", "display_name", "sources"}],
    "sources": [{"label", "ok", "count", "error"}], "live": bool}``. ``live`` is
    True when at least one source answered. ``sources == []`` means no saved
    credential (or no adapter) exists for this provider -- the client shows the
    catalog and says so. Never raises for a provider failure.

    ``on_discovered`` receives each successful adapter's raw
    ``DiscoveredModel`` list (the route writes it to the L2 cache, so a model
    seen live today stays in the catalog tomorrow -- the detect-key contract).
    Verified Vertex entries are NOT discoveries and are not passed to it.
    """
    hook = on_discovered or (lambda _models: None)
    adapters = ADAPTERS if adapters is None else adapters
    target = (provider or "").strip().lower()
    union = _Union()
    sources: list[dict[str, Any]] = []

    if target in GEMINI_PROVIDERS:
        await _gemini(records, adapters, verify or _default_verify, sources,
                      union, hook)
    elif target in _PROVIDER_SURFACES:
        adapter_key, label = _PROVIDER_SURFACES[target]
        discover = adapters.get(adapter_key)
        creds = _credentials(records, target) if discover else []
        results = await asyncio.gather(
            *(_run_adapter(discover, key, base) for key, base in creds))
        listed: set[str] = set()
        for models, err in results:
            sources.append({"label": label, "ok": not err,
                            "count": len(models), "error": err})
            if not err:
                hook(models)
            for m in models:
                union.add(m.model_id, m.display_name, label)
                listed.add(_bare(m.model_id))
                listed.update(getattr(m, "aliases", ()) or ())
        if any(s["ok"] for s in sources):
            _keep_picked(records, target, label, listed, union)

    return {
        "provider": target,
        "models": union.models(),
        "sources": sources,
        "live": any(s["ok"] for s in sources),
    }


def _vertex_projects(records: list[dict]) -> dict[str, str]:
    """Each Vertex key's Google Cloud project, from the record that saved it
    (the first record with a valid one wins; a value that is not a project
    id is dropped, never sent). The project travels with its key."""
    from server.engine_rebuild import vertex_url
    out: dict[str, str] = {}
    for rec in records:
        if not isinstance(rec, dict) or _surface(rec) != "vertex":
            continue
        key = rec.get("api_key")
        if not isinstance(key, str) or not key or key in out:
            continue
        try:
            project = vertex_url.clean_project(rec.get("vertex_project"))
        except vertex_url.VertexRouteError:
            project = ""
        if project:
            out[key] = project
    return out


async def _default_verify(api_key: str, project: str = "") -> dict:
    from server.engine_rebuild.capabilities import vertex_verify
    return await vertex_verify.verify_models(api_key, "vertex", project=project)
