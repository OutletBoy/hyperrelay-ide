"""
wheelcost -- the linear tokenizer, BOTH polarities.

Polarity 1 (equality): the linear path returns the SAME tokens as the
unmodified tiktoken encoder.  A meter is a number people trust, so a speed-up
that shifts the count is a regression with no error message.

Polarity 2 (the split is real): the fast path is actually exercised by the
shapes that need it, and NOT by content that already encodes linearly.  Without
this, the equality tests above would pass by never doing anything.

>>> SIZES ARE DELIBERATELY SMALL IN THE DEFAULT TIER.  Proving equality means
running the UNMODIFIED encoder on the same input, and the unmodified encoder is
the quadratic one -- a 500,000-character run costs it about 200 seconds.  The
big sizes live in ONE test marked `slow`, excluded from the default run
(pytest.ini).  A test written to catch a half-hour test must not become one. <<<

Also guarded: the seam this fix hangs on.  server/engine/ is frozen (sec-16),
so server/engine_rebuild/linear_tokenizer.py installs itself into
token_counter._encoding_cache -- the registry token_counter._get_tiktoken_encoding
reads.  If that contract ever changes, the seam test reddens instead of the fix
silently doing nothing.
"""

import os
import random
import string
import sys

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

tiktoken = pytest.importorskip("tiktoken")

from server.engine_rebuild import wheel_tokens as token_counter  # noqa: E402
from server.engine_rebuild import linear_tokenizer as lt  # noqa: E402
from server.engine_rebuild.linear_tokenizer import (  # noqa: E402
    LinearEncoding,
    install_linear_tokenizer,
    linear_tokenizer_is_installed,
    uninstall_linear_tokenizer,
)

UNIT = "the quick brown fox jumps over the lazy dog and then writes code "
B64 = "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVowMTIzNDU2Nzg5"

RUN = 12000   # long enough for many window seams, short enough that the
              # quadratic reference encoder still answers in well under a second


def _fresh_pair(name="cl100k_base"):
    """A real encoding and an adapter over a separate instance of the same."""
    return tiktoken.get_encoding(name), LinearEncoding(tiktoken.get_encoding(name), name=name)


