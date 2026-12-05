"""modelcache MC-1: the saved model list opens instantly and still picks up new models.

Plan: docs/PLANS/ide-chat-experience/2026-09-26-modelcache-the-model-list-opens-instantly.md
Dispatch: docs/superpowers/dispatch-queue/2026-09-26-modelcache-1-implement.md

Every edge case the plan names, each both ways: first run; provider offline or
key invalid; two refreshes at once; a huge list; a slow provider; a key
removed; a key changed; a corrupt or unreadable store; an unknown provider;
clock skew. Plus the new / withdrawn flags, key hygiene, the routes, the
roster hook and the timer.

No network and no real key: every provider call is an injected fake adapter.
"""
from __future__ import annotations

import asyncio
import io
import json
import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from server.engine_rebuild.capabilities import model_list_refresh as refresh
from server.engine_rebuild.capabilities import model_list_store as store
from server.engine_rebuild.capabilities import roster_listing
from server.engine_rebuild.capabilities.adapters import DiscoveredModel

KEY_A = "xai-fake-key-AAAA-never-real-0000"
KEY_B = "xai-fake-key-BBBB-never-real-1111"
ANT_KEY = "sk-ant-fake-never-real-2222"


def _xai(key=KEY_A, model="grok-4"):
    return {"id": f"agent-{key[-4:]}", "provider": "xai", "api_key": key, "model": model}


def _ant(key=ANT_KEY, model="claude-x"):
    return {"id": "agent-ant", "provider": "anthropic", "api_key": key, "model": model}


class _Adapter:
    """A fake discover(key, base) that counts calls and can be steered."""

    def __init__(self, *ids, delay=0.0, error=None, gate=None):
        self.ids = list(ids)
        self.delay = delay
        self.error = error
        self.gate = gate
        self.calls = 0
        self.keys = []

    async def __call__(self, key, base=""):
        self.calls += 1
        self.keys.append(key)
        if self.gate is not None:
            await asyncio.to_thread(self.gate.wait, 10)
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error is not None:
            raise self.error
        return [DiscoveredModel(model_id=i, display_name=i.upper()) for i in self.ids]


@pytest.fixture(autouse=True)
def _clean_globals():
    refresh._FLIGHTS.clear()
    refresh._RUNNING.clear()
    yield
    stop = refresh._TIMER.get("stop")
    if stop is not None:
        stop.set()
    refresh._TIMER.update(thread=None, stop=None)
    refresh._FLIGHTS.clear()
    refresh._RUNNING.clear()


def _run(coro):
    return asyncio.run(coro)


def _refresh(tmp_path, records, provider, adapters, **kw):
    return _run(refresh.refresh_provider(tmp_path, records, provider,
                                         adapters=adapters, **kw))


def _ids(view):
    return [m["model_id"] for m in view["models"]]


def _entry(tmp_path, group, key, base=""):
    return store.load(tmp_path)["entries"].get(
        store.entry_key(group, refresh.fingerprint(group, key, base)))


# ---------------------------------------------------------------------------
# first run
# ---------------------------------------------------------------------------

def test_first_run_nothing_saved_answers_empty_and_asks_for_a_refresh(tmp_path):
    records = [_xai()]
    view = refresh.read_view(tmp_path, records, "xai")
    assert view["known"] is True and view["saved"] is False
    assert view["models"] == [] and view["updated_at"] == ""
    assert refresh.needs_refresh(tmp_path, records, "xai") is True


def test_first_fill_marks_nothing_new_and_a_fresh_list_needs_no_refresh(tmp_path):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4", "grok-5")})
    view = refresh.read_view(tmp_path, records, "xai")
    assert view["saved"] is True and _ids(view) == ["grok-4", "grok-5"]
    assert not any(m["new"] for m in view["models"]), "first fill is the baseline"
    assert refresh.needs_refresh(tmp_path, records, "xai") is False


def test_list_survives_a_restart(tmp_path):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    reread = json.loads(store.store_path(tmp_path).read_text(encoding="utf-8"))
    assert reread["version"] == store.SCHEMA_VERSION
    assert _ids(refresh.read_view(tmp_path, records, "xai")) == ["grok-4"]


# ---------------------------------------------------------------------------
# new ids
# ---------------------------------------------------------------------------

def test_an_id_added_after_the_first_fill_is_new_until_seen(tmp_path):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4", "grok-6")})
    view = refresh.read_view(tmp_path, records, "xai")
    flags = {m["model_id"]: m["new"] for m in view["models"]}
    assert flags == {"grok-4": False, "grok-6": True}
    # still new across another refresh until a picker marks it seen
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4", "grok-6")})
    assert {m["model_id"]: m["new"] for m in
            refresh.read_view(tmp_path, records, "xai")["models"]}["grok-6"] is True

    def _clear(root):
        for e in root["entries"].values():
            store.mark_seen(e, {"grok-6"})
    store.update(tmp_path, _clear)
    assert not any(m["new"] for m in refresh.read_view(tmp_path, records, "xai")["models"])


