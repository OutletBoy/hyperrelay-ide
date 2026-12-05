"""reasonday-b (A3) -- Gemini direct learns a refused reasoning field once.

docs/PLANS/rebuild-engine/2026-11-17-reasonday-b-gemini-direct-learns-a-refusal.md.
A model with no row of its own is sent the thinking level (or budget) its
line's newest model takes (ASSUMED) or its route states (ROUTE). When Google
AI Studio answers a 400 naming that field, the refusal is learned
(capabilities/learned.py), this turn goes once more without it and the person
reads one plain line. Every other 400 is raised unchanged.

Every test drives the real bridge (google_stream.stream_google) with a fake
SDK client: no network, no key (a fake one), the learned file in a temporary
folder the fixture makes.
"""
from __future__ import annotations

import asyncio
import json
import threading
import types

import pytest
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from server.engine_rebuild import google_stream
from server.engine_rebuild import provider_field_retry as field_retry
from server.engine_rebuild.capabilities import learned, resolver
from server.engine_rebuild.capabilities.profile import Layer
from server.engine_rebuild.capabilities.resolver import resolve
from server.engine_rebuild.stream_events import ModelNotice, TextDelta, TurnError

LEVEL_ASSUMED = "gemini-5-argon"          # continues gemini-4-argon: levels ASSUMED
LEVEL_ASSUMED_2 = "gemini-4-argon-lite"   # a variant of gemini-4-argon: levels ASSUMED
BUDGET_ASSUMED = "gemini-2.5-flash-turbo"  # a variant of gemini-2.5-flash: budget ASSUMED
OWN_ROW = "gemini-4-argon"                # its own row decides its levels
NEW_NAME = "gemini-5-neverseen"           # a brand-new name: only its route can speak


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    relay.mkdir()
    monkeypatch.setenv("HYPERRELAY_RELAY_DIR", str(relay))
    resolver.reset_prefix_inheritance_warned()
    learned._READ_CACHE.clear()
    yield relay
    learned._READ_CACHE.clear()


# ---------------------------------------------------------------------------
# The fake SDK
# ---------------------------------------------------------------------------

def _google_400(message, field=None):
    """A Google API 400 as the SDK raises it (the body Google sends)."""
    error = {"code": 400, "message": message, "status": "INVALID_ARGUMENT"}
    if field:
        error["details"] = [{"@type": "type.googleapis.com/google.rpc.BadRequest",
                             "fieldViolations": [{"field": field, "description": message}]}]
    return genai_errors.ClientError(400, {"error": error}, None)


def _level_400():
    return _google_400("Thinking level is not supported for this model.",
                       field="generation_config.thinking_config.thinking_level")


def _chunk(text):
    return genai_types.GenerateContentResponse(candidates=[genai_types.Candidate(
        content=genai_types.Content(role="model", parts=[genai_types.Part(text=text)]))])


class _FakeGemini:
    """Each send takes the next step: an exception (raised before any reply),
    ("after_text", exc) (one text chunk, then exc), or nothing (a reply)."""

    def __init__(self, steps=()):
        self.steps = list(steps)
        self.configs: list = []
        self.models: list[str] = []
        self.refuse_level = False       # Google refusing every level, as the real one would
        self.lock = threading.Lock()

    def next_step(self, model):
        with self.lock:
            return self.steps.pop(0) if self.steps else None

    def install(self, monkeypatch):
        fake = self

        class _Models:
            async def generate_content_stream(self, *, model, contents, config):
                fake.configs.append(config)
                fake.models.append(model)
                if fake.refuse_level and _level(config) is not None:
                    raise _level_400()
                step = fake.next_step(model)
                if isinstance(step, BaseException):
                    raise step

                async def reply():
                    yield _chunk("ok")
                    if isinstance(step, tuple):
                        raise step[1]
                return reply()

        class _Client:
            def __init__(self, **_kw):
                self.aio = types.SimpleNamespace(models=_Models())

        monkeypatch.setattr(google_stream.genai, "Client", _Client)
        return self


