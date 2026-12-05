"""timeout_config.py unit tests -- the resolver, the persistence, and the
explicit no-limit state.

The slice's premise: every ceiling a user can hit is theirs to move or remove.
That makes THREE properties load-bearing, and each is asserted here rather than
assumed:

  * RESOLUTION ORDER. A stored user value wins; an unset entry falls back to the
    shipped default. Nothing else is consulted -- there is exactly one resolver,
    so a future entry cannot drift into reading the JSON on its own.
  * THE UNBOUNDED STATE IS A STATE, NOT A NUMBER. "No limit" is stored as its own
    token and resolves to ``None`` -- which is what the standard library already
    means by unbounded at every consumer shape this slice touches
    (``subprocess.run(timeout=None)``, ``asyncio.wait_for(timeout=None)``,
    ``httpx.Timeout(read=None)``). A user can never reach it by typing a big
    number, and the code never has to special-case a magic sentinel.
  * FAIL-SAFE READ. A corrupt or absent config file yields the shipped defaults
    and never raises. A bad config file must not brick the app -- this mirrors
    a3_config.load_a3_config, whose docstring records the same discipline.
"""
import json
import os

import pytest

from server.engine_rebuild import timeout_config as tc
from server.engine_rebuild.timeout_config import (
    NO_LIMIT,
    TIMEOUT_ENTRIES,
    TIMEOUT_CONFIG_PREFIX,
    TimeoutEntry,
    entry_for,
    effective_timeouts,
    load_timeout_overrides,
    resolve_timeout,
    save_timeout_overrides,
)


# ---------------------------------------------------------------------------
# The registry
# ---------------------------------------------------------------------------

def test_registry_is_non_empty_and_frozen():
    assert isinstance(TIMEOUT_ENTRIES, tuple)
    assert len(TIMEOUT_ENTRIES) >= 10
    for e in TIMEOUT_ENTRIES:
        assert isinstance(e, TimeoutEntry)


def test_registry_keys_are_unique():
    keys = [e.key for e in TIMEOUT_ENTRIES]
    assert len(keys) == len(set(keys)), f"duplicate keys: {keys}"


def test_registry_tiers_are_one_or_two_only():
    """Tier 3 is the DO-NOT-SURFACE class -- by construction it has no registry
    entry. A tier-3 value appearing here would mean an internal liveness probe
    had been handed to the user, which only makes failures slower."""
    for e in TIMEOUT_ENTRIES:
        assert e.tier in (1, 2), f"{e.key} carries tier {e.tier}"


def test_every_entry_has_user_language_label_and_help():
    for e in TIMEOUT_ENTRIES:
        assert e.label.strip(), f"{e.key} has no label"
        assert e.help_text.strip(), f"{e.key} has no help text"
        # The label is what the user reads. A constant's name leaking into it is
        # the failure this asserts against: "_DEFAULT_TIMEOUT_SEC" is not English.
        assert "_" not in e.label, f"{e.key} label looks like a constant: {e.label!r}"
        assert e.default_timeout_seconds > 0, f"{e.key} ships a non-positive default"


def test_tier_one_covers_the_five_work_blocking_ceilings():
    """These are the ones that abort real work mid-run -- the class that produced
    the directive. Named explicitly so a future edit cannot quietly demote one."""
    tier1 = {e.key for e in TIMEOUT_ENTRIES if e.tier == 1}
    assert tier1 == {"repl", "bash", "powershell", "terminal", "question"}


def test_entry_for_returns_none_on_unknown_key():
    assert entry_for("repl") is not None
    assert entry_for("no_such_entry") is None


# ---------------------------------------------------------------------------
# Resolution
# ---------------------------------------------------------------------------

def test_unset_entry_falls_back_to_the_shipped_default(tmp_path):
    for e in TIMEOUT_ENTRIES:
        assert resolve_timeout(e.key, relay_dir=str(tmp_path)) == e.default_timeout_seconds


