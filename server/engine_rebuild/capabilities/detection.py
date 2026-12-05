"""Key-to-provider detection -- two stages, all DATA-driven (spec Sec 7).

Stage 1 classifies by key prefix; stage 2 fires the candidates' zero-cost
probe endpoints in parallel and lets EVIDENCE decide (never prefix-guessing
alone -- the bare 'sk-' OpenAI/DeepSeek collision is the canonical case).
A future provider = one DETECTION_TABLE row + one adapter registry entry.

SECURITY (spec Sec 9.3; plan addendum R10-6): every probe request carries the
user's API key as an auth header to the provider's FIXED documented endpoint --
never model-controlled input; this is the user-directed setup path, separate
from the SSRF-guarded web_fetch path (validate_outbound_url is NOT touched).
Key-bearing clients MUST NEVER follow redirects: a 3xx would replay the key to
another host. httpx defaults ``follow_redirects=False`` -- we KEEP that default
and never enable it on these clients. Keys transit only as headers; they are
never logged, echoed in errors, or placed in a URL (an in-URL key can leak via
access logs) -- which is why AI-Studio/Vertex use the x-goog-api-key HEADER
rather than the ``?key=`` query form.

Endpoint rows are DATA re-verified against current official docs at build
(2026-07-11, plan addendum R8): Anthropic GET /v1/models (x-api-key +
anthropic-version 2023-06-01) CONFIRMED; Google GET /v1beta/models
(x-goog-api-key header) CONFIRMED; xAI GET /v1/language-models (bearer)
CONFIRMED; Vertex :countTokens POST (x-goog-api-key) CONFIRMED. The Vertex
express-key prefix ("AQ.") was UNCONFIRMABLE from official docs -> shipped
probe-only (prefix=""); detection still resolves it via stage 2.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field

import httpx

from server.engine_rebuild.capabilities.shared_tls import shared_tls

# 30.0, NOT 10.0 (B4 live-verify defect, 2026-07-11): Vertex :countTokens has
# BIMODAL latency -- <1s in good periods, ~11s tails in slow periods (measured
# 8/8 timeouts at a 10s cap; the same call returned 200 in 10.95s at 60s). A
# 10s cap sits BETWEEN the modes and clips every slow-period response into a
# false network failure. 30s = ~3x the observed tail. Probes run in parallel,
# so worst-case detect latency = the slowest single probe. Do not lower this
# without re-measuring the tail. (Follow-up: shared http_client factory
# consolidating the per-module timeout constants.)
_TIMEOUT = 30.0


@dataclass(frozen=True)
class ProbeSpec:
    provider: str
    prefix: str                 # "" = never prefix-matched (probe-only)
    probe_url: str
    probe_method: str = "GET"   # GET list endpoints; POST for vertex countTokens
    auth_style: str = "bearer"  # bearer | x-api-key | x-goog
    probe_body: dict | None = None
    # The saved-key store's id for this provider ("" = the same as provider);
    # store_provider / detector_provider below derive both directions from it.
    store_id: str = ""
    # Rows sharing a family take keys of one shape: a prefix hit on one row
    # probes every row of its family ("" = a family of one). keypool-a1,
    # brief point 28: an AIza key may be a Google Cloud key as well.
    family: str = ""


# Vertex row ships prefix="" (probe-only), and "AQ." must NEVER be added as a
# prefix for ANY provider: originally unconfirmable (plan addendum R8), the
# "AQ." shape is now FIELD-CONFIRMED AMBIGUOUS (LA observation 2026-07-12:
# newly-issued Google AI-STUDIO keys also begin "AQ." -- Google moved both key
# classes to the format). Mapping AQ.->vertex would restrict probes and hard-
# fail every new AI-Studio key (403 on the lone vertex probe -> DETECT_FAILED).
# The former banked "AQ.-prefix tighten" follow-up is KILLED on this basis.
# Detection stays correct by construction: an AQ.-shaped key hits no prefix,
# falls to "probe all", and stage-2 EVIDENCE resolves it (dual-valid
# prefer-vertex tiebreak). The "AIza" row is a legacy Google key shape, and a
# Google Cloud key may have it too (keypool-a1, brief point 28): the two
# Google rows share the "google" family, so an AIza key is probed on both.
DETECTION_TABLE: tuple[ProbeSpec, ...] = (
    ProbeSpec("anthropic", "sk-ant-", "https://api.anthropic.com/v1/models",
              auth_style="x-api-key"),
    ProbeSpec("google_ai_studio", "AIza",
              "https://generativelanguage.googleapis.com/v1beta/models",
              auth_style="x-goog", store_id="google", family="google"),
    ProbeSpec("vertex", "",
              "https://aiplatform.googleapis.com/v1/publishers/google/models/"
              "gemini-2.5-flash:countTokens",
              probe_method="POST", auth_style="x-goog",
              probe_body={"contents": [{"role": "user", "parts": [{"text": "k"}]}]},
              family="google"),
    ProbeSpec("xai", "xai-", "https://api.x.ai/v1/language-models"),
    ProbeSpec("openai", "sk-", "https://api.openai.com/v1/models"),
    ProbeSpec("deepseek", "sk-", "https://api.deepseek.com/models"),
)


@dataclass(frozen=True)
class DetectionResult:
    provider: str | None
    confidence: str = ""                      # "endpoint-validated" | ""
    statuses: dict[str, int] = field(default_factory=dict)


def _with_family(provider: str) -> list[str]:
    """``provider`` and, in table order, every row of its family."""
    row = next(r for r in DETECTION_TABLE if r.provider == provider)
    if not row.family:
        return [provider]
    kin = [r.provider for r in DETECTION_TABLE
           if r.family == row.family and r.provider != provider]
    return [provider] + kin


def classify_key_prefix(api_key: str) -> list[str]:
    key = (api_key or "").strip()
    # most-specific prefix first (sk-ant- beats sk-)
    rows = sorted((r for r in DETECTION_TABLE if r.prefix),
                  key=lambda r: -len(r.prefix))
    hits = [r.provider for r in rows if key.startswith(r.prefix)]
    specific = [p for p in hits if p != "openai" and p != "deepseek"]
    if specific:
        return _with_family(specific[0])
    if hits:
        return hits                            # the sk- ambiguity set
    return [r.provider for r in DETECTION_TABLE]  # unknown shape: probe all


async def _probe_one(row: ProbeSpec, api_key: str) -> int:
    headers: dict[str, str] = {}
    if row.auth_style == "bearer":
        headers["Authorization"] = f"Bearer {api_key}"
    elif row.auth_style == "x-api-key":
        # Anthropic: x-api-key + the documented (re-verified 2026-07-11) version
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
    elif row.auth_style == "x-goog":
        headers["x-goog-api-key"] = api_key
    try:
        # follow_redirects stays at httpx's default False (R10-6): never replay
        # a key-bearing request to a redirected host.
        async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT) as client:
            if row.probe_method == "POST":
                resp = await client.post(row.probe_url, headers=headers,
                                         json=row.probe_body or {})
            else:
                resp = await client.get(row.probe_url, headers=headers)
        return resp.status_code
    except Exception:
        return 0


async def detect_provider_for_key(api_key: str) -> DetectionResult:
    candidates = classify_key_prefix(api_key)
    rows = [r for r in DETECTION_TABLE if r.provider in candidates]
    statuses_list = await asyncio.gather(*(_probe_one(r, api_key) for r in rows))
    statuses = {r.provider: s for r, s in zip(rows, statuses_list)}
    ok = [r.provider for r, s in zip(rows, statuses_list) if s == 200]
    if len(ok) == 1:
        return DetectionResult(ok[0], "endpoint-validated", statuses)
    if len(ok) > 1:
        # dual-valid (the Gemini AI-Studio+Vertex case): prefer vertex
        # (agent_probe tiebreak precedent); otherwise first table-order hit.
        provider = "vertex" if "vertex" in ok else ok[0]
        return DetectionResult(provider, "endpoint-validated", statuses)
    return DetectionResult(None, "", statuses)


# ---------------------------------------------------------------------------
# One provider id, both vocabularies (keypool-a1, plan decision 8)
# ---------------------------------------------------------------------------
# The detector names a provider by its ProbeSpec.provider; the saved-key store
# (server/api_key_store.py) by ProbeSpec.store_id where the row sets one. The
# two maps below are DERIVED from DETECTION_TABLE, so a provider added as a row
# is translated in both directions with no list kept anywhere else. A name
# neither table knows passes through unchanged (lower-cased, trimmed).

def _clean_name(name) -> str:
    return name.strip().lower() if isinstance(name, str) else ""


_TO_STORE = {r.provider: (r.store_id or r.provider) for r in DETECTION_TABLE}
_TO_DETECTOR = {store: det for det, store in _TO_STORE.items()}


def store_provider(name) -> str:
    """The saved-key store's id for a provider named in either vocabulary."""
    clean = _clean_name(name)
    return _TO_STORE.get(clean, clean)