# ---------------------------------------------------------------------------
# withdrawn ids
# ---------------------------------------------------------------------------

def test_a_withdrawn_id_stays_listed_only_while_something_uses_it(tmp_path):
    records = [_xai(model="grok-4")]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4", "grok-3")})
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-3")})
    view = refresh.read_view(tmp_path, records, "xai")
    row = {m["model_id"]: m for m in view["models"]}
    assert row["grok-4"]["withdrawn"] is True, "the roster still uses grok-4"
    assert row["grok-3"]["withdrawn"] is False

    unused = [_xai(model="grok-3")]  # nothing uses grok-4 any more
    assert "grok-4" not in _ids(refresh.read_view(tmp_path, unused, "xai"))
    # a browser-side per-chat choice keeps it listed through in_use
    kept = refresh.read_view(tmp_path, unused, "xai", {"grok-4"})
    assert {m["model_id"]: m["withdrawn"] for m in kept["models"]}["grok-4"] is True


def test_a_withdrawn_id_that_returns_is_no_longer_withdrawn(tmp_path):
    records = [_xai(model="grok-4")]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4", "grok-3")})
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-3")})
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-3", "grok-4")})
    rows = {m["model_id"]: m for m in refresh.read_view(tmp_path, records, "xai")["models"]}
    assert rows["grok-4"]["withdrawn"] is False and rows["grok-4"]["new"] is False


def test_a_long_withdrawn_unused_id_is_dropped_but_a_used_one_is_kept():
    long_ago = (datetime.now(timezone.utc) - timedelta(
        seconds=store.WITHDRAWN_RETENTION_SECONDS + 60)).isoformat()
    entry = store.new_entry("xai", "fp-x")
    entry["updated_at"] = long_ago
    entry["models"] = [
        {"model_id": "old-unused", "withdrawn_at": long_ago, "new": False},
        {"model_id": "old-used", "withdrawn_at": long_ago, "new": False},
    ]
    store.apply_success(entry, [{"model_id": "grok-5"}], store.now_iso(), {"old-used"})
    assert [m["model_id"] for m in entry["models"]] == ["grok-5", "old-used"]


# ---------------------------------------------------------------------------
# provider offline / key invalid / empty listing
# ---------------------------------------------------------------------------

# Each message carries a marker no timestamp or hex digest can hold: a bare "401" turned up by
# chance in a stamp's microseconds and failed the 2026-10-31 nightly.
_LEAK = "zz-leak-marker"


@pytest.mark.parametrize("error", [ConnectionError(f"offline {_LEAK}"),
                                   PermissionError(f"401 Unauthorized {_LEAK}")])
def test_a_failed_refresh_keeps_the_saved_list_and_says_why(tmp_path, error):
    _check_failed_refresh(tmp_path, error)


# the 2026-10-31 nightly's stamp: its microseconds hold "401"
_STAMP_WITH_401 = "2026-10-31T01:33:23.274019+00:00"


def test_a_timestamp_that_holds_the_message_text_is_not_a_leak(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "now_iso", lambda: _STAMP_WITH_401)
    _check_failed_refresh(tmp_path, PermissionError(f"401 Unauthorized {_LEAK}"))
    assert "401" in json.dumps(refresh.read_view(tmp_path, [_xai()], "xai")), (
        "the pinned stamp must still hold the text that fooled the old check")


def _check_failed_refresh(tmp_path, error):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4", "grok-5")})
    result = _refresh(tmp_path, records, "xai", {"xai": _Adapter(error=error)})
    assert result["keys"][0]["error"] == type(error).__name__
    view = refresh.read_view(tmp_path, records, "xai")
    assert _ids(view) == ["grok-4", "grok-5"], "a failure never wipes the list"
    assert view["sources"][0]["error"] == type(error).__name__
    dumped = json.dumps(view)
    assert str(error) not in dumped and _LEAK not in dumped, (
        "only the exception class is reported, never its message")
    # and the next success clears the error
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    assert refresh.read_view(tmp_path, records, "xai")["sources"][0]["error"] == ""


def test_an_empty_listing_is_a_failure_not_a_wipe(tmp_path):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    result = _refresh(tmp_path, records, "xai", {"xai": _Adapter()})
    assert result["keys"][0]["error"]
    assert _ids(refresh.read_view(tmp_path, records, "xai")) == ["grok-4"]


# ---------------------------------------------------------------------------
# the person's pinned model (nightly-a group A): the picker keeps it, the
# saved list never records it as something the provider returned
# ---------------------------------------------------------------------------