def test_user_value_wins_over_the_shipped_default(tmp_path):
    save_timeout_overrides(str(tmp_path), {"repl": 1234})
    assert resolve_timeout("repl", relay_dir=str(tmp_path)) == 1234
    # every OTHER entry still resolves to its default -- one override is not a reset
    assert resolve_timeout("bash", relay_dir=str(tmp_path)) == entry_for("bash").default_timeout_seconds


def test_no_limit_resolves_to_none_at_the_consumer(tmp_path):
    """None is the unbounded sentinel the standard library already uses, so a
    consumer passes the resolver's return straight through with no branch."""
    save_timeout_overrides(str(tmp_path), {"repl": NO_LIMIT})
    assert resolve_timeout("repl", relay_dir=str(tmp_path)) is None


def test_no_limit_is_not_reachable_by_typing_a_number(tmp_path):
    """A huge number stays a number. Unbounded is a separate, deliberate state --
    never something a user stumbles into by holding down the 9 key."""
    save_timeout_overrides(str(tmp_path), {"repl": 999999999})
    assert resolve_timeout("repl", relay_dir=str(tmp_path)) == 999999999


def test_unknown_key_resolves_to_none_rather_than_raising():
    """A consumer asking for a key that no longer exists must degrade to
    unbounded-by-absence rather than take the whole turn down with a KeyError."""
    assert resolve_timeout("no_such_entry", relay_dir="") is None


# ---------------------------------------------------------------------------
# Persistence + the fail-safe read
# ---------------------------------------------------------------------------

def test_round_trip_persists_across_a_reload(tmp_path):
    save_timeout_overrides(str(tmp_path), {"bash": 42, "repl": NO_LIMIT})
    assert load_timeout_overrides(str(tmp_path)) == {"bash": 42, "repl": NO_LIMIT}


def test_absent_file_reads_as_no_overrides(tmp_path):
    assert load_timeout_overrides(str(tmp_path / "nothing-here")) == {}


def test_corrupt_file_yields_defaults_and_does_not_raise(tmp_path):
    path = tmp_path / tc._CONFIG_FILENAME
    path.write_text("{not json at all", encoding="utf-8")
    assert load_timeout_overrides(str(tmp_path)) == {}
    for e in TIMEOUT_ENTRIES:
        assert resolve_timeout(e.key, relay_dir=str(tmp_path)) == e.default_timeout_seconds


def test_non_object_json_yields_defaults_and_does_not_raise(tmp_path):
    (tmp_path / tc._CONFIG_FILENAME).write_text("[1, 2, 3]", encoding="utf-8")
    assert load_timeout_overrides(str(tmp_path)) == {}
    assert resolve_timeout("repl", relay_dir=str(tmp_path)) == entry_for("repl").default_timeout_seconds


def test_garbage_values_are_dropped_entry_by_entry(tmp_path):
    """One bad row must not discard the user's other choices. A negative, a zero,
    a string, and a null are each garbage; the good sibling survives them."""
    (tmp_path / tc._CONFIG_FILENAME).write_text(
        json.dumps({
            "repl": -5, "bash": 0, "powershell": "soon", "terminal": None,
            "question": 77,
        }),
        encoding="utf-8",
    )
    assert resolve_timeout("repl", relay_dir=str(tmp_path)) == entry_for("repl").default_timeout_seconds
    assert resolve_timeout("bash", relay_dir=str(tmp_path)) == entry_for("bash").default_timeout_seconds
    assert resolve_timeout("powershell", relay_dir=str(tmp_path)) == entry_for("powershell").default_timeout_seconds
    assert resolve_timeout("terminal", relay_dir=str(tmp_path)) == entry_for("terminal").default_timeout_seconds
    assert resolve_timeout("question", relay_dir=str(tmp_path)) == 77


def test_unknown_keys_in_the_file_are_ignored(tmp_path):
    (tmp_path / tc._CONFIG_FILENAME).write_text(
        json.dumps({"repl": 11, "retired_entry": 22}), encoding="utf-8"
    )
    loaded = load_timeout_overrides(str(tmp_path))
    assert loaded == {"repl": 11}


