import tempfile
from pathlib import Path

import pytest

from server.engine_rebuild.confinement.effects import Effect, EffectSet
from server.engine_rebuild.confinement.grant_store import GrantStore
from server.engine_rebuild.confinement.reach import location_verdict, pointed_paths


@pytest.fixture()
def wd():
    return str(Path(tempfile.mkdtemp()).resolve())


def _es(tool, *effects, incomplete=False):
    return EffectSet(tool, tuple(effects), (), (), incomplete, ())


def _store():
    return GrantStore(project_file=Path(tempfile.mkdtemp()) / "g.json")


def test_write_inside_root_passes(wd):
    es = _es("file_write", Effect(str(Path(wd) / "a.py"), "WRITE", "param"))
    assert location_verdict(es, _store(), "s1", workspace_root=wd, pointed=frozenset()) == "pass"


def test_write_outside_root_cards(wd):
    es = _es("file_write", Effect(str(Path(tempfile.mkdtemp()) / "b.py"), "WRITE", "param"))
    assert location_verdict(es, _store(), "s1", workspace_root=wd, pointed=frozenset()) == "card"


def test_read_outside_root_passes_read_liberal(wd):
    es = _es("file_read", Effect(str(Path(tempfile.mkdtemp()) / "c.txt"), "READ", "param"))
    assert location_verdict(es, _store(), "s1", workspace_root=wd, pointed=frozenset()) == "pass"


def test_granted_location_passes(wd):
    other = str(Path(tempfile.mkdtemp()).resolve())
    store = _store(); store.grant(other, "s1", "session")
    es = _es("file_write", Effect(str(Path(other) / "d.py"), "WRITE", "param"))
    assert location_verdict(es, store, "s1", workspace_root=wd, pointed=frozenset()) == "pass"


def test_pointed_location_passes(wd):
    other = Path(tempfile.mkdtemp()).resolve()
    es = _es("file_write", Effect(str(other / "e.py"), "WRITE", "param"))
    assert location_verdict(es, _store(), "s1", workspace_root=wd,
                            pointed=frozenset({str(other)})) == "pass"


def test_incomplete_set_cards(wd):
    es = _es("bash", incomplete=True)
    assert location_verdict(es, _store(), "s1", workspace_root=wd, pointed=frozenset()) == "card"


def test_mixed_effects_worst_wins(wd):
    inside = Effect(str(Path(wd) / "ok.py"), "WRITE", "param")
    outside = Effect(str(Path(tempfile.mkdtemp()) / "no.py"), "DELETE", "param")
    es = _es("bash", inside, outside)
    assert location_verdict(es, _store(), "s1", workspace_root=wd, pointed=frozenset()) == "card"


# --- pointed_paths (spec 6.2 interim matcher; narrow by design) -------------

def test_pointed_extracts_quoted_and_at_mentions(wd):
    txt = 'please look at @C:/Users/alex/notes and also "D:/data/report.txt" thanks'
    got = pointed_paths(txt, wd)
    assert any(p.replace("\\", "/").lower().endswith("users/alex/notes") for p in got)
    assert any(p.replace("\\", "/").lower().endswith("data/report.txt") for p in got)


def test_pointed_extracts_bare_pathlike_tokens(wd):
    got = pointed_paths("edit src/main.py for me", wd)
    assert any(p.replace("\\", "/").endswith("src/main.py") for p in got)


def test_pointed_ignores_non_paths(wd):
    got = pointed_paths("the ratio is 3/4 and the date is 07/18", wd)
    assert got == frozenset()  # ambiguity -> NOT pointed (one card, never a hole)


def test_pointed_empty_text(wd):
    assert pointed_paths("", wd) == frozenset()
