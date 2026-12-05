"""Google adapter -- AI-Studio (GET /v1beta/models) mapping + Vertex
dual-surface fold-in. Endpoint + shape RE-VERIFIED against current official
docs 2026-07-11 (plan addendum R8): ``name`` / ``displayName`` /
``inputTokenLimit`` / ``outputTokenLimit`` / ``supportedGenerationMethods`` /
``maxTemperature`` / ``thinking`` (boolean) CONFIRMED. Auth uses the
``x-goog-api-key`` HEADER (also documented) rather than the ``?key=`` query
form -- an in-URL key can leak via access logs (spec Sec 9.3 key hygiene);
this is a deliberate, verified deviation from the plan body's query-key note.

R3 (binding): this adapter NEVER emits any search axis -- Google reports
``thinking`` but not web search; native search rides the L3 family entry.
A ``generateContent`` method is NOT tool-calling evidence and image support is
not reported here, so ``tool_calling`` / ``vision`` stay ABSENT.

Vertex (vertexroster, 2026-09-26): ``discover_vertex`` GETs the publisher-model
COLLECTION on the same pinned ``aiplatform.googleapis.com`` host this product
streams and counts tokens against, and maps it (``map_vertex_list``). Where the
collection refuses the key (the live 401/403/404 recorded in vertex_verify.py),
it DEGRADES to the prior behaviour: validate the key via the zero-cost
:countTokens probe and return ``[]``, so the add-flow's countTokens-verified
grid takes over and refresh reads it as "not enumerable", never as absence.
The route merges both Google kinds' lists (capabilities/gemini_roster.py);
ROUTING is untouched (the detection tiebreak still prefers Vertex).
httpx follow_redirects stays at its default False (key-bearing requests).
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from server.engine_rebuild import vertex_url
from server.engine_rebuild.capabilities.shared_tls import shared_tls
from server.engine_rebuild.capabilities.adapters import DiscoveredModel
from server.engine_rebuild.capabilities.ingest import validate_numeric

_AI_STUDIO_URL = "https://generativelanguage.googleapis.com/v1beta/models"
# The pinned Vertex :countTokens host lives HERE ONCE (R13 single-source rule).
# Both the publisher-catalog key-validation probe (discover_vertex) and the
# per-model existence probe (count_tokens_probe, Epic B B5-ii-d) build their URL
# from this base, so vertex_verify never re-derives the host.
_VERTEX_COUNT_TOKENS_BASE = (
    "https://aiplatform.googleapis.com/v1/publishers/google/models/"
)
# The publisher-model COLLECTION (vertexroster): the single pinned base above
# with its trailing model separator removed -- derived, never a second host
# literal (tests/test_vertexroster.py pins it against vertex_stream too).
_VERTEX_LIST_URL = _VERTEX_COUNT_TOKENS_BASE.rstrip("/")
_VERTEX_MODEL_PREFIX = "publishers/google/models/"
# Page ceiling for the collection walk: a runaway or looping nextPageToken can
# never pin the Detect button. Far above any real Gemini catalogue.
_VERTEX_LIST_PAGE_CAP = 20


def _count_tokens_url(model_id: str, project: str = "", location: str | None = None) -> str:
    """Per-model Vertex :countTokens URL from the one Vertex URL builder
    (argonglobal): a model the manifest locates goes to *project* there, and
    raises ``VertexRouteError`` without one; any other keeps today's URL."""
    return vertex_url.method_url(model_id, "countTokens", project=project, location=location)


# discover_vertex validates the key against a known-good model. Behavior is
# unchanged: byte-identical to the prior literal. Built with no location
# lookup, so importing this module never resolves capabilities.
_VERTEX_COUNT_TOKENS = _count_tokens_url("gemini-2.5-flash", location="")
_VERTEX_PROBE_BODY = {"contents": [{"role": "user", "parts": [{"text": "k"}]}]}
# 30.0, NOT 10.0: Vertex :countTokens shows a bimodal ~11s latency tail that a
# 10s cap clips into a false failure (B4 live-verify defect 2026-07-11; full
# measurement note at detection.py's _TIMEOUT). Same constant, same reason.
_TIMEOUT = 30.0


def _strip_prefix(name: str) -> str:
    return name[len("models/"):] if name.startswith("models/") else name


def _axes(entry: dict) -> dict[str, Any]:
    """The capability axes one Google model entry reports -- shared by the AI
    Studio and Vertex mappers (one field vocabulary, one validator)."""
    axes: dict[str, Any] = {}
    cw = validate_numeric("context_window", entry.get("inputTokenLimit"))
    if cw:
        axes["context_window"] = cw
    mo = validate_numeric("max_output_tokens", entry.get("outputTokenLimit"))
    if mo:
        axes["max_output_tokens"] = mo
    # temperature_max is a FLOAT axis: use validate_numeric only as the
    # range-plausibility GATE, then store the original float so a fractional
    # max is not truncated to int (validate_numeric returns int).
    mt = entry.get("maxTemperature")
    if validate_numeric("temperature_max", mt) is not None:
        axes["temperature_max"] = float(mt)
    if entry.get("thinking"):
        axes["thinking_supported"] = True
    return axes


