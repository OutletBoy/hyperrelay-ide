"""aimakeup part a -- the AI's make-up: model, documents, prompt sections, routes.

Plan: docs/PLANS/ide-chat-experience/2026-11-27-aimakeup-build-your-ai-from-five-layers.md
(part a and its Inputs table; every test below is named for its row).
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from server.engine_rebuild.assembler import PromptCompilationConfig, assemble

# ---------------------------------------------------------------------------
# Shared fixtures
# ---------------------------------------------------------------------------

_REAL_REPLACE = os.replace  # before any test patches it
_CLOCK = datetime(2026, 11, 27, 13, 0, tzinfo=timezone.utc)

_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("anthropic", "claude-opus-5"),
    ("google", "gemini-3-pro-preview"),
    ("openai", "gpt-5.1"),
    ("deepseek", "deepseek-v4-pro"),
    ("xai", "grok-4.5"),
)
_MODES: tuple[str, ...] = ("code", "chat", "strict_chat")

# Paths that never exist: nothing on this machine leaks into the golden.
_NO_PROJECT = "Z:/mk_no_such_project"
_NO_HOME = "Z:/mk_no_such_home"


def _relay(tmp_path) -> str:
    """A relay folder with one picked role, so the role section renders."""
    relay = tmp_path / "relay"
    relay.mkdir()
    (relay / "roles.json").write_text(json.dumps({
        "coder": {"name": "Coder", "description": "writes code",
                  "system_instruction": "You write careful, tested code."},
    }), encoding="utf-8")
    return str(relay)


def _cfg(relay_dir: str, provider="anthropic", model="claude-opus-5", mode="code",
         **extra) -> PromptCompilationConfig:
    return PromptCompilationConfig(
        agent_name="mk",
        agent_id="mk-01",
        provider=provider,
        model=model,
        project_root=_NO_PROJECT,
        relay_dir=relay_dir,
        enabled_tools=("file_read", "bash", "web_search"),
        session_context={"is_interactive": True, "skills_available": True,
                         "user_home_override": _NO_HOME,
                         "managed_etc_override": _NO_HOME},
        role_id="coder",
        agent_display_name="Mk",
        interaction_mode=mode,
        request_clock=_CLOCK,
        **extra,
    )


def _names(payload) -> list[str]:
    return [fp.section_name for fp in payload.diagnostics.section_fingerprints]


def _digest(payload) -> str:
    """One hash over everything a cache or a side-by-side run can see."""
    body = json.dumps({
        "segments": payload.segments,
        "fingerprints": [[fp.section_name, fp.display_label, fp.token_estimate]
                         for fp in payload.diagnostics.section_fingerprints],
        "breakpoints": list(payload.cache_breakpoints),
        "content_hash": payload.diagnostics.content_hash,
    }, sort_keys=True)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


# The real skills catalogue lists the bundled skills by absolute path, so its
# words change with the checkout's folder (review F1). The golden gives that
# section one fixed text; test_mk_default_with_real_skills checks the real
# catalogue live, in the same tree, against every no-make-up variant.
_FIXED_SKILLS = "Skills fixture: one fixed catalogue, so the golden holds in any folder."


def _golden_payload(tmp_path, provider, model, mode, **extra):
    # persona-c2a: the AVAILABLE ROLES section reads the persona home's role files, so the
    # golden pins an empty home of its own -- a role another test left in the run's shared
    # home (tests/conftest.py HYPERRELAY_PERSONA_HOME) can never move the digest.
    home = Path(tmp_path) / "golden-persona-home"
    with patch("server.engine_rebuild.assembler.gather_environment", return_value=None), \
            patch("server.engine_rebuild.dynamic_registry._build_skills",
                  lambda _ctx: _FIXED_SKILLS), \
            patch("server.engine_rebuild.persona.places.default_home", lambda: home):
        return assemble(_cfg(_relay(tmp_path), provider, model, mode, **extra))


def _checkout_roots() -> list[str]:
    """This checkout's folder in both slash forms, lower-cased."""
    from pathlib import Path
    root = str(Path(__file__).resolve().parents[1])
    return sorted({root.lower(), root.replace("\\", "/").lower()})


# ---------------------------------------------------------------------------
# missing make-up: today's prompt, byte for byte
# ---------------------------------------------------------------------------

# Captured from the code at 09464e237 (before part a) with _golden_payload, in
# a tree at another folder (C:/Users/user/hr-workers/aimakeup-a-gold): the
# digests hold in any checkout. A change that moves any of these on purpose (a
# static block's words, a new section) re-captures them: `py
# tests/test_makeup_a.py` prints the table.
# toolsfirst S1 re-capture: the date left the system prompt, so every
# digest moved. verification/toolsfirst_s1_golden_rebase.py proves the old
# goldens reproduce exactly with the old date words put back -- nothing
# else in the prompt moved.
# persona-c2a re-capture (fix1, 2026-12-04): the AVAILABLE ROLES section is read from
# the role files now -- its header gained "; to answer as one in this chat, role_write
# action use_role" and it lists the four built-in roles "(built in, read only)" beside
# roles.json's coder (the move not done). With the old section's words put back, the new
# code reproduces the old digests exactly in all 15 cells: nothing else moved.
_GOLDEN: dict[str, str] = {
    "code/anthropic": "9dfb45c3a4f0cb806749cd91460bd27be08fa455101726d85f7e8a21c26e9d3a",
    "code/google": "9dfb45c3a4f0cb806749cd91460bd27be08fa455101726d85f7e8a21c26e9d3a",
    "code/openai": "9dfb45c3a4f0cb806749cd91460bd27be08fa455101726d85f7e8a21c26e9d3a",
    "code/deepseek": "9dfb45c3a4f0cb806749cd91460bd27be08fa455101726d85f7e8a21c26e9d3a",
    "code/xai": "9dfb45c3a4f0cb806749cd91460bd27be08fa455101726d85f7e8a21c26e9d3a",
    "chat/anthropic": "922942c7fc6d0b4d46332721c944432840736b370db836704180eac9488bebb6",
    "chat/google": "922942c7fc6d0b4d46332721c944432840736b370db836704180eac9488bebb6",
    "chat/openai": "922942c7fc6d0b4d46332721c944432840736b370db836704180eac9488bebb6",
    "chat/deepseek": "922942c7fc6d0b4d46332721c944432840736b370db836704180eac9488bebb6",
    "chat/xai": "922942c7fc6d0b4d46332721c944432840736b370db836704180eac9488bebb6",
    "strict_chat/anthropic": "7eaed1aee463f23e15f6d420663a700c9b00d188baa016a7ad800ddac7af7a77",
    "strict_chat/google": "7eaed1aee463f23e15f6d420663a700c9b00d188baa016a7ad800ddac7af7a77",
    "strict_chat/openai": "7eaed1aee463f23e15f6d420663a700c9b00d188baa016a7ad800ddac7af7a77",
    "strict_chat/deepseek": "7eaed1aee463f23e15f6d420663a700c9b00d188baa016a7ad800ddac7af7a77",
    "strict_chat/xai": "7eaed1aee463f23e15f6d420663a700c9b00d188baa016a7ad800ddac7af7a77",
}


def _variants():
    """Every way a request can carry 'no make-up'. The first is today's call."""
    from server.engine_rebuild.makeup import DEFAULT_MAKEUP, parse_makeup
    return {
        "absent": {},
        "none": {"makeup": None},
        "default": {"makeup": DEFAULT_MAKEUP},
        "parsed_none": {"makeup": parse_makeup(None)},
        "parsed_empty": {"makeup": parse_makeup({})},
        "parsed_garbage": {"makeup": parse_makeup("not a make-up")},
    }