def _saved_ids(tmp_path, key=KEY_A):
    return [m["model_id"] for m in (_entry(tmp_path, "xai", key) or {}).get("models", [])]


def test_a_pinned_model_still_listed_is_saved_as_a_normal_row(tmp_path):
    records = [_xai(model="grok-4")]
    result = _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4", "grok-5")})
    assert result["keys"][0] == {"fingerprint": refresh.fingerprint("xai", KEY_A),
                                 "shared": False, "error": "", "count": 2}
    assert _saved_ids(tmp_path) == ["grok-4", "grok-5"]
    rows = {m["model_id"]: m for m in refresh.read_view(tmp_path, records, "xai")["models"]}
    assert rows["grok-4"]["withdrawn"] is False


def test_a_pinned_model_the_provider_dropped_is_marked_in_the_picker_not_saved(tmp_path):
    records = [_xai(model="grok-4")]
    adapter = _Adapter("grok-3")
    result = _refresh(tmp_path, records, "xai", {"xai": adapter})
    assert result["keys"][0]["count"] == 1, "only what the provider returned"
    assert _saved_ids(tmp_path) == ["grok-3"], "the pin is never saved as discovered"
    # the live picker still shows the pinned model, tagged
    live = _run(roster_listing.list_live_models("xai", records, adapters={"xai": adapter}))
    marked = {m["model_id"]: m["sources"] for m in live["models"]}
    assert marked["grok-4"] == [roster_listing.not_listed_label("from xAI")]
    assert roster_listing.only_marks_a_pick(live["models"][0]) is False
    assert roster_listing.only_marks_a_pick(
        next(m for m in live["models"] if m["model_id"] == "grok-4")) is True


def test_an_empty_listing_with_a_pinned_model_is_a_failure_on_first_fill(tmp_path):
    records = [_xai(model="grok-4")]
    result = _refresh(tmp_path, records, "xai", {"xai": _Adapter()})
    assert result["keys"][0]["error"] == "the provider returned no models"
    entry = _entry(tmp_path, "xai", KEY_A)
    assert entry["models"] == [] and entry["updated_at"] == "", "no empty cache saved"
    assert refresh.read_view(tmp_path, records, "xai")["saved"] is False


@pytest.mark.parametrize("pinned", ["m-00000", "grok-4"], ids=["pin-inside", "pin-outside"])
def test_a_listing_exactly_at_the_cap_is_whole_with_or_without_the_pin(tmp_path, pinned):
    records = [_xai(model=pinned)]
    ids = [f"m-{i:05d}" for i in range(store.MAX_MODELS_PER_ENTRY)]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter(*ids)})
    entry = _entry(tmp_path, "xai", KEY_A)
    assert entry["truncated"] is False
    assert len(entry["models"]) == store.MAX_MODELS_PER_ENTRY
    assert pinned in ids or pinned not in _saved_ids(tmp_path)


def test_a_failed_attempt_is_not_retried_on_every_open(tmp_path):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter(error=ConnectionError())})
    assert refresh.needs_refresh(tmp_path, records, "xai") is False
    later = datetime.now(timezone.utc) + timedelta(
        seconds=refresh.FAILURE_RETRY_SECONDS + 5)
    assert refresh.needs_refresh(tmp_path, records, "xai", now=later) is True


def test_a_saved_list_goes_stale_after_the_window(tmp_path):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    soon = datetime.now(timezone.utc) + timedelta(seconds=refresh.STALE_AFTER_SECONDS - 30)
    late = datetime.now(timezone.utc) + timedelta(seconds=refresh.STALE_AFTER_SECONDS + 30)
    assert refresh.needs_refresh(tmp_path, records, "xai", now=soon) is False
    assert refresh.needs_refresh(tmp_path, records, "xai", now=late) is True


# ---------------------------------------------------------------------------
# two refreshes at once
# ---------------------------------------------------------------------------

def test_two_refreshes_of_one_key_make_one_call_and_both_get_the_result(tmp_path):
    records = [_xai()]
    gate = threading.Event()
    adapter = _Adapter("grok-4", "grok-5", gate=gate)
    results = []

    def _go():
        results.append(_refresh(tmp_path, records, "xai", {"xai": adapter}))

    threads = [threading.Thread(target=_go) for _ in range(2)]
    for t in threads:
        t.start()
    deadline = time.monotonic() + 5
    while len(refresh._FLIGHTS) == 0 and time.monotonic() < deadline:
        time.sleep(0.01)
    time.sleep(0.2)  # the second caller joins the flight
    gate.set()
    for t in threads:
        t.join(10)
    assert adapter.calls == 1, "the second refresh reuses the first one's call"
    shared = sorted(r["keys"][0]["shared"] for r in results)
    assert shared == [False, True]
    assert all(r["keys"][0]["count"] == 2 for r in results)
    json.loads(store.store_path(tmp_path).read_text(encoding="utf-8"))  # not torn


