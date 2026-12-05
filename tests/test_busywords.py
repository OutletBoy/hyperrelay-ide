"""busywords -- a bare Google 429 says Google is busy, not that a limit was used up.

Plan: docs/PLANS/rebuild-engine/2026-11-18-busywords-a-google-429-says-google-is-busy.md
Covers B1 (IDE words in gemini_client_errors.py) and B2 (loop stop words in
tools/cc-relay/lib/key_rotation.py) through the one shared classifier.
"""
from __future__ import annotations

import json
import os
import sys
import types

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELAY_DIR = os.path.join(REPO, "tools", "cc-relay")
if REPO not in sys.path:
    sys.path.insert(0, REPO)
if RELAY_DIR not in sys.path:
    sys.path.insert(0, RELAY_DIR)

from server.engine_rebuild import gemini_client_errors as gce  # noqa: E402
from lib import key_rotation as kr  # noqa: E402

# Exact body measured 2026-11-18 on master 1b244b2e7 (C:/tmp/agy/neon-ping.log line 1).
NEON_BARE_429 = json.dumps({
    "code": 429,
    "message": "Resource exhausted. Please try again later.",
    "status": "RESOURCE_EXHAUSTED",
})

FREE_TIER_QUOTA_BODY = json.dumps({
    "error": {
        "code": 429,
        "message": (
            "You exceeded your current quota, please check your plan and "
            "billing details. Quota exceeded for metric: "
            "generativelanguage.googleapis.com/generate_content_free_tier_requests, "
            "limit: 15"
        ),
        "status": "RESOURCE_EXHAUSTED",
        "details": [
            {
                "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [
                    {
                        "quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                        "quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier",
                        "quotaValue": "15",
                    }
                ],
            }
        ],
    }
})


def _wrapped_error(code, status, message, details=()):
    return json.dumps({
        "error": {
            "code": code,
            "status": status,
            "message": message,
            "details": list(details),
        }
    })


def _make_options(slept=130.0):
    stopped = []

    class _State:
        stop_reason = ""

        def stop(self, reason):
            self.stop_reason = reason
            stopped.append(reason)

    rot = kr.RotationState(slept=slept)
    return types.SimpleNamespace(state=_State(), rotation=rot)


# ---------------------------------------------------------------------------
# B1 -- IDE 429 classification and wording
# ---------------------------------------------------------------------------

def test_a_bare_resource_exhausted_says_google_is_busy():
    # Exact unwrapped neon-ping.log body.
    err = gce.google_http_error(429, NEON_BARE_429, project="pinpals-507302",
                                location="global", model="Gemini 4 Neon")
    assert err.code == "http_429"
    assert err.retriable is False
    assert "Google is busy and turned this request away" in err.message
    assert "HTTP 429 RESOURCE_EXHAUSTED" in err.message
    assert "shared capacity, not a limit you used up" in err.message
    assert "priority lane (Settings)" in err.message
    assert "per-minute" not in err.message.lower()
    assert "over a quota" not in err.message.lower()

    # Wrapped {"error": ...} bare body and future bare rate-limit wordings also get case (c).
    for msg in ("Resource exhausted. Please try again later.",
                "rate limited",
                "too many requests"):
        wrapped = _wrapped_error(429, "RESOURCE_EXHAUSTED", msg)
        got = gce.google_http_error(429, wrapped, project="p1", location="global")
        assert "Google is busy and turned this request away" in got.message, msg
        assert "not a limit you used up" in got.message, msg


@pytest.mark.parametrize("field_name,metric_val", [
    ("quota_metric", "aiplatform.googleapis.com/online_prediction_requests"),
    ("quotaMetric", "aiplatform.googleapis.com/generate_content_requests_per_minute"),
    ("quota_id", "GenerateRequestsPerMinutePerProject"),
    ("quotaId", "GenerateRequestsPerDayPerProject"),
])
def test_a_quota_body_names_the_quota(field_name, metric_val):
    body = _wrapped_error(
        429,
        "RESOURCE_EXHAUSTED",
        "Quota exceeded for this project.",
        details=[
            {
                "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                "violations": [{field_name: metric_val}],
            }
        ],
    )
    err = gce.google_http_error(429, body, project="my-proj-1", location="global")
    assert "Google says project 'my-proj-1' in Google's global region is over a quota" in err.message
    assert metric_val in err.message
    assert "Waiting for it to reset, or raising it in the Google Cloud console, will help." in err.message
    assert "Google is busy" not in err.message

    # Quota wording in message alone (no structured details) still hits case (b).
    plain_quota = _wrapped_error(429, "RESOURCE_EXHAUSTED", "Quota exceeded.")
    got_plain = gce.google_http_error(429, plain_quota, project="my-proj-1", location="global")
    assert "is over a quota" in got_plain.message
    assert "Google is busy" not in got_plain.message