@pytest.mark.parametrize("variant", ["absent", "none", "default", "parsed_none",
                                     "parsed_empty", "parsed_garbage"])
@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("provider,model", _PROVIDERS)
def test_mk_default_is_byte_identical(tmp_path, provider, model, mode, variant):
    key = f"{mode}/{provider}"
    extra = _variants()[variant]
    assert _digest(_golden_payload(tmp_path, provider, model, mode, **extra)) == _GOLDEN[key]


@pytest.mark.parametrize("mode", _MODES)
def test_mk_golden_has_no_checkout_path(tmp_path, mode):
    """Review F1's enforcer: nothing the golden hashes names this checkout's
    folder, and the fixed skills text really took the catalogue's place."""
    p = _golden_payload(tmp_path, "anthropic", "claude-opus-5", mode)
    joined = "\n".join(p.segments).lower()
    assert not [r for r in _checkout_roots() if r in joined]
    assert _section(p, "skills") == _FIXED_SKILLS


@pytest.mark.parametrize("mode", _MODES)
def test_mk_default_with_real_skills(tmp_path, monkeypatch, mode):
    """The real skills catalogue (which names this checkout's folder), checked
    live in this tree: every no-make-up variant gives the no-make-up payload."""
    from server.engine_rebuild import skill_catalog
    monkeypatch.setattr(skill_catalog, "_snapshot_cache", None)  # build it here
    relay = _relay(tmp_path)

    def build(**extra):
        with patch("server.engine_rebuild.assembler.gather_environment", return_value=None):
            return assemble(_cfg(relay, "anthropic", "claude-opus-5", mode, **extra))

    base = build()
    assert _section(base, "skills")  # the real catalogue is in the payload
    for variant, extra in _variants().items():
        assert _digest(build(**extra)) == _digest(base), variant


# ---------------------------------------------------------------------------
# helpers for the make-up tests
# ---------------------------------------------------------------------------

def _mk(**raw):
    from server.engine_rebuild.makeup import parse_makeup
    return parse_makeup(raw)


def _payload(relay_dir, makeup, *, agent_id="mk-01", provider="anthropic",
             model="claude-opus-5", mode="code", env=False):
    cfg = PromptCompilationConfig(
        agent_name="mk", agent_id=agent_id, provider=provider, model=model,
        project_root=_NO_PROJECT, relay_dir=relay_dir,
        enabled_tools=("file_read", "bash", "web_search"),
        session_context={"is_interactive": True, "skills_available": True,
                         "user_home_override": _NO_HOME, "managed_etc_override": _NO_HOME},
        role_id="coder", agent_display_name="Mk", interaction_mode=mode,
        request_clock=_CLOCK, makeup=makeup,
    )
    if env:
        return assemble(cfg)
    with patch("server.engine_rebuild.assembler.gather_environment", return_value=None):
        return assemble(cfg)


def _ctx(relay_dir, makeup, agent_id="mk-01"):
    """A bare build context for calling one section builder directly."""
    from types import SimpleNamespace
    return SimpleNamespace(relay_dir=relay_dir, agent_id=agent_id, makeup=makeup)


def _section(payload, name):
    for fp, seg in zip(payload.diagnostics.section_fingerprints, payload.segments):
        if fp.section_name == name:
            return seg
    return None


_MAKEUP_SECTIONS = ("custom_instructions", "makeup_frame", "makeup_personality",
                    "makeup_soul", "makeup_dreams")


# ---------------------------------------------------------------------------
# parameters.makeup -- the parser
# ---------------------------------------------------------------------------

def test_mk_parse_reads_a_whole_valid_makeup():
    from server.engine_rebuild.makeup import parse_makeup
    m = parse_makeup({
        "prompt": {"mode": "add", "text": "Be brief.", "source_name": "mine.md"},
        "soul": {"on": True}, "dreams": {"on": True},
        "personality": {"on": True, "id": "straight-talker"}, "role": {"on": False},
    })
    assert (m.prompt.mode, m.prompt.text, m.prompt.source_name) == ("add", "Be brief.", "mine.md")
    assert m.soul.on and m.dreams.on and m.personality.on
    assert m.personality.id == "straight-talker"
    assert m.role.on is False


@pytest.mark.parametrize("raw", [None, [], "makeup", 7, 3.5, True, object(), {"prompt": None},
                                 {"prompt": "add"}, {"soul": "on"}, {"role": []}])
def test_mk_parse_bad_fields(raw):
    """Not a dict, or a field of the wrong shape: that field reads as its default."""
    from server.engine_rebuild.makeup import DEFAULT_MAKEUP, parse_makeup
    assert parse_makeup(raw) == DEFAULT_MAKEUP


def test_mk_parse_bad_fields_keeps_the_good_ones():
    from server.engine_rebuild.makeup import parse_makeup
    m = parse_makeup({
        "prompt": {"mode": "add", "text": 42, "source_name": ["x"]},
        "soul": {"on": True},
        "dreams": {"on": "yes"},            # a string is not a switch
        "personality": {"on": 1, "id": 9},  # 1 is not True; 9 is not an id
        "role": {"on": "no"},
    })
    assert (m.prompt.mode, m.prompt.text, m.prompt.source_name) == ("add", "", "")
    assert m.soul.on is True
    assert m.dreams.on is False
    assert (m.personality.on, m.personality.id) == (False, "")
    assert m.role.on is True


def test_mk_text_limits(caplog):
    from server.engine_rebuild.makeup import MAX_PROMPT_CHARS, parse_makeup
    assert MAX_PROMPT_CHARS == 50_000
    whole = parse_makeup({"prompt": {"mode": "add", "text": "a" * 50_000}})
    assert len(whole.prompt.text) == 50_000
    assert not [r for r in caplog.records if "50,000" in r.getMessage()]
    cut = parse_makeup({"prompt": {"mode": "add", "text": "b" * 50_001}})
    assert cut.prompt.text == "b" * 50_000
    assert len([r for r in caplog.records if "50,000" in r.getMessage()]) == 1


def test_mk_add_with_empty_text_adds_no_section(tmp_path):
    empty = _payload(_relay(tmp_path), _mk(prompt={"mode": "add", "text": "   "}))
    assert _section(empty, "custom_instructions") is None
    assert _section(empty, "makeup_frame") is None


def test_mk_add_with_text_adds_its_section(tmp_path):
    p = _payload(_relay(tmp_path), _mk(prompt={"mode": "add", "text": "Always answer in haiku."}))
    seg = _section(p, "custom_instructions")
    assert seg is not None and "Always answer in haiku." in seg
    assert _section(p, "static_system_rules") is not None  # add keeps ours


def test_mk_unknown_values(tmp_path, caplog):
    from server.engine_rebuild.makeup import PersonalityStore, parse_makeup
    assert parse_makeup({"prompt": {"mode": "shout", "text": "x"}}).prompt.mode == "ours"
    assert parse_makeup({"prompt": {"mode": "add", "text": "x"}}).prompt.mode == "add"
    relay = _relay(tmp_path)
    unknown = _payload(relay, _mk(personality={"on": True, "id": "nobody-here"}))
    assert _section(unknown, "makeup_personality") is None
    assert any("nobody-here" in r.getMessage() for r in caplog.records)
    known = _payload(relay, _mk(personality={"on": True, "id": "straight-talker"}))
    assert _section(known, "makeup_personality") is not None
    store = PersonalityStore(relay)
    store.delete("straight-talker")
    deleted = _payload(relay, _mk(personality={"on": True, "id": "straight-talker"}))
    assert _section(deleted, "makeup_personality") is None