def test_saving_drops_values_that_are_not_a_positive_number_or_no_limit(tmp_path):
    save_timeout_overrides(str(tmp_path), {"repl": 5, "bash": -1, "terminal": NO_LIMIT})
    assert load_timeout_overrides(str(tmp_path)) == {"repl": 5, "terminal": NO_LIMIT}


def test_the_config_file_is_its_own_file_not_the_agent_writable_config(tmp_path):
    """Protected-config discipline, PRIMARY (structural) layer: this state lives in
    its own file in the relay dir. The agent-facing config tool writes
    relay/config.json and only that path, so it cannot reach this one -- exactly
    the separation a3_config records as live-smoke-proven."""
    save_timeout_overrides(str(tmp_path), {"repl": 5})
    assert tc._CONFIG_FILENAME != "config.json"
    assert (tmp_path / tc._CONFIG_FILENAME).exists()
    assert not (tmp_path / "config.json").exists()


def test_settings_prefix_rides_the_protected_security_namespace():
    """Protected-config discipline, DEFENSE-IN-DEPTH: even a future surface that
    maps these keys onto config.json inherits permission_engine's existing
    ``security.`` carve-out (a never_auto card), not an auto-write. No new prefix
    is added -- reusing the sealed one IS the mechanism, per a3_config."""
    from server.engine_rebuild.permission_engine import _PROTECTED_CONFIG_PREFIXES
    assert any(TIMEOUT_CONFIG_PREFIX.startswith(p) for p in _PROTECTED_CONFIG_PREFIXES)


# ---------------------------------------------------------------------------
# The route body
# ---------------------------------------------------------------------------

def test_effective_timeouts_reports_value_source_and_default(tmp_path):
    save_timeout_overrides(str(tmp_path), {"repl": 600, "bash": NO_LIMIT})
    rows = {r["key"]: r for r in effective_timeouts(str(tmp_path))}

    assert rows["repl"]["seconds"] == 600
    assert rows["repl"]["source"] == "user"
    assert rows["repl"]["no_limit"] is False
    assert rows["repl"]["default_seconds"] == entry_for("repl").default_timeout_seconds

    assert rows["bash"]["no_limit"] is True
    assert rows["bash"]["seconds"] is None
    assert rows["bash"]["source"] == "user"

    assert rows["powershell"]["source"] == "default"
    assert rows["powershell"]["seconds"] == entry_for("powershell").default_timeout_seconds

    # every registry entry is reported -- a panel that silently omits a row is a
    # ceiling the user cannot see, which is the whole defect this slice closes
    assert set(rows) == {e.key for e in TIMEOUT_ENTRIES}


def test_effective_timeouts_rows_carry_the_label_and_tier_the_panel_renders():
    for row in effective_timeouts(""):
        assert row["label"].strip()
        assert row["help_text"].strip()
        assert row["tier"] in (1, 2)


def test_reset_to_default_is_removal_not_a_rewrite(tmp_path):
    """Resetting drops the key entirely, so the row goes back to tracking the
    shipped default. Writing the default back as a user value would freeze it: a
    later change to the shipped default would not reach a user who had 'reset'."""
    save_timeout_overrides(str(tmp_path), {"repl": 600})
    save_timeout_overrides(str(tmp_path), {})
    assert load_timeout_overrides(str(tmp_path)) == {}
    rows = {r["key"]: r for r in effective_timeouts(str(tmp_path))}
    assert rows["repl"]["source"] == "default"


def test_the_stream_control_names_the_providers_it_actually_reaches():
    """A generic 'waiting for a model' label would promise coverage this control
    does not have. It reaches the streams that build their own HTTP client;
    Anthropic and Gemini-direct go through the vendor SDKs and carry no timeout
    of ours. That gap is CLAUDE.md sec-14's silent capability gap the moment the
    label stops naming it -- the third instance this epic of an affordance
    promising what the system does not perform."""
    entry = next(e for e in tc.TIMEOUT_ENTRIES if e.key == "llm_stream_read")
    named = entry.label + " " + entry.help_text
    assert "OpenAI" in entry.label, "the label must name the providers it covers"
    for vendor in ("Anthropic", "Google"):
        assert vendor in named, f"the uncovered provider {vendor} must be named as uncovered"