def _ctx(model_id, mode=None, effort="high"):
    from server.engine_rebuild.effort_system import EffortLevel
    from server.engine_rebuild.model_router import get_model_config
    from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
    from server.engine_rebuild.turn_handler import TurnContext
    return TurnContext(
        messages=({"role": "user", "content": [{"type": "text", "text": "hi"}]},),
        system_blocks=("S",), enabled_tools=(), model_config=get_model_config(model_id),
        thinking_spec=ThinkingSpec(mode=mode or ThinkingMode.ENABLED),
        effort_level=EffortLevel(effort) if effort else None,
        session_id="reasonday-test", api_key="fake-key-not-real")


def _turn(model_id, **kw):
    """One turn through the bridge: (events, the error raised or None)."""
    events, raised = [], None

    async def run():
        async for ev in google_stream.stream_google(_ctx(model_id, **kw)):
            events.append(ev)
    try:
        asyncio.run(run())
    except Exception as exc:  # noqa: BLE001 -- the test inspects it
        raised = exc
    return events, raised


def _level(config):
    thinking = config.thinking_config
    return getattr(thinking, "thinking_level", None) if thinking is not None else None


def _budget(config):
    thinking = config.thinking_config
    return getattr(thinking, "thinking_budget", None) if thinking is not None else None


def _learned(model_id, routing="google"):
    learned._READ_CACHE.clear()
    return learned.learned_layer(routing, model_id)


def _notices(events):
    return [e for e in events if isinstance(e, ModelNotice)]


# ---------------------------------------------------------------------------
# The plan's six
# ---------------------------------------------------------------------------

def test_gemini_direct_drops_a_refused_level_retries_once_and_remembers(monkeypatch, _isolated):
    fake = _FakeGemini([_level_400()]).install(monkeypatch)
    events, raised = _turn(LEVEL_ASSUMED)
    assert raised is None and len(fake.configs) == 2
    assert _level(fake.configs[0]) is not None                 # the assumed level went out
    assert _level(fake.configs[1]) is None                     # the retry carries none
    assert _budget(fake.configs[1]) is None                    # and no budget guess either
    assert fake.configs[1].thinking_config.include_thoughts is True   # thoughts still shown
    assert any(isinstance(e, TextDelta) for e in events)
    [notice] = _notices(events)
    assert notice.text == ("Gemini 5 Argon does not accept that thinking level here, so "
                           "HyperRelay sent your message again without it and will leave "
                           "it out for this model.")
    assert _learned(LEVEL_ASSUMED) == {"thinking_levels": (), "thinking_budget_control": False}
    stored = json.loads((_isolated / learned.FILENAME).read_text(encoding="utf-8"))
    assert stored["models"]["google:gemini-5-argon"]["deny"]["thinking_levels"] == "none"

    # The next turn sends no level and gets no 400 (the fake refuses any level).
    fake.configs.clear()
    fake.refuse_level = True
    events, raised = _turn(LEVEL_ASSUMED)
    assert raised is None and len(fake.configs) == 1 and not _notices(events)
    assert _level(fake.configs[0]) is None

    # A restart: every in-process memory gone, the same learned file on disk.
    learned._READ_CACHE.clear()
    resolver.reset_prefix_inheritance_warned()
    profile = resolve(LEVEL_ASSUMED, {"provider": "google", "model": LEVEL_ASSUMED})
    assert profile.thinking_levels == ()
    assert profile.provenance["thinking_levels"] is Layer.LEARNED
    params = google_stream._build_request_params(_ctx(LEVEL_ASSUMED))
    assert _level(params["config"]) is None