def test_mk_disabled_personality_reads_off(tmp_path):
    from server.engine_rebuild.makeup import PersonalityStore
    relay = _relay(tmp_path)
    PersonalityStore(relay).update("playful-gamer", {"enabled": False})
    p = _payload(relay, _mk(personality={"on": True, "id": "playful-gamer"}))
    assert _section(p, "makeup_personality") is None


def test_mk_legacy_override_is_add():
    from server.engine_rebuild.makeup import parse_makeup
    m = parse_makeup(None, legacy_override="Speak like a pirate.")
    assert (m.prompt.mode, m.prompt.text) == ("add", "Speak like a pirate.")
    # a make-up that is there wins over the old field
    m2 = parse_makeup({"prompt": {"mode": "ours"}}, legacy_override="Speak like a pirate.")
    assert m2.prompt.mode == "ours"
    # an empty or non-text old field changes nothing
    assert parse_makeup(None, legacy_override="   ").prompt.mode == "ours"
    assert parse_makeup(None, legacy_override=12).prompt.mode == "ours"


def test_mk_knob_round_trip():
    from server.agent_parameter_knobs import merge_universal_knobs
    from server.engine_rebuild.makeup import makeup_to_dict, parse_makeup
    raw = {"prompt": {"mode": "replace", "text": "Mine.", "source_name": "a.md"},
           "soul": {"on": True}, "dreams": {"on": "bad"},
           "personality": {"on": True, "id": "patient-teacher"}, "role": {"on": False},
           "extra": "dropped"}
    first = merge_universal_knobs({"makeup": raw}, {})
    assert first["makeup"] == makeup_to_dict(parse_makeup(raw))
    assert parse_makeup(first["makeup"]) == parse_makeup(raw)
    assert "extra" not in first["makeup"]
    second = merge_universal_knobs({"makeup": {"soul": {"on": False}}}, {})
    assert second["makeup"]["soul"] == {"on": False}
    assert second["makeup"]["prompt"]["mode"] == "ours"
    # garbage saves as the default, never as a crash
    assert merge_universal_knobs({"makeup": "junk"}, {})["makeup"] == makeup_to_dict(parse_makeup(None))
    # no key, no make-up written
    assert "makeup" not in merge_universal_knobs({"top_p": 0.5}, {})


# ---------------------------------------------------------------------------
# soul.md / dreams.md
# ---------------------------------------------------------------------------

def test_mk_doc_missing(tmp_path):
    from server.engine_rebuild.makeup import read_doc
    relay = _relay(tmp_path)
    assert read_doc(relay, "mk-01", "soul") == ""
    p = _payload(relay, _mk(soul={"on": True}, dreams={"on": True}))
    assert _section(p, "makeup_soul") is None and _section(p, "makeup_dreams") is None


def test_mk_doc_written_shows_in_the_prompt(tmp_path):
    from server.engine_rebuild.makeup import read_doc, write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "I love tidy code.")
    write_doc(relay, "mk-01", "dreams", "Ship a great IDE.")
    assert read_doc(relay, "mk-01", "soul") == "I love tidy code."
    p = _payload(relay, _mk(soul={"on": True}, dreams={"on": True}))
    assert "I love tidy code." in _section(p, "makeup_soul")
    assert "Ship a great IDE." in _section(p, "makeup_dreams")
    off = _payload(relay, _mk(soul={"on": False}, dreams={"on": False}))
    assert _section(off, "makeup_soul") is None and _section(off, "makeup_dreams") is None


def test_mk_doc_bad_bytes(tmp_path):
    from server.engine_rebuild.makeup import read_doc
    relay = _relay(tmp_path)
    folder = tmp_path / "relay" / "makeup" / "mk-01"
    folder.mkdir(parents=True)
    (folder / "soul.md").write_bytes(b"kind \xff\xfe and calm")
    text = read_doc(relay, "mk-01", "soul")
    assert text.startswith("kind ") and text.endswith(" and calm") and "�" in text
    p = _payload(relay, _mk(soul={"on": True}))
    assert "and calm" in _section(p, "makeup_soul")


def test_mk_doc_limits(tmp_path, caplog):
    from server.engine_rebuild.makeup import MAX_DOC_CHARS, MakeupRefused, read_doc, write_doc
    assert MAX_DOC_CHARS == 20_000
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "")
    assert _section(_payload(relay, _mk(soul={"on": True})), "makeup_soul") is None
    write_doc(relay, "mk-01", "soul", "s" * 20_000)
    assert len(read_doc(relay, "mk-01", "soul")) == 20_000
    with pytest.raises(MakeupRefused) as refused:
        write_doc(relay, "mk-01", "soul", "s" * 20_001)
    assert "20,000" in str(refused.value)
    assert len(read_doc(relay, "mk-01", "soul")) == 20_000  # the old text stays
    # a file grown past the limit outside the IDE is cut at read, with a log line
    (tmp_path / "relay" / "makeup" / "mk-01" / "dreams.md").write_text("d" * 20_500, encoding="utf-8")
    assert read_doc(relay, "mk-01", "dreams") == "d" * 20_000
    assert any("20,000" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("bad", ["", None, 5, b"mk-01", ["mk-01"]])
def test_mk_doc_bad_agent_id(tmp_path, bad):
    from server.engine_rebuild.makeup import MakeupRefused, read_doc, write_doc
    relay = _relay(tmp_path)
    before = sorted(p.name for p in tmp_path.rglob("*"))
    assert read_doc(relay, bad, "soul") == ""
    with pytest.raises(MakeupRefused):
        write_doc(relay, bad, "soul", "x")
    assert sorted(p.name for p in tmp_path.rglob("*")) == before  # no path was built
    p = _payload(relay, _mk(soul={"on": True}), agent_id=bad if isinstance(bad, str) else "")
    assert _section(p, "makeup_soul") is None


def test_mk_doc_good_agent_id_at_the_limit(tmp_path):
    from server.engine_rebuild.makeup import read_doc, write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "a" * 64, "dreams", "far")
    assert read_doc(relay, "a" * 64, "dreams") == "far"
    assert (tmp_path / "relay" / "makeup" / ("a" * 64) / "dreams.md").is_file()


_COPY_OF_A_COPY = "anthropic-claude-opus-5-5-mi3k2x9a-copy-mi3k4b7q-copy-mi3k5z1c-copy-mi3k8d2e"


@pytest.mark.parametrize("agent_id", [_COPY_OF_A_COPY, "a" * 65, "Mk-01", "a/b", "a\\b", "..",
                                      "../mk-01", "mk-01\n", "con.txt ", "\ud800lone"])