def test_sequential_refreshes_each_call_the_provider(tmp_path):
    """The other polarity: single-flight only merges CONCURRENT refreshes."""
    records = [_xai()]
    adapter = _Adapter("grok-4")
    _refresh(tmp_path, records, "xai", {"xai": adapter})
    _refresh(tmp_path, records, "xai", {"xai": adapter})
    assert adapter.calls == 2


def test_parallel_writes_of_different_providers_lose_nothing(tmp_path):
    records = [_xai(), _ant()]
    adapters = {"xai": _Adapter("grok-4"), "anthropic": _Adapter("claude-x")}
    threads = [threading.Thread(target=_refresh, args=(tmp_path, records, p, adapters))
               for p in ("xai", "anthropic") for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert _entry(tmp_path, "xai", KEY_A) is not None
    assert _entry(tmp_path, "anthropic", ANT_KEY) is not None
    assert not list(tmp_path.glob(".model_list_cache.*.tmp")), "no temp debris"


# ---------------------------------------------------------------------------
# a huge list
# ---------------------------------------------------------------------------

def test_a_huge_list_is_capped_flagged_and_still_read_at_once(tmp_path):
    records = [_xai()]
    ids = [f"m-{i:05d}" for i in range(store.MAX_MODELS_PER_ENTRY + 2000)]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter(*ids)})
    started = time.perf_counter()
    view = refresh.read_view(tmp_path, records, "xai")
    elapsed = time.perf_counter() - started
    assert len(view["models"]) == store.MAX_MODELS_PER_ENTRY
    assert view["sources"][0]["truncated"] is True
    assert elapsed < 1.0, f"read took {elapsed:.3f}s"


def test_a_list_under_the_cap_is_whole_and_not_flagged(tmp_path):
    records = [_xai()]
    ids = [f"m-{i:05d}" for i in range(store.MAX_MODELS_PER_ENTRY)]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter(*ids)})
    view = refresh.read_view(tmp_path, records, "xai")
    assert len(view["models"]) == len(ids) and view["sources"][0]["truncated"] is False


# ---------------------------------------------------------------------------
# a slow provider
# ---------------------------------------------------------------------------

def test_a_slow_provider_never_holds_back_a_fast_one(tmp_path):
    records = [_xai(), _ant()]
    gate = threading.Event()
    adapters = {"xai": _Adapter("grok-4", gate=gate), "anthropic": _Adapter("claude-x")}
    worker = threading.Thread(target=lambda: _run(refresh.refresh_all(
        tmp_path, records, ["xai", "anthropic"], adapters=adapters)))
    worker.start()
    deadline = time.monotonic() + 5
    while _entry(tmp_path, "anthropic", ANT_KEY) is None and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        assert _entry(tmp_path, "anthropic", ANT_KEY) is not None, (
            "the fast provider is saved while the slow one is still out")
        assert _entry(tmp_path, "xai", KEY_A) is None
    finally:
        gate.set()
        worker.join(10)
    assert _entry(tmp_path, "xai", KEY_A) is not None


def test_a_provider_past_its_timeout_fails_and_keeps_its_list(tmp_path):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    result = _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-9", delay=2)},
                      timeout=0.2)
    assert result["keys"][0]["error"] == "timed out"
    assert _ids(refresh.read_view(tmp_path, records, "xai")) == ["grok-4"]


def test_a_provider_inside_its_timeout_succeeds(tmp_path):
    records = [_xai()]
    result = _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-9", delay=0.05)},
                      timeout=2)
    assert result["keys"][0]["error"] == ""


# ---------------------------------------------------------------------------
# key removed / key changed / two keys
# ---------------------------------------------------------------------------