def test_a_zero_limit_keeps_its_words():
    body = _wrapped_error(429, "RESOURCE_EXHAUSTED",
                          "Quota exceeded for metric x, limit: 0")
    err = gce.google_http_error(429, body, project="my-proj-1", location="global",
                                model="Gemini 4 Argon")
    assert "limit: 0" in err.message
    assert "Waiting will not help" in err.message
    assert "Google is busy" not in err.message

    # Non-zero digits after 0 are not zero limits.
    for other in ("limit: 05", "limit: 0.5", "limit: 00"):
        got = gce.google_http_error(429, _wrapped_error(429, "RESOURCE_EXHAUSTED", other))
        assert "limit: 0" not in got.message
        assert "Google is busy" in got.message


@pytest.mark.parametrize("body", [b"", "", None])
def test_a_429_with_no_body_says_google_is_busy(body):
    err = gce.google_http_error(429, body, project="p1", location="global")
    assert err.code == "http_429"
    assert "Google is busy and turned this request away" in err.message
    assert "not a limit you used up" in err.message


@pytest.mark.parametrize("body", [
    b"not json at all",
    b'{"error": {"message": "truncated',
    pytest.param(b"[" * 5000, id="deep_brackets"),
    12,
    pytest.param(b"\xff\xfe", id="invalid_utf8"),
])
def test_a_torn_429_body_says_google_is_busy(body):
    err = gce.google_http_error(429, body, project="p1", location="global")
    assert err.code == "http_429"
    assert "Google is busy and turned this request away" in err.message
    assert "not a limit you used up" in err.message


def test_a_huge_429_body_is_capped_and_classified():
    huge_bare = _wrapped_error(429, "RESOURCE_EXHAUSTED", "Resource exhausted. " + ("x" * 20000))
    err_bare = gce.google_http_error(429, huge_bare, project="p1", location="global")
    assert "Google is busy" in err_bare.message
    assert len(err_bare.message) < 500

    huge_quota = _wrapped_error(
        429,
        "RESOURCE_EXHAUSTED",
        "Quota exceeded for metric big_metric " + ("y" * 20000),
    )
    err_quota = gce.google_http_error(429, huge_quota, project="p1", location="global")
    assert "is over a quota" in err_quota.message
    assert len(err_quota.message) < 500


def test_other_statuses_keep_their_words():
    assert "temporary problem" in gce.google_http_error(503, b"").message
    assert "billing is off" in gce.google_http_error(402, b"").message
    assert "billing is off" in gce.google_http_error(
        429, _wrapped_error(429, "RESOURCE_EXHAUSTED", "billing account is not active")
    ).message
    assert "did not accept this agent's key" in gce.google_http_error(401, b"").message
    assert "refused access" in gce.google_http_error(403, b"", project="p1", location="global").message
    assert "could not find" in gce.google_http_error(404, b"", project="p1", location="global").message


def test_a_free_tier_quota_is_not_called_busy():
    # Real AI Studio free-tier non-zero quota body (contains both "quota" and "billing details").
    info = gce.classify_429_body(FREE_TIER_QUOTA_BODY)
    assert info.kind == "quota"
    assert "free_tier" in info.quota_name or "FreeTier" in info.quota_name

    err = gce.google_http_error(429, FREE_TIER_QUOTA_BODY)
    assert "Google's free tier allows 15 requests a minute" in err.message
    assert "Google is busy" not in err.message
    assert "billing is off" not in err.message

    # On the SDK path, non-zero free-tier refusal is NOT called free-tier-refused (limit: 0 only).
    sdk_exc = types.SimpleNamespace(code=429, status="RESOURCE_EXHAUSTED",
                                    message=FREE_TIER_QUOTA_BODY, details="")
    assert gce.free_tier_refused(sdk_exc) is False