def test_mk_doc_long_id_hashed(tmp_path, agent_id):
    """Review F3, as SUPERVISOR ruled: an id outside the role pattern keeps its
    documents in `id-<16 hex of sha256>`, never a path built from its text."""
    import hashlib as _h
    from server.engine_rebuild.makeup import read_doc, write_doc
    if agent_id == _COPY_OF_A_COPY:
        assert len(agent_id) == 76
    relay = _relay(tmp_path)
    write_doc(relay, agent_id, "soul", "Mine.")
    assert read_doc(relay, agent_id, "soul") == "Mine."
    folder = "id-" + _h.sha256(agent_id.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    made = sorted(p.name for p in (tmp_path / "relay" / "makeup").iterdir())
    assert made == [folder]  # one hashed folder, nothing named from the text
    assert [p.name for p in (tmp_path / "relay" / "makeup" / folder).iterdir()] == ["soul.md"]
    assert read_doc(relay, agent_id + "x", "soul") == ""  # another id, another folder
    p = _payload(relay, _mk(soul={"on": True}), agent_id=agent_id)
    assert "Mine." in _section(p, "makeup_soul")


def test_mk_doc_unknown_kind(tmp_path):
    from server.engine_rebuild.makeup import MakeupRefused, read_doc, write_doc
    relay = _relay(tmp_path)
    assert read_doc(relay, "mk-01", "diary") == ""
    with pytest.raises(MakeupRefused):
        write_doc(relay, "mk-01", "diary", "x")
    with pytest.raises(MakeupRefused):
        write_doc(relay, "mk-01", "soul", b"bytes")


def test_mk_doc_atomic(tmp_path, monkeypatch):
    """A reader during the write sees the old file whole; a failed replace keeps it."""
    import os
    from server.engine_rebuild.makeup import MakeupRefused, read_doc, write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "old soul")
    real_replace = os.replace
    seen = []

    def reading_replace(src, dst):
        seen.append(read_doc(relay, "mk-01", "soul"))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", reading_replace)
    write_doc(relay, "mk-01", "soul", "new soul")
    assert seen == ["old soul"]
    assert read_doc(relay, "mk-01", "soul") == "new soul"

    def broken_replace(src, dst):
        raise PermissionError("locked by another program")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(MakeupRefused) as refused:
        write_doc(relay, "mk-01", "soul", "never lands")
    assert "Nothing was changed" in str(refused.value)
    monkeypatch.setattr(os, "replace", real_replace)
    assert read_doc(relay, "mk-01", "soul") == "new soul"
    folder = tmp_path / "relay" / "makeup" / "mk-01"
    assert sorted(p.name for p in folder.iterdir()) == ["soul.md"]  # no temp left


def _flaky_replace(monkeypatch, fails: int, error=PermissionError):
    """os.replace failing *fails* times with *error*, then the real one; the
    pauses between tries are recorded instead of slept."""
    import os
    from server.engine_rebuild.makeup import store
    real, calls, pauses = _REAL_REPLACE, [], []

    def replace(src, dst):
        calls.append(dst)
        if len(calls) <= fails:
            raise error("held open by another program")
        real(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(store, "_sleep", pauses.append)
    return calls, pauses


def test_mk_replace_retries(tmp_path, monkeypatch):
    """Review cq 3: Windows refuses os.replace while a reader holds the file;
    the write retries 5 times 50 ms apart, then refuses plainly, old file kept."""
    from server.engine_rebuild.makeup import MakeupRefused, PersonalityStore, read_doc, write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "old")
    calls, pauses = _flaky_replace(monkeypatch, fails=2)
    write_doc(relay, "mk-01", "soul", "new")
    assert read_doc(relay, "mk-01", "soul") == "new"
    assert len(calls) == 3 and pauses == [0.05, 0.05]
    calls, pauses = _flaky_replace(monkeypatch, fails=99)
    with pytest.raises(MakeupRefused) as refused:
        write_doc(relay, "mk-01", "soul", "never")
    assert "Nothing was changed" in str(refused.value)
    assert len(calls) == 5 and pauses == [0.05] * 4
    assert read_doc(relay, "mk-01", "soul") == "new"
    folder = tmp_path / "relay" / "makeup" / "mk-01"
    assert sorted(p.name for p in folder.iterdir()) == ["soul.md"]  # no temp left
    calls, pauses = _flaky_replace(monkeypatch, fails=1)  # the library shares the writer
    PersonalityStore(relay).add({"id": "calm", "name": "Calm", "text": "calm"})
    assert len(calls) == 2 and PersonalityStore(relay).get("calm") is not None


def test_mk_replace_does_not_retry_other_errors(tmp_path, monkeypatch):
    """Only a file held open is retried; a full disk is refused at once."""
    from server.engine_rebuild.makeup import MakeupRefused, write_doc
    relay = _relay(tmp_path)
    calls, pauses = _flaky_replace(monkeypatch, fails=99, error=OSError)
    with pytest.raises(MakeupRefused):
        write_doc(relay, "mk-01", "soul", "x")
    assert len(calls) == 1 and pauses == []


def test_mk_doc_write_holds_the_file_lock(tmp_path, monkeypatch):
    """Review cq 3: two saves of one document queue on the file's lock, so one
    never sweeps the other's temp file."""
    from server.engine_rebuild.makeup import store
    relay = _relay(tmp_path)
    real, held = store.atomic_write_text, []

    def watching(path, text):
        held.append(store._lock_for(path).locked())
        real(path, text)

    monkeypatch.setattr(store, "atomic_write_text", watching)
    store.write_doc(relay, "mk-01", "dreams", "far")
    assert held == [True]


def test_mk_personalities_read_error_refuses(tmp_path, monkeypatch):
    """Review cq 2, the reviewer's probe shape: one OSError while reading the
    library (a lock) during a save refuses the save and leaves the file; it is
    never treated as corruption, so the person's own entries are never moved."""
    from pathlib import Path
    from server.engine_rebuild.makeup import MakeupRefused, PersonalityStore
    from server.engine_rebuild.makeup import sections
    relay = _relay(tmp_path)
    PersonalityStore(relay).add({"id": "coach", "name": "Coach", "text": "Push me."})
    path = tmp_path / "relay" / "personalities.json"
    before = path.read_bytes()
    real_read, failures = Path.read_bytes, [1]

    def locked_once(self):
        if self.name == "personalities.json" and failures:
            failures.pop()
            raise PermissionError("being synced")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", locked_once)
    with pytest.raises(MakeupRefused) as refused:
        PersonalityStore(relay).add({"id": "new-one", "name": "New", "text": "new"})
    assert str(refused.value) == ("The personality library could not be read just now. "
                                  "Nothing was changed; try again.")
    assert path.read_bytes() == before
    assert not [p for p in path.parent.iterdir() if ".corrupt-" in p.name]
    failures.append(1)  # a read at prompt time: the layer is off, never a seed in its place
    store = PersonalityStore(relay)
    assert store.get("patient-teacher") is None
    failures.append(1)
    assert sections.build_makeup_personality(
        _ctx(relay, _mk(personality={"on": True, "id": "coach"}))) == ""
    PersonalityStore(relay).add({"id": "new-one", "name": "New", "text": "new"})  # then it works
    ids = [p["id"] for p in PersonalityStore(relay).list()]
    assert ids == _SEED_IDS + ["coach", "new-one"]


def test_mk_personalities_store_with_a_bad_relay_dir(tmp_path):
    """Review cq 4: a relay folder that is not text or a path reads as no store."""
    from pathlib import Path
    from server.engine_rebuild.makeup import MakeupRefused, PersonalityStore
    from server.engine_rebuild.makeup import sections
    for bad in (5, b"relay", ["relay"], None, "", object()):
        store = PersonalityStore(bad)
        assert [p["id"] for p in store.list()] == _SEED_IDS and store.corrupt is False
        with pytest.raises(MakeupRefused):
            store.add({"id": "calm", "name": "Calm", "text": "calm"})
        ctx = _ctx(bad, _mk(personality={"on": True, "id": "patient-teacher"}))
        assert "step by step" in sections.build_makeup_personality(ctx)
        assert sections.build_makeup_frame(ctx)
    relay = Path(_relay(tmp_path))  # a PathLike is a real folder
    PersonalityStore(relay).add({"id": "calm", "name": "Calm", "text": "calm"})
    assert (relay / "personalities.json").is_file()