# The vendor markers a model-response module carries. Endpoint hostnames and SDK
# imports, because those are what actually identify whose service a module talks
# to. Not a hand-list of which module serves whom: that list is the thing most
# likely to be wrong, so it is derived from the source below.
_VENDOR_MARKERS = {
    "Anthropic": ("anthropic.com", "import anthropic"),
    "Google": ("googleapis.com", "google.genai", "from google import genai"),
    "OpenAI": ("openai.com",),
    "xAI": ("x.ai",),
    "DeepSeek": ("deepseek.com",),
}


def _repo_root():
    import pathlib
    return pathlib.Path(__file__).resolve().parents[2]


def _model_response_modules():
    """Every `*_stream.py` under engine_rebuild: the modules whose job is to
    fetch a model's response. Globbed, not enumerated, so a newly added provider
    stream joins the check by existing."""
    return sorted((_repo_root() / "server" / "engine_rebuild").glob("*_stream.py"))


def _web_search_modules():
    """Every module registered in web_search's `_PROVIDER_HANDLERS`.

    Read from the registration statements rather than listed here, because that
    map IS the source of truth for which handler serves a search. A provider
    added to it joins this check automatically."""
    import ast
    root = _repo_root()
    src = (root / "server" / "engine_rebuild" / "tools" / "web_search.py").read_text(
        encoding="utf-8")
    tree = ast.parse(src)
    # alias -> module path, from `from ...providers import X as _X`
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module \
                and "providers" in node.module:
            for a in node.names:
                aliases[a.asname or a.name] = a.name
    used = set()
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Assign) and len(node.targets) == 1):
            continue
        tgt = node.targets[0]
        if not (isinstance(tgt, ast.Subscript) and isinstance(tgt.value, ast.Name)
                and tgt.value.id == "_PROVIDER_HANDLERS"):
            continue
        val = node.value
        base = val.value if isinstance(val, ast.Attribute) else val
        if isinstance(base, ast.Name) and base.id in aliases:
            used.add(aliases[base.id])
    return sorted(root / "server" / "engine_rebuild" / "providers" / f"{m}.py"
                  for m in used)


# Each surfaced control, paired with the family of modules its copy makes a
# coverage claim about. The family is DERIVED from the tree in both cases; only
# the pairing is stated here, because only a human knows which sentence is about
# which family.
_COVERAGE_FAMILIES = [
    ("llm_stream_read", _model_response_modules),
    ("web_search_read", _web_search_modules),
]


def _split_family_by_coverage(modules):
    """(covered, uncovered) vendor maps for one family.

    covered:   vendor -> {registry key}, for modules that resolve through us.
    uncovered: vendor -> {module name},  for modules that carry no timeout of ours.

    Wholly derived from the tree. This is the half of every coverage claim that
    nobody enumerates by hand and therefore nobody keeps current."""
    import ast
    covered, uncovered = {}, {}
    for path in modules:
        src = path.read_text(encoding="utf-8")
        keys = set()
        for node in ast.walk(ast.parse(src)):
            if not isinstance(node, ast.Call):
                continue
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else getattr(fn, "attr", None)
            if name == "resolve_timeout" and node.args \
                    and isinstance(node.args[0], ast.Constant):
                keys.add(node.args[0].value)
        low = src.lower()
        for vendor, markers in _VENDOR_MARKERS.items():
            if not any(m.lower() in low for m in markers):
                continue
            if keys:
                covered.setdefault(vendor, set()).update(keys)
            else:
                uncovered.setdefault(vendor, set()).add(path.name)
    return covered, uncovered