# Shapes that reach a real chat.  Every one must be byte-identical.
SHAPES = {
    # -- content that never enters the windowed path (it has whitespace) --
    "empty": "",
    "short": "hello world",
    "prose": (UNIT * 400)[:20000],
    "mixed_unicode_prose": "café naïve 中文 " * 800,
    "whitespace_only": " " * 8000,
    "newlines_only": "\n" * 8000,
    # -- unbroken runs: these DO take the windowed path --
    "letter_run": "x" * RUN,
    "punct_run": "=" * RUN,
    "dash_rule": "-" * RUN,
    "dna_run": ("ACGTACGTAGGCTTAC" * 1000)[:RUN],
    "base64_blob": (B64 * 400)[:RUN],
    "minified_json": ('{"k":"v","n":12345,"a":[1,2,3]},' * 600)[:RUN],
    "digits": "1234567890" * (RUN // 10),
    "cyrillic_run": "б" * RUN,
    "cjk_run": "中" * RUN,
    "emoji_run": "\U0001F600" * 3000,
    # -- the seams between a run and its surroundings --
    "run_inside_prose": UNIT * 5 + " " + "z" * RUN + " " + UNIT * 5,
    "run_after_newline": UNIT * 3 + "\n" + "q" * RUN + "\n" + UNIT * 3,
    "run_after_two_spaces": UNIT * 3 + "  " + "w" * RUN + "  " + UNIT * 3,
    "run_after_tab": UNIT * 3 + "\t" + "e" * RUN + "\t" + UNIT * 3,
    "run_at_start": "r" * RUN + " " + UNIT * 3,
    "run_at_end": UNIT * 3 + " " + "t" * RUN,
    "two_runs": "a" * RUN + " " + "b" * RUN,
    "crlf_around_run": UNIT * 2 + "\r\n" + "y" * RUN + "\r\n" + UNIT * 2,
}

# Which shapes are expected to reach the windowed path.  Anything whose longest
# unbroken run exceeds the window is routed there -- that includes minified
# JSON and base64, which have no whitespace at all.
WHITESPACE_FREE = {
    "letter_run", "punct_run", "dash_rule", "dna_run", "base64_blob",
    "minified_json", "digits", "cyrillic_run", "cjk_run", "emoji_run",
}


# ───────────────────────────────────────────────────────────────────
# Polarity 1 -- the figures do not move
# ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("label", sorted(SHAPES))
@pytest.mark.parametrize("encoding_name", ["cl100k_base", "o200k_base"])
def test_linear_encoder_is_byte_identical(label, encoding_name):
    base, fast = _fresh_pair(encoding_name)
    text = SHAPES[label]
    assert fast.encode(text) == base.encode(text), (
        f"{encoding_name}/{label}: the linear path changed the token stream. "
        "The context wheel's number would move with no error message."
    )


@pytest.mark.slow  # the reference encoder is the quadratic one: ~200 s on 500k
def test_linear_encoder_is_byte_identical_at_product_scale():
    """The sizes the LA would actually hit, against the slow reference.

    Marked slow on purpose: proving equality at 500,000 characters means paying
    the 200-second cost of the path this slice exists to remove.  Run it with
    `py -m pytest -m slow tests/test_wheelcost_linear_tokenizer.py`.
    """
    base, fast = _fresh_pair()
    for text in ("x" * 500000, "=" * 128000, UNIT * 8000 + " " + "z" * 64000):
        assert fast.encode(text) == base.encode(text)


def test_memo_returns_the_same_answer_as_the_first_call():
    """The identical-input memo must not be able to hand back a stale count."""
    base, fast = _fresh_pair()
    long_a = "a" * (lt.MEMO_MIN_CHARS * 2)
    long_b = "b" * (lt.MEMO_MIN_CHARS * 2)
    first = fast.encode(long_a)
    other = fast.encode(long_b)
    again = fast.encode(long_a)
    assert first == base.encode(long_a)
    assert other == base.encode(long_b)
    assert again == first
    # the memo must hand back a private copy, never its own stored object
    again.append(-1)
    assert fast.encode(long_a) == first


def test_memo_is_bounded():
    _, fast = _fresh_pair()
    for i in range(lt.MEMO_MAX_ENTRIES * 3):
        fast.encode(chr(ord("a") + i % 26) * (lt.MEMO_MIN_CHARS + i))
    assert len(fast._memo) <= lt.MEMO_MAX_ENTRIES


# ───────────────────────────────────────────────────────────────────
# Polarity 2 -- the split path is real, and it is narrow
# ───────────────────────────────────────────────────────────────────

def _spy_on(monkeypatch, method_name):
    seen = []
    original = getattr(LinearEncoding, method_name)

    def spy(self, arg, **kw):
        seen.append(len(arg))
        return original(self, arg, **kw)

    monkeypatch.setattr(LinearEncoding, method_name, spy)
    return seen


def test_split_path_is_exercised_by_an_oversized_run(monkeypatch):
    """Without this, the equality tests could pass by never splitting."""
    seen = _spy_on(monkeypatch, "_encode_run")
    _, fast = _fresh_pair()
    fast.encode("x" * RUN)
    assert seen == [RUN], "the oversized run did NOT take the windowed path"


@pytest.mark.parametrize("label", sorted(WHITESPACE_FREE))
def test_every_whitespace_free_shape_reaches_the_windowed_path(monkeypatch, label):
    seen = _spy_on(monkeypatch, "_encode_run")
    _, fast = _fresh_pair()
    fast.encode(SHAPES[label])
    assert seen, f"{label} did not reach the windowed path, so its equality test proves nothing"


@pytest.mark.parametrize("label", ["prose", "mixed_unicode_prose", "short",
                                   "whitespace_only", "newlines_only"])
def test_whitespace_bearing_content_keeps_the_untouched_encoder(monkeypatch, label):
    """Ordinary prose is already linear, so this fix must not touch it at all."""
    seen = _spy_on(monkeypatch, "_encode_split")
    _, fast = _fresh_pair()
    fast.encode(SHAPES[label])
    assert seen == [], (
        f"{label} was routed through the windowed path. That widens the blast "
        "radius of this fix over content that never needed it."
    )


def test_whitespace_absorption_rule_is_load_bearing(monkeypatch):
    """Negative control: break the rule, equality must go RED.

    A guard that cannot fail proves nothing.  Emptying the absorbable-whitespace
    set changes where a segment starts relative to the space the encoder folds
    into the following word, so the token stream must then differ.
    """
    text = SHAPES["run_inside_prose"]
    base, fast = _fresh_pair()
    assert fast.encode(text) == base.encode(text)

    monkeypatch.setattr(lt, "_ABSORBABLE_WS", set())
    _, broken = _fresh_pair()
    assert broken.encode(text) != base.encode(text), (
        "emptying _ABSORBABLE_WS did NOT change the output -- this battery is "
        "blind to the boundary rule and would not catch a real break in it."
    )


# ───────────────────────────────────────────────────────────────────
# The measured caveat, pinned so it cannot quietly widen
# ───────────────────────────────────────────────────────────────────

MAX_TOKENS_OFF_PER_RUN = 2
MAX_RELATIVE_ERROR_PCT = 0.06


def test_adversarial_random_runs_stay_inside_the_measured_bound():
    """An unbroken run of RANDOM characters is the one shape where the windowed
    path is not provably exact: byte-pair merging is global, so a merge far to
    the right can change a merge to its left across a window seam.

    Measured 2026-09-15 at MAX_PIECE_CHARS=384 / REALIGN_TAIL_CHARS=128 over
    200 seeded 6,000-character runs (verification/wheelcost/window-tuning.txt):
    14 differed, worst case 2 tokens, worst relative error 0.0551%.  No window
    size removes this -- 1536/512 still left 4 of 200 differing -- so the bound
    is pinned here rather than claimed away.  If a change widens it, this
    reddens.
    """
    base = tiktoken.get_encoding("cl100k_base")
    rnd = random.Random(99)
    alphabets = [string.ascii_lowercase, "abc", "ab", string.ascii_letters,
                 "!@#$%^&*", "aeiou"]
    worst_abs = 0
    worst_rel = 0.0
    for _ in range(40):
        text = "".join(rnd.choice(rnd.choice(alphabets)) for _ in range(6000))
        want = len(base.encode(text))
        got = len(LinearEncoding(tiktoken.get_encoding("cl100k_base")).encode(text))
        worst_abs = max(worst_abs, abs(got - want))
        worst_rel = max(worst_rel, abs(got - want) / want * 100)
    assert worst_abs <= MAX_TOKENS_OFF_PER_RUN, (
        f"a 6,000-char random run was off by {worst_abs} tokens; the measured "
        f"bound is {MAX_TOKENS_OFF_PER_RUN}"
    )
    assert worst_rel <= MAX_RELATIVE_ERROR_PCT, (
        f"relative error {worst_rel:.4f}% exceeds the measured bound "
        f"{MAX_RELATIVE_ERROR_PCT}%"
    )


# ───────────────────────────────────────────────────────────────────
# The seam
# ───────────────────────────────────────────────────────────────────

@pytest.fixture(autouse=True)
def _restore_encoding_cache():
    """Never leave an adapter installed for another test file."""
    saved = dict(token_counter._encoding_cache)
    saved_avail = token_counter._tiktoken_available
    saved_mode = token_counter._exact_mode
    yield
    token_counter._encoding_cache.clear()
    token_counter._encoding_cache.update(saved)
    token_counter._tiktoken_available = saved_avail
    token_counter._exact_mode = saved_mode


def test_seam_contract_encoding_cache_is_the_registry():
    """token_counter resolves encodings through _encoding_cache and only fills
    a MISSING key.  install_linear_tokenizer() relies on exactly that.  If the
    frozen module ever stops honouring it, this reddens instead of the fix
    quietly becoming a no-op."""
    token_counter._encoding_cache.clear()
    token_counter._tiktoken_available = None
    sentinel = object()
    token_counter._encoding_cache["cl100k_base"] = sentinel
    assert token_counter._get_tiktoken_encoding("") is sentinel
    assert token_counter._get_tiktoken_encoding("claude-opus-4-6") is sentinel


def test_install_is_idempotent_and_reversible():
    token_counter._encoding_cache.clear()
    token_counter._tiktoken_available = None

    n1 = install_linear_tokenizer()
    assert n1 >= 1
    assert linear_tokenizer_is_installed()
    n2 = install_linear_tokenizer()
    assert n2 == n1, "a second install must not double-wrap"
    assert all(not isinstance(e._base, LinearEncoding)
               for e in token_counter._encoding_cache.values())

    removed = uninstall_linear_tokenizer()
    assert removed == n1
    assert not linear_tokenizer_is_installed()
    assert uninstall_linear_tokenizer() == 0


def test_install_covers_every_encoding_token_counter_can_choose():
    """ADR-072: the installed set is DERIVED from token_counter's own map, not
    a literal list, so a new model prefix cannot silently miss the fix."""
    token_counter._encoding_cache.clear()
    token_counter._tiktoken_available = None
    install_linear_tokenizer()

    # masterred4 part c (C2): the encodings come from wheel_tokens._ENCODINGS,
    # not a model-name map; every model, known or not, gets the fix.
    expected = set(token_counter._ENCODINGS)
    assert set(token_counter._encoding_cache) == expected

    for model in ["", "gpt-5", "claude-opus-4-6", "gemini-3-pro", "a-model-from-next-year"]:
        enc = token_counter._get_tiktoken_encoding(model)
        assert isinstance(enc, LinearEncoding), f"model {model!r} escaped the fix"


def test_estimate_tokens_is_unchanged_by_the_install():
    """The public entry point every caller uses must return the same number
    with the adapter installed as without it."""
    token_counter._encoding_cache.clear()
    token_counter._tiktoken_available = None
    token_counter._exact_mode = True

    samples = [SHAPES[k] for k in ("prose", "letter_run", "punct_run", "minified_json")]
    before = [token_counter.estimate_tokens(s) for s in samples]

    install_linear_tokenizer()
    after = [token_counter.estimate_tokens(s) for s in samples]

    assert after == before, (
        "estimate_tokens changed its answer once the adapter was installed"
    )