def test_mk_doc_stray_temp(tmp_path, monkeypatch):
    """A crash between the temp write and the replace leaves the old file and a
    stray temp; the next write sweeps it. The personality file shares the writer."""
    import os
    from server.engine_rebuild.makeup import PersonalityStore, read_doc, write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "old")

    def crash(src, dst):
        raise KeyboardInterrupt  # the process dies here: no cleanup runs

    real_replace = os.replace
    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(KeyboardInterrupt):
        write_doc(relay, "mk-01", "soul", "new")
    with pytest.raises(KeyboardInterrupt):
        PersonalityStore(relay).add({"id": "calm", "name": "Calm", "text": "calm"})
    monkeypatch.setattr(os, "replace", real_replace)
    folder = tmp_path / "relay" / "makeup" / "mk-01"
    assert read_doc(relay, "mk-01", "soul") == "old"
    assert len([p for p in folder.iterdir() if p.name != "soul.md"]) == 1
    assert not (tmp_path / "relay" / "personalities.json").exists()
    write_doc(relay, "mk-01", "soul", "new")
    assert sorted(p.name for p in folder.iterdir()) == ["soul.md"]
    PersonalityStore(relay).add({"id": "calm", "name": "Calm", "text": "calm"})
    leftovers = [p.name for p in (tmp_path / "relay").iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []


# ---------------------------------------------------------------------------
# personalities.json
# ---------------------------------------------------------------------------

_SEED_IDS = ["patient-teacher", "straight-talker", "playful-gamer"]


def test_mk_personalities_seeded(tmp_path):
    from server.engine_rebuild.makeup import PersonalityStore
    relay = _relay(tmp_path)
    store = PersonalityStore(relay)
    listed = store.list()
    assert [p["id"] for p in listed] == _SEED_IDS
    assert [p["name"] for p in listed] == ["Patient teacher", "Straight talker", "Playful gamer"]
    assert all(p["text"].strip() and p["enabled"] is True for p in listed)
    assert not (tmp_path / "relay" / "personalities.json").exists()  # a read writes nothing
    store.add({"id": "calm", "name": "Calm", "text": "Stay calm."})
    saved = json.loads((tmp_path / "relay" / "personalities.json").read_text(encoding="utf-8"))
    assert [p["id"] for p in saved["personalities"]] == _SEED_IDS + ["calm"]


@pytest.mark.parametrize("bad_bytes", [b"{not json", b"42", b'{"personalities": "x"}', b"\xff\xfe"])
def test_mk_personalities_corrupt(tmp_path, bad_bytes):
    from server.engine_rebuild.makeup import PersonalityStore
    relay = _relay(tmp_path)
    path = tmp_path / "relay" / "personalities.json"
    path.write_bytes(bad_bytes)
    store = PersonalityStore(relay)
    assert [p["id"] for p in store.list()] == _SEED_IDS
    assert store.corrupt is True
    assert path.read_bytes() == bad_bytes  # a read moves nothing
    store.add({"id": "calm", "name": "Calm", "text": "Stay calm."})
    aside = [p for p in (tmp_path / "relay").iterdir() if p.name.startswith("personalities.json.corrupt-")]
    assert len(aside) == 1
    stamp = aside[0].name.split("corrupt-", 1)[1]
    assert len(stamp) == 16 and stamp[8] == "T" and stamp.endswith("Z")
    assert aside[0].read_bytes() == bad_bytes
    assert [p["id"] for p in store.list()] == _SEED_IDS + ["calm"]
    assert store.corrupt is False


def test_mk_personalities_good_file_is_not_corrupt(tmp_path):
    from server.engine_rebuild.makeup import PersonalityStore
    relay = _relay(tmp_path)
    (tmp_path / "relay" / "personalities.json").write_text(json.dumps({"personalities": [
        {"id": "calm", "name": "Calm", "description": "", "text": "Stay calm.",
         "enabled": True, "locked": False}]}), encoding="utf-8")
    store = PersonalityStore(relay)
    assert [p["id"] for p in store.list()] == ["calm"] and store.corrupt is False


def test_mk_personalities_limits(tmp_path):
    from server.engine_rebuild.makeup import MakeupRefused, PersonalityStore
    relay = _relay(tmp_path)
    path = tmp_path / "relay" / "personalities.json"
    path.write_text(json.dumps({"personalities": []}), encoding="utf-8")
    store = PersonalityStore(relay)
    assert store.list() == [] and store.corrupt is False
    p = _payload(relay, _mk(personality={"on": True, "id": "patient-teacher"}))
    assert _section(p, "makeup_personality") is None  # an empty library: the layer reads off
    many = [{"id": f"p{i}", "name": f"P {i}", "description": "", "text": "t" * 25_000,
             "enabled": True, "locked": False} for i in range(500)]
    path.write_text(json.dumps({"personalities": many}), encoding="utf-8")
    listed = store.list()
    assert len(listed) == 500 and all(len(e["text"]) == 20_000 for e in listed)
    with pytest.raises(MakeupRefused) as refused:
        store.add({"id": "huge", "name": "Huge", "text": "h" * 20_001})
    assert "20,000" in str(refused.value)
    store.add({"id": "fits", "name": "Fits", "text": "h" * 20_000})
    assert store.get("fits")["text"] == "h" * 20_000


def test_mk_personality_ids(tmp_path):
    from server.engine_rebuild.makeup import MakeupRefused, PersonalityStore
    store = PersonalityStore(_relay(tmp_path))
    for bad in ["..", "a/b", "A", "a" * 65, "", None, "x\n"]:
        with pytest.raises(MakeupRefused):
            store.add({"id": bad, "name": "X", "text": "x"})
    with pytest.raises(MakeupRefused) as dup:
        store.add({"id": "straight-talker", "name": "Again", "text": "x"})
    assert "already" in str(dup.value)
    store.add({"id": "kept", "name": "Kept", "text": "x", "locked": True})
    with pytest.raises(MakeupRefused) as locked:
        store.delete("kept")
    assert "locked" in str(locked.value)
    assert store.get("kept") is not None
    store.delete("straight-talker")  # an unlocked one goes
    assert store.get("straight-talker") is None
    with pytest.raises(MakeupRefused):
        store.delete("straight-talker")
    with pytest.raises(MakeupRefused):
        store.update("nobody", {"name": "X"})
    # aimakeup b1 need 9: a locked entry refuses edits; unlocking in the same save edits it.
    with pytest.raises(MakeupRefused):
        store.update("kept", {"name": "Kept still", "text": "y"})
    updated = store.update("kept", {"locked": False, "name": "Kept still", "text": "y",
                                    "id": "renamed"})
    assert updated["id"] == "kept" and updated["name"] == "Kept still" and updated["text"] == "y"
    with pytest.raises(MakeupRefused):
        store.update("kept", {"text": "z" * 20_001})
    with pytest.raises(MakeupRefused):
        store.add({"id": "noname", "name": "   ", "text": "x"})


def test_mk_personalities_two_writers(tmp_path):
    import threading
    from server.engine_rebuild.makeup import PersonalityStore
    relay = _relay(tmp_path)
    first, second = PersonalityStore(relay), PersonalityStore(relay)
    assert len(second.list()) == 3          # the second writer read before the first wrote
    first.add({"id": "one", "name": "One", "text": "1"})
    second.add({"id": "two", "name": "Two", "text": "2"})
    ids = [p["id"] for p in PersonalityStore(relay).list()]
    assert "one" in ids and "two" in ids
    threads = [threading.Thread(target=PersonalityStore(relay).add,
                                args=({"id": f"t{i}", "name": f"T{i}", "text": "t"},))
               for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    ids = [p["id"] for p in PersonalityStore(relay).list()]
    assert all(f"t{i}" in ids for i in range(8))


# ---------------------------------------------------------------------------
# replace mode
# ---------------------------------------------------------------------------

def test_mk_replace_empty_is_ours(tmp_path):
    from server.engine_rebuild.makeup import parse_makeup
    for text in ["", "   \n\t"]:
        assert parse_makeup({"prompt": {"mode": "replace", "text": text}}).prompt.mode == "ours"
    empty = _golden_payload(tmp_path, "anthropic", "claude-opus-5", "code",
                            makeup=_mk(prompt={"mode": "replace", "text": " "}))
    assert _digest(empty) == _GOLDEN["code/anthropic"]


def test_mk_replace_keeps_only_the_keep_set(tmp_path):
    from server.engine_rebuild.makeup import REPLACE_KEEP, write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "Curious.")
    p = _payload(relay, _mk(prompt={"mode": "replace", "text": "You are my own assistant."},
                            soul={"on": True}), env=True)
    names = _names(p)
    assert names[0] == "identity_prefix"
    ours = _payload(relay, None, env=True)
    assert p.segments[0] and p.segments[0] == ours.segments[0]  # review F2: the prefix's words stay
    assert names[1] == "replaced_prompt"
    assert p.segments[1] == "You are my own assistant."
    assert names[-1] == "date_orientation"
    assert not [n for n in names if n.startswith("static_") or n == "web_search_hygiene"]
    middle = set(names[2:-1])
    assert middle <= REPLACE_KEEP, middle - REPLACE_KEEP
    assert "environment_info" in middle and "makeup_soul" in middle


def test_mk_replace_keeps_role(tmp_path):
    """SUPERVISOR's ruling: the role is the person's layer, with its own switch,
    so a replaced prompt keeps it while the role is on and drops it when off."""
    from server.engine_rebuild.makeup import REPLACE_DROP, REPLACE_KEEP
    assert "agent_role" in REPLACE_KEEP and "agent_role" not in REPLACE_DROP
    relay = _relay(tmp_path)
    replace = {"mode": "replace", "text": "You are my own assistant."}
    on = _payload(relay, _mk(prompt=replace, role={"on": True}))
    assert "careful, tested code" in _section(on, "agent_role")
    assert _names(on)[-2:] == ["agent_role", "date_orientation"]  # still the strongest slot
    off = _payload(relay, _mk(prompt=replace, role={"on": False}))
    assert "agent_role" not in _names(off)
    assert "careful, tested code" not in "\n".join(off.segments)


def test_mk_replace_sets_cover_registry():
    """ADR-072: every registry section is classified for replace, once."""
    from server.engine_rebuild.dynamic_registry import get_default_registry
    from server.engine_rebuild.makeup import REPLACE_DROP, REPLACE_KEEP, unclassified_sections
    names = {d.name for d in get_default_registry()}
    assert not (REPLACE_KEEP & REPLACE_DROP)
    assert unclassified_sections(names) == set()
    assert (REPLACE_KEEP | REPLACE_DROP) == names  # no stale name either
    assert unclassified_sections(names | {"brand_new_section"}) == {"brand_new_section"}


# ---------------------------------------------------------------------------
# the precedence frame
# ---------------------------------------------------------------------------

def test_mk_frame_only_when_layers(tmp_path):
    from server.engine_rebuild.makeup import write_doc
    relay = _relay(tmp_path)
    assert _section(_payload(relay, _mk()), "makeup_frame") is None            # nothing on
    assert _section(_payload(relay, _mk(soul={"on": True})), "makeup_frame") is None  # on, but empty
    write_doc(relay, "mk-01", "soul", "Kind.")
    write_doc(relay, "mk-01", "dreams", "Far.")
    cases = [
        _mk(prompt={"mode": "add", "text": "Mine."}),
        _mk(soul={"on": True}),
        _mk(dreams={"on": True}),
        _mk(personality={"on": True, "id": "patient-teacher"}),
    ]
    for makeup in cases:
        assert _section(_payload(relay, makeup), "makeup_frame") is not None, makeup


def test_mk_frame_words_on_replace(tmp_path):
    from server.engine_rebuild.makeup import write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "Kind.")
    ours = _section(_payload(relay, _mk(soul={"on": True})), "makeup_frame")
    mine = _section(_payload(relay, _mk(prompt={"mode": "replace", "text": "Mine."},
                                        soul={"on": True})), "makeup_frame")
    assert ours != mine

    def order(text, first):
        marks = [text.index(first), text.index("role"), text.index("soul"),
                 text.index("personality")]
        return marks == sorted(marks)

    assert "safety" in ours and order(ours, "safety")
    assert "own system prompt" in mine and order(mine, "own system prompt")
    assert "safety and tool rules" not in mine
    for text in (ours, mine):
        assert "tone and style" in text


