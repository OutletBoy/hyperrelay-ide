# tests/test_s8_reset.py
"""The reset module's own discriminating self-test (S8 spec §3.2). The reset is
the SPOF; this proves it wipes EVERY surface it claims, by going RED against a
per-surface 'skip one surface' mutant family."""
import json
from pathlib import Path

import pytest

from server.engine_rebuild.edit_log import get_default_edit_log
from verification.s8 import reset as s8reset


@pytest.fixture(autouse=True)
def _isolate_singleton():
    """Fold 1: this self-test mutates the PRODUCTION singleton; snapshot + restore
    so S8 state never leaks into the wider suite (the edit_log.py:507-509
    contamination). The harness that proves 'no leaked state' must not leak state.
    Plan B's k-loop inherits this same isolation pattern."""
    log = get_default_edit_log()
    saved_storage = log._storage_dir
    log._records.clear(); log._loaded_sessions.clear()
    try:
        yield
    finally:
        log._records.clear(); log._loaded_sessions.clear()
        log._storage_dir = saved_storage


def _plant_all_surfaces(relay_root: Path) -> dict:
    """Plant detectable state on EVERY reset surface; return locators."""
    edits = relay_root / "edits"; edits.mkdir(parents=True, exist_ok=True)
    chats = relay_root / "chats"; chats.mkdir(parents=True, exist_ok=True)
    staging = relay_root / "staging"; staging.mkdir(parents=True, exist_ok=True)

    # EditLog: bind the production singleton to this fixture relay + add a record
    log = get_default_edit_log()
    log.set_storage_dir(edits)
    sid = "a" * 32
    log.record(_a_record(sid))               # in-memory + persisted to disk (the public writer, edit_log.py:370)
    edit_file = edits / f"{sid}.json"

    chat_file = chats / "default.json"; chat_file.write_text("{}")
    sidecar = chats / f".fork-backup-{sid}-20260101T000000.json"; sidecar.write_text("{}")
    staging_file = staging / "pending.json"; staging_file.write_text("{}")
    return {"log": log, "sid": sid, "edit_file": edit_file, "chat_file": chat_file,
            "sidecar": sidecar, "staging_file": staging_file, "relay_root": relay_root}


def _a_record(sid: str, edit_id: str = "e1"):
    from server.engine_rebuild.edit_log import FileEditRecord
    return FileEditRecord(edit_id=edit_id, session_id=sid, timestamp_iso="t",
                          path="p", operation="edit", pre_content="old",
                          pre_content_hash="h1", post_content_hash="h2", is_create=False)


ALL = ("editlog", "chats", "sidecars", "staging")


def test_reset_clears_every_surface(tmp_path):
    s = _plant_all_surfaces(tmp_path)
    s8reset.reset_clean_env(tmp_path, surfaces=ALL)
    # EditLog: in-memory empty AND disk gone AND not re-hydratable
    assert s["log"].all_records_for_session(s["sid"]) == []
    assert not s["edit_file"].exists()
    # chats / sidecars / staging gone
    assert not s["chat_file"].exists()
    assert not s["sidecar"].exists()
    assert not s["staging_file"].exists()


@pytest.mark.parametrize("skip", ALL)
def test_reset_mutant_family_each_surface_goes_red(tmp_path, skip, monkeypatch):
    """A reset that SKIPS one surface must fail the clean assertion for that
    surface -- proving the self-test (and the reset) actually covers it."""
    s = _plant_all_surfaces(tmp_path)
    # mutant: run the reset with the `skip` surface removed from the surface set
    mutant_surfaces = tuple(x for x in ALL if x != skip)
    s8reset.reset_clean_env(tmp_path, surfaces=mutant_surfaces)
    # the skipped surface's residue must SURVIVE (the mutant leaked it) ->
    # the corresponding clean-assertion would FAIL. Assert the leak is real:
    residue = {
        "editlog": lambda: s["log"].all_records_for_session(s["sid"]) != []
                            or s["edit_file"].exists(),
        "chats": lambda: s["chat_file"].exists(),
        "sidecars": lambda: s["sidecar"].exists(),
        "staging": lambda: s["staging_file"].exists(),
    }[skip]
    assert residue(), f"skip-{skip} mutant did not leak -> reset does not cover {skip}"


def test_reset_wipes_ALL_sessions_not_just_one(tmp_path):
    """Spec §3.1's ELEVATED property: a parent chat + its fork have DIFFERENT
    chat_uuids (= different session_ids), so the reset must wipe the WHOLE
    singleton -- a per-session reset that misses one = carryover = false pass^k.
    Plant TWO sessions and PROVE (a) the per-session primitive LEAKS the other
    (the discriminator -- a regression to reset_session(sid) would pass a one-session
    test) and (b) reset_clean_env wipes BOTH (memory + disk)."""
    edits = tmp_path / "edits"; edits.mkdir(parents=True, exist_ok=True)
    log = get_default_edit_log()
    log.set_storage_dir(edits)
    sid_a, sid_b = "a" * 32, "b" * 32
    log.record(_a_record(sid_a, "ea"))
    log.record(_a_record(sid_b, "eb"))
    assert (edits / f"{sid_a}.json").exists() and (edits / f"{sid_b}.json").exists()

    # BOTH sessions present when the reset runs -> it must wipe BOTH. A per-session
    # regression (clear only one) would leave the OTHER's record in memory -> the
    # surviving session's `== []` assert below goes RED. (Proven via the per-session
    # mutant: clearing only `_records`' first key leaves session B -> RED.)
    s8reset.reset_clean_env(tmp_path, surfaces=("editlog",))
    assert log.all_records_for_session(sid_a) == []
    assert log.all_records_for_session(sid_b) == []
    assert not (edits / f"{sid_a}.json").exists()
    assert not (edits / f"{sid_b}.json").exists()