@pytest.mark.parametrize("key,family", _COVERAGE_FAMILIES)
@pytest.mark.gate
def test_no_vendor_called_uncovered_is_secretly_covered_by_another_control(key, family):
    """THE INVERSE of the label check above, and the one that matters more.

    The label test asserts the uncovered providers ARE NAMED. That catches an
    OVER-promise: a control claiming reach it does not have. It cannot catch the
    mirror defect, an UNDER-promise that HIDES a working control -- copy telling
    the user a vendor is beyond the panel's reach when a DIFFERENT row in the
    same panel adjusts exactly that vendor's path.

    That is not the smaller bug. Its failure mode is worse, because it is silent:
    a slow Gemini response on Vertex, the user reads "Google connections are
    managed by the vendor's library", concludes the panel cannot help, and never
    touches the Vertex AI row that would have fixed it. Nothing errors. Nothing
    times out wrongly. The control simply goes unused forever.

    THE PROPERTY, not the wording (the em-dash sweep's shape): if a vendor is
    named in a control's copy, and a module in that control's family carrying
    that vendor's marker resolves through a DIFFERENT registry key, the copy must
    name that key's label. Both halves are read from the tree, so wiring a new
    provider to the registry reddens this the moment its vendor is still
    described as out of reach.
    """
    entry = tc.entry_for(key)
    copy = entry.label + " " + entry.help_text
    covered, _ = _split_family_by_coverage(family())

    # Sanity: the derivation must find something, or this passes by asserting
    # nothing at all about a family it failed to read.
    assert covered, f"no covered vendor derived for {key!r} -- the marker scan is broken"

    for vendor, keys in sorted(covered.items()):
        if vendor not in copy:
            continue                      # not claimed either way; nothing to check
        for other in sorted(keys - {key}):
            label = tc.entry_for(other).label
            assert label in copy, (
                f"{key!r} names {vendor} while {other!r} ({label!r}) adjusts a "
                f"{vendor} path in the same panel. A user reading this concludes "
                f"the panel cannot help them and never finds that control. Name "
                f"{label!r} in the help text, or stop naming {vendor}."
            )


@pytest.mark.parametrize("key,family", _COVERAGE_FAMILIES)
@pytest.mark.gate
def test_every_uncovered_vendor_in_a_family_is_named_as_uncovered(key, family):
    """The over-promise half, generalized off the one control it was written for.

    The original check was hardcoded to the model-response control and to the two
    vendors that happened to be uncovered the day it was written. That is the
    hand-enumeration this repo keeps getting wrong. Here the uncovered set is
    derived per family, so a control whose label implies whole-category reach
    ("Web search results") is held to naming every provider in that category it
    cannot actually reach."""
    entry = tc.entry_for(key)
    copy = entry.label + " " + entry.help_text
    _, uncovered = _split_family_by_coverage(family())

    for vendor, modules in sorted(uncovered.items()):
        assert vendor in copy, (
            f"{key!r} covers its family EXCEPT {vendor} ({', '.join(sorted(modules))}), "
            f"and never says so. Its label reads {entry.label!r}, which a user takes "
            f"as covering {vendor} too. Name {vendor} as not covered, or narrow the label."
        )


def test_the_sdk_streams_still_carry_no_timeout_of_ours():
    """The TRIGGER for the queued SDK-wiring slice, not merely a fact.

    This passes today because anthropic_stream.py and google_stream.py contain
    no timeout of ours to move. When someone wires either SDK, this test FAILS --
    which is the point: at that moment the label above becomes wrong, and the
    failure lands on the person holding the context to fix both together. A
    comment would not have done that.
    """
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]
    for name in ("anthropic_stream.py", "google_stream.py"):
        src = (root / "server" / "engine_rebuild" / name).read_text(encoding="utf-8")
        code = "\n".join(
            line for line in src.splitlines() if not line.lstrip().startswith("#")
        )
        assert "timeout" not in code.lower(), (
            f"{name} now references a timeout. If it was wired to the registry, update "
            "llm_stream_read's label -- it currently tells users this provider is NOT covered."
        )