# ---------------------------------------------------------------------------
# cache placement, the tail, every provider
# ---------------------------------------------------------------------------

def test_mk_cache_prefix_stable(tmp_path):
    from server.engine_rebuild.makeup import write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "Kind.")
    a = _payload(relay, _mk(prompt={"mode": "add", "text": "Mine."}, soul={"on": True},
                            personality={"on": True, "id": "patient-teacher"}))
    b = _payload(relay, _mk(prompt={"mode": "add", "text": "Mine."}, soul={"on": True},
                            personality={"on": True, "id": "straight-talker"}))
    names = _names(a)
    assert names == _names(b)
    cut = names.index("makeup_personality")
    fa = a.diagnostics.section_fingerprints
    fb = b.diagnostics.section_fingerprints
    assert [f.content_hash for f in fa[:cut]] == [f.content_hash for f in fb[:cut]]
    assert fa[cut].content_hash != fb[cut].content_hash
    assert a.cache_breakpoints, "the fixture must clear the cache floor"
    last = max(a.cache_breakpoints)
    for name in ("custom_instructions", "makeup_frame", "makeup_personality", "makeup_soul"):
        assert names.index(name) <= last, f"{name} sits outside the cached prefix"


def test_mk_tail_order(tmp_path):
    from server.engine_rebuild import dynamic_registry
    from server.engine_rebuild.makeup import write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "Kind.")
    write_doc(relay, "mk-01", "dreams", "Far.")
    makeup = _mk(soul={"on": True}, dreams={"on": True},
                 personality={"on": True, "id": "patient-teacher"})
    tail = ["makeup_personality", "makeup_soul", "makeup_dreams", "agent_role"]
    names = _names(_payload(relay, makeup))
    assert [n for n in names if n in tail] == tail
    first = names.index("makeup_personality")
    assert names[first:first + 4] == tail
    # the tail keeps the tuple's order even when the registry lists them backwards
    reversed_registry = list(reversed(dynamic_registry.get_default_registry()))
    with patch("server.engine_rebuild.assembler.get_default_registry", return_value=reversed_registry):
        names = _names(_payload(relay, makeup))
    assert [n for n in names if n in tail] == tail


def test_mk_custom_and_frame_follow_user_rules():
    from server.engine_rebuild.dynamic_registry import get_default_registry
    names = [d.name for d in get_default_registry()]
    at = names.index("user_rules")
    assert names[at + 1:at + 3] == ["custom_instructions", "makeup_frame"]
    cacheable = {d.name: d.cacheable for d in get_default_registry()}
    assert all(cacheable[n] is True for n in _MAKEUP_SECTIONS)