def test_a_400_naming_nothing_we_added_is_raised_unchanged(monkeypatch):
    big = "z" * (field_retry.BODY_CAP + 5) + " thinking_level"
    cases = [
        _google_400("contents: an empty part is not allowed."),
        _google_400('Invalid JSON payload received. Unknown name "fooBar": Cannot find field.'),
        genai_errors.ClientError(400, {"message": "<html>bad</html>"}, None),
        genai_errors.ClientError(400, {"error": {"code": 400, "message": big}}, None),
        genai_errors.ClientError(403, {"error": {"code": 403, "message": "thinking_level",
                                                 "status": "PERMISSION_DENIED"}}, None),
        genai_errors.ClientError(429, {"error": {"code": 429, "message": "thinking_level",
                                                 "status": "RESOURCE_EXHAUSTED"}}, None),
    ]
    for exc in cases:
        learned._READ_CACHE.clear()
        fake = _FakeGemini([exc]).install(monkeypatch)
        _events, raised = _turn(LEVEL_ASSUMED)
        assert isinstance(raised, TurnError) and raised.__cause__ is exc, exc
        assert len(fake.configs) == 1, exc
        assert _learned(LEVEL_ASSUMED) == {}, exc

    # A 400 naming the level when no level was sent (thinking off this turn).
    from server.engine_rebuild.thinking_config import ThinkingMode
    fake = _FakeGemini([_level_400()]).install(monkeypatch)
    _events, raised = _turn(LEVEL_ASSUMED, mode=ThinkingMode.DISABLED, effort=None)
    assert isinstance(raised, TurnError) and len(fake.configs) == 1
    assert _learned(LEVEL_ASSUMED) == {}

    # A 400 naming the level when a budget went out: the wire is the truth,
    # even were the level axis inferred too.
    from server.engine_rebuild import gemini_field_retry
    monkeypatch.setattr(gemini_field_retry, "inferred_axes",
                        lambda _m: frozenset({"thinking_levels", "thinking_budget_control"}))
    fake = _FakeGemini([_google_400("thinking_level is not supported for this model.")]
                       ).install(monkeypatch)
    _events, raised = _turn(BUDGET_ASSUMED)
    assert _budget(fake.configs[0]) is not None and _level(fake.configs[0]) is None
    assert isinstance(raised, TurnError) and len(fake.configs) == 1
    assert _learned(BUDGET_ASSUMED) == {}


def test_no_retry_after_text_reached_the_person(monkeypatch):
    fake = _FakeGemini([("after_text", _level_400())]).install(monkeypatch)
    events, raised = _turn(LEVEL_ASSUMED)
    assert isinstance(raised, TurnError) and raised.status == 400
    assert len(fake.configs) == 1
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["ok"]
    assert not _notices(events)
    assert _learned(LEVEL_ASSUMED) == {}


def test_a_refused_level_on_a_model_with_its_own_row_is_not_learned(monkeypatch):
    fake = _FakeGemini([_level_400()]).install(monkeypatch)
    events, raised = _turn(OWN_ROW)
    assert isinstance(raised, TurnError) and raised.status == 400
    assert len(fake.configs) == 1 and _level(fake.configs[0]) is not None
    assert not _notices(events)
    assert _learned(OWN_ROW) == {}
    assert resolve(OWN_ROW, {"provider": "google", "model": OWN_ROW}).thinking_levels
    # Even when another of its axes is inferred, the row's own levels are not.
    from server.engine_rebuild import gemini_field_retry
    monkeypatch.setattr(gemini_field_retry, "inferred_axes",
                        lambda _m: frozenset({"tool_calling", "thinking_budget_control"}))
    fake = _FakeGemini([_level_400()]).install(monkeypatch)
    _events, raised = _turn(OWN_ROW)
    assert isinstance(raised, TurnError) and len(fake.configs) == 1
    assert _learned(OWN_ROW) == {}


