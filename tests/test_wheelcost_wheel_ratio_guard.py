"""
wheelcost -- ADR-126 guard: the token meter must stay LINEAR in chat size.

THE DEFECT THIS CATCHES.  POST /api/context/stats was super-quadratic on an
unbroken run of one character class.  Measured 2026-09-15 on the Stable path:

    chars     seconds   ratio vs half
     32,000     1.75     --
     64,000     6.34     3.62
    128,000    30.58     4.83
    256,000   208.30     6.81

The ratio per doubling CLIMBS.  Quadratic would hold flat at 4.00, so the
exponent itself was growing with n.  That is the signature, and the signature is
what this file reads -- NOT a wall-clock pass/fail, which would go green on a
faster machine while the shape stayed wrong.

>>> WHAT "LINEAR" CAN AND CANNOT MEAN AS A RATIO.  A perfectly linear cost
doubles when the input doubles: ratio 2.00.  A ratio below that only happens
while fixed overhead still dominates, which is a property of the harness, not of
the code.  So the machine-independent bar is the NORMALISED one: ratio / 2.00
must stay at or under LINEARITY_SLACK.  The plan's "under 1.3" is read here as
that 30% slack over linear.  Measured against the literal raw-ratio reading,
ORDINARY PROSE through the completely unmodified path also fails it (1.24, 1.40,
1.55, 1.73 -- verification/wheelcost/bar-feasibility-prose.txt), which is what
shows the raw reading is unreachable by any implementation rather than missed by
this one.  The handback carries that measurement and the recommendation. <<<

>>> AND THE SECOND BAR IS THE ONE THAT ACTUALLY STATES THE FIX: the pathological
shape must cost no more than SHAPE_PARITY x what ordinary prose of the same size
costs.  The defect was that the meter cared what the characters WERE.  It must
not any more. <<<

>>> THIS GUARD IS ITSELF WALL-CLOCK BOUNDED, so the test written to catch a
half-hour test cannot become one.  It fails LOUDLY at the ceiling. <<<
"""

import json
import os
import sys
import tempfile
import time

import pytest

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

pytest.importorskip("tiktoken")

from server.engine_rebuild.wheel_tokens import estimate_tokens  # noqa: E402

# ── bars ───────────────────────────────────────────────────────────
# WHEELCOST_GUARD_SIZES exists for the negative control: at the default sizes
# the unfixed path trips the per-call ceiling before the ratio assertion is ever
# reached, so smaller sizes are how the RATIO bar itself is shown able to fire.
SIZES = tuple(int(s) for s in os.environ.get(
    "WHEELCOST_GUARD_SIZES", "32000,64000,128000").split(","))
LINEAR_RATIO = 2.0          # what a doubling costs when cost is linear
LINEARITY_SLACK = 1.3       # ADR-126: 30% over linear, normalised
# Pathological vs prose at the same size. Was 1.6, which sat ON the true
# value: masterred5 (2026-11-24) measured letter_run at 128,000 chars at
# 1.61-1.74x prose, min-of-3, red 7 of 10 runs before masterred4-c and 3 of
# 10 after -- the bar, not the meter. The defect this states was 750x; 2.0
# keeps every measured run under it and the defect ~375x over it.
SHAPE_PARITY = 2.0
REPEATS = 3                 # min-of-N; timing noise is one-sided upward

# ── the ceiling: this guard's own budget ───────────────────────────
WALL_CLOCK_CEILING_SEC = 90.0
SINGLE_CALL_CEILING_SEC = 10.0


def _stats_fn():
    """The wheel's entry point.

    WHEELCOST_GUARD_USE_STABLE=1 swaps in the unfixed Stable path.  That is the
    negative control: it is how this guard was shown RED before the fix, and how
    anyone can show it is still able to fail.
    """
    if os.environ.get("WHEELCOST_GUARD_USE_STABLE") == "1":
        from server.engine.context_stats import get_comprehensive_context_stats
        return get_comprehensive_context_stats
    from server.engine_rebuild.context_wheel_stats import get_comprehensive_context_stats
    return get_comprehensive_context_stats