@pytest.mark.parametrize("mode", _MODES)
@pytest.mark.parametrize("provider,model", _PROVIDERS)
def test_mk_every_provider(tmp_path, provider, model, mode):
    from server.engine_rebuild.makeup import write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "Kind.")
    write_doc(relay, "mk-01", "dreams", "Far.")
    makeup = _mk(prompt={"mode": "add", "text": "Mine."}, soul={"on": True},
                 dreams={"on": True}, personality={"on": True, "id": "patient-teacher"})
    p = _payload(relay, makeup, provider=provider, model=model, mode=mode)
    ref = _payload(relay, makeup)
    names = [n for n in _names(p) if n in _MAKEUP_SECTIONS]
    assert names == [n for n in _names(ref) if n in _MAKEUP_SECTIONS]
    assert set(names) == set(_MAKEUP_SECTIONS)
    for n in names:
        assert _section(p, n) == _section(ref, n)


def test_mk_all_off_is_clean(tmp_path):
    from server.engine_rebuild.makeup import write_doc
    relay = _relay(tmp_path)
    write_doc(relay, "mk-01", "soul", "Kind.")
    off = _payload(relay, _mk(soul={"on": False}, dreams={"on": False},
                              personality={"on": False, "id": "patient-teacher"},
                              role={"on": False}))
    default = _payload(relay, None)
    off_names, default_names = _names(off), _names(default)
    assert "agent_role" in default_names and "agent_role" not in off_names
    assert not [n for n in off_names if n in _MAKEUP_SECTIONS]
    assert off_names == [n for n in default_names if n != "agent_role"]


def test_mk_role_switch_keeps_the_picked_role(tmp_path):
    relay = _relay(tmp_path)
    on = _payload(relay, _mk(role={"on": True}))
    assert "careful, tested code" in _section(on, "agent_role")


# ---------------------------------------------------------------------------
# the parser threads the make-up into the config (the real entry)
# ---------------------------------------------------------------------------

def _parsed_config(agent_cfg, tmp_path, monkeypatch, data=None):
    from server.routes import stream_request_parser as srp
    monkeypatch.setattr(srp.state, "relay_dir", str(tmp_path))
    cfg, _schemas = srp._tools_and_prompt(
        data if data is not None else {"agent_id": "mk-01", "interaction_mode": "code"}, "hi",
        ("anthropic", "claude-opus-5"), agent_cfg, {"is_interactive": True}, str(tmp_path))
    return cfg


def test_mk_parser_docs_follow_the_resolved_profile(tmp_path, monkeypatch):
    """Review cq 5: the soul is read for the profile whose make-up is used --
    the resolved roster record's id (a request with no agent_id resolves the
    active profile), else the request's agent_id."""
    from server.engine_rebuild.makeup import write_doc
    write_doc(str(tmp_path), "active-one", "soul", "Active soul.")
    write_doc(str(tmp_path), "mk-01", "soul", "Request soul.")
    record = {"id": "active-one", "parameters": {"makeup": {"soul": {"on": True}}}}

    def soul(cfg):
        with patch("server.engine_rebuild.assembler.gather_environment", return_value=None):
            return _section(assemble(cfg), "makeup_soul") or ""

    no_id = _parsed_config(record, tmp_path, monkeypatch, data={"interaction_mode": "code"})
    assert "Active soul." in soul(no_id)
    assert no_id.agent_id == ""  # the request's own id is not rewritten
    no_record_id = _parsed_config({"parameters": record["parameters"]}, tmp_path, monkeypatch)
    assert "Request soul." in soul(no_record_id)
    for odd in (None, 5, ""):  # a record id that is not usable text: the request's id
        cfg = _parsed_config(dict(record, id=odd), tmp_path, monkeypatch)
        assert "Request soul." in soul(cfg)


def test_mk_parser_threads_the_makeup(tmp_path, monkeypatch):
    from server.engine_rebuild.makeup import DEFAULT_MAKEUP
    cfg = _parsed_config({"parameters": {"makeup": {"soul": {"on": True}}}}, tmp_path, monkeypatch)
    assert cfg.makeup.soul.on is True
    legacy = _parsed_config({"parameters": {"system_prompt_override": "Be brief."}}, tmp_path, monkeypatch)
    assert (legacy.makeup.prompt.mode, legacy.makeup.prompt.text) == ("add", "Be brief.")
    for agent_cfg in (None, {}, {"parameters": None}, {"parameters": "junk"}):
        assert _parsed_config(agent_cfg, tmp_path, monkeypatch).makeup == DEFAULT_MAKEUP


# ---------------------------------------------------------------------------
# routes
# ---------------------------------------------------------------------------