def test_two_turns_learning_at_once_both_keep_theirs(monkeypatch):
    barrier = threading.Barrier(2, timeout=20)

    class _Both(_FakeGemini):
        def __init__(self):
            super().__init__()
            self.refused: set[str] = set()

        def next_step(self, model):
            with self.lock:
                first = model not in self.refused
                self.refused.add(model)
            if first:
                barrier.wait()          # both turns reach their refusal together
                return _level_400()
            return None

    fake = _Both().install(monkeypatch)
    results: dict[str, tuple] = {}

    def run(model):
        results[model] = _turn(model)
    threads = [threading.Thread(target=run, args=(m,)) for m in (LEVEL_ASSUMED, LEVEL_ASSUMED_2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert all(not t.is_alive() for t in threads)
    for model in (LEVEL_ASSUMED, LEVEL_ASSUMED_2):
        events, raised = results[model]
        assert raised is None and len(_notices(events)) == 1, model
        assert _learned(model)["thinking_levels"] == (), model
    assert len(fake.configs) == 4


def test_a_torn_learned_file_is_nothing_learned(monkeypatch, _isolated):
    path = _isolated / learned.FILENAME
    path.write_text('{"version": 1, "models": {"google:gemini-5-argon": {"deny": '
                    '{"thinking_levels": "no', encoding="utf-8")
    assert _learned(LEVEL_ASSUMED) == {}
    fake = _FakeGemini().install(monkeypatch)
    _events, raised = _turn(LEVEL_ASSUMED)
    assert raised is None and _level(fake.configs[0]) is not None
    # A well-formed file whose level entry is not the stored word: nothing learned.
    for foreign in (["low"], "all", "", None, False, 0):
        path.write_text(json.dumps({"version": 1, "models": {"google:gemini-5-argon": {
            "deny": {"thinking_levels": foreign}}}}), encoding="utf-8")
        assert _learned(LEVEL_ASSUMED) == {}, foreign


# ---------------------------------------------------------------------------
# fix round 1 (F1, F2): a refusal for a knob already learned -- a request
# built before the learning (another chat, the outer transient retry, a key
# rotation) -- is dropped again, learns nothing new and never turns thinking off
# ---------------------------------------------------------------------------

def _server_503():
    return genai_errors.ServerError(503, {"error": {"code": 503, "message": "overloaded",
                                                   "status": "UNAVAILABLE"}}, None)


def _drain(ctx):
    events, raised = [], None

    async def run():
        async for ev in google_stream.stream_google(ctx):
            events.append(ev)
    try:
        asyncio.run(run())
    except Exception as exc:  # noqa: BLE001 -- the test inspects it
        raised = exc
    return events, raised


def test_a_stale_request_for_an_already_learned_level_retries_and_learns_nothing_new(monkeypatch):
    """(a) The request was built before another chat learned the level; Google
    refuses it again, naming the field's path (thinking_config.thinking_level)."""
    stale = _ctx(LEVEL_ASSUMED)                         # carries the assumed level
    assert learned.record_denial("google", LEVEL_ASSUMED,
                                 {"thinking_levels": (), "thinking_budget_control": False})
    before = _learned(LEVEL_ASSUMED)
    fake = _FakeGemini([_level_400()]).install(monkeypatch)
    events, raised = _drain(stale)
    assert raised is None and len(fake.configs) == 2
    assert _level(fake.configs[0]) is not None and _level(fake.configs[1]) is None
    assert fake.configs[1].thinking_config is not None             # thinking stays on
    assert fake.configs[1].thinking_config.include_thoughts is True
    assert "thinking_supported" not in _learned(LEVEL_ASSUMED)
    assert _learned(LEVEL_ASSUMED) == before                        # nothing new learned
    assert not _notices(events)                                     # no repeat "learned" line
    assert any(isinstance(e, TextDelta) for e in events)


def test_the_outer_retry_resending_the_original_request_learns_nothing_new(monkeypatch):
    """(b) Turn 1: level refused, learned, retry hits a 503 (raised, retriable).
    The caller re-enters with the ORIGINAL context: refused again, dropped
    again, answered; thinking never learned off; one line in the whole turn."""
    original = _ctx(LEVEL_ASSUMED)
    fake = _FakeGemini([_level_400(), _server_503(), _level_400()]).install(monkeypatch)
    events1, raised1 = _drain(original)
    assert isinstance(raised1, TurnError) and raised1.retriable is True
    events2, raised2 = _drain(original)
    assert raised2 is None and len(fake.configs) == 4
    assert _level(fake.configs[2]) is not None and _level(fake.configs[3]) is None
    assert fake.configs[3].thinking_config is not None
    assert "thinking_supported" not in _learned(LEVEL_ASSUMED)
    assert _learned(LEVEL_ASSUMED) == {"thinking_levels": (), "thinking_budget_control": False}
    assert len(_notices(events1 + events2)) == 1


def test_a_whole_config_refusal_still_turns_thinking_off_and_a_level_word_never_does(monkeypatch):
    """(c) Text naming thinking_config / include_thoughts and no level or
    budget word turns thinking off; a level word (even inside the
    thinking_config path) never falls through to that."""
    for text in ('Unknown name "include_thoughts" at \'generation_config.thinking_config\'.',
                 "thinking_config is not supported for this model."):
        learned.clear("google", LEVEL_ASSUMED)
        learned._READ_CACHE.clear()
        fake = _FakeGemini([_google_400(text)]).install(monkeypatch)
        events, raised = _turn(LEVEL_ASSUMED)
        assert raised is None and len(fake.configs) == 2, text
        assert fake.configs[1].thinking_config is None, text
        assert _learned(LEVEL_ASSUMED)["thinking_supported"] is False, text
    # A budget model: a 400 naming the level inside the thinking_config path is
    # not its budget and not the whole config -- raised unchanged.
    learned._READ_CACHE.clear()
    fake = _FakeGemini([_google_400(
        "Unknown name \"thinking_level\" at 'generation_config.thinking_config'.")]
    ).install(monkeypatch)
    _events, raised = _turn(BUDGET_ASSUMED)
    assert isinstance(raised, TurnError) and len(fake.configs) == 1
    assert _learned(BUDGET_ASSUMED) == {}


def test_two_chats_on_the_same_model_refused_at_once_never_turn_thinking_off(monkeypatch):
    """F2: the same model, two chats, both requests built before either learns."""
    barrier = threading.Barrier(2, timeout=20)

    class _SameModel(_FakeGemini):
        def __init__(self):
            super().__init__()
            self.refused: set[str] = set()

        def next_step(self, model):
            me = threading.current_thread().name
            with self.lock:
                first = me not in self.refused
                self.refused.add(me)
            if first:
                barrier.wait()
                return _level_400()
            return None

    fake = _SameModel().install(monkeypatch)
    results: dict[str, tuple] = {}

    def run(name):
        results[name] = _turn(LEVEL_ASSUMED)
    threads = [threading.Thread(target=run, args=(n,), name=n) for n in ("chat-1", "chat-2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(60)
    assert all(not t.is_alive() for t in threads)
    for name in ("chat-1", "chat-2"):
        events, raised = results[name]
        assert raised is None and any(isinstance(e, TextDelta) for e in events), name
        assert len(_notices(events)) <= 1, name
    assert len(fake.configs) == 4
    assert all(_level(c) is None and c.thinking_config is not None for c in fake.configs[2:])
    assert _learned(LEVEL_ASSUMED) == {"thinking_levels": (), "thinking_budget_control": False}


# ---------------------------------------------------------------------------
# The rest of the class: a budget, the whole config, the limit, a new name
# ---------------------------------------------------------------------------

def test_a_refused_budget_is_learned_too(monkeypatch):
    fake = _FakeGemini([_google_400("thinking_budget is not supported by this model.")]
                       ).install(monkeypatch)
    events, raised = _turn(BUDGET_ASSUMED)
    assert raised is None and len(fake.configs) == 2
    assert _budget(fake.configs[0]) is not None and _budget(fake.configs[1]) is None
    assert "thinking budget" in _notices(events)[0].text
    assert _learned(BUDGET_ASSUMED) == {"thinking_budget_control": False}


def test_a_refused_thinking_config_turns_thinking_off(monkeypatch):
    fake = _FakeGemini([_google_400(
        "Invalid JSON payload received. Unknown name \"thinkingConfig\" at "
        "'generation_config': Cannot find field.")]).install(monkeypatch)
    events, raised = _turn(LEVEL_ASSUMED)
    assert raised is None and len(fake.configs) == 2
    assert fake.configs[1].thinking_config is None
    assert _learned(LEVEL_ASSUMED)["thinking_supported"] is False
    assert "thinking here" in _notices(events)[0].text


def test_a_refused_output_limit_is_left_unset(monkeypatch):
    fake = _FakeGemini([_google_400("The specified maxOutputTokens value is out of range.")]
                       ).install(monkeypatch)
    _events, raised = _turn(LEVEL_ASSUMED)
    assert raised is None and len(fake.configs) == 2
    assert fake.configs[0].max_output_tokens and fake.configs[1].max_output_tokens is None
    assert _learned(LEVEL_ASSUMED) == {"max_output_tokens": None}


def test_a_400_naming_a_kept_level_and_a_guessed_limit_still_drops_the_limit(monkeypatch):
    # spec re-review N1: a level word whose knob is not ours to drop must not hide the limit check.
    from server.engine_rebuild import gemini_field_retry
    monkeypatch.setattr(gemini_field_retry, "inferred_axes", lambda _m: frozenset({"max_output_tokens"}))
    fake = _FakeGemini([_google_400("Thinking level is not supported and the specified maxOutputTokens "
                                    "value is out of range.")]).install(monkeypatch)
    _events, raised = _turn(OWN_ROW)
    assert raised is None and len(fake.configs) == 2
    assert _level(fake.configs[1]) is not None          # its own row's level is kept
    assert fake.configs[0].max_output_tokens and fake.configs[1].max_output_tokens is None


def test_a_retry_refused_again_is_raised_and_never_sent_a_third_time(monkeypatch):
    fake = _FakeGemini([_level_400(), _google_400("thinkingConfig is not supported")]
                       ).install(monkeypatch)
    _events, raised = _turn(LEVEL_ASSUMED)
    assert isinstance(raised, TurnError) and raised.status == 400
    assert len(fake.configs) == 2


def test_a_new_name_whose_route_states_levels_learns_the_same_way(monkeypatch):
    """The route facts reasonday-a adds: a brand-new name takes its route's
    levels (ROUTE), and a refusal narrows them exactly as an assumed row's."""
    facts = dict(resolver._cached_route_facts())
    facts["google"] = {**facts.get("google", {}), "thinking_levels": ["low", "medium", "high"]}
    monkeypatch.setattr(resolver, "_cached_route_facts", lambda: facts)
    assert resolve(NEW_NAME, {"provider": "google", "model": NEW_NAME}
                   ).provenance["thinking_levels"] is Layer.ROUTE
    fake = _FakeGemini([_level_400()]).install(monkeypatch)
    _events, raised = _turn(NEW_NAME)
    assert raised is None and len(fake.configs) == 2
    assert _level(fake.configs[0]) is not None and _level(fake.configs[1]) is None
    assert _learned(NEW_NAME) == {"thinking_levels": ()}
    assert resolve(NEW_NAME, {"provider": "google", "model": NEW_NAME}).thinking_levels == ()


def test_one_spelling_learns_for_every_spelling(monkeypatch):
    fake = _FakeGemini([_level_400()]).install(monkeypatch)
    events, raised = _turn("GEMINI-5.ARGON")
    assert raised is None and len(fake.configs) == 2
    assert _learned(LEVEL_ASSUMED)["thinking_levels"] == ()
    assert _notices(events)[0].text.startswith("Gemini 5 Argon does not accept")


def test_a_learned_file_that_cannot_be_saved_still_answers(monkeypatch, caplog):
    def broken(*_a, **_k):
        raise OSError("disk full")
    monkeypatch.setattr(learned, "_atomic_write", broken)
    fake = _FakeGemini([_level_400()]).install(monkeypatch)
    events, raised = _turn(LEVEL_ASSUMED)
    assert raised is None and len(fake.configs) == 2
    assert "will leave it out" not in _notices(events)[0].text   # nothing was saved


def test_learned_level_denial_round_trips_and_merges_with_others():
    assert "thinking_levels" in learned.DENIABLE and "thinking_budget_control" in learned.DENIABLE
    assert learned.record_denial("google", LEVEL_ASSUMED, {"thinking_levels": ()}) is True
    assert learned.record_denial("google", LEVEL_ASSUMED, {"max_output_tokens": 1000}) is True
    assert _learned(LEVEL_ASSUMED) == {"thinking_levels": (), "max_output_tokens": 1000}
    # Anything but "no levels" is not a denial: a level list is never stored.
    assert learned.record_denial("google", "gemini-6-argon", {"thinking_levels": ("low",)}) is False
    assert learned.forget(LEVEL_ASSUMED) is True and _learned(LEVEL_ASSUMED) == {}
    # A model that has its own row (one added later): a learned "no levels"
    # does not apply, the row's levels win at once.
    assert learned.record_denial("google", OWN_ROW, {"thinking_levels": ()}) is True
    learned._READ_CACHE.clear()
    profile = resolve(OWN_ROW, {"provider": "google", "model": OWN_ROW})
    assert profile.thinking_levels and profile.provenance["thinking_levels"] is Layer.MANIFEST
