"""keypool-c1b -- another key of a pool carries the reply on.

Plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-keypool-c1b-another-key-
carries-on.md (items 1-6, its edge cases and plan check folds 1-13). Every
provider here is a fake bridge: a key answers from its own script and raises
the TurnError a real bridge raises at the byte the test chooses. No network,
no real key; the pool's state lives in a temporary folder with a fake clock.
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from server.engine_rebuild import api_client, google_stream, key_pool_continue as kpc
from server.engine_rebuild import key_pool_stream as kps, stop_broker
from server.engine_rebuild.key_pool_errors import RATE
from server.engine_rebuild.key_pool_state import KeyPoolState
from server.engine_rebuild.model_router import Provider as ModelProvider, get_model_config
from server.engine_rebuild.refusal import make_refusal
from server.engine_rebuild.sse_format import format_sse_event
from server.engine_rebuild.stream_events import (
    AttemptDropped,
    ContentBlockCaptured,
    InputTokensUsed,
    KeyRotated,
    ModelRefusal,
    OutputTokensUsed,
    ProgressDelta,
    StreamContinued,
    TextDelta,
    ThinkingDelta,
    ToolUseBlock,
    TurnComplete,
    TurnError,
)
from server.engine_rebuild.thinking_config import ThinkingMode, ThinkingSpec
from server.engine_rebuild.tool_turn_history import build_tool_turn
from server.engine_rebuild.turn_handler import StreamRestarted, TurnContext, stream_turn
from server.key_pool_store import PoolMember, ResolvedPool

ROOT = Path(__file__).resolve().parents[1]
GEMINI = "gemini-2.5-flash"
SESSION = "kpc-session"

GOOGLE_RATE = json.dumps({"error": {"code": 429, "status": "RESOURCE_EXHAUSTED",
                                    "message": "Resource has been exhausted (e.g. check quota)."}})
SERVER_DOWN = json.dumps({"error": {"code": 503, "status": "UNAVAILABLE", "message": "The model is overloaded."}})


def _rate():
    return TurnError("client_error", "429 Too Many Requests", retriable=True,
                     upstream_body=GOOGLE_RATE, status=429)


def _server_down():
    return TurnError("server_error", "503 overloaded", retriable=True,
                     upstream_body=SERVER_DOWN, status=503)


# -- the pool, its clock and a scripted provider ------------------------------------

class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def _handle(tmp_path, n=3, provider="google"):
    clock = Clock()
    members = tuple(PoolMember("m%d" % i, "Key %d" % i, "fixture-key-%d" % i, "")
                    for i in range(1, n + 1))
    state = KeyPoolState(str(tmp_path), clock=clock)
    return kps.KeyPoolHandle(ResolvedPool("pool_w", "Work", provider, members), state), clock


def _k(i):
    return "fixture-key-%d" % i


class Provider:
    """A fake bridge: each key answers from its own script, one step a call.
    A step is a list of events, ending in an exception to raise there (the
    cut), or just an exception. Every request it was sent is kept."""

    def __init__(self, before_raise=None, **scripts):
        self.scripts = {k: list(v) for k, v in scripts.items()}
        self.requests: list = []
        self.before_raise = before_raise

    async def __call__(self, context):
        self.requests.append(context)
        script = self.scripts.get(context.api_key) or [[TextDelta(text="(no script)")]]
        step = script.pop(0) if len(script) > 1 else script[0]
        for item in (step if isinstance(step, list) else [step]):
            if isinstance(item, BaseException):
                if self.before_raise is not None:
                    self.before_raise(context)
                raise item
            yield item

    def keys(self):
        return [c.api_key for c in self.requests]


def _ctx(handle, model=GEMINI, messages=None):
    return TurnContext(
        messages=messages or ({"role": "user", "content": [{"type": "text", "text": "hello"}]},),
        system_blocks=("system",),
        enabled_tools=(),
        model_config=get_model_config(model),
        thinking_spec=ThinkingSpec(mode=ThinkingMode.DISABLED),
        session_id=SESSION,
        api_key=handle.current().api_key,
        key_pool=handle,
    )


def _collect(agen):
    async def _run():
        return [e async for e in agen]
    return asyncio.run(_run())


def _turn(handle, clock, provider, monkeypatch, model=GEMINI, messages=None):
    """One model call through stream_turn and the pool, with the bridge
    replaced by the scripted provider (any model: the pool reads no model
    capability)."""
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)

    async def _sleep(seconds):
        clock.now += seconds

    def fn(context):
        return kps.stream_pooled(provider, context, handle, retry=api_client._retry_on_transient,
                                 sleep=_sleep)

    return _collect(stream_turn(_ctx(handle, model, messages), fn))


def _result(events):
    return next(e for e in events if isinstance(e, TurnComplete)).result


def _of(events, kind):
    return [e for e in events if isinstance(e, kind)]


def _shown_text(events):
    return "".join(e.text for e in events if isinstance(e, TextDelta))


def _texts_sent(context):
    """The text of every part of every message in a request, in order."""
    out = []
    for m in context.messages:
        content = m.get("content")
        if isinstance(content, str):
            out.append((m["role"], content))
        else:
            out.extend((m["role"], p.get("text", "")) for p in content)
    return out


@pytest.fixture(autouse=True)
def _no_stale_stop():
    stop_broker.clear_stop(SESSION)
    yield
    stop_broker.clear_stop(SESSION)


# -- the route loop with a chat file on disk (what a reload shows) ------------------

def _chat(tmp_path: Path) -> Path:
    path = tmp_path / "chat.json"
    path.write_text(json.dumps([{"id": "msg_user", "sender": "User", "message": "the ask"}]),
                    encoding="utf-8")
    return path


def _assistant(chat_path: Path) -> list:
    from server.core.chat_io import load_chat_messages
    return [e for e in load_chat_messages(chat_path)[1] if e.get("role") == "assistant"]


def _pump(events, chat_path, *, on_event=None):
    """The real route loop (run_sse_loop) over ``events``."""
    from server.routes.engine_rebuild_stream import run_sse_loop

    async def agen():
        for e in events:
            if on_event is not None:
                on_event(e)
            yield e

    handler = MagicMock()
    frames: list[str] = []
    handler.wfile.write = lambda b: frames.append(b.decode("utf-8"))
    config = MagicMock()
    config.model_config = get_model_config(GEMINI)
    config.compilation_config = SimpleNamespace(provider="google")
    config.base_url = ""
    tool_ctx = MagicMock()
    tool_ctx.session_id = SESSION
    with patch("server.routes.engine_rebuild_stream.run_agent_session", return_value=agen()):
        parts, _entry_id, _gone, stopped = run_sse_loop(
            handler=handler, config=config, tool_ctx=tool_ctx, dispatcher_fn=MagicMock(),
            chat_path=chat_path, agent_name="Gemini", agent_id="gemini-agent")
    return parts, stopped, frames


def _text_parts(parts):
    return [p["text"] for p in parts if p.get("type") == "text"]


# =================================================================================
# The seam (parent decision 2; plan check fold 2)
# =================================================================================

@pytest.mark.parametrize("kept,new,cut", [
    ("Hello wor", "world, friend.", 3),          # the cut word restarted
    ("Hello wor", "ld, friend.", 0),             # carried on exactly
    ("The cat sat on the", "the mat.", 3),       # exact overlap of the last word
    ("The cat sat on the", " the mat.", 4),      # one more character: the space
    ("The cat sat on the", "he mat.", 0),        # one fewer: mid-word, never eaten
    ("It costs 10", "0 dollars", 0),             # 10 -> 100: digits run on, never eaten
    ("Total: 1", "1,000 in all", 0),             # re-decided fix round 2: a number is never cut into
    ("first line\n", "\nsecond", 0),             # whitespace alone is never trimmed
    ("```python\ndef f():\n    ret", "    return 1\n```", 7),   # inside a code fence
])
def test_the_seam_trims_exactly_the_repeat_and_never_more(kept, new, cut):
    assert kpc.seam_cut(kept, new, final=True) == cut


@pytest.mark.parametrize("kept,new", [
    ("```py\nx=1\n`", "``\n"),                 # the closing fence: three backticks stay three
    ("f(g(x)", ")"),                             # the closing bracket
    ("**bold*", "* rest"),                       # the bold markup
    ("wait..", ". then"),                        # the ellipsis
    ("a list:\n- one\n-", "- two"),              # a markdown bullet run on
    ("done \U0001F389", "\U0001F389 next"),      # a symbol with no letter in it
    ("say ) ", ") "),                            # punctuation and space only
], ids=["fence", "bracket", "bold", "ellipsis", "bullet", "symbol", "punct_space"])
def test_negative_a_punctuation_only_overlap_is_never_trimmed(kept, new):
    """Fix round 1, CQ 1: an overlap counts only when it holds a letter or a
    digit. A run of marks is how code and markdown go on, so a repeat of one is
    kept (a short repeat at worst) and the next key's first character is never
    lost."""
    assert kpc.seam_cut(kept, new, final=True) == 0
    assert kpc.seam_cut(kept, new) == 0          # and it is never held back for one either


def test_a_restart_holding_marks_is_trimmed_only_across_a_word_boundary():
    """Re-decided in fix round 2 (lesson 123): a lone token holding marks
    ("f(x", "**bold*") is no longer trimmed -- it may be the token going on.
    The same token restarted with the word before it holds whitespace, so it
    is clear evidence of a restart and is still trimmed."""
    assert kpc.seam_cut("call f(x", "f(x) now", final=True) == 0
    assert kpc.seam_cut("so **bold*", "**bold** it", final=True) == 0
    assert kpc.seam_cut("call f(x", " f(x) now", final=True) == 4
    assert kpc.seam_cut("so **bold*", "so **bold** it", final=True) == 10
    assert kpc.seam_cut("a ``", "`") == 0         # marks alone never hold the seam open


@pytest.mark.parametrize("kept,new", [
    ("an a", "ardvark"),                         # a one-letter word finished: "an aardvark"
    ("Oh o", "ops, sorry"),                      # "Oh oops", never "Oh ops"
    ("costs 1", "100 dollars"),                  # "1100", never "100": a number changed silently
    ("print(x", "x)"),                           # the identifier "xx" kept whole
    ("v 12", "12,5"),                            # digits only
    ("use v2", "v2.1"),                          # a token mixing letters, digits and marks
    ("go to", "today"),                          # a two-letter word start
], ids=["one_letter", "two_letter_o", "digit", "identifier", "digits_only", "mixed_token", "two_letter_to"])
def test_negative_a_short_or_numeric_overlap_inside_one_word_is_never_trimmed(kept, new):
    """Fix round 2 (the seam rule): the continue ask tells the model to finish
    a cut word, so an obedient model's next text is exactly what a short
    overlap would eat. Inside the one cut word only 3+ letters count."""
    assert kpc.seam_cut(kept, new, final=True) == 0
    assert kpc.seam_cut(kept, new) == 0          # held: the full text never waits either


def test_the_seam_rule_trims_clear_restarts():
    """The rule parts, each on its own: (a1) a whole word inside the overlap;
    (b) 3+ letters inside the cut word. Re-decided in fix round 3 (lesson
    123): "an a" + " aardvark" and "costs 1" + " 100 dollars" were trimmed by
    round 2's (a) and are now 0 -- the next word only STARTS with the kept
    one, so the trim ate a word ("in an" + " analysis" is the same class)."""
    assert kpc.seam_cut("an a", " aardvark", final=True) == 0        # re-decided, round 3
    assert kpc.seam_cut("costs 1", " 100 dollars", final=True) == 0  # re-decided, round 3
    assert kpc.seam_cut("costs 1", "costs 100", final=True) == 7     # (a1), the whole kept text
    assert kpc.seam_cut("Hello wor", "world", final=True) == 3       # (b), exactly 3 letters
    assert kpc.seam_cut("go to", "go today", final=True) == 5        # (a1) rescues a short word


# -- Fix round 3: the final seam rule, its whole case table (plan "Review fix round 3") --

_ROUND3_KEPT_WHOLE = [
    ("Go to", " town"),
    ("change the", " theme color"),
    ("based on", " one thing"),
    ("he said he", " helped"),
    ("in an", " analysis"),
    ("I have a", " apple on it"),
    ("Use the to", " tool"),
    ("costs 1", " 100"),
    ("costs 1", "100 dollars"),
    ("Total: 1", " 1,000 in all"),
    ("It is 3", " 3.5 times"),
    ("version v2", " v2.1 is out"),
    ("see the ca", " cat sat"),                 # residual: the half-word shows twice
    ("x = 1\n    ret", "    rest"),
    # every round-1 negative
    ("```py\nx=1\n`", "``\n"), ("f(g(x)", ")"), ("**bold*", "* rest"), ("wait..", ". then"),
    ("a list:\n- one\n-", "- two"), ("done \U0001F389", "\U0001F389 next"), ("say ) ", ") "),
    # every round-2 negative
    ("an a", "ardvark"), ("Oh o", "ops, sorry"), ("print(x", "x)"), ("v 12", "12,5"),
    ("use v2", "v2.1"), ("go to", "today"),
]

_ROUND3_TRIMMED = [
    ("Hello wor", "Hello world", 9),                        # (a1)
    ("Hello wor", "world, friend.", 3),                     # (b)
    ("The cat sat on the", "the mat.", 3),                  # (b)
    ("The cat sat on the", " the mat.", 4),                 # (a3) a space ends the token
    ("I said no", " no way", 3),                            # (a3)
    ("Hello ", "Hello world", 6),                           # (a1)
    ("call f(x", " f(x) now", 4),                           # (a3) a bracket ends the token
    ("a. the to", "the tool", 6),                           # (a1) only
    ("We said the cat sat", " the cat sat down", 12),       # (a1)
    ("```python\ndef f():\n    ret", "    return 1\n```", 7),   # (a2) only
]


def _streamed(kept, new):
    """What ``AttemptLog`` does with the next key's text: hold it a character
    at a time; the first answer settles the seam; text that never settles is
    answered as ``final`` when the attempt ends."""
    for j in range(1, len(new) + 1):
        cut = kpc.seam_cut(kept, new[:j])
        if cut is not None:
            return cut
    return kpc.seam_cut(kept, new, final=True)


@pytest.mark.parametrize("kept,new", _ROUND3_KEPT_WHOLE)
def test_round3_negative_an_ambiguous_overlap_keeps_every_character(kept, new):
    assert kpc.seam_cut(kept, new, final=True) == 0
    assert _streamed(kept, new) == 0                          # held back, then settled the same


@pytest.mark.parametrize("kept,new,cut", _ROUND3_TRIMMED)
def test_round3_a_clear_restart_is_trimmed_exactly(kept, new, cut):
    assert kpc.seam_cut(kept, new, final=True) == cut
    assert _streamed(kept, new) == cut


@pytest.mark.parametrize("kept,held,cut", [
    ("Go to", " to", 3),                # the next character decides: " town" or " to the"
    ("costs 1", " 1", 2),
    ("I said no", " no", 3),
    ("Total: 1", " 1,", 2),             # a joiner: "1,000" or "1, then" is not known yet
    ("It is 3", " 3.", 2),
    ("call f(x", " f(x", 4),
])
def test_round3_an_unknown_token_end_holds_back_and_final_trims(kept, held, cut):
    """(a3) needs the character after the overlap. Until it comes the seam
    waits; when the held text is all there is (``final``) the overlap is
    trimmed (plan "Review fix round 3")."""
    assert kpc.seam_cut(kept, held) is None
    assert kpc.seam_cut(kept, held, final=True) == cut


def test_round3_a_joiner_followed_by_a_non_word_character_ends_the_token():
    assert kpc.seam_cut("I said no", " no. Then", final=True) == 3
    assert kpc.seam_cut("I said no", " no, then") == 3
    assert kpc.seam_cut("I said no", " no-way") == 0           # "no-way" is one token
    assert kpc.seam_cut("I said no", " no'") is None            # "no'" + letter or not


def test_round3_a_line_start_restart_needs_three_letters_or_digits():
    """(a2): a code line restarted from its start, indentation included. The
    start of the kept text counts as a line start."""
    assert kpc.seam_cut("x\n    ret", "    return", final=True) == 7
    assert kpc.seam_cut("    ret", "    return", final=True) == 7
    assert kpc.seam_cut("x\n    re", "    return", final=True) == 0   # 2 letters: kept
    assert kpc.seam_cut("x\n    r2d", "    r2d2", final=True) == 7    # digits count


def test_round3_the_named_residuals_are_pinned():
    """Accepted on purpose (plan "Review fix round 3"), each the safe or the
    rare direction; pinned so a change is a decision, not a drift."""
    assert kpc.seam_cut("costs 1", " 1,000", final=True) == 0        # shows "costs 1 1,000"
    assert kpc.seam_cut("see the ca", " cat sat", final=True) == 0   # shows "ca cat"
    assert kpc.seam_cut("is very", " very good", final=True) == 5    # a doubled word loses one copy
    assert kpc.seam_cut("a mur", "mur.", final=True) == 3            # "murmur" loses its start


def test_the_named_residual_a_word_repeating_its_own_start_loses_it():
    """Accepted on purpose (fix round 2 ruling): a word that repeats its own
    3+ letter start, cut exactly there, loses that start ("mur" + "mur." reads
    "mur."). Pinned so a change to it is a decision, not a drift."""
    assert kpc.seam_cut("a mur", "mur.", final=True) == 3


def test_negative_a_number_cut_mid_way_keeps_every_digit_end_to_end(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="It costs 1"), _rate()]],
                           _k(2): [[TextDelta(text="100 dollars.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == "It costs 1100 dollars."
    assert _shown_text(events) == "It costs 1100 dollars."


def test_round3_negative_the_next_word_is_never_eaten_end_to_end(tmp_path, monkeypatch):
    """Fix round 3 (CQ 1): key 2 goes on with a word that only starts with the
    last kept word; the page and the turn result both keep every word."""
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="Go to"), _rate()]],
                           _k(2): [[TextDelta(text=" "), TextDelta(text="to"),
                                    TextDelta(text="wn now.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == "Go to town now."
    assert _shown_text(events) == "Go to town now."


def test_negative_the_fence_cut_keeps_every_character_end_to_end(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="```py\nx=1\n`"), _rate()]],
                           _k(2): [[TextDelta(text="``\nDone.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == "```py\nx=1\n```\nDone."
    assert _shown_text(events) == "```py\nx=1\n```\nDone."


def test_the_seam_waits_while_a_longer_repeat_is_still_possible():
    assert kpc.seam_cut("Hello wor", "wo") is None          # could still be "wor"
    assert kpc.seam_cut("Hello wor", "wo", final=True) == 0
    assert kpc.seam_cut("Hello wor", "x") == 0             # settled at once
    # Fix round 2: the hold answers by the same rule as the trim.
    assert kpc.seam_cut("go to", "t") == 0                 # a 2-letter start never holds
    assert kpc.seam_cut("costs 1", "1") == 0               # nor a digit
    assert kpc.seam_cut("an a", "a") is None               # could still be "an a" again
    assert kpc.seam_cut("an a", "ar") == 0                 # ... and is settled at once


def test_the_seam_never_looks_back_more_than_200_characters():
    kept = " ".join("word%03d" % i for i in range(60))     # 479 characters
    assert kpc.SEAM_MAX_CHARS == 200
    assert kpc.seam_cut(kept, kept[-152:] + " and on", final=True) == 152
    # A repeat longer than the window is never trimmed (the text stays as written) ...
    start = kept.index(" ", len(kept) - 260) + 1
    long_repeat = kept[start:]                              # starts at a word, > 200 long
    assert len(long_repeat) > 200
    assert kpc.seam_cut(kept, long_repeat + " and on", final=True) == 0
    # ... and 200 held characters always decide: the hold never grows past them.
    held = kept[-260:][:200]
    assert kpc.seam_cut(kept, held) == 0


def test_negative_a_fresh_reply_has_no_seam():
    assert kpc.seam_cut("", "Hello") == 0
    log = kpc.AttemptLog("")
    assert log.take(TextDelta(text="Hel")) == [TextDelta(text="Hel")]


# =================================================================================
# The next key's request (fixed instruction for every model; fold 8, fold 12)
# =================================================================================

def test_the_continued_request_adds_the_kept_text_and_the_fixed_ask():
    original = ({"role": "user", "content": [{"type": "text", "text": "hi"}]},)
    out = kpc.continued_messages(original, "Hello wor")
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert out[1]["content"] == [{"type": "text", "text": "Hello wor"}]
    assert out[2]["content"] == [{"type": "text", "text": kpc.CONTINUE_INSTRUCTION}]
    assert original == ({"role": "user", "content": [{"type": "text", "text": "hi"}]},)


def test_a_history_ending_in_the_models_turn_is_merged_so_roles_alternate():
    history = ({"role": "user", "content": "hi"}, {"role": "assistant", "content": "Earlier."})
    out = kpc.continued_messages(history, "Hello")
    assert [m["role"] for m in out] == ["user", "assistant", "user"]
    assert out[1]["content"] == [{"type": "text", "text": "Earlier."}, {"type": "text", "text": "Hello"}]


def test_negative_nothing_kept_leaves_the_request_as_it_was():
    history = ({"role": "user", "content": "hi"},)
    assert kpc.continued_messages(history, "") == history


def test_the_ask_is_plain_ascii_and_names_no_model_or_provider():
    assert kpc.CONTINUE_INSTRUCTION.isascii() and all(w.isascii() for w in kpc.CONTINUED_WORDS.values())
    import ast
    tree = ast.parse((ROOT / "server/engine_rebuild/key_pool_continue.py").read_text(encoding="utf-8"))
    docs = {id(n.body[0].value) for n in ast.walk(tree)
            if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef)) and ast.get_docstring(n)}
    code = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs:
            code.append(n.value)
        elif isinstance(n, ast.Name):
            code.append(n.id)
        elif isinstance(n, ast.Attribute):
            code.append(n.attr)
        elif isinstance(n, ast.ImportFrom):
            code.append(n.module or "")
            assert "capabilit" not in (n.module or "") and "model_router" not in (n.module or "")
    # keypool-c1g item 5: ``provider_metadata`` is the call part's own field, one
    # name for every wire (stream_events.ToolUseBlock); it moves with the record
    # as a whole, never read for any provider. That field name alone is let by.
    words = " ".join(c for c in code if c != "provider_metadata").lower()
    for name in ("anthropic", "claude", "gemini", "google", "openai", "gpt", "deepseek", "xai",
                 "vertex", "grok", "capabilit", "provider", "model_id"):
        assert not re.search(r"\b%s" % name, words), name


# =================================================================================
# The Done-test: key 1 cut at a chosen byte, key 2 carries on
# =================================================================================

def test_done_test_key_one_cut_mid_word_key_two_carries_on_with_one_seam(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello "), TextDelta(text="wor"), _rate()]],
                           _k(2): [[TextDelta(text="wo"), TextDelta(text="rld, "),
                                    TextDelta(text="friend.")]]})
    monkeypatch.setattr(google_stream, "stream_google", provider)
    monkeypatch.setattr(api_client, "_BACKOFF_BASE", 0.0)
    events = _collect(stream_turn(_ctx(handle), api_client.stream_api_call))   # the real entry

    assert _result(events).response_text == "Hello world, friend."
    assert _shown_text(events) == "Hello world, friend."       # the page: nothing twice
    assert provider.keys() == [_k(1), _k(2)]
    cont = _of(events, StreamContinued)
    assert [(c.attempt, c.kept_chars, c.dropped_thinking) for c in cont] == [(2, 9, False)]
    assert not _of(events, AttemptDropped) and not _of(events, StreamRestarted)
    assert [(r.from_key, r.to_key) for r in _of(events, KeyRotated)] == [("Key 1", "Key 2")]
    assert not _of(events, TurnError)
    assert _texts_sent(provider.requests[1]) == [
        ("user", "hello"), ("assistant", "Hello wor"), ("user", kpc.CONTINUE_INSTRUCTION)]
    assert handle.state.snapshot("pool_w", ["m1"])["m1"]["kind"] == RATE

    # The draft a reload shows reads as one reply: one text part, one seam.
    chat = _chat(tmp_path)
    parts, _stopped, frames = _pump(events, chat)
    assert _text_parts(parts) == ["Hello world, friend."]
    saved = _assistant(chat)
    assert len(saved) == 1 and _text_parts(saved[0]["content"]) == ["Hello world, friend."]
    assert kpc.CONTINUE_INSTRUCTION not in json.dumps(saved)   # the ask is never saved
    assert sum("event: stream_continued" in f for f in frames) == 1


@pytest.mark.parametrize("second", ["wor", "wo"], ids=["whole_repeat", "repeat_cut_part_way"])
def test_two_keys_failing_back_to_back_mid_seam(tmp_path, monkeypatch, second):
    """Key 2 is cut while its first words are still held at the seam (a
    repeat of key 1's tail, whole or part-way): none of it is shown, and key 3
    is asked from key 1's text."""
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate()]],
                           _k(2): [[TextDelta(text=second), _rate()]],     # held, then cut
                           _k(3): [[TextDelta(text="world!")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == "Hello world!"
    assert _shown_text(events) == "Hello world!"
    assert [c.attempt for c in _of(events, StreamContinued)] == [2, 3]
    assert _texts_sent(provider.requests[2])[1] == ("assistant", "Hello wor")


def test_a_continue_whose_first_key_fails_at_once_still_carries_key_ones_text(tmp_path, monkeypatch):
    """Fold 4: decided by what the REPLY kept, never the failed attempt alone."""
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate()]],
                           _k(2): [_rate()],                               # nothing at all
                           _k(3): [[TextDelta(text="ld.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == "Hello world."
    assert [(c.attempt, c.kept_chars) for c in _of(events, StreamContinued)] == [(2, 9), (3, 9)]
    assert not _of(events, AttemptDropped)
    assert _texts_sent(provider.requests[2])[1] == ("assistant", "Hello wor")


def test_a_cut_inside_a_code_fence_carries_the_code_on(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="```python\ndef f():\n    ret"), _rate()]],
                           _k(2): [[TextDelta(text="    return 1\n```\n")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == "```python\ndef f():\n    return 1\n```\n"


def test_a_cut_inside_a_half_sent_tool_call_discards_it(tmp_path, monkeypatch):
    """The call never finished, so it never became a tool call: it never runs
    and the next key's request does not carry it."""
    handle, clock = _handle(tmp_path)
    provider = Provider(**{
        _k(1): [[TextDelta(text="Let me look."),
                 ContentBlockCaptured(index=0, block={"type": "text", "text": "Let me look."}),
                 _rate()]],                          # the tool block had started, never stopped
        _k(2): [[ToolUseBlock(tool_use_id="t2", name="read_file", input={"path": "a"}),
                 ContentBlockCaptured(index=0, block={"type": "tool_use", "id": "t2",
                                                      "name": "read_file", "input": {}})]]})
    events = _turn(handle, clock, provider, monkeypatch)
    result = _result(events)
    assert [t.tool_use_id for t in result.tool_calls] == ["t2"]
    assert result.stop_reason == "tool_use"
    assert result.response_text == "Let me look."
    assert "tool_use" not in json.dumps(provider.requests[1].messages)


def test_a_cut_in_reasoning_after_text_drops_only_the_cut_reasoning(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[ThinkingDelta(thinking="Plan it. "), TextDelta(text="Answer: "),
                                    ThinkingDelta(thinking="half a tho"), _rate()]],
                           _k(2): [[TextDelta(text="42.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    result = _result(events)
    assert result.response_text == "Answer: 42."
    assert result.thinking_text == "Plan it. "                 # finished reasoning stays
    assert [c.dropped_thinking for c in _of(events, StreamContinued)] == [True]
    assert "half a tho" not in json.dumps(provider.requests[1].messages)

    chat = _chat(tmp_path)
    parts, _stopped, _frames = _pump(events, chat)
    assert [p["type"] for p in parts] == ["thought", "text"]
    assert parts[0]["text"] == "Plan it. " and parts[1]["text"] == "Answer: 42."
    assert "half a tho" not in json.dumps(_assistant(chat))


def test_cut_reasoning_past_a_progress_note_is_dropped_by_the_engine_and_the_draft_alike(
        tmp_path, monkeypatch):
    """Fix round 1, CQ 2: text, reasoning T1, a progress note, reasoning T2,
    cut. The engine drops all reasoning after the last text (T1 and T2); the
    saved parts walk back past the note and drop the same, so a reload never
    shows reasoning the engine's result says was cut. The note was shown and
    is display-only: it stays. Reasoning BEFORE the last text (T0) stays in
    both."""
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[ThinkingDelta(thinking="T0 plan. "), TextDelta(text="Answer: "),
                                    ThinkingDelta(thinking="T1 check"), ProgressDelta(text="checking"),
                                    ThinkingDelta(thinking="T2 half"), _rate()]],
                           _k(2): [[TextDelta(text="42.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    result = _result(events)
    assert result.response_text == "Answer: 42."
    assert result.thinking_text == "T0 plan. "
    assert [c.dropped_thinking for c in _of(events, StreamContinued)] == [True]

    chat = _chat(tmp_path)
    parts, _stopped, _frames = _pump(events, chat)
    for shown in (parts, _assistant(chat)[0]["content"]):
        assert [p["text"] for p in shown if p["type"] == "thought"] == [result.thinking_text]
        assert "".join(_text_parts(shown)) == result.response_text
        assert [p["type"] for p in shown] == ["thought", "text", "progress", "text"]
        assert "T1" not in json.dumps(shown) and "T2" not in json.dumps(shown)


def test_negative_the_draft_walk_back_never_crosses_the_start_point():
    """The engine's mark is per model call, so the saved parts' walk stops at
    the start point: a finished call's reasoning (before a note) is never
    dropped by a later continue, even one that kept no text of its own."""
    from server.routes.stream_parts import StreamParts
    acc = StreamParts(chat_path=None, entry_id="msg_x", sender="s", target="t", config=None)
    for e in (TextDelta(text="a"), ThinkingDelta(thinking="T0"), ProgressDelta(text="note"),
              TurnComplete(result=None), StreamContinued(attempt=2)):
        acc.take(e)
    acc.finish()
    assert [p["type"] for p in acc.parts] == ["text", "thought", "progress"]


def test_a_cut_in_reasoning_on_the_carrying_key_continues_again(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate()]],
                           _k(2): [[ThinkingDelta(thinking="where was"), _rate()]],
                           _k(3): [[TextDelta(text="ld.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == "Hello world."
    assert _result(events).thinking_text == ""
    assert [(c.attempt, c.dropped_thinking) for c in _of(events, StreamContinued)] == [(2, False), (3, True)]
    chat = _chat(tmp_path)
    parts, _stopped, _frames = _pump(events, chat)
    assert [p["type"] for p in parts] == ["text"] and parts[0]["text"] == "Hello world."


@pytest.mark.parametrize("first", [
    [ThinkingDelta(thinking="let me think")],
    [ContentBlockCaptured(index=0, block={"type": "thinking", "thinking": "", "signature": "s"})],
    [ProgressDelta(text="Looking around.")],
], ids=["reasoning", "captured_block", "note"])
def test_a_cut_before_any_text_starts_again_and_never_continues(tmp_path, monkeypatch, first):
    """Fold 10: kept means text or a finished tool call."""
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [first + [_rate()]], _k(2): [[TextDelta(text="Fresh answer.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == "Fresh answer."
    assert not _of(events, StreamContinued)
    dropped = _of(events, AttemptDropped)
    assert [d.attempt for d in dropped] == [2]
    assert dropped[0].shown is not isinstance(first[0], ContentBlockCaptured)
    assert _texts_sent(provider.requests[1]) == [("user", "hello")]   # the plain request again


# =================================================================================
# A same-key retry (plan check fold 1, keypool-a2 nit 1)
# =================================================================================

def test_a_same_key_retry_after_text_starts_over_and_is_never_continued(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="half a repl"), _server_down()],
                                   [TextDelta(text="The whole reply.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert provider.keys() == [_k(1), _k(1)]
    assert _result(events).response_text == "The whole reply."
    assert not _of(events, StreamContinued)
    assert [(d.attempt, d.shown) for d in _of(events, AttemptDropped)] == [(2, True)]


def test_nit_1_a_5xx_after_text_then_a_key_limit_rotates_instead_of_ending(tmp_path, monkeypatch):
    """The dropped attempt's text never carries into the retry: the retry
    showed nothing, so its key limit rotates (and starts the reply again)."""
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="half"), _server_down()], _rate()],
                           _k(2): [[TextDelta(text="From key two.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert provider.keys() == [_k(1), _k(1), _k(2)]
    assert _result(events).response_text == "From key two."
    assert not _of(events, TurnError) and not _of(events, StreamContinued)
    assert _texts_sent(provider.requests[2]) == [("user", "hello")]


def test_fold_5_a_continue_then_a_same_key_restart_keeps_key_ones_text(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate()]],
                           _k(2): [[TextDelta(text="ld, and the"), _server_down()],
                                   [TextDelta(text="world, friend.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert provider.keys() == [_k(1), _k(2), _k(2)]
    assert _result(events).response_text == "Hello world, friend."
    assert [c.attempt for c in _of(events, StreamContinued)] == [2]
    assert [(d.attempt, d.shown) for d in _of(events, AttemptDropped)] == [(2, True)]
    assert provider.requests[2].messages == provider.requests[1].messages   # the same ask again
    # The line the person reads is true: only what came after key 2 took over goes.
    assert "where the last key took over" in _of(events, AttemptDropped)[0].message

    chat = _chat(tmp_path)
    parts, _stopped, _frames = _pump(events, chat)
    assert _text_parts(parts) == ["Hello world, friend."]
    assert _text_parts(_assistant(chat)[0]["content"]) == ["Hello world, friend."]


# =================================================================================
# A finished tool call is never continued (plan check fold 6)
# =================================================================================

@pytest.mark.parametrize("after", [
    [TextDelta(text=" and then I will")],
    [ThinkingDelta(thinking="next I")],
    [],                                                     # a second call, half sent
], ids=["text_after", "reasoning_after", "half_sent_second_call"])
def test_a_cut_after_a_finished_tool_call_ends_as_tool_use(tmp_path, monkeypatch, after):
    handle, clock = _handle(tmp_path)
    call = ToolUseBlock(tool_use_id="t1", name="read_file", input={"path": "a"})
    provider = Provider(**{_k(1): [[TextDelta(text="Reading."), call] + after + [_rate()]],
                           _k(2): [[TextDelta(text="never")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    result = _result(events)
    assert provider.keys() == [_k(1)]
    assert result.stop_reason == "tool_use" and [t.tool_use_id for t in result.tool_calls] == ["t1"]
    assert result.response_text == "Reading." and result.thinking_text == ""
    assert _shown_text(events) == "Reading."                   # the partial was never shown
    assert not _of(events, ThinkingDelta)
    assert not _of(events, TurnError) and not _of(events, StreamContinued)
    assert handle.state.snapshot("pool_w", ["m1"])["m1"]["kind"] == RATE

    # The next model call (after the tools) goes to the key the pool picks.
    provider.scripts[_k(2)] = [[TextDelta(text="Done.")]]
    after_tools = _turn(handle, clock, provider, monkeypatch)
    assert provider.keys()[-1] == _k(2)
    assert _result(after_tools).response_text == "Done."


def test_negative_what_follows_a_finished_tool_call_shows_in_order_when_nothing_fails(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    script = [TextDelta(text="A"), ToolUseBlock(tool_use_id="t1", name="x", input={}),
              TextDelta(text="B"), ToolUseBlock(tool_use_id="t2", name="y", input={}),
              TextDelta(text="C"), OutputTokensUsed(tokens=4)]
    provider = Provider(**{_k(1): [script]})
    events = _turn(handle, clock, provider, monkeypatch)
    order = [(type(e).__name__, getattr(e, "text", getattr(e, "tool_use_id", "")))
             for e in events if isinstance(e, (TextDelta, ToolUseBlock))]
    assert order == [("TextDelta", "A"), ("ToolUseBlock", "t1"), ("TextDelta", "B"),
                     ("ToolUseBlock", "t2"), ("TextDelta", "C")]
    assert _result(events).output_tokens == 4


# =================================================================================
# Any model: the fixed floor, never a capability (sec-4.6)
# =================================================================================

@pytest.mark.parametrize("model", ["gpt-4o-mini", "totally-new-model-9", "claude-opus-5-5", GEMINI],
                         ids=["no_reasoning_channel", "unknown_model", "claude", "gemini"])
def test_every_model_gets_the_same_continue_and_none_crashes(tmp_path, monkeypatch, model):
    if model == "gpt-4o-mini":
        # The label is proved, not assumed: this model's RESOLVED profile has
        # no reasoning channel (fix round 1, spec nit 3). An empty folder for
        # the live layer keeps the read on the manifest row alone.
        from server.engine_rebuild.capabilities.resolver import resolve
        profile = resolve(model, {"provider": "openai"}, relay_dir=str(tmp_path / "no-live"))
        assert profile.thinking_supported is False and profile.thinking_adaptive is False
    handle, clock = _handle(tmp_path, provider="unknown")
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate()]],
                           _k(2): [[TextDelta(text="world.")]]})
    events = _turn(handle, clock, provider, monkeypatch, model=model)
    assert _result(events).response_text == "Hello world."
    assert _texts_sent(provider.requests[1])[-1] == ("user", kpc.CONTINUE_INSTRUCTION)


# =================================================================================
# The history (parent fold 3, minor 9, fold 12)
# =================================================================================

def test_the_history_after_a_continue_holds_both_keys_blocks_in_order(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    signed = {"type": "thinking", "thinking": "plan", "signature": "sig-key-one"}
    provider = Provider(**{
        _k(1): [[ThinkingDelta(thinking="plan"), ContentBlockCaptured(index=0, block=signed),
                 TextDelta(text="I will rea"), _rate()]],               # text block cut open
        _k(2): [[TextDelta(text="read the file."),
                 ContentBlockCaptured(index=0, block={"type": "text", "text": "read the file."}),
                 ContentBlockCaptured(index=1, block={"type": "tool_use", "id": "t9",
                                                      "name": "read_file", "input": {}}),
                 ToolUseBlock(tool_use_id="t9", name="read_file", input={"path": "a"})]]})
    events = _turn(handle, clock, provider, monkeypatch, model="claude-opus-5-5")
    result = _result(events)
    assert result.response_text == "I will read the file."
    assert [(b["type"], b.get("text", b.get("id", ""))) for b in result.content_blocks] == [
        ("thinking", ""), ("text", "I will rea"), ("text", "d the file."), ("tool_use", "t9")]
    turn = build_tool_turn(result, list(result.tool_calls), ModelProvider.ANTHROPIC)
    assert [(b["type"], b.get("text", b.get("id", ""))) for b in turn["content"]] == [
        ("thinking", ""), ("text", "I will rea"), ("text", "d the file."), ("tool_use", "t9")]
    # Fold 12: key 1's signed reasoning never reaches key 2 (maybe another account).
    sent = json.dumps(provider.requests[1].messages)
    assert "sig-key-one" not in sent and "thinking" not in sent


def test_minor_9_the_kept_text_reaches_the_next_tool_turn_on_every_provider(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="Checking a"), _rate()]],
                           _k(2): [[TextDelta(text="a.py now."),
                                    ToolUseBlock(tool_use_id="t1", name="read_file", input={})]]})
    events = _turn(handle, clock, provider, monkeypatch, model="claude-opus-5-5")
    result = _result(events)
    for prov in (ModelProvider.ANTHROPIC, ModelProvider.GOOGLE):
        words = " ".join(b.get("text", "") for b in build_tool_turn(
            result, list(result.tool_calls), prov)["content"])
        assert "Checking a" in words, prov


# =================================================================================
# Tokens (minor 11)
# =================================================================================

def test_output_tokens_sum_across_three_continued_attempts_and_input_is_the_last(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{
        _k(1): [[InputTokensUsed(tokens=100), TextDelta(text="One "), OutputTokensUsed(tokens=5), _rate()]],
        _k(2): [[InputTokensUsed(tokens=120), TextDelta(text="two "), OutputTokensUsed(tokens=7), _rate()]],
        _k(3): [[InputTokensUsed(tokens=130), TextDelta(text="three."), OutputTokensUsed(tokens=11)]]})
    events = _turn(handle, clock, provider, monkeypatch)
    result = _result(events)
    assert result.response_text == "One two three."
    assert (result.output_tokens, result.input_tokens) == (23, 130)
    assert [e.tokens for e in _of(events, OutputTokensUsed)] == [5, 7, 11]   # raw events unchanged


def test_negative_a_same_key_restart_is_never_summed(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="x"), OutputTokensUsed(tokens=5), _server_down()],
                                   [TextDelta(text="y"), OutputTokensUsed(tokens=9)]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).output_tokens == 9


# =================================================================================
# A refusal and a Stop after a continue (fold 12)
# =================================================================================

def test_a_refusal_on_the_carrying_key_drops_only_its_own_part(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    refusal = make_refusal("google", None, None, "SAFETY")
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate()]],
                           _k(2): [[TextDelta(text="ld, and the"), refusal]]})
    events = _turn(handle, clock, provider, monkeypatch)
    result = _result(events)
    assert result.stop_reason == "refusal"
    assert result.response_text == "Hello wor"                   # key 1's kept text stays
    refused = _of(events, ModelRefusal)
    assert len(refused) == 1 and "Hello" not in json.dumps(refused[0].__dict__, default=str)

    chat = _chat(tmp_path)
    parts, _stopped, _frames = _pump(events, chat)
    assert _text_parts(parts) == ["Hello wor"]
    card = [p for p in parts if p.get("type") not in ("text", "thought")]
    assert len(card) == 1 and card[0].get("partial_text") == "ld, and the"   # marked unfinished


def test_negative_a_refusal_with_no_continue_still_drops_the_whole_attempt(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    refusal = make_refusal("google", None, None, "SAFETY")
    provider = Provider(**{_k(1): [[TextDelta(text="Hello"), refusal]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == ""
    chat = _chat(tmp_path)
    parts, _stopped, _frames = _pump(events, chat)
    assert _text_parts(parts) == []


def test_stop_between_key_ones_cut_and_key_twos_first_word_keeps_key_ones_text(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(before_raise=lambda _c: stop_broker.set_stop(SESSION),
                        **{_k(1): [[TextDelta(text="Hello wor"), _rate()]],
                           _k(2): [[TextDelta(text="never sent")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert provider.keys() == [_k(1)]                              # no second request
    assert _result(events).response_text == "Hello wor"
    assert not _of(events, StreamContinued)

    # Today's interrupted path saves what was kept.
    stop_broker.clear_stop(SESSION)
    chat = _chat(tmp_path)

    def _press(e):
        if isinstance(e, TurnComplete):
            stop_broker.set_stop(SESSION)

    parts, stopped, _frames = _pump(events, chat, on_event=_press)
    assert stopped
    assert "Hello wor" in json.dumps(_assistant(chat))


# =================================================================================
# The event on the wire
# =================================================================================

def test_the_event_is_a_wire_frame_with_every_field():
    frame = format_sse_event(StreamContinued(attempt=2, kept_chars=9, dropped_thinking=True,
                                             message=kpc.CONTINUED_WORDS[True]))
    assert frame.startswith("event: stream_continued\n")
    data = json.loads(frame.split("data: ", 1)[1])
    assert data == {"attempt": 2, "kept_chars": 9, "dropped_thinking": True,
                    "message": kpc.CONTINUED_WORDS[True]}


def test_the_event_lives_with_the_person_only_notices():
    from server.engine_rebuild import stream_events_notices
    assert StreamContinued.__module__ == stream_events_notices.__name__
    lines = (ROOT / "server/engine_rebuild/sse_event_catalog.py").read_text(encoding="utf-8")
    assert "StreamContinued" not in lines                       # the general catalog is untouched


def test_the_next_keys_block_numbers_follow_the_kept_ones():
    """Parent fold 3: the stored (index, block) pairs stay strictly increasing
    across a continue, so the restart check never mistakes key 2's first
    block for a restarted stream."""
    from server.engine_rebuild.turn_handler import _ReplyParts
    acc = _ReplyParts()
    acc.capture(ContentBlockCaptured(index=0, block={"type": "thinking", "thinking": "", "signature": "s"}))
    acc.add_text("Hello wor")
    acc.carry_on(0)
    acc.capture(ContentBlockCaptured(index=0, block={"type": "text", "text": "ld."}))
    acc.capture(ContentBlockCaptured(index=1, block={"type": "tool_use", "id": "t", "name": "n", "input": {}}))
    assert [i for i, _ in acc.captured] == [0, 1, 2, 3]
    assert [b["type"] for _, b in acc.captured] == ["thinking", "text", "text", "tool_use"]


def test_negative_a_restart_with_no_continue_keeps_todays_words(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="half"), _server_down()], [TextDelta(text="ok")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _of(events, AttemptDropped)[0].message == (
        "The reply is starting again, so what it wrote so far is cleared.")


def test_an_empty_first_piece_from_the_next_key_never_settles_the_seam(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    provider = Provider(**{_k(1): [[TextDelta(text="Hello wor"), _rate()]],
                           _k(2): [[TextDelta(text=""), TextDelta(text="world.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == "Hello world."


def test_a_huge_kept_reply_is_carried_on_whole_and_the_seam_stays_bounded(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    big = "line %05d of the reply.\n" % 0 + "".join("line %05d of the reply.\n" % i for i in range(1, 8000))
    provider = Provider(**{_k(1): [[TextDelta(text=big), _rate()]],
                           _k(2): [[TextDelta(text="The end.")]]})
    events = _turn(handle, clock, provider, monkeypatch)
    assert _result(events).response_text == big + "The end."
    assert _texts_sent(provider.requests[1])[1] == ("assistant", big)


# =================================================================================
# keypool-c1c item 4: the quiet key change after a tool call is told
# =================================================================================

def _tool_end_on_key_one(tmp_path, monkeypatch, n=3):
    handle, clock = _handle(tmp_path, n=n)
    call = ToolUseBlock(tool_use_id="t1", name="read_file", input={"path": "a"})
    provider = Provider(**{_k(1): [[TextDelta(text="Reading."), call, _rate()],
                                   [TextDelta(text="Done on one.")]],
                           _k(2): [[TextDelta(text="Done.")]]})
    first = _turn(handle, clock, provider, monkeypatch)
    assert _result(first).stop_reason == "tool_use"
    assert not _of(first, KeyRotated)                         # nothing to tell yet
    return handle, clock, provider


def test_c1c_after_a_tool_end_the_next_call_on_another_key_is_told_first(tmp_path, monkeypatch):
    handle, clock, provider = _tool_end_on_key_one(tmp_path, monkeypatch)
    after = _turn(handle, clock, provider, monkeypatch)
    assert provider.keys()[-1] == _k(2)
    rotated = _of(after, KeyRotated)
    assert [(r.from_key, r.to_key, r.reason) for r in rotated] == [("Key 1", "Key 2", RATE)]
    assert after.index(rotated[0]) < after.index(_of(after, TextDelta)[0])   # told before the words
    assert "Key 1 hit its rate limit" in rotated[0].message
    # A fresh model call, not a carried-on or dropped one.
    assert not _of(after, AttemptDropped) and not _of(after, StreamContinued)
    assert _result(after).response_text == "Done."
    # Told once: the call after that, on the same key, sends nothing new.
    again = _turn(handle, clock, provider, monkeypatch)
    assert not _of(again, KeyRotated)


def test_c1c_negative_after_a_tool_end_the_next_call_on_the_same_key_is_silent(tmp_path, monkeypatch):
    handle, clock, provider = _tool_end_on_key_one(tmp_path, monkeypatch, n=1)
    after = _turn(handle, clock, provider, monkeypatch)
    assert provider.keys() == [_k(1), _k(1)]                  # it waited for the one key
    assert not _of(after, KeyRotated)
    assert _result(after).response_text == "Done on one."


def test_c1c_negative_a_tool_end_with_no_cut_tells_nothing_on_the_next_call(tmp_path, monkeypatch):
    handle, clock = _handle(tmp_path)
    call = ToolUseBlock(tool_use_id="t1", name="read_file", input={"path": "a"})
    provider = Provider(**{_k(1): [[TextDelta(text="Reading."), call], [TextDelta(text="Done.")]]})
    _turn(handle, clock, provider, monkeypatch)
    after = _turn(handle, clock, provider, monkeypatch)
    assert provider.keys() == [_k(1), _k(1)] and not _of(after, KeyRotated)


# =================================================================================
# keypool-c1c item 5: signed reasoning after a continue -- the next tool turn's
# request carries the provider's drop-block safety net where the model binds
# =================================================================================

def _anthropic_rows_by_binding():
    """Anthropic manifest rows split by their RESOLVED profile's
    ``thinking_block_binding`` -- never by a model or provider name."""
    from server.engine_rebuild.model_router import detect_provider
    manifest = ROOT / "server" / "engine_rebuild" / "capabilities" / "manifest_data.json"
    rows = [m for m in json.loads(manifest.read_text(encoding="utf-8"))["entries"]
            if detect_provider(m) is ModelProvider.ANTHROPIC and not m.endswith("-")]  # no family prefix
    binds = [m for m in rows if get_model_config(m).thinking_block_binding]
    free = [m for m in rows if not get_model_config(m).thinking_block_binding
            and get_model_config(m).supports_thinking]
    assert binds and free
    return binds[0], free[0]


def _next_tool_turn_request(tmp_path, monkeypatch, model):
    """A reply on ``model`` cut on key 1 after text, carried on by key 2 (which
    signs its own reasoning and calls a tool), then the tool loop's next
    request, built the way the runner builds it (tool_turn_history)."""
    from server.engine_rebuild.anthropic_stream import _build_request_params
    from server.engine_rebuild.effort_system import EffortLevel
    handle, clock = _handle(tmp_path, provider="anthropic")
    signed_two = {"type": "thinking", "thinking": "", "signature": "sig-key-two"}
    provider = Provider(**{
        _k(1): [[TextDelta(text="I will rea"), _rate()]],
        _k(2): [[ContentBlockCaptured(index=0, block=signed_two),
                 TextDelta(text="read the file."),
                 ContentBlockCaptured(index=1, block={"type": "text", "text": "read the file."}),
                 ContentBlockCaptured(index=2, block={"type": "tool_use", "id": "t9",
                                                      "name": "read_file", "input": {}}),
                 ToolUseBlock(tool_use_id="t9", name="read_file", input={"path": "a"})]]})
    events = _turn(handle, clock, provider, monkeypatch, model=model)
    assert _of(events, StreamContinued)                       # a continued turn
    result = _result(events)
    config = get_model_config(model)
    history = (
        {"role": "user", "content": [{"type": "text", "text": "hello"}]},
        build_tool_turn(result, list(result.tool_calls), config.provider),
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t9", "content": "x"}]},
    )
    ctx = TurnContext(messages=history, system_blocks=("system",), enabled_tools=(),
                      model_config=config, thinking_spec=ThinkingSpec(mode=ThinkingMode.ADAPTIVE),
                      effort_level=EffortLevel.HIGH, session_id=SESSION, api_key=_k(2),
                      cache_breakpoints=())
    return _build_request_params(ctx), history


def test_c1c_a_continued_turn_on_a_binding_model_then_a_tool_turn_carries_drop_block(
        tmp_path, monkeypatch):
    binding, _free = _anthropic_rows_by_binding()
    params, history = _next_tool_turn_request(tmp_path, monkeypatch, binding)
    assert params["thinking"]["block_binding"] == {"prefix_mismatch_behavior": "drop_block"}
    # The replay holds key 2's signed block after both keys' text: the block
    # the provider drops (with every later one) when key 2's prefix differs.
    replay = history[1]["content"]
    assert [b["type"] for b in replay] == ["text", "thinking", "text", "tool_use"]
    assert replay[1]["signature"] == "sig-key-two"


def test_c1c_negative_the_same_turn_on_a_model_without_the_field_is_unchanged(
        tmp_path, monkeypatch):
    _binding, free = _anthropic_rows_by_binding()
    params, _history = _next_tool_turn_request(tmp_path, monkeypatch, free)
    thinking = params.get("thinking")
    assert not (isinstance(thinking, dict) and "block_binding" in thinking)


def test_c1c_an_unknown_model_gets_the_safe_floor_and_no_drop_block(tmp_path, monkeypatch):
    params, _history = _next_tool_turn_request(tmp_path, monkeypatch, "claude-future-9")
    assert get_model_config("claude-future-9").thinking_block_binding is False
    thinking = params.get("thinking")
    assert not (isinstance(thinking, dict) and "block_binding" in thinking)