def map_models(raw: dict) -> list[DiscoveredModel]:
    out: list[DiscoveredModel] = []
    for entry in raw.get("models", []):
        if not isinstance(entry, dict):
            continue  # CQ B4-i finding-1: reject-per-ENTRY, never crash (spec Sec 10)
        methods = entry.get("supportedGenerationMethods", []) or []
        # skip non-generative models (embedders etc.) -- not addable agents
        if "generateContent" not in methods:
            continue
        model_id = _strip_prefix(entry.get("name", ""))
        if not model_id:
            continue
        out.append(DiscoveredModel(
            model_id=model_id,
            display_name=entry.get("displayName", ""),   # R11-2 raw passthrough
            axes=_axes(entry),
        ))
    return out


def _bare_vertex_id(name: str) -> str:
    if name.startswith(_VERTEX_MODEL_PREFIX):
        name = name[len(_VERTEX_MODEL_PREFIX):]
    return _strip_prefix(name)


class VertexCatalog(list):
    """A Vertex listing that knows whether it saw the WHOLE catalogue.

    ``complete`` is False when the walk stopped early -- the page cap was hit
    with a fresh ``nextPageToken`` still pending, or the server repeated a
    token. A model missing from an incomplete list proves nothing, so the
    refresh route raises no "possibly retired" signal from it (F4). Still a
    plain list to every other caller (the adapter contract)."""

    complete: bool = True


def listing_complete(models: Any) -> bool:
    """Did this listing see the whole catalogue? Plain adapter lists: True."""
    return bool(getattr(models, "complete", True))


def vertex_could_list(model_id: Any) -> bool:
    """Could the Vertex listing EVER admit this saved id, whatever the server
    reports? Only ``publishers/google`` ids (or bare ids) that pass the
    Gemini-family shape rule of ``_is_chat_generative`` -- so a saved id the
    filter could never list (another publisher, an embedding model, a
    non-Gemini shape) is never called retired by its absence (F4)."""
    if not isinstance(model_id, str):
        return False
    mid = model_id.strip()
    if mid.startswith("publishers/") and not mid.startswith(_VERTEX_MODEL_PREFIX):
        return False
    mid = _bare_vertex_id(mid)
    return bool(mid) and _is_chat_generative({}, mid)


def _is_chat_generative(entry: dict, model_id: str) -> bool:
    """Is this publisher entry an addable chat model?

    When the entry REPORTS its generation methods, that report decides (the
    AI Studio mapper's rule). The publisher collection can answer without that
    field; then the Gemini-family id SHAPE decides (``gemini-*``), minus the
    embedding line -- the one Gemini-named family that is not a chat model.
    A shape, not a model-name list: a new Gemini release passes with no edit.
    """
    methods = entry.get("supportedGenerationMethods")
    if isinstance(methods, list):
        return "generateContent" in methods
    return model_id.startswith("gemini-") and "embedding" not in model_id


def map_vertex_list(raw: Any) -> list[DiscoveredModel]:
    """Map a Vertex publisher-model list body to bare-id DiscoveredModels.

    Reads the ``models`` array, else ``publisherModels``; any other body is [].
    Ids lose ``publishers/google/models/`` (the add-flow re-prefixes on save for
    a Vertex agent); duplicates collapse to the first; non-dict or nameless
    entries are skipped per entry, never a crash (spec Sec 10).
    """
    if not isinstance(raw, dict):
        return []
    entries = raw.get("models")
    if not isinstance(entries, list):
        entries = raw.get("publisherModels")
    if not isinstance(entries, list):
        return []
    out: list[DiscoveredModel] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        name = entry.get("name")
        model_id = _bare_vertex_id(name) if isinstance(name, str) else ""
        if not model_id or model_id in seen:
            continue
        if not _is_chat_generative(entry, model_id):
            continue
        seen.add(model_id)
        out.append(DiscoveredModel(
            model_id=model_id,
            display_name=entry.get("displayName", "") or "",  # R11-2 raw passthrough
            axes=_axes(entry),
        ))
    return out


async def discover_ai_studio(api_key: str, base_url: str = "") -> list[DiscoveredModel]:
    url = (base_url.rstrip("/") + "/models") if base_url else _AI_STUDIO_URL
    headers = {"x-goog-api-key": api_key}
    async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        return map_models(resp.json())