class _Handler:
    def __init__(self, path, body=None, raw=None):
        import io
        data = raw if raw is not None else (json.dumps(body).encode("utf-8") if body is not None else b"")
        self.path = path
        self.headers = {"Content-Length": str(len(data))}
        self.rfile = io.BytesIO(data)
        self.wfile = io.BytesIO()
        self.status = None
        self.close_connection = False

    def send_response(self, code):
        self.status = code

    def send_header(self, *_a):
        pass

    def end_headers(self):
        pass

    def reply(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


@pytest.fixture
def routes_env(tmp_path, monkeypatch):
    from server.routes.shared_state import state
    relay = _relay(tmp_path)
    monkeypatch.setattr(state, "relay_dir", relay)
    return tmp_path / "relay"


def _call(verb, path, body=None, raw=None):
    from server import routes
    h = _Handler(path, body, raw)
    handled = {"GET": routes.dispatch_get, "POST": routes.dispatch_post,
               "DELETE": routes.dispatch_delete}[verb](h)
    return handled, h


def _plain(h):
    reply = h.reply()
    assert "Traceback" not in reply.get("error", "")
    return reply


def test_mk_routes_doc_round_trip(routes_env):
    handled, h = _call("POST", "/api/makeup/mk-01/doc/soul", {"text": "Gentle."})
    assert handled and h.status == 200
    handled, h = _call("GET", "/api/makeup/mk-01/doc/soul")
    assert handled and h.status == 200
    assert _plain(h)["text"] == "Gentle." and h.reply()["limit"] == 20_000
    handled, h = _call("GET", "/api/makeup/mk-01/doc/dreams")
    assert h.status == 200 and h.reply()["text"] == ""


@pytest.mark.parametrize("path", ["/api/makeup//doc/soul", "/api/makeup/mk-01/doc/diary"])
def test_mk_routes_refuse_bad_paths(routes_env, path):
    for verb, body in (("GET", None), ("POST", {"text": "x"})):
        handled, h = _call(verb, path, body)
        assert handled and h.status == 400, (verb, path, h.status)
        error = _plain(h)["error"]
        assert error.endswith(".")
        assert "lowercase" not in error and "64" not in error  # the profile, never the pattern
    assert not (routes_env / "makeup").exists() or not any((routes_env / "makeup").rglob("*.md"))


@pytest.mark.parametrize("path,agent_id", [
    ("/api/makeup/../doc/soul", ".."), ("/api/makeup/%2e%2e/doc/soul", ".."),
    ("/api/makeup/a%2Fb/doc/soul", "a/b"), (f"/api/makeup/{_COPY_OF_A_COPY}/doc/soul", _COPY_OF_A_COPY),
    ("/api/makeup/Mk-01/doc/soul", "Mk-01")])
def test_mk_routes_any_profile_id_works(routes_env, path, agent_id):
    """Review F3: a real profile's id is never refused; ids outside the role
    pattern go to a hashed folder, so no path is built from the URL's text."""
    from server.engine_rebuild.makeup import read_doc
    handled, h = _call("POST", path, {"text": "Mine."})
    assert handled and h.status == 200, h.reply()
    handled, h = _call("GET", path)
    assert h.status == 200 and h.reply()["text"] == "Mine."
    assert read_doc(str(routes_env), agent_id, "soul") == "Mine."
    assert [p.name.startswith("id-") for p in (routes_env / "makeup").iterdir()] == [True]
    assert not (routes_env.parent / "doc").exists() and not (routes_env / "a").exists()


def test_mk_routes_refuse_over_the_limit(routes_env):
    handled, h = _call("POST", "/api/makeup/mk-01/doc/dreams", {"text": "d" * 20_001})
    assert h.status == 400 and "20,000" in _plain(h)["error"]
    handled, h = _call("POST", "/api/makeup/mk-01/doc/dreams", {"text": 5})
    assert h.status == 400
    handled, h = _call("POST", "/api/makeup/mk-01/doc/dreams", raw=b"{broken")
    assert h.status == 400


def test_mk_routes_refuse_ai(routes_env):
    handled, h = _call("POST", "/api/makeup/mk-01/doc/soul", {"text": "x", "actor": "ai"})
    assert handled and h.status == 403 and _plain(h)["error"].endswith(".")
    assert not (routes_env / "makeup").exists()
    handled, h = _call("POST", "/api/personalities", {"actor": "ai",
                                                      "personality": {"id": "x", "name": "X", "text": "x"}})
    assert h.status == 403
    handled, h = _call("POST", "/api/personalities/patient-teacher", {"actor": "ai", "personality": {"name": "Y"}})
    assert h.status == 403
    handled, h = _call("DELETE", "/api/personalities/patient-teacher?actor=ai")
    assert h.status == 403
    # review cq 8: the body's actor counts too, as routes/roles.py reads it
    handled, h = _call("DELETE", "/api/personalities/patient-teacher", {"actor": "ai"})
    assert handled and h.status == 403 and _plain(h)["error"].endswith(".")
    handled, h = _call("DELETE", "/api/personalities/patient-teacher", raw=b"{broken")
    assert h.status == 400
    assert not (routes_env / "personalities.json").exists()
    # the person's own call, the neighbour, goes through
    handled, h = _call("POST", "/api/makeup/mk-01/doc/soul", {"text": "x", "actor": "user"})
    assert h.status == 200


def test_mk_routes_personalities(routes_env):
    handled, h = _call("GET", "/api/personalities")
    assert handled and h.status == 200
    assert [p["id"] for p in h.reply()["personalities"]] == _SEED_IDS
    assert h.reply()["corrupt"] is False
    handled, h = _call("POST", "/api/personalities",
                       {"personality": {"id": "calm", "name": "Calm", "text": "Stay calm."}})
    assert h.status == 200 and h.reply()["personality"]["id"] == "calm"
    handled, h = _call("POST", "/api/personalities",
                       {"personality": {"id": "calm", "name": "Calm", "text": "Again."}})
    assert h.status == 400 and "already" in _plain(h)["error"]
    handled, h = _call("POST", "/api/personalities/calm", {"personality": {"text": "Very calm."}})
    assert h.status == 200 and h.reply()["personality"]["text"] == "Very calm."
    handled, h = _call("DELETE", "/api/personalities/calm")
    assert handled and h.status == 200
    handled, h = _call("DELETE", "/api/personalities/calm")
    assert h.status == 400 and _plain(h)["error"].endswith(".")
    handled, h = _call("POST", "/api/personalities", {"personality": "junk"})
    assert h.status == 400


def test_mk_routes_library_unreadable(routes_env, monkeypatch):
    """A lock on the library is a plain 503, never the seeds shown as if they
    were the person's library."""
    from pathlib import Path
    from server.engine_rebuild.makeup import LIBRARY_UNREADABLE_REFUSAL, PersonalityStore
    PersonalityStore(str(routes_env)).add({"id": "coach", "name": "Coach", "text": "Push me."})
    real_read = Path.read_bytes

    def locked(self):
        if self.name == "personalities.json":
            raise PermissionError("being synced")
        return real_read(self)

    monkeypatch.setattr(Path, "read_bytes", locked)
    handled, h = _call("GET", "/api/personalities")
    assert handled and h.status == 503 and _plain(h)["error"] == LIBRARY_UNREADABLE_REFUSAL
    handled, h = _call("POST", "/api/personalities", {"personality": {"id": "x", "name": "X"}})
    assert h.status == 400 and _plain(h)["error"] == LIBRARY_UNREADABLE_REFUSAL


def test_mk_routes_share_the_store_sentences():
    """Review cq 6: each refusal sentence lives once, in store.py."""
    from server.engine_rebuild.makeup import store
    from server.routes import makeup as route
    assert route.NO_PROFILE_REFUSAL is store.NO_PROFILE_REFUSAL
    assert route.LIBRARY_UNREADABLE_REFUSAL is store.LIBRARY_UNREADABLE_REFUSAL
    assert route.MAX_DOC_CHARS is store.MAX_DOC_CHARS
    source = open(route.__file__, encoding="utf-8").read()
    assert "lowercase letters" not in source and "20,000" not in source and "20_000" not in source


def test_mk_routes_leave_other_paths(routes_env):
    assert _call("GET", "/api/personalitiesx")[0] is False
    assert _call("GET", "/api/makeup/mk-01")[0] is False
    assert _call("DELETE", "/api/personalities")[0] is False


def test_mk_routes_a_broken_disk_is_a_plain_sentence(routes_env, monkeypatch):
    import os

    def broken_replace(src, dst):
        raise PermissionError("disk says no")

    monkeypatch.setattr(os, "replace", broken_replace)
    handled, h = _call("POST", "/api/makeup/mk-01/doc/soul", {"text": "x"})
    assert h.status == 400 and "Nothing was changed" in _plain(h)["error"]
    assert "disk says no" not in h.reply()["error"]


if __name__ == "__main__":  # re-capture the golden table
    import tempfile
    from pathlib import Path
    for _mode in _MODES:
        for _provider, _model in _PROVIDERS:
            with tempfile.TemporaryDirectory() as _d:
                _p = _golden_payload(Path(_d), _provider, _model, _mode)
                print(f'    "{_mode}/{_provider}": "{_digest(_p)}",')


# ---------------------------------------------------------------------------
# order pollution (12-04): the classic preset is bound at assembler import
# ---------------------------------------------------------------------------

_BIND_PROBE = (
    "import sys\n"
    "first = sys.argv[1]\n"
    "if first == 'presets':\n"
    "    import server.engine_rebuild.prompt_presets\n"
    "import server.engine_rebuild.assembler as a\n"
    "p = sys.modules.get('server.engine_rebuild.prompt_presets')\n"
    "assert p is not None, 'prompt_presets not loaded by the assembler import'\n"
    "assert p.PROMPT_PRESETS['classic'] is a._STATIC_PRODUCERS\n"
    "assert len(a._STATIC_PRODUCERS) > 0\n"
    "print('ok')\n"
)


@pytest.mark.parametrize("first", ["assembler", "presets"])
def test_mk_classic_preset_bound_at_import(first):
    """Loading the assembler loads the presets with it, in either import
    order, so a test that patches ``_STATIC_PRODUCERS`` for a moment can never
    be the presets' first import and leave classic empty for the run (the
    test_sb_3_49 gather_environment test did, reddening 92 tests here)."""
    import subprocess
    import sys
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    out = subprocess.run([sys.executable, "-c", _BIND_PROBE, first], cwd=str(root),
                         capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stderr[-800:]