def test_a_removed_key_is_hidden_at_once_and_dropped_from_the_file(tmp_path):
    records = [_xai(), _ant()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    _refresh(tmp_path, records, "anthropic", {"anthropic": _Adapter("claude-x")})
    without_xai = [_ant()]
    assert refresh.read_view(tmp_path, without_xai, "xai")["models"] == []
    assert refresh.prune(tmp_path, without_xai) == 1
    assert _entry(tmp_path, "xai", KEY_A) is None
    assert _entry(tmp_path, "anthropic", ANT_KEY) is not None, "other keys untouched"
    assert refresh.prune(tmp_path, without_xai) == 0, "nothing left to drop"


def test_a_changed_key_is_a_new_fingerprint_and_a_fresh_list(tmp_path):
    _refresh(tmp_path, [_xai(KEY_A)], "xai", {"xai": _Adapter("grok-4")})
    changed = [_xai(KEY_B)]
    assert refresh.fingerprint("xai", KEY_A) != refresh.fingerprint("xai", KEY_B)
    assert refresh.read_view(tmp_path, changed, "xai")["models"] == []
    assert refresh.needs_refresh(tmp_path, changed, "xai") is True
    adapter = _Adapter("grok-5")
    _refresh(tmp_path, changed, "xai", {"xai": adapter})
    assert adapter.keys == [KEY_B]
    assert _ids(refresh.read_view(tmp_path, changed, "xai")) == ["grok-5"]
    assert _entry(tmp_path, "xai", KEY_A) is None, "the old key's list is pruned"


def test_two_keys_for_one_provider_are_listed_separately_and_merged(tmp_path):
    records = [_xai(KEY_A), _xai(KEY_B)]
    calls = {}

    async def per_key(key, base=""):
        calls[key] = calls.get(key, 0) + 1
        return [DiscoveredModel(model_id="grok-shared"),
                DiscoveredModel(model_id=f"grok-{key[-4:]}")]
    _refresh(tmp_path, records, "xai", {"xai": per_key})
    assert calls == {KEY_A: 1, KEY_B: 1}
    assert _ids(refresh.read_view(tmp_path, records, "xai")) == [
        "grok-0000", "grok-1111", "grok-shared"]


# ---------------------------------------------------------------------------
# corrupt / unreadable store
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("content", ["{not json", "[]", '{"entries": 5}',
                                     '{"entries": {"x": {"models": "nope"}}}'])
def test_a_corrupt_store_reads_as_empty_and_is_rewritten(tmp_path, content):
    store.store_path(tmp_path).write_text(content, encoding="utf-8")
    records = [_xai()]
    view = refresh.read_view(tmp_path, records, "xai")
    assert view["models"] == [] and refresh.needs_refresh(tmp_path, records, "xai")
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    assert _ids(refresh.read_view(tmp_path, records, "xai")) == ["grok-4"]
    json.loads(store.store_path(tmp_path).read_text(encoding="utf-8"))


def test_an_unreadable_store_reads_as_empty(tmp_path):
    store.store_path(tmp_path).mkdir()  # a directory where the file belongs
    assert store.load(tmp_path) == {"version": store.SCHEMA_VERSION, "entries": {}}
    assert refresh.read_view(tmp_path, [_xai()], "xai")["models"] == []


# ---------------------------------------------------------------------------
# unknown provider (the safe floor)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("provider", ["made-up-ai", "", "claude_code"])
def test_an_unknown_provider_has_no_list_no_call_no_crash(tmp_path, provider):
    adapter = _Adapter("x")
    records = [{"provider": provider, "api_key": KEY_A, "model": "m"}]
    result = _refresh(tmp_path, records, provider, {provider or "none": adapter})
    assert result["known"] is False and adapter.calls == 0
    view = refresh.read_view(tmp_path, records, provider)
    assert view["known"] is False and view["models"] == []
    assert refresh.needs_refresh(tmp_path, records, provider) is False
    assert refresh.refresh_in_background(tmp_path, lambda: records, provider) is None


def test_an_azure_key_is_never_offered_to_the_openai_listing(tmp_path):
    azure = {"provider": "openai", "api_key": KEY_A,
             "base_url": "https://x.openai.azure.com/openai/v1"}
    assert refresh.credential_groups([azure], "openai") == {}
    plain = {"provider": "openai", "api_key": KEY_A}
    assert len(refresh.credential_groups([plain], "openai")) == 1


def test_gemini_surfaces_share_one_list_and_vertex_ids_count_as_in_use():
    rec = {"provider": "google", "api_key": KEY_A,
           "model": "publishers/google/models/gemini-9"}
    assert refresh.provider_group("vertex") == refresh.provider_group("google") == "google"
    assert "gemini-9" in refresh.in_use_ids([rec], "google")


# ---------------------------------------------------------------------------
# clock skew
# ---------------------------------------------------------------------------

def _stamp(tmp_path, records, when):
    def _set(root):
        for e in root["entries"].values():
            e["updated_at"] = when
            e["last_attempt_at"] = when
    store.update(tmp_path, _set)


def test_a_future_updated_at_is_skew_refreshed_and_never_fresh_forever(tmp_path):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    _stamp(tmp_path, records, (datetime.now(timezone.utc) + timedelta(days=2)).isoformat())
    view = refresh.read_view(tmp_path, records, "xai")
    assert view["clock_skew"] is True and view["age_seconds"] == 0
    assert refresh.needs_refresh(tmp_path, records, "xai") is True


def test_a_small_future_drift_is_not_skew(tmp_path):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    _stamp(tmp_path, records, (datetime.now(timezone.utc) + timedelta(seconds=30)).isoformat())
    view = refresh.read_view(tmp_path, records, "xai")
    assert view["clock_skew"] is False and view["age_seconds"] == 0
    assert refresh.needs_refresh(tmp_path, records, "xai") is False


def test_an_unparseable_updated_at_is_refreshed(tmp_path):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    _stamp(tmp_path, records, "yesterday-ish")
    assert refresh.needs_refresh(tmp_path, records, "xai") is True
    assert refresh.read_view(tmp_path, records, "xai")["age_seconds"] is None


def test_updated_at_is_the_oldest_key_so_freshness_is_never_overstated(tmp_path):
    records = [_xai(KEY_A), _xai(KEY_B)]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    old = (datetime.now(timezone.utc) - timedelta(hours=3)).isoformat()

    def _age_one(root):
        root["entries"][store.entry_key("xai", refresh.fingerprint("xai", KEY_A))][
            "updated_at"] = old
    store.update(tmp_path, _age_one)
    assert refresh.read_view(tmp_path, records, "xai")["updated_at"] == old


# ---------------------------------------------------------------------------
# key hygiene
# ---------------------------------------------------------------------------

def test_no_key_ever_reaches_the_file_or_the_view(tmp_path):
    records = [_xai(KEY_A), _ant()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    _refresh(tmp_path, records, "anthropic", {"anthropic": _Adapter(error=ValueError(ANT_KEY))})
    text = store.store_path(tmp_path).read_text(encoding="utf-8")
    views = json.dumps([refresh.read_view(tmp_path, records, p) for p in ("xai", "anthropic")])
    for secret in (KEY_A, ANT_KEY):
        assert secret not in text and secret not in views
        assert secret[:12] not in text, "not even a prefix of the key"


# ---------------------------------------------------------------------------
# background refresh + timer
# ---------------------------------------------------------------------------

def test_background_refresh_runs_once_per_provider_at_a_time(tmp_path, monkeypatch):
    gate = threading.Event()
    adapter = _Adapter("grok-4", gate=gate)
    monkeypatch.setattr(roster_listing, "ADAPTERS", {"xai": adapter})
    records = [_xai()]
    first = refresh.refresh_in_background(tmp_path, lambda: records, "xai")
    assert first is not None and refresh.is_refreshing("xai") is True
    assert refresh.refresh_in_background(tmp_path, lambda: records, "xai") is None
    gate.set()
    first.join(10)
    assert refresh.is_refreshing("xai") is False
    assert _ids(refresh.read_view(tmp_path, records, "xai")) == ["grok-4"]
    again = refresh.refresh_in_background(tmp_path, lambda: records, "xai")
    assert again is not None
    again.join(10)


def test_a_crashing_background_refresh_never_escapes(tmp_path):
    def boom():
        raise RuntimeError("roster gone")
    thread = refresh.refresh_in_background(tmp_path, boom, "xai")
    thread.join(10)
    assert refresh.is_refreshing("xai") is False


def test_the_timer_refreshes_every_provider_with_a_key_and_starts_once(tmp_path, monkeypatch):
    kicked = []
    monkeypatch.setattr(refresh, "refresh_in_background",
                        lambda relay, fn, provider, **kw: kicked.append(provider))
    records = [_xai(), _ant(), {"provider": "made-up-ai", "api_key": "k"}]
    stop = refresh.start_timer(tmp_path, lambda: records, interval=0.05, first_delay=0.01)
    assert refresh.start_timer(tmp_path, lambda: records) is stop, "one timer per process"
    deadline = time.monotonic() + 5
    while len(kicked) < 4 and time.monotonic() < deadline:
        time.sleep(0.02)
    stop.set()
    assert {"xai", "anthropic"} <= set(kicked) and "made-up-ai" not in kicked


# ---------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------

class _Sent:
    status = None
    body = None


def _wire(monkeypatch, tmp_path, records, body=None):
    from server.routes import model_list as route
    sent = _Sent()

    def send(handler, data, status=200):
        sent.status, sent.body = status, data
    monkeypatch.setattr(route, "send_json_response", send)
    monkeypatch.setattr(route, "send_json_error",
                        lambda h, m, status=500: send(h, {"ok": False, "error": m}, status))
    monkeypatch.setattr(route, "read_json_body", lambda h: body)
    monkeypatch.setattr(route, "_saved_records", lambda: list(records))
    monkeypatch.setattr(route, "state", SimpleNamespace(relay_dir=str(tmp_path)))
    return route, sent


def test_get_list_answers_from_the_store_and_starts_a_refresh_when_needed(tmp_path, monkeypatch):
    records = [_xai()]
    route, sent = _wire(monkeypatch, tmp_path, records)
    kicked = []
    monkeypatch.setattr(route.refresh, "refresh_in_background",
                        lambda *a, **k: kicked.append(a[2]))
    assert route.handle_get(object(), "/api/models/list", {"provider": ["xai"]}) is True
    assert sent.status == 200 and sent.body["saved"] is False and kicked == ["xai"]

    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    kicked.clear()
    route.handle_get(object(), "/api/models/list", {"provider": ["XAI"]})
    assert _ids(sent.body) == ["grok-4"] and kicked == [], "fresh list: no refresh"
    assert KEY_A not in json.dumps(sent.body)


def test_get_list_refresh_0_never_starts_a_refresh(tmp_path, monkeypatch):
    route, sent = _wire(monkeypatch, tmp_path, [_xai()])
    kicked = []
    monkeypatch.setattr(route.refresh, "refresh_in_background",
                        lambda *a, **k: kicked.append(a[2]))
    route.handle_get(object(), "/api/models/list", {"provider": ["xai"], "refresh": ["0"]})
    assert sent.status == 200 and kicked == []


def test_get_list_rejects_a_missing_provider_and_passes_other_paths(tmp_path, monkeypatch):
    route, sent = _wire(monkeypatch, tmp_path, [])
    assert route.handle_get(object(), "/api/models/list", {}) is True
    assert sent.status == 400
    assert route.handle_get(object(), "/api/models/other", {}) is False


def test_get_list_unknown_provider_is_a_200_safe_floor(tmp_path, monkeypatch):
    route, sent = _wire(monkeypatch, tmp_path, [])
    route.handle_get(object(), "/api/models/list", {"provider": ["made-up-ai"]})
    assert sent.status == 200 and sent.body["known"] is False and sent.body["models"] == []


def test_get_list_in_use_keeps_a_withdrawn_model(tmp_path, monkeypatch):
    records = [_xai(model="grok-3")]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4", "grok-3")})
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-3")})
    route, sent = _wire(monkeypatch, tmp_path, records)
    route.handle_get(object(), "/api/models/list", {"provider": ["xai"], "refresh": ["0"]})
    assert "grok-4" not in _ids(sent.body)
    route.handle_get(object(), "/api/models/list",
                     {"provider": ["xai"], "refresh": ["0"], "in_use": ["grok-4, x"]})
    assert "grok-4" in _ids(sent.body)


def test_post_refresh_wait_returns_the_fresh_view(tmp_path, monkeypatch):
    records = [_xai()]
    route, sent = _wire(monkeypatch, tmp_path, records, body={"provider": "xai", "wait": True})
    monkeypatch.setattr(roster_listing, "ADAPTERS", {"xai": _Adapter("grok-7")})
    written = []
    monkeypatch.setattr(route, "write_models", lambda models, **k: written.append(models))
    assert route.handle_post(object(), "/api/models/refresh") is True
    assert sent.status == 200
    assert _ids(sent.body["providers"][0]) == ["grok-7"]
    assert written, "the L2 capability cache stays fed"


def test_post_refresh_background_answers_at_once(tmp_path, monkeypatch):
    records = [_xai(), _ant()]
    route, sent = _wire(monkeypatch, tmp_path, records, body={})
    started = []
    monkeypatch.setattr(route.refresh, "refresh_in_background",
                        lambda *a, **k: started.append(a[2]) or object())
    route.handle_post(object(), "/api/models/refresh")
    assert sent.status == 200 and sorted(sent.body["started"]) == ["anthropic", "xai"]


@pytest.mark.parametrize("body", [[1], {"provider": 5}, {"provider": "  "}])
def test_post_refresh_rejects_a_bad_body(tmp_path, monkeypatch, body):
    route, sent = _wire(monkeypatch, tmp_path, [], body=body)
    route.handle_post(object(), "/api/models/refresh")
    assert sent.status == 400


def test_post_seen_clears_new_flags(tmp_path, monkeypatch):
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4", "grok-6")})
    route, sent = _wire(monkeypatch, tmp_path, records,
                        body={"provider": "xai", "model_ids": ["grok-6"]})
    route.handle_post(object(), "/api/models/seen")
    assert sent.status == 200 and sent.body["updated_keys"] == 1
    assert not any(m["new"] for m in refresh.read_view(tmp_path, records, "xai")["models"])


@pytest.mark.parametrize("body", [{"provider": "xai"}, {"provider": "xai", "model_ids": [1]},
                                  {"model_ids": ["a"]}])
def test_post_seen_rejects_a_bad_body(tmp_path, monkeypatch, body):
    route, sent = _wire(monkeypatch, tmp_path, [], body=body)
    route.handle_post(object(), "/api/models/seen")
    assert sent.status == 400


def test_the_real_dispatcher_reaches_the_routes(tmp_path, monkeypatch):
    from server import routes
    records = [_xai()]
    _refresh(tmp_path, records, "xai", {"xai": _Adapter("grok-4")})
    route, sent = _wire(monkeypatch, tmp_path, records,
                        body={"provider": "xai", "model_ids": ["grok-4"]})
    handler = SimpleNamespace(path="/api/models/list?provider=xai&refresh=0")
    assert routes.dispatch_get(handler) is True
    assert sent.status == 200 and _ids(sent.body) == ["grok-4"]
    handler = SimpleNamespace(path="/api/models/seen")
    assert routes.dispatch_post(handler) is True and sent.body["ok"] is True
    assert routes.dispatch_get(SimpleNamespace(path="/api/models/nope")) is False


def test_routes_are_registered_in_both_tables():
    from server import routes
    from server.routes import model_list
    assert ("/api/models/", model_list) in routes._GET_DISPATCH
    assert ("/api/models/", model_list) in routes._POST_DISPATCH


# ---------------------------------------------------------------------------
# roster hook + server start
# ---------------------------------------------------------------------------

def test_after_roster_change_prunes_and_warms_the_changed_provider(tmp_path, monkeypatch):
    _refresh(tmp_path, [_xai(), _ant()], "xai", {"xai": _Adapter("grok-4")})
    route, _ = _wire(monkeypatch, tmp_path, [_ant()])
    kicked = []
    monkeypatch.setattr(route.refresh, "refresh_in_background",
                        lambda *a, **k: kicked.append(a[2]))
    route.after_roster_change("anthropic")
    assert _entry(tmp_path, "xai", KEY_A) is None and kicked == ["anthropic"]
    kicked.clear()
    route.after_roster_change(None)
    route.after_roster_change("made-up-ai")
    assert kicked == []


def test_after_roster_change_never_raises(tmp_path, monkeypatch):
    route, _ = _wire(monkeypatch, tmp_path, [])
    monkeypatch.setattr(route.refresh, "prune",
                        lambda *a: (_ for _ in ()).throw(OSError("disk")))
    route.after_roster_change("xai")


class _FakeHandler:
    def __init__(self):
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, code):
        self.status = code

    def send_header(self, *a):
        pass

    def end_headers(self):
        pass


@pytest.mark.parametrize("action,expected", [("add", "xai"), ("update", "xai"),
                                             ("delete", None)])
def test_agents_manage_calls_the_roster_hook(monkeypatch, action, expected):
    from server.routes import agents, model_list
    calls = []
    monkeypatch.setattr(model_list, "after_roster_change", lambda p: calls.append(p))

    class _Mgr:
        def add_agent(self, data):
            return True, "ok"

        def update_agent(self, agent_id, data):
            return True, "ok"

        def delete_agent(self, agent_id):
            return True, "ok"

        def get_active_agent(self):
            return None

        def get_agent(self, agent_id):
            return {"id": agent_id, "provider": "xai"} if action != "delete" else None

    monkeypatch.setattr(agents, "read_json_body", lambda h: {
        "action": action, "agent_id": "a1", "agent": {"provider": "xai"}})
    monkeypatch.setattr(agents, "_resolve_saved_key", lambda m, d: None)
    monkeypatch.setattr(agents, "state", SimpleNamespace(
        relay_dir="unused", get_agent_manager=lambda d: _Mgr()))
    handler = _FakeHandler()
    agents._post_agents_manage(handler)
    assert handler.status == 200 and calls == [expected]


def test_update_role_does_not_touch_the_model_lists(monkeypatch):
    from server.routes import agents, model_list
    calls = []
    monkeypatch.setattr(model_list, "after_roster_change", lambda p: calls.append(p))

    class _Mgr:
        def update_agent_role(self, agent_id, role_id):
            return True, "ok"
    monkeypatch.setattr(agents, "read_json_body", lambda h: {
        "action": "update_role", "agent_id": "a1", "role_id": "r"})
    monkeypatch.setattr(agents, "state", SimpleNamespace(
        relay_dir="unused", get_agent_manager=lambda d: _Mgr()))
    agents._post_agents_manage(_FakeHandler())
    assert calls == []


def test_server_start_starts_the_timer_and_survives_its_failure(tmp_path, monkeypatch):
    from server import background_services as bg
    monkeypatch.setattr(bg, "start_search_and_music", lambda *a, **k: None)
    monkeypatch.setattr(bg, "start_skill_ecosystem", lambda *a, **k: None)
    started = []
    thread = bg.start_after_listen(str(tmp_path), str(tmp_path), str(tmp_path),
                                   str(tmp_path), model_list_timer=lambda: started.append(1))
    thread.join(30)
    assert started == [1]

    def boom():
        raise RuntimeError("no")
    thread = bg.start_after_listen(str(tmp_path), str(tmp_path), str(tmp_path),
                                   str(tmp_path), model_list_timer=boom)
    thread.join(30)
    assert not thread.is_alive()
    skipped = bg.start_after_listen(str(tmp_path), str(tmp_path), str(tmp_path),
                                    str(tmp_path), model_list_timer=False)
    skipped.join(30)