async def list_vertex_catalog(api_key: str, base_url: str = "") -> list[DiscoveredModel]:
    """GET the publisher-model collection, following ``nextPageToken`` up to
    the page cap (a repeated token stops the walk). Raises on a non-2xx.
    Returns a ``VertexCatalog``: ``complete`` is False when the walk was cut
    short (page cap or repeated token), so absence in it is no evidence.

    LIST-ONLY -- no countTokens re-validation. The add-flow's Detect uses this
    (detection has just validated the key, and a refused list must cost one
    fast round trip, not a second ~11s-tail probe); refresh uses
    ``discover_vertex`` below. ``base_url`` is ignored (pinned host only)."""
    headers = {"x-goog-api-key": api_key}
    out = VertexCatalog()
    out.complete = False  # proven True only when the last page has no token
    seen_ids: set[str] = set()
    seen_tokens: set[str] = set()
    url = _VERTEX_LIST_URL
    async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT) as client:
        for _ in range(_VERTEX_LIST_PAGE_CAP):
            resp = await client.get(url, headers=headers)
            resp.raise_for_status()
            body = resp.json()
            for m in map_vertex_list(body):
                if m.model_id not in seen_ids:
                    seen_ids.add(m.model_id)
                    out.append(m)
            token = body.get("nextPageToken") if isinstance(body, dict) else None
            if not isinstance(token, str) or not token:
                out.complete = True  # the catalogue said it ended
                break
            if token in seen_tokens:
                break  # a looping server: stop, and claim nothing about absence
            seen_tokens.add(token)
            url = f"{_VERTEX_LIST_URL}?pageToken={quote(token, safe='')}"
    return out


async def discover_vertex(api_key: str, base_url: str = "") -> list[DiscoveredModel]:
    """List the Vertex publisher catalogue for *api_key* (vertexroster).

    ``base_url`` is accepted for the adapter contract and deliberately IGNORED:
    the key only ever travels to the pinned host. If the collection refuses the
    key or fails in transit, DEGRADE (plan Decision 6): validate the key via the
    zero-cost :countTokens probe and return [] -- the add-flow then offers the
    countTokens-verified grid, and refresh reads [] as not-enumerable. Raises
    only when that validation fails too, so the route can compose the
    provider-specific diagnostic (B4-ii).
    """
    try:
        return await list_vertex_catalog(api_key)
    except Exception:
        # Never log the exception text: an httpx error string can carry the
        # request URL or headers. The validation below is the honest verdict.
        pass
    headers = {"x-goog-api-key": api_key}
    async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT) as client:
        resp = await client.post(_VERTEX_COUNT_TOKENS, headers=headers,
                                 json=_VERTEX_PROBE_BODY)
        resp.raise_for_status()
    return []


async def count_tokens_probe(
    model_id: str, api_key: str, client: httpx.AsyncClient | None = None,
    *, project: str = "",
) -> bool:
    """Probe whether *model_id* exists and is accessible to *api_key* via the
    zero-cost Vertex :countTokens endpoint (Epic B Slice B5-ii-d).

    Google does not let an API key ENUMERATE the Vertex publisher catalog, but
    :countTokens DISCRIMINATES a real model from a bogus/retired one cleanly and
    for free (Helper live-probe on the operator key + the Vertex CountTokens doc,
    re-verified 2026-07-12: "There is no charge or quota restriction for using
    the CountTokens API"; ceiling 3000 req/min):

        200 -> True   (real + accessible to this key)
        404 -> False  (bogus id / retired model -- the Sec-15 discontinued signal)

    Any OTHER status, a timeout, or any transport error -> False. A probe is
    ADVISORY, never fatal: it RAISES NOTHING, so a fan-out over many candidates
    never aborts on one slow/errored probe. The 30s client rides the same
    bimodal-latency-tail rationale as ``discover_vertex`` (a 10s cap false-fails
    the slow-period tail; B4 live-verify defect 2026-07-11).

    Key hygiene (spec Sec 9.3): the key transits ONLY as the x-goog-api-key
    HEADER to the fixed pinned host; it is never logged, echoed, or interpolated
    into any string here.

    ``client``: a FAN-OUT caller MUST pass one shared ``httpx.AsyncClient`` for
    all its probes (LA live-verify defect, measured 2026-07-12: 40 per-probe
    clients = 40 concurrent TLS handshakes to the same host; contention pushed
    ~11s probes into the 30s timeout -- 35s server-side / ~45s at the UI. The
    SAME 40 probes through ONE shared client complete in ~11.5s, the cost of a
    single probe's latency). A single ad-hoc probe may omit it and gets a
    one-shot client (unchanged behavior).

    ``project`` (argonglobal): the Google Cloud project paired with this key,
    used only for a model the manifest locates. A located model with no
    project is UNVERIFIED -- False, no call made.
    """
    if not model_id or not api_key:
        return False
    try:
        url = _count_tokens_url(model_id, project)
    except vertex_url.VertexRouteError:
        return False
    headers = {"x-goog-api-key": api_key}
    try:
        if client is None:
            async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT) as own:
                resp = await own.post(url, headers=headers, json=_VERTEX_PROBE_BODY)
        else:
            resp = await client.post(url, headers=headers, json=_VERTEX_PROBE_BODY)
    except Exception:
        return False
    return resp.status_code == 200