def detector_provider(name) -> str:
    """The DETECTION_TABLE / adapter id for a provider named in either
    vocabulary ("google" -> "google_ai_studio")."""
    clean = _clean_name(name)
    if clean in _TO_STORE:
        return clean
    return _TO_DETECTOR.get(clean, clean)


def row_for(name) -> ProbeSpec | None:
    """The DETECTION_TABLE row for a provider in either vocabulary, or None."""
    wanted = detector_provider(name)
    return next((r for r in DETECTION_TABLE if r.provider == wanted), None)


# ---------------------------------------------------------------------------
# The probe limited to one provider (keypool-a1, plan decision 9)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PoolProbeResult:
    """What a key pool's provider said about one more key.

    ``ok``: the provider's own zero-cost check answered 200. ``status``: that
    check's HTTP status (0 = no answer, or no check was made). ``looks_like``:
    the providers the key's prefix names when that is NOT the pool's provider
    -- the key was never sent anywhere. ``known``: the pool's provider has a
    DETECTION_TABLE row (an unknown one cannot be checked)."""
    ok: bool
    provider: str
    status: int = 0
    looks_like: tuple[str, ...] = ()
    known: bool = True


async def probe_for_provider(api_key: str, provider: str) -> PoolProbeResult:
    """Check one key against ONE provider: the pool's (keys 2..N of a pool).

    The key goes to that provider's fixed probe endpoint only, never to any
    other provider's. A key whose prefix belongs to another provider is
    refused with no network call at all, naming what the prefix says."""
    row = row_for(provider)
    if row is None:
        return PoolProbeResult(False, _clean_name(provider), known=False)
    key = (api_key or "").strip() if isinstance(api_key, str) else ""
    if not key:
        return PoolProbeResult(False, row.provider)
    candidates = classify_key_prefix(key)
    if row.provider not in candidates:
        return PoolProbeResult(False, row.provider, looks_like=tuple(candidates))
    status = await _probe_one(row, key)
    return PoolProbeResult(status == 200, row.provider, status)