# ---------------------------------------------------------------------------
# B2 -- Loop stop words in key_rotation.still_limited
# ---------------------------------------------------------------------------

def test_a_busy_stop_says_google_stayed_busy():
    opts = _make_options(slept=195.0)
    stop = kr.still_limited(opts, 3, NEON_BARE_429)
    text = str(stop.code)
    assert "Google stayed busy (shared capacity, not a quota)" in text
    assert "after 3 passes over 195s" in text
    assert "try again later or use another model" in text
    assert "per-DAY" not in text
    assert "last:" in text


@pytest.mark.parametrize("last_err", ["", "   ", None])
def test_a_stop_with_no_last_error_claims_nothing(last_err):
    opts = _make_options(slept=130.0)
    stop = kr.still_limited(opts, 3, last_err)
    text = str(stop.code)
    assert "Google stayed busy" not in text
    assert "per-DAY" not in text
    assert "still rate-limited after 3 passes" in text


def test_the_loop_and_the_ide_share_one_rule(monkeypatch):
    # Non-JSON bare text classified identically as busy by the shared helper and still_limited.
    raw_non_json = "HTTP 429 RESOURCE_EXHAUSTED: server overloaded"
    assert gce.classify_429_body(raw_non_json).kind == "busy"
    opts_busy = _make_options(slept=65.0)
    stop_busy = kr.still_limited(opts_busy, 2, raw_non_json)
    assert "Google stayed busy (shared capacity, not a quota)" in str(stop_busy.code)

    # Quota body without minute/day window: says "a quota was hit", never guesses per-minute or per-day.
    neutral_quota = _wrapped_error(429, "RESOURCE_EXHAUSTED",
                                   "Quota exceeded for metric custom_pool_quota")
    opts_q = _make_options(slept=130.0)
    stop_q = kr.still_limited(opts_q, 3, neutral_quota)
    q_text = str(stop_q.code)
    assert "a quota was hit" in q_text
    assert "per-minute" not in q_text.lower()
    assert "per-day" not in q_text.lower()
    assert "Google stayed busy" not in q_text

    # Quota body naming per-minute / per-day names only the window stated.
    stop_min = kr.still_limited(_make_options(slept=120.0), 3, FREE_TIER_QUOTA_BODY)
    assert "per-minute quota was hit" in str(stop_min.code)
    assert "per-day" not in str(stop_min.code).lower()

    day_body = _wrapped_error(429, "RESOURCE_EXHAUSTED",
                              "Quota exceeded: GenerateRequestsPerDayPerProject")
    stop_day = kr.still_limited(_make_options(slept=60.0), 1, day_body)
    assert "per-day quota was hit" in str(stop_day.code)

    # Prove key_rotation delegates to gemini_client_errors.classify_429_body (one rule, not a copy).
    calls = []
    real_fn = gce.classify_429_body

    def spy(body):
        calls.append(body)
        return real_fn(body)

    monkeypatch.setattr(gce, "classify_429_body", spy)
    kr.still_limited(_make_options(slept=65.0), 2, NEON_BARE_429)
    assert calls == [NEON_BARE_429]


def test_the_stop_words_stay_capped():
    huge_last = "Resource exhausted. " + ("z" * 1500)
    stop = kr.still_limited(_make_options(slept=130.0), 3, huge_last)
    text = str(stop.code)
    assert "last: " in text
    tail = text.split("last: ", 1)[1]
    assert len(tail) <= 300


@pytest.mark.parametrize("last_err", ["429 too many", "Error 429: Too Many Requests",
                                      '{"error": {"code": 429, "message": "Rate limit is exceeded."}}'])
def test_a_bare_429_from_another_provider_never_says_google(last_err):
    # nightred19 (2026-11-19): an Azure or OpenAI 429 with no quota words got Google's busy words.
    stop = kr.still_limited(_make_options(slept=60.0), 3, last_err)
    text = str(stop.code)
    assert "Google" not in text
    assert "still rate-limited after 3 passes" in text
    assert "quota was hit" not in text