UNIT = "the quick brown fox jumps over the lazy dog and then writes code "


def _body(shape, n, salt):
    if shape == "letter_run":
        return salt * n
    if shape == "punct_run":
        return "=~!@#$%^"["=~!@#$%^".index(salt) if salt in "=~!@#$%^" else 0] * n
    return ((salt + UNIT) * (n // len(UNIT) + 2))[:n]


class _Budget:
    """Fails loudly the moment this guard spends more than it is allowed."""

    def __init__(self, ceiling):
        self.ceiling = ceiling
        self.t0 = time.perf_counter()

    def check(self, where):
        spent = time.perf_counter() - self.t0
        if spent > self.ceiling:
            pytest.fail(
                f"ADR-126 GUARD BLEW ITS OWN WALL-CLOCK CEILING at {where}: "
                f"{spent:.1f}s spent, ceiling {self.ceiling:.0f}s. The meter is "
                f"slow again -- this is the defect, reported by the guard "
                f"refusing to become a half-hour test itself."
            )


def _time_wheel(tmp, stats, shape, n, salt, tag, budget):
    project_root = os.path.join(tmp, f"p{tag}")
    relay_dir = os.path.join(tmp, f"r{tag}")
    chats_dir = os.path.join(relay_dir, "chats")
    os.makedirs(os.path.join(project_root, ".pinpals"))
    os.makedirs(chats_dir)
    with open(os.path.join(chats_dir, "huge.json"), "w", encoding="utf-8") as f:
        json.dump([{"role": "user", "content": _body(shape, n, salt)}], f)

    t0 = time.perf_counter()
    stats(project_root, relay_dir, "huge.json", chats_dir=chats_dir)
    elapsed = time.perf_counter() - t0
    budget.check(f"{shape}/{n}")
    if elapsed > SINGLE_CALL_CEILING_SEC:
        pytest.fail(
            f"a single wheel call on {n:,} characters of {shape} took "
            f"{elapsed:.1f}s, over the {SINGLE_CALL_CEILING_SEC:.0f}s per-call "
            f"ceiling. Before this slice it was 208s at 256,000 characters."
        )
    return elapsed


def _curve(tmp, stats, shape, budget, counter):
    """min-of-N per size, every call on a DISTINCT body so the identical-input
    memo can never hide the cost being measured."""
    out = {}
    for n in SIZES:
        best = None
        for j in range(REPEATS):
            counter[0] += 1
            salt = "abcdefgh"[j] if shape != "punct_run" else "=~!"[j % 3]
            dt = _time_wheel(tmp, stats, shape, n, salt, counter[0], budget)
            best = dt if best is None else min(best, dt)
        out[n] = best
    return out


@pytest.fixture(scope="module")
def measured():
    stats = _stats_fn()
    budget = _Budget(WALL_CLOCK_CEILING_SEC)
    counter = [0]
    # Warm the one-time tiktoken BPE load OUT of every timing. Leaving it in
    # would inflate the first size and flatter every ratio after it.
    estimate_tokens("warm the encoding so its one-time load sits in no timing")
    with tempfile.TemporaryDirectory() as tmp:
        data = {
            "letter_run": _curve(tmp, stats, "letter_run", budget, counter),
            "punct_run": _curve(tmp, stats, "punct_run", budget, counter),
            "prose": _curve(tmp, stats, "prose", budget, counter),
        }
    data["_spent"] = time.perf_counter() - budget.t0
    return data


@pytest.mark.parametrize("shape", ["letter_run", "punct_run"])
def test_wheel_cost_is_linear_in_chat_size(measured, shape):
    """The ADR-126 bar: no doubling may cost more than 30% over linear."""
    curve = measured[shape]
    ratios = []
    for lo, hi in zip(SIZES, SIZES[1:]):
        raw = curve[hi] / curve[lo]
        ratios.append((lo, hi, raw, raw / LINEAR_RATIO))
    worst = max(r[3] for r in ratios)
    detail = "  ".join(
        f"{lo:,}->{hi:,}: raw={raw:.2f} normalised={norm:.2f}"
        for lo, hi, raw, norm in ratios
    )
    assert worst <= LINEARITY_SLACK, (
        f"{shape}: the wheel is growing faster than linear again. {detail}. "
        f"Bar is normalised <= {LINEARITY_SLACK}. Raw seconds: "
        + ", ".join(f"{n:,}={curve[n]:.4f}s" for n in SIZES)
    )


@pytest.mark.parametrize("shape", ["letter_run", "punct_run"])
def test_the_meter_no_longer_cares_what_the_characters_are(measured, shape):
    """The defect in one sentence: an unbroken run cost 750x what prose cost.

    (9.51s vs 0.0127s to tokenize 128,000 characters, measured 2026-09-15.)
    """
    for n in SIZES:
        parity = measured[shape][n] / measured["prose"][n]
        assert parity <= SHAPE_PARITY, (
            f"{shape} at {n:,} chars costs {parity:.2f}x what prose costs "
            f"({measured[shape][n]:.4f}s vs {measured['prose'][n]:.4f}s). "
            f"The meter is shape-sensitive again; bar is {SHAPE_PARITY}x."
        )


def test_guard_stayed_inside_its_own_budget(measured):
    assert measured["_spent"] <= WALL_CLOCK_CEILING_SEC, (
        f"this guard spent {measured['_spent']:.1f}s of its "
        f"{WALL_CLOCK_CEILING_SEC:.0f}s ceiling"
    )


# ───────────────────────────────────────────────────────────────────
# The equality polarity: a faster path must return the SAME NUMBERS
# ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("shape,size", [
    ("prose", 64000),
    ("letter_run", 20000),
    ("punct_run", 20000),
    ("minified_json", 20000),
])
def test_rebuild_and_stable_return_identical_figures(shape, size):
    """Every field the wheel renders, old path vs new path, same input."""
    from server.engine.context_stats import get_comprehensive_context_stats as stable
    from server.engine_rebuild.context_wheel_stats import (
        get_comprehensive_context_stats as rebuild,
    )
    from server.engine_rebuild.linear_tokenizer import uninstall_linear_tokenizer

    if shape == "minified_json":
        body = ('{"k":"v","n":12345,"a":[1,2,3]},' * (size // 31 + 1))[:size]
    else:
        body = _body(shape, size, "a")

    with tempfile.TemporaryDirectory() as tmp:
        project_root = os.path.join(tmp, "project")
        relay_dir = os.path.join(tmp, "relay")
        chats_dir = os.path.join(relay_dir, "chats")
        os.makedirs(os.path.join(project_root, ".pinpals"))
        os.makedirs(chats_dir)
        with open(os.path.join(chats_dir, "c.json"), "w", encoding="utf-8") as f:
            json.dump([{"role": "user", "content": body}], f)

        fast = rebuild(project_root, relay_dir, "c.json", chats_dir=chats_dir)
        try:
            uninstall_linear_tokenizer()
            slow = stable(project_root, relay_dir, "c.json", chats_dir=chats_dir)
        finally:
            uninstall_linear_tokenizer()

    # masterred4 part c (C1, C3): with no model named, the rebuild reads the
    # capability profile's safe floor, where the stable path defaulted to a
    # named model's limit. The limit differs on purpose; every counted figure
    # must still match.
    assert fast.pop("limit") == 128000
    slow.pop("limit")
    assert json.dumps(fast, sort_keys=True, default=str) == \
        json.dumps(slow, sort_keys=True, default=str), (
            f"{shape}/{size}: the re-pointed route returns different figures. "
            "A speed-up that shifts the meter is a regression with no error "
            "message."
        )
