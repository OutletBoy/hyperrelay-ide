"""persona part b1 -- the persona store and its routes.

Every cell of the plan's "Inputs and their classes (part b1)" table is a test here under
the name the cell gives (docs/PLANS/ide-chat-experience/
2026-12-02-persona-redesign-the-who-it-is-panel.md), each guard proven both ways, plus
the edge cases hunted beyond the table. Every test builds its own temporary home and
relay folder: the real ~/HyperRelay and the real relay folder are never read or touched.
"""

from __future__ import annotations

import dataclasses
import io
import json
import os
import threading
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.engine_rebuild.makeup import store as mstore
from server.engine_rebuild.makeup import diary
from server.engine_rebuild.makeup.diary import install_root
from server.engine_rebuild.persona import library, migrate, parts, places, store
from server.engine_rebuild.persona.places import PersonaRefused


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def env(tmp_path, monkeypatch):
    """A temporary relay folder and persona home; the default home is temporary too."""
    relay = tmp_path / "relay"
    relay.mkdir()
    monkeypatch.setattr(places, "default_home", lambda: tmp_path / "default-home")
    home = tmp_path / "home"
    places.set_home(str(relay), str(home))
    return SimpleNamespace(tmp=tmp_path, relay=str(relay), home=home)


def _link_dir(link: Path, target: Path) -> None:
    """A folder link: a symlink, or on Windows without the right a junction."""
    try:
        os.symlink(target, link, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            raise
        import _winapi
        _winapi.CreateJunction(str(target), str(link))


def _new(env, name="Banyan", **kw):
    return store.create_persona(env.relay, name, **kw)


def _refused(fn, *args, **kw) -> str:
    with pytest.raises(PersonaRefused) as caught:
        fn(*args, **kw)
    return str(caught.value)


# ---------------------------------------------------------------------------
# The persona home
# ---------------------------------------------------------------------------

def test_home_made_on_first_use(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    relay.mkdir()
    monkeypatch.setattr(places, "default_home", lambda: tmp_path / "HyperRelay")
    assert store.list_personas(str(relay)) == []          # a read makes nothing
    assert not (tmp_path / "HyperRelay").exists()
    view = store.create_persona(str(relay), "Banyan")     # the first write makes it
    for sub in ("personas", "personalities", "roles", "prompts"):
        assert (tmp_path / "HyperRelay" / sub).is_dir()
    assert Path(view["folder"]) == tmp_path / "HyperRelay" / "personas" / "banyan"


def test_home_not_a_folder_refused(tmp_path):
    relay = tmp_path / "relay"
    relay.mkdir()
    afile = tmp_path / "home.txt"
    afile.write_text("x")
    assert _refused(places.set_home, str(relay), str(afile)) == places.HOME_NOT_FOLDER
    assert places.check_home(str(tmp_path / "fine"), str(relay)) is None   # its neighbour


@pytest.fixture
def ide_probe(tmp_path):
    """A folder name inside the IDE that the code must never make; removed afterwards
    should a broken build (a mutation run) make it anyway."""
    path = os.path.join(install_root(), f".persona-probe-{tmp_path.name}")
    yield path
    if os.path.isdir(path):
        os.rmdir(path)


def test_home_inside_ide_refused(tmp_path, ide_probe):
    relay = tmp_path / "relay"
    relay.mkdir()
    words = "Your personas can't live inside the IDE's own folder."
    assert places.HOME_IN_IDE == words
    inside_ide = ide_probe
    assert _refused(places.set_home, str(relay), inside_ide) == words
    assert not os.path.exists(inside_ide)
    assert _refused(places.set_home, str(relay), str(relay / "personas")) == words   # relay folder
    assert _refused(places.set_home, str(relay), install_root()) == words
    link = tmp_path / "link-to-ide"
    _link_dir(link, Path(install_root()))
    assert _refused(places.set_home, str(relay), str(link)) == words               # by link
    assert _refused(places.set_home, str(relay), str(link / "deeper")) == words
    dotted = os.path.join(str(tmp_path), "..", os.path.basename(tmp_path), "relay", "x")
    assert _refused(places.set_home, str(relay), dotted) == words                  # by ..
    # the harmless neighbour: a sibling folder of the relay is fine
    assert places.set_home(str(relay), str(tmp_path / "relay-sibling")) == str(tmp_path / "relay-sibling")


def test_home_inside_ide_refused_by_spelling(tmp_path):
    """target-path-spelling / network-device-path: the \\\\?\\ prefix, a loopback share,
    another case -- each is still the IDE's folder."""
    relay = tmp_path / "relay"
    relay.mkdir()
    ide = install_root()
    spellings = [ide.upper(), ide.lower(), ide + os.sep + "x" + os.sep + ".." + os.sep + "y"]
    if os.name == "nt":
        spellings.append("\\\\?\\" + ide + "\\p")
        drive, rest = os.path.splitdrive(ide)
        spellings.append(f"\\\\localhost\\{drive[0]}$" + rest + "\\p")
    for spelled in spellings:
        assert places.check_home(spelled, str(relay)) == places.HOME_IN_IDE, spelled


def test_home_env_indirection_refused(tmp_path):
    """env-indirection: a home spelled with %VAR%, $VAR or ~ is not a full path and is
    refused, never expanded into somewhere unexpected."""
    relay = tmp_path / "relay"
    relay.mkdir()
    for spelled in ("%USERPROFILE%\\HyperRelay", "$HOME/HyperRelay", "~/HyperRelay", "HyperRelay"):
        assert places.check_home(spelled, str(relay)) == places.HOME_RELATIVE, spelled
    for bad in (None, 5, "", "   "):
        assert places.check_home(bad, str(relay)) in (places.HOME_NOT_TEXT, places.HOME_EMPTY)
    assert places.check_home("C:\\" + "x" * 5000, str(relay)) == places.HOME_TOO_LONG


def test_home_moved_reads_new(env):
    _new(env, "Banyan")
    other = env.tmp / "other-home"
    places.set_home(env.relay, str(other))
    assert store.list_personas(env.relay) == []               # read from the new one
    view = _new(env, "Scout")
    assert view["folder"].startswith(str(other))
    assert (env.home / "personas" / "banyan").is_dir()        # the old files stay
    assert places.folder_paths(env.relay)["personas"] == str(other / "personas")


def test_settings_torn_moved_aside_never_wiped(env):
    path = Path(env.relay) / "persona" / "settings.json"
    path.write_text("{torn", encoding="utf-8")
    assert places.read_settings(env.relay) == {"home": "", "profiles": {}}
    places.set_home(env.relay, str(env.home))
    kept = list(path.parent.glob("settings.json.corrupt-*"))
    assert kept and kept[0].read_text(encoding="utf-8") == "{torn"


# ---------------------------------------------------------------------------
# persona.json
# ---------------------------------------------------------------------------

def test_persona_json_missing_defaults(env):
    folder = env.home / "personas" / "scout"
    folder.mkdir(parents=True)
    (folder / "SOUL.md").write_text("Curious.", encoding="utf-8")
    [view] = store.list_personas(env.relay)
    assert view["id"] == "scout" and view["name"] == "scout" and view["state"] == "ok"
    assert view["json"] == "missing"
    assert view["parts"]["soul"]["source"] == "own" and view["parts"]["soul"]["on"] is True
    assert view["usual"] == {"personality": "", "role": "", "base_instructions": ""}


def test_persona_json_torn_kept(env):
    _new(env, "Banyan")
    folder = env.home / "personas" / "banyan"
    (folder / "SOUL.md").write_text("Rooted.", encoding="utf-8")
    (folder / "persona.json").write_text('{"name": "Banyan", "parts": {', encoding="utf-8")
    [view] = store.list_personas(env.relay)
    assert view["state"] == "needs_repair"
    words = "banyan's settings file couldn't be read. Your files are safe."
    assert view["problem"] == words
    assert _refused(parts.set_usual, env.relay, "banyan", {"role": "worker"}) == words
    assert (folder / "persona.json").read_text(encoding="utf-8") == '{"name": "Banyan", "parts": {'
    assert (folder / "SOUL.md").read_text(encoding="utf-8") == "Rooted."
    assert store.torn_words("Banyan") == "Banyan's settings file couldn't be read. Your files are safe."
    repaired = parts.repair_persona(env.relay, "banyan")      # Repair: moved aside, never wiped
    assert repaired["state"] == "ok"
    assert list(folder.glob("persona.json.corrupt-*"))
    assert (folder / "SOUL.md").read_text(encoding="utf-8") == "Rooted."


def test_persona_json_cap(env):
    _new(env, "Banyan")
    path = env.home / "personas" / "banyan" / "persona.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["pad"] = "x" * (store.MAX_PERSONA_JSON_BYTES + 1)
    path.write_text(json.dumps(doc), encoding="utf-8")
    view = store.get_persona(env.relay, "banyan")
    assert view["state"] == "needs_repair" and view["json"] == "huge"
    assert "too big" in view["problem"] and "Your files are safe." in view["problem"]
    doc["pad"] = "x" * 100                                    # the neighbour under the cap
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert store.get_persona(env.relay, "banyan")["state"] == "ok"


def _shared_dreams(env):
    _new(env, "Banyan")
    _new(env, "Scout")
    (env.home / "personas" / "banyan" / "DREAMS.md").write_text("Grow wide.", encoding="utf-8")
    return parts.set_part(env.relay, "scout", "dreams", "shared", "banyan")


def _set_raw_part(env, pid, part, rec):
    path = env.home / "personas" / pid / "persona.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["parts"][part] = rec
    path.write_text(json.dumps(doc), encoding="utf-8")


def test_part_source_outside_refused(env):
    view = _shared_dreams(env)
    good = view["parts"]["dreams"]
    assert good["state"] == "ok" and good["path"].endswith(os.path.join("banyan", "DREAMS.md"))
    secret = env.tmp / "secret.md"
    secret.write_text("PRIVATE", encoding="utf-8")
    (env.home / "personas" / "scout" / "DREAMS.md").write_text("mine", encoding="utf-8")
    (env.home / "personas" / "out").mkdir()
    _link_dir(env.home / "personas" / "linked", env.tmp)
    for raw in ("../../secret.md", str(secret), "personas/banyan/persona.json",
                "personas/linked/secret.md", "personas/scout/DREAMS.md",
                "personas/.trash/x/DREAMS.md", "personas/banyan/sub/DREAMS.md", "a\0b"):
        _set_raw_part(env, "scout", "dreams", {"on": True, "source": "shared", "with": "banyan",
                                              "path": raw})
        entry = store.get_persona(env.relay, "scout")["parts"]["dreams"]
        assert entry["state"] == "outside", raw
        assert entry["path"] == str(env.home / "personas" / "scout" / "DREAMS.md"), raw
    places.bind(env.relay, "mk-01", "scout")
    assert mstore.read_doc(env.relay, "mk-01", "dreams") == "mine"
    mstore.write_doc(env.relay, "mk-01", "dreams", "changed")
    assert secret.read_text(encoding="utf-8") == "PRIVATE"


def test_shared_source_gone(env):
    _shared_dreams(env)
    store.delete_persona(env.relay, "banyan")
    entry = store.get_persona(env.relay, "scout")["parts"]["dreams"]
    assert entry["state"] == "source_gone"
    # b2: the person reads the gone persona's name, never its folder id
    assert entry["notice"] == "Shared with Banyan, but Banyan is gone. Make it its own to keep using it."
    assert _refused(parts.open_part, env.relay, "scout", "dreams") == entry["notice"]
    assert not (env.home / "personas" / "banyan").exists()          # Open never brings it back
    parts.make_own(env.relay, "scout", "dreams")
    assert store.get_persona(env.relay, "scout")["parts"]["dreams"]["state"] == "ok"


def test_two_writers_dreams(env):
    _shared_dreams(env)
    errors = []

    def writer(pid, label):
        try:
            for i in range(40):
                parts.append_dreams(env.relay, pid, f"{label} entry {i}", writer=label)
        except Exception as exc:   # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=writer, args=("banyan", "A")),
               threading.Thread(target=writer, args=("scout", "B"))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    text = (env.home / "personas" / "banyan" / "DREAMS.md").read_text(encoding="utf-8")
    for label in ("A", "B"):
        for i in range(40):
            assert f"{label} entry {i}\n" in text
    assert text.startswith("Grow wide.")
    assert not (env.home / "personas" / "scout" / "DREAMS.md").exists()


def test_persona_write_atomic(env, monkeypatch):
    _new(env, "Banyan")
    path = env.home / "personas" / "banyan" / "persona.json"
    before = path.read_bytes()

    def refuse(src, dst):
        raise OSError("disk refused")
    monkeypatch.setattr(mstore, "replace_with_retry", refuse)
    assert _refused(parts.set_usual, env.relay, "banyan", {"role": "worker"}) == store.WRITE_FAILED
    assert path.read_bytes() == before
    assert not [p for p in path.parent.iterdir() if p.name.endswith(".tmp")]
    monkeypatch.undo()
    assert parts.set_usual(env.relay, "banyan", {"role": "worker"})["usual"]["role"] == "worker"


# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

def test_name_rules(env):
    assert _refused(_new, env, "") == store.NAME_EMPTY
    assert _refused(_new, env, "   ") == store.NAME_EMPTY
    assert _refused(_new, env, None) == store.NAME_EMPTY
    assert _refused(_new, env, "x" * 200) == "That name is 200 characters; the limit is 120."
    for bad in ("../evil", "..\\evil", "C:\\Windows", "C:", "a/b", "a\\b", "x..y", "bell\x07",
                'quo"te', "pipe|x", "star*", "q?"):
        assert _refused(_new, env, bad) == store.NAME_BAD, bad
    assert not any(p.name not in ("personas", "personalities", "roles", "prompts")
                   for p in env.home.iterdir())
    assert not list((env.home / "personas").iterdir())
    view = _new(env, "x" * 120)                               # the neighbours that pass
    assert len(view["id"]) <= 64
    assert _new(env, "Banyan (old) - v2.0")["id"] == "banyan-old-v2-0"


def test_name_windows_reserved_and_non_ascii(env):
    """target-path-spelling: a name Windows keeps for a device, or with no ASCII letter,
    still gets a folder that works."""
    assert _new(env, "CON")["id"] == "con-persona"
    assert _new(env, "nul")["id"] == "nul-persona"
    view = _new(env, "\u6a39")
    assert view["id"] == "persona" and view["name"] == "\u6a39"
    assert (env.home / "personas" / "persona").is_dir()


def test_duplicate_name_suffix(env):
    _new(env, "Banyan")
    assert _refused(_new, env, "Banyan") == "That name is taken -- try Banyan (2)."
    assert _refused(_new, env, "banyan") == "That name is taken -- try banyan (2)."
    dup = store.duplicate_persona(env.relay, "banyan")
    assert dup["name"] == "Banyan (2)" and dup["id"] == "banyan-2"
    copy = store.create_persona(env.relay, store.free_name(env.home, "Banyan", start=2),
                                copy_from="banyan")
    assert copy["name"] == "Banyan (3)"
    assert store.duplicate_persona(env.relay, "banyan-2")["name"] == "Banyan (4)"
    # a display name taken by a persona in a folder of another id is still taken
    tree = env.home / "personas" / "tree"
    tree.mkdir()
    (tree / "persona.json").write_text(json.dumps({"name": "Oak"}), encoding="utf-8")
    assert _refused(_new, env, "OAK") == "That name is taken -- try OAK (2)."
    assert not (env.home / "personas" / "oak").exists()


def test_copy_from_brings_soul_dreams_not_diary(env):
    _new(env, "Banyan")
    folder = env.home / "personas" / "banyan"
    (folder / "SOUL.md").write_text("Rooted.", encoding="utf-8")
    (folder / "DREAMS.md").write_text("Shade.", encoding="utf-8")
    (folder / "diary" / "2026").mkdir(parents=True)
    (folder / "diary" / "2026" / "page.md").write_text("private", encoding="utf-8")
    parts.set_usual(env.relay, "banyan", {"personality": "straight-talker", "role": "worker"})
    copy = store.create_persona(env.relay, "Sapling", copy_from="banyan")
    new = env.home / "personas" / "sapling"
    assert (new / "SOUL.md").read_text(encoding="utf-8") == "Rooted."
    assert (new / "DREAMS.md").read_text(encoding="utf-8") == "Shade."
    assert list((new / "diary").iterdir()) == []
    assert copy["usual"]["role"] == "worker" and copy["parts"]["soul"]["source"] == "copy"
    (new / "SOUL.md").write_text("Young.", encoding="utf-8")
    assert (folder / "SOUL.md").read_text(encoding="utf-8") == "Rooted."   # its own now


def test_rename_then_read(env):
    _shared_dreams(env)
    places.bind(env.relay, "mk-01", "banyan")
    mstore.write_doc(env.relay, "mk-01", "soul", "Rooted.")
    view = store.rename_persona(env.relay, "banyan", "Oak")
    assert view["id"] == "oak" and view["name"] == "Oak"
    assert places.bound_persona(env.relay, "mk-01") == "oak"
    assert mstore.read_doc(env.relay, "mk-01", "soul") == "Rooted."     # the next read finds it
    scout = store.get_persona(env.relay, "scout")["parts"]["dreams"]
    assert scout["state"] == "ok" and scout["with"] == "oak"
    assert _refused(store.rename_persona, env.relay, "oak", "Scout") == "That name is taken -- try Scout (2)."
    assert store.rename_persona(env.relay, "oak", "oak")["id"] == "oak"   # same name, new case: fine


def test_delete_and_undo(env):
    _new(env, "Banyan")
    places.bind(env.relay, "mk-01", "banyan")
    mstore.write_doc(env.relay, "mk-01", "soul", "Rooted.")
    token = store.delete_persona(env.relay, "banyan")
    assert not (env.home / "personas" / "banyan").exists()
    assert places.bound_persona(env.relay, "mk-01") is None
    assert [p["id"] for p in store.list_personas(env.relay)] == []       # .trash never lists
    back = store.undo_delete(env.relay, token["trash"])
    assert back["id"] == "banyan" and places.bound_persona(env.relay, "mk-01") == "banyan"
    assert mstore.read_doc(env.relay, "mk-01", "soul") == "Rooted."
    assert _refused(store.undo_delete, env.relay, token["trash"]) == store.UNDO_GONE
    for bad in ("../x", "..\\..\\relay", "20261203T000000Z-../x", None, 7):
        assert _refused(store.undo_delete, env.relay, bad) == store.UNDO_GONE


def test_delete_undo_when_name_taken_again(env):
    _new(env, "Banyan")
    token = store.delete_persona(env.relay, "banyan")
    _new(env, "Banyan")
    back = store.undo_delete(env.relay, token["trash"])
    assert back["name"] == "Banyan (2)" and back["id"] == "banyan-2"


def test_make_own_and_undo(env):
    _shared_dreams(env)
    own = env.home / "personas" / "scout" / "DREAMS.md"
    own.write_text("old own", encoding="utf-8")
    token = parts.make_own(env.relay, "scout", "dreams")
    assert own.read_text(encoding="utf-8") == "Grow wide."
    assert store.get_persona(env.relay, "scout")["parts"]["dreams"]["source"] == "own"
    view = parts.undo_make_own(env.relay, token)
    assert view["parts"]["dreams"]["source"] == "shared"
    assert own.read_text(encoding="utf-8") == "old own"
    bad = dict(token, kept="../../secret.md")
    assert _refused(parts.undo_make_own, env.relay, bad) == store.UNDO_GONE


def test_shared_with_itself_refused(env):
    _shared_dreams(env)
    assert _refused(parts.set_part, env.relay, "banyan", "soul", "shared", "banyan") == store.SHARED_WITH_SELF
    # a share of a share points at the file's owner, never a chain
    _new(env, "Third")
    view = parts.set_part(env.relay, "third", "dreams", "shared", "scout")
    assert view["parts"]["dreams"]["with"] == "banyan"
    assert _refused(parts.set_part, env.relay, "banyan", "dreams", "shared", "scout") == store.SHARED_WITH_SELF


# ---------------------------------------------------------------------------
# The readers follow
# ---------------------------------------------------------------------------

def test_readers_follow_soul_and_dreams(env):
    from server.engine_rebuild.makeup import Makeup, Switch
    from server.engine_rebuild.makeup.model import DEFAULT_MAKEUP
    from server.engine_rebuild.makeup.sections import build_makeup_soul
    mstore.write_doc(env.relay, "mk-01", "soul", "Calm and steady.")
    on = dataclasses.replace(DEFAULT_MAKEUP, soul=Switch(on=True))
    ctx = SimpleNamespace(relay_dir=env.relay, agent_id="mk-01", makeup=on)
    before = build_makeup_soul(ctx)
    assert "Calm and steady." in before
    migrate.run(env.relay, {"mk-01": "Banyan"})
    assert places.bound_persona(env.relay, "mk-01") == "banyan"
    assert build_makeup_soul(ctx) == before                             # the same text, new place
    mstore.write_doc(env.relay, "mk-01", "soul", "Rooted.")
    assert (env.home / "personas" / "banyan" / "SOUL.md").read_text(encoding="utf-8") == "Rooted."
    assert (Path(env.relay) / "makeup" / "mk-01" / "soul.md").read_text(encoding="utf-8") == "Calm and steady."
    (env.home / "personas" / "banyan" / "SOUL.md").write_text("Edited outside.", encoding="utf-8")
    assert mstore.read_doc(env.relay, "mk-01", "soul") == "Edited outside."  # no cache past mtime
    assert mstore.read_doc(env.relay, "other", "soul") == ""            # an unbound profile: old place
    assert isinstance(Makeup, type)


def test_diary_default_follows_persona(env):
    _new(env, "Banyan")
    places.bind(env.relay, "mk-01", "banyan")
    folder = str(env.home / "personas" / "banyan" / "diary")
    assert diary.read_diary(env.relay, "mk-01") == {"on": False, "folder": folder}
    saved = diary.set_diary(env.relay, True, agent_id="mk-01")
    assert saved == {"on": True, "folder": folder}
    assert diary.diary_ready(env.relay, "mk-01") == folder
    stored = json.loads((Path(env.relay) / "makeup" / "diary.json").read_text(encoding="utf-8"))
    assert stored["profiles"]["mk-01"]["folder"] == ""                 # follows a rename
    store.rename_persona(env.relay, "banyan", "Oak")
    assert diary.diary_ready(env.relay, "mk-01") == str(env.home / "personas" / "oak" / "diary")
    mine = env.tmp / "my-diary"
    mine.mkdir()
    diary.set_diary(env.relay, True, str(mine), agent_id="mk-01")       # the person's own stays
    assert diary.read_diary(env.relay, "mk-01")["folder"] == str(mine)
    assert diary.read_diary(env.relay, "unbound")["folder"] == ""


# ---------------------------------------------------------------------------
# The move of today's files
# ---------------------------------------------------------------------------

def _old_store(env, *, personalities=None, roles=None):
    relay = Path(env.relay)
    (relay / "makeup" / "mk-01").mkdir(parents=True)
    (relay / "makeup" / "mk-01" / "soul.md").write_text("Calm and steady.", encoding="utf-8")
    (relay / "makeup" / "mk-01" / "dreams.md").write_text("A great IDE.", encoding="utf-8")
    (relay / "makeup" / "id-0123456789abcdef").mkdir(parents=True)
    (relay / "makeup" / "id-0123456789abcdef" / "soul.md").write_text("Orphan soul.", encoding="utf-8")
    if personalities is None:
        personalities = {"version": 1, "personalities": [
            {"id": "patient-teacher", "name": "Patient teacher", "description": "Step by step.",
             "text": "Explain slowly.", "enabled": True, "locked": False},
            {"id": "straight-talker", "name": "Straight talker", "description": "",
             "text": "Be direct.", "enabled": False, "locked": True}]}
    (relay / "personalities.json").write_text(
        personalities if isinstance(personalities, str) else json.dumps(personalities), encoding="utf-8")
    if roles is None:
        roles = {"default": {"name": "Default (No Role)", "system_instruction": ""},
                 "raw_mode": {"name": "Raw", "system_instruction": "", "prompt_file": "raw.md"},
                 "game_developer": {"name": "Game developer", "description": "Makes games",
                                    "system_instruction": "You build games."},
                 "observer": {"name": "Observer", "system_instruction": "",
                              "prompt_file": "observer.md"},
                 "supervisor": {"name": "Supervisor", "system_instruction": "My own boss."}}
    (relay / "roles.json").write_text(json.dumps(roles), encoding="utf-8")
    (relay / "prompts").mkdir()
    (relay / "prompts" / "observer.md").write_text("Watch closely.", encoding="utf-8")
    return relay


def _snapshot(relay: Path) -> dict:
    return {str(p.relative_to(relay)): p.read_bytes() for p in relay.rglob("*")
            if p.is_file() and "persona" not in p.relative_to(relay).parts[:1]}


def test_migrate_nothing(env):
    journal = migrate.run(env.relay, {})
    assert journal["state"] == "done" and journal["moved"] == 0
    assert journal["words"] == migrate.NOTHING_WORDS
    assert migrate.status(env.relay)["state"] == "done"                # recorded
    assert not list(env.home.glob("backup-*"))


def test_migrate_all(env):
    many = {"version": 1, "personalities": [
        {"id": f"p{i:02d}", "name": f"Personality {i}", "text": f"text {i}"} for i in range(20)]}
    _old_store(env, personalities=many)
    journal = migrate.run(env.relay, {"mk-01": "Banyan"}, today=date(2026, 12, 4))
    assert journal["state"] == "done"
    got = sorted(p.stem for p in (env.home / "personalities").glob("*.md"))
    assert got == [f"p{i:02d}" for i in range(20)]
    meta, body = library.parse_md((env.home / "personalities" / "p07.md").read_text(encoding="utf-8"))
    assert meta["name"] == "Personality 7" and body == "text 7"
    assert (env.home / "personas" / "banyan" / "SOUL.md").read_text(encoding="utf-8") == "Calm and steady."
    assert (env.home / "personas" / "banyan" / "DREAMS.md").read_text(encoding="utf-8") == "A great IDE."
    orphan = env.home / "personas" / "id-0123456789abcdef" / "SOUL.md"
    assert orphan.read_text(encoding="utf-8") == "Orphan soul."
    roles = {p.stem for p in (env.home / "roles").glob("*.md")}
    assert roles == {"game_developer", "observer", "supervisor-mine"}   # never default / raw_mode
    assert library.parse_md((env.home / "roles" / "observer.md").read_text(encoding="utf-8"))[1] == "Watch closely."
    backup = env.home / "backup-2026-12-04"
    for rel in ("makeup/mk-01/soul.md", "personalities.json", "roles.json", "prompts/observer.md"):
        assert (backup / rel).read_bytes() == (Path(env.relay) / rel).read_bytes()


def test_migrate_torn_library(env):
    torn = {"version": 1, "personalities": [
        {"id": "good-one", "name": "Good", "text": "fine"}, "junk", {"id": "../bad", "name": "Bad"}]}
    _old_store(env, personalities=torn)
    journal = migrate.run(env.relay, {})
    assert (env.home / "personalities" / "good-one.md").is_file()
    assert len(journal["skipped"]) == 2 and "personality 2" in journal["skipped"][0]
    assert (Path(env.relay) / "personalities.json").read_text(encoding="utf-8") == json.dumps(torn)


def test_migrate_torn_library_whole_file(env):
    _old_store(env, personalities="{not json")
    journal = migrate.run(env.relay, {})
    assert journal["state"] == "done"
    assert any("personalities.json could not be read" in s for s in journal["skipped"])
    assert list((env.home / "personalities").glob("*.md")) == []
    assert (env.home / journal["backup"] / "personalities.json").read_text(encoding="utf-8") == "{not json"


def test_migrate_builtin_clash(env):
    _old_store(env, roles={"supervisor": {"name": "Supervisor", "system_instruction": "Mine."},
                           "boss": {"name": "Reviewer", "system_instruction": "Also mine."},
                           "game_developer": {"name": "Game developer", "system_instruction": "x"}})
    migrate.run(env.relay, {})
    sup = library.parse_md((env.home / "roles" / "supervisor-mine.md").read_text(encoding="utf-8"))
    assert sup[0]["name"] == "Supervisor (mine)" and sup[1] == "Mine."
    rev = library.parse_md((env.home / "roles" / "boss-mine.md").read_text(encoding="utf-8"))
    assert rev[0]["name"] == "Reviewer (mine)"
    assert (env.home / "roles" / "game_developer.md").is_file()              # the neighbour: as is
    builtin = library.get_entry(env.relay, "roles", "supervisor")
    assert builtin["source"] == "builtin" and builtin["read_only"] is True


def test_migrate_once(env):
    _old_store(env)
    first = migrate.run(env.relay, {"mk-01": "Banyan"})
    (env.home / "personas" / "banyan" / "SOUL.md").write_text("Edited since.", encoding="utf-8")
    second = migrate.run(env.relay, {"mk-01": "Banyan"})
    assert second == first
    assert (env.home / "personas" / "banyan" / "SOUL.md").read_text(encoding="utf-8") == "Edited since."
    assert not (env.home / "personas" / "banyan-2").exists()
    assert len(list(env.home.glob("backup-*"))) == 1


def test_migrate_old_store_whole(env, monkeypatch):
    relay = _old_store(env)
    before = _snapshot(relay)
    seen = []
    monkeypatch.setattr(migrate, "_after_item", lambda item: seen.append(_snapshot(relay) == before))
    migrate.run(env.relay, {"mk-01": "Banyan"})
    assert seen and all(seen)
    assert _snapshot(relay) == before


def test_migrate_resumes(env, monkeypatch):
    _old_store(env)
    count = {"n": 0}

    def stop(item):
        count["n"] += 1
        if count["n"] == 3:
            raise OSError("power cut")
    monkeypatch.setattr(migrate, "_after_item", stop)
    journal = migrate.run(env.relay, {"mk-01": "Banyan"})
    assert journal["state"] == "running" and journal["words"] == migrate.STOPPED_WORDS
    assert places.bound_persona(env.relay, "mk-01") is None              # never half in force
    monkeypatch.setattr(migrate, "_after_item", None)
    done = migrate.run(env.relay, {"mk-01": "Banyan"})
    assert done["state"] == "done"
    assert (env.home / "personas" / "banyan" / "SOUL.md").read_text(encoding="utf-8") == "Calm and steady."
    assert {p.stem for p in (env.home / "roles").glob("*.md")} == {"game_developer", "observer", "supervisor-mine"}
    assert not (env.home / "personas" / "banyan-2").exists()
    assert places.bound_persona(env.relay, "mk-01") == "banyan"


def test_migrate_resumes_from_backup_stop(env, monkeypatch):
    _old_store(env)
    import shutil as _sh
    real = _sh.copy2
    calls = {"n": 0}

    def flaky(src, dst, *a, **k):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk hiccup")
        return real(src, dst, *a, **k)
    monkeypatch.setattr(migrate.shutil, "copy2", flaky)
    assert migrate.run(env.relay, {})["state"] == "running"
    assert not list((env.home / "personas").iterdir())                 # nothing moved before the backup
    monkeypatch.setattr(migrate.shutil, "copy2", real)
    journal = migrate.run(env.relay, {})
    assert journal["state"] == "done" and len(list(env.home.glob("backup-*"))) == 1


def test_migrate_words(env):
    _old_store(env)
    journal = migrate.run(env.relay, {"mk-01": "Banyan"}, today=date(2026, 12, 4))
    # mk-01 soul + dreams, the orphan's soul, two personalities, three roles
    assert journal["moved"] == 8
    assert journal["words"] == f"Moved 8 files to {env.home}. A backup is in backup-2026-12-04."
    assert migrate.moved_words(1, "H", "b") == "Moved 1 file to H. A backup is in b."


def test_migrate_undo(env):
    relay = _old_store(env)
    before = _snapshot(relay)
    migrate.run(env.relay, {"mk-01": "Banyan"})
    mstore.write_doc(env.relay, "mk-01", "soul", "Written after the move.")
    journal = migrate.undo(env.relay)
    assert journal["state"] == "undone"
    assert places.bound_persona(env.relay, "mk-01") is None
    assert mstore.read_doc(env.relay, "mk-01", "soul") == "Calm and steady."   # the old place again
    assert not (env.home / "personas" / "banyan").exists()
    kept = Path(journal["trash"]) / "personas" / "banyan" / "SOUL.md"
    assert kept.read_text(encoding="utf-8") == "Written after the move."     # nothing lost
    assert _snapshot(relay) == before
    assert migrate.run(env.relay, {"mk-01": "Banyan"})["state"] == "undone"  # never again unasked
    assert migrate.run(env.relay, {"mk-01": "Banyan"}, again=True)["state"] == "done"
    assert _refused(migrate.undo, str(env.tmp / "relay-none")) == migrate.NOT_DONE_WORDS


def test_migrate_profile_already_bound_kept(env):
    _old_store(env)
    _new(env, "Mine")
    places.bind(env.relay, "mk-01", "mine")
    migrate.run(env.relay, {"mk-01": "Banyan"})
    assert places.bound_persona(env.relay, "mk-01") == "mine"


# ---------------------------------------------------------------------------
# Roles and personalities
# ---------------------------------------------------------------------------

def test_builtin_roles_ship_read_only(env):
    ids = {e["id"]: e for e in library.list_entries(env.relay, "roles")}
    assert set(ids) == {"supervisor", "worker", "helper", "reviewer"}
    assert all(e["read_only"] and e["source"] == "builtin" for e in ids.values())
    assert ids["supervisor"]["name"] == "Supervisor"


def test_builtin_role_read_only(env):
    words = "Built-in role -- read only. Duplicate to edit."
    assert library.BUILTIN_READ_ONLY == words
    before = (places.BUILTIN_ROLES_DIR / "worker.md").read_bytes()
    assert _refused(library.save_entry, env.relay, "roles", {"name": "W", "text": "x"}, eid="worker") == words
    assert _refused(library.delete_entry, env.relay, "roles", "worker") == words
    assert (places.BUILTIN_ROLES_DIR / "worker.md").read_bytes() == before
    assert not (env.home / "roles" / "worker.md").exists()
    mine = library.save_entry(env.relay, "roles", {"name": "Tester", "text": "Test it."})   # neighbour
    assert mine["source"] == "user" and mine["read_only"] is False


def test_duplicate_role_suffix(env):
    first = library.duplicate_entry(env.relay, "roles", "supervisor")
    assert first["name"] == "Supervisor (my copy)" and first["read_only"] is False
    assert first["text"].startswith("Your job in this chat or loop is the supervisor.")
    second = library.duplicate_entry(env.relay, "roles", "supervisor")
    assert second["name"] == "Supervisor (my copy 2)"
    edited = library.save_entry(env.relay, "roles", {"name": first["name"], "text": "Mine now."},
                                eid=first["id"])
    assert edited["text"] == "Mine now."


def test_role_deleted_outside(env):
    library.save_entry(env.relay, "roles", {"name": "Tester", "text": "Test it."})
    assert "tester" in {e["id"] for e in library.list_entries(env.relay, "roles")}
    (env.home / "roles" / "tester.md").unlink()
    assert "tester" not in {e["id"] for e in library.list_entries(env.relay, "roles")}


def test_role_empty(env):
    (env.home / "roles").mkdir(parents=True, exist_ok=True)
    (env.home / "roles" / "blank.md").write_text("", encoding="utf-8")
    entry = {e["id"]: e for e in library.list_entries(env.relay, "roles")}["blank"]
    assert entry["empty"] is True and entry["name"] == "blank"
    assert library.get_entry(env.relay, "roles", "blank")["text"] == ""


def test_project_role_wins(env):
    project = env.tmp / "project"
    (project / ".hyperrelay" / "roles").mkdir(parents=True)
    library.save_entry(env.relay, "roles", {"name": "Tester", "text": "Mine."})
    (project / ".hyperrelay" / "roles" / "tester.md").write_text("---\nname: Tester\n---\nTeam's.",
                                                                  encoding="utf-8")
    entry = library.get_entry(env.relay, "roles", "tester", str(project))
    assert entry["source"] == "project" and entry["text"] == "Team's."
    listed = {e["id"]: e for e in library.list_entries(env.relay, "roles", str(project))}
    assert listed["tester"]["source"] == "project"
    assert library.get_entry(env.relay, "roles", "tester")["source"] == "user"   # outside it


def test_project_layer_link_out_not_read(env):
    """archivers-indirect-readers: a cloned project's role file that is a link to a
    file outside the project is never read, listed or put in a prompt."""
    project = env.tmp / "project"
    (project / ".hyperrelay").mkdir(parents=True)
    outside = env.tmp / "outside-roles"
    outside.mkdir()
    (outside / "leak.md").write_text("SECRET", encoding="utf-8")
    _link_dir(project / ".hyperrelay" / "roles", outside)
    assert "leak" not in {e["id"] for e in library.list_entries(env.relay, "roles", str(project))}
    assert _refused(library.get_entry, env.relay, "roles", "leak", str(project)) == library.NO_SUCH_ENTRY


def test_project_role_file_link_out_not_read(env):
    """A single role FILE that is a link out of its folder is not read either. A file
    link needs a right Windows gives only to some accounts: without it this proof
    cannot be built here and is skipped, the folder-link proof above standing."""
    project = env.tmp / "project"
    (project / ".hyperrelay" / "roles").mkdir(parents=True)
    secret = env.tmp / "leak.md"
    secret.write_text("SECRET", encoding="utf-8")
    try:
        os.symlink(secret, project / ".hyperrelay" / "roles" / "leak.md")
    except OSError:
        pytest.skip("file links need a right this account does not hold")
    assert "leak" not in {e["id"] for e in library.list_entries(env.relay, "roles", str(project))}
    assert _refused(library.get_entry, env.relay, "roles", "leak", str(project)) == library.NO_SUCH_ENTRY


def test_front_matter_parse(env):
    """quoting-parse-structure: front matter with odd shapes reads safely."""
    assert library.parse_md("---\nname: A: b\n---\nBody") == ({"name": "A: b"}, "Body")
    assert library.parse_md("---\nno close\nBody") == ({}, "---\nno close\nBody")
    assert library.parse_md("Plain") == ({}, "Plain")
    assert library.parse_md("---\n---\n---\nx") == ({}, "---\nx")
    text = library.render_md({"name": "Two\nlines"}, "body")
    assert library.parse_md(text) == ({"name": "Two lines"}, "body")
    assert library.parse_md(library.render_md({}, "---\nlooks like front matter"))[1].endswith(
        "looks like front matter")


def test_move_candidates_and_undo(env):
    library.save_entry(env.relay, "roles", {"name": "Observer", "text": "Watch."})
    cands = library.move_candidates(env.relay)
    assert [c["id"] for c in cands] == ["observer"] and cands[0]["ticked"] is True
    out = library.move_roles_to_personalities(env.relay, ["observer", "supervisor", "../x", 5])
    assert out["moved"] == [{"from": "observer", "to": "observer"}]
    assert out["skipped"] == ["supervisor", "../x", ""]
    assert (env.home / "personalities" / "observer.md").is_file()
    library.undo_move_roles(env.relay, out["undo"]["moved"])
    assert (env.home / "roles" / "observer.md").is_file()


# ---------------------------------------------------------------------------
# The folder picker and reveal
# ---------------------------------------------------------------------------

def test_picker_start_gone(env):
    gone = env.tmp / "gone"
    assert _refused(places.list_folders, str(gone), "", env.relay) == places.PICKER_START_GONE
    gone.mkdir()
    assert places.list_folders(str(gone), "", env.relay)["folders"] == []


def test_picker_cap(env, monkeypatch):
    start = env.tmp / "many"
    start.mkdir()
    for i in range(30):
        (start / f"d{i:03d}").mkdir()
    (start / "a-file.txt").write_text("x")
    monkeypatch.setattr(places, "PICKER_CAP", 10)
    out = places.list_folders(str(start), "", env.relay)
    assert out["total"] == 30 and out["more"] is True and len(out["folders"]) == 10
    assert out["folders"][0]["name"] == "d000"
    assert places.PICKER_CAP == 10
    monkeypatch.undo()
    assert places.PICKER_CAP == 500


def test_picker_confined(env):
    start = env.tmp / "start"
    (start / "inner").mkdir(parents=True)
    outside = env.tmp / "outside"
    outside.mkdir()
    _link_dir(start / "out", outside)
    listed = places.list_folders(str(start), "", env.relay)
    assert [f["name"] for f in listed["folders"]] == ["inner"]          # the link out is not listed
    assert places.list_folders(str(start), str(start / "inner"), env.relay)["parent"] == str(start)
    for path in (str(env.tmp), str(start / ".." / "outside"), str(start / "out"),
                 str(outside), "relative/inner"):
        assert _refused(places.list_folders, str(start), path, env.relay) in (
            places.PICKER_OUTSIDE, places.NOT_FULL_PATH), path
    assert _refused(places.list_folders, install_root(), "", env.relay) == places.PICKER_IN_IDE
    assert _refused(places.list_folders, env.relay, "", env.relay) == places.PICKER_IN_IDE
    # a start that holds the IDE's folder: the IDE's folder itself is never listed
    parent = os.path.dirname(install_root())
    names = [f["name"] for f in places.list_folders(parent, "", env.relay)["folders"]]
    assert os.path.basename(install_root()) not in names


def test_picker_network_and_spelling(env):
    """network-device-path / target-path-spelling: the \\\\?\\ spelling of a folder above
    the start is still above it."""
    start = env.tmp / "start"
    start.mkdir()
    if os.name == "nt":
        assert _refused(places.list_folders, str(start), "\\\\?\\" + str(env.tmp), env.relay) == places.PICKER_OUTSIDE
        assert _refused(places.list_folders, str(start), "\\\\?\\" + install_root(), env.relay) == places.PICKER_OUTSIDE
    assert places.list_folders(str(start).upper() if os.name == "nt" else str(start), "",
                               env.relay)["folders"] == []


def test_reveal_confined(env, monkeypatch):
    from server.routes import persona as route
    _new(env, "Banyan")
    soul = env.home / "personas" / "banyan" / "SOUL.md"
    soul.write_text("x", encoding="utf-8")
    assert places.reveal_target(str(soul), env.relay) == os.path.realpath(soul)
    assert places.reveal_target(str(places.BUILTIN_ROLES_DIR / "worker.md"), env.relay)
    outside = env.tmp / "outside.txt"
    outside.write_text("x")
    _link_dir(env.home / "personas" / "out", env.tmp)
    for path in (str(outside), str(env.home / "personas" / "out" / "outside.txt"),
                 str(Path(env.relay) / "persona" / "settings.json"),
                 os.path.join(install_root(), "server.py"), "relative.md",
                 str(env.home / ".." / "outside.txt")):
        assert _refused(places.reveal_target, path, env.relay) in (
            places.REVEAL_OUTSIDE, places.NOT_FULL_PATH), path
    assert _refused(places.reveal_target, str(env.home / "nope.md"), env.relay) == places.REVEAL_GONE
    launched = []
    monkeypatch.setattr(route, "_launch", launched.append)
    handled, h = _call(env, monkeypatch, "POST", "/api/persona/reveal", {"path": str(outside)})
    assert h.status == 400 and launched == []


def test_reveal_fails_soft(env, monkeypatch):
    from server.routes import persona as route
    _new(env, "Banyan")
    soul = env.home / "personas" / "banyan" / "SOUL.md"
    soul.write_text("x", encoding="utf-8")

    def broken(path):
        raise FileNotFoundError("no file manager")
    monkeypatch.setattr(route, "_launch", broken)
    handled, h = _call(env, monkeypatch, "POST", "/api/persona/reveal", {"path": str(soul)})
    reply = h.reply()
    assert handled and h.status == 500 and reply["ok"] is False
    assert reply["error"] == f"The file manager couldn't be opened. The file is at {os.path.realpath(soul)}."
    assert "Traceback" not in reply["error"]


def test_reveal_launch_argv(monkeypatch, tmp_path):
    """wrappers-runners / runtime-args: Show in folder runs the file manager with a list of
    arguments (no shell) and a full path, so a name cannot become an option or a command."""
    from server.routes import persona as route
    seen = []
    monkeypatch.setattr(route.subprocess, "Popen", lambda argv, **kw: seen.append((argv, kw)))
    target = str(tmp_path / "a & b; rm -rf" / "SOUL.md")
    route._launch(target)
    argv, kw = seen[0]
    assert "shell" not in kw
    if os.name == "nt":   # fix1 F10: one line Explorer parses itself, the path whole in quotes
        assert argv == f'explorer /select,"{target}"'
    else:
        assert isinstance(argv, list)
        assert argv[-1].endswith(target) or argv[-1] == os.path.dirname(target)


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

class _Handler:
    def __init__(self, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else b""
        self.path = path
        self.headers = {"Content-Length": str(len(data))}
        self.client_address = ("127.0.0.1", 51000)   # the person at the PC (phonefolder)
        self.rfile = io.BytesIO(data)
        self.wfile = io.BytesIO()
        self.status = None

    def send_response(self, code):
        self.status = code

    def send_header(self, *_a):
        pass

    def end_headers(self):
        pass

    def reply(self):
        return json.loads(self.wfile.getvalue().decode("utf-8"))


def _call(env, monkeypatch, verb, path, body=None):
    from server import routes
    from server.routes.shared_state import state
    monkeypatch.setattr(state, "relay_dir", env.relay)
    h = _Handler(path, body)
    handled = {"GET": routes.dispatch_get, "POST": routes.dispatch_post}[verb](h)
    return handled, h


def test_routes_round_trip(env, monkeypatch):
    ok = lambda verb, path, body=None: _call(env, monkeypatch, verb, path, body)[1]  # noqa: E731
    h = ok("POST", "/api/persona/personas", {"name": "Banyan"})
    assert h.status == 200 and h.reply()["persona"]["id"] == "banyan"
    h = ok("GET", "/api/persona/personas")
    assert [p["id"] for p in h.reply()["personas"]] == ["banyan"]
    h = ok("POST", "/api/persona/open", {"kind": "persona", "id": "banyan", "part": "soul"})
    path = Path(h.reply()["path"])
    assert path.is_file() and path.read_text(encoding="utf-8") == ""   # made empty, then opened
    h = ok("POST", "/api/persona/open", {"kind": "roles", "id": "supervisor"})
    assert h.reply()["read_only"] is True and h.reply()["notice"] == library.BUILTIN_READ_ONLY
    h = ok("POST", "/api/persona/roles/supervisor", {"name": "S", "text": "x"})
    assert h.status == 403 and h.reply()["error"] == library.BUILTIN_READ_ONLY
    h = ok("POST", "/api/persona/bind", {"agent_id": "mk-01", "persona": "banyan"})
    assert h.status == 200 and places.bound_persona(env.relay, "mk-01") == "banyan"
    h = ok("POST", "/api/persona/bind", {"agent_id": "mk-01", "persona": "nobody"})
    assert h.status == 404
    h = ok("POST", "/api/persona/personas/banyan/delete", {})
    token = h.reply()["undo"]
    h = ok("POST", "/api/persona/undo", {"undo": token})
    assert h.status == 200 and h.reply()["persona"]["id"] == "banyan"
    h = ok("GET", "/api/persona/places")
    assert h.reply()["places"]["home"] == str(env.home)
    h = ok("GET", "/api/persona/move")
    assert h.reply()["move"]["state"] == "not_started"
    h = ok("GET", "/api/persona/folders?start=" + str(env.tmp))
    assert "home" in [f["name"] for f in h.reply()["folders"]]
    h = ok("GET", "/api/persona/personas/..%2F..%2Frelay")
    assert h.status == 404 and "Traceback" not in h.reply()["error"]


def test_routes_refuse_the_ai(env, monkeypatch):
    for body in ({"name": "X", "actor": "ai"},):
        _handled, h = _call(env, monkeypatch, "POST", "/api/persona/personas", body)
        assert h.status == 403
    _handled, h = _call(env, monkeypatch, "POST", "/api/persona/personas?actor=ai", {"name": "X"})
    assert h.status == 403
    assert store.list_personas(env.relay) == []


def test_routes_person_only(env, monkeypatch):
    """Every family the persona routes answer is walled off from the AI's tools (the
    two lists held equal), and the wall still names /api/personalities as itself."""
    from server.engine_rebuild.confinement.person_only_routes import (
        PERSON_ONLY_ROUTES, person_only_route_for,
    )
    from server import routes
    from server.routes import persona as route
    walled = {r[len(route.PREFIX):] for r in PERSON_ONLY_ROUTES if r.startswith(route.PREFIX)}
    assert walled == set(route.ROUTE_HEADS)
    for head in route.ROUTE_HEADS:
        assert person_only_route_for(f"/api/persona/{head}/x/y") == f"/api/persona/{head}"
    assert person_only_route_for("/api/personalities/calm") == "/api/personalities"
    # one dispatch row per family, GET and POST, and no bare /api/persona/ row (its
    # prefix would label /api/personalities as this module's in the wall)
    for table in (routes._GET_DISPATCH, routes._POST_DISPATCH):
        rows = {p for p, m in table if m is route}
        assert rows == {route.PREFIX + h for h in route.ROUTE_HEADS}
    # a head the module does not own is not answered by it
    handled, _h = _call(env, monkeypatch, "GET", "/api/persona/elsewhere")
    assert handled is False


def test_routes_no_relay(env, monkeypatch):
    from server import routes
    from server.routes.shared_state import state
    monkeypatch.setattr(state, "relay_dir", "")
    h = _Handler("/api/persona/personas")
    assert routes.dispatch_get(h) and h.status == 503


def test_start_runs_move_only_when_asked(tmp_path, monkeypatch):
    """The background start moves files only for the real server (persona_move=True)."""
    from server import background_services as bg
    monkeypatch.delenv(bg.PERSONA_MOVE_SWITCH, raising=False)   # persona-movefix: the person's IDE
    monkeypatch.setattr(bg, "start_search_and_music", lambda *a, **k: None)
    monkeypatch.setattr(bg, "start_skill_ecosystem", lambda *a, **k: None)
    calls = []
    monkeypatch.setattr(migrate, "run", lambda relay, profiles: calls.append((relay, profiles)))
    manager = SimpleNamespace(list_agents=lambda **_: [{"id": "mk-01", "name": "Banyan"}])
    for flag in (False, True):
        bg.start_after_listen(str(tmp_path), str(tmp_path), str(tmp_path), str(tmp_path),
                              agent_manager=lambda _relay: manager, model_list_timer=False,
                              persona_move=flag).join(30)
    assert calls == [(str(tmp_path), {"mk-01": "Banyan"})]


# ===========================================================================
# Part b1 fix1 -- the spec review's findings (plan: "Inputs and their classes
# (part b1 fix1)"; every cell is a test under the name the cell gives)
# ===========================================================================

GONE_WORDS = "Banyan's dreams were deleted. Make Scout's dreams its own to keep writing."


def _gone_share(env):
    """Scout shares Banyan's dreams; Banyan is deleted; mk-01 uses Scout."""
    _shared_dreams(env)
    token = store.delete_persona(env.relay, "banyan")
    places.bind(env.relay, "mk-01", "scout")
    return token


def _tree(root: Path) -> dict:
    """Every file and folder under *root*, with each file's bytes."""
    if not root.exists():
        return {}
    return {str(p.relative_to(root)): (p.read_bytes() if p.is_file() else None)
            for p in root.rglob("*")}


# --- F2: a write through a shared part whose source is gone --------------------

def test_gone_source_never_written(env):
    _gone_share(env)
    ghost = env.home / "personas" / "banyan"
    assert _refused(parts.append_dreams, env.relay, "scout", "more") == GONE_WORDS
    assert not ghost.exists()
    for by_ai in (True, False):                          # the AI's save and the person's
        with pytest.raises(mstore.MakeupRefused) as caught:
            mstore.write_doc(env.relay, "mk-01", "dreams", "x", by_ai=by_ai)
        assert str(caught.value) == GONE_WORDS
        assert not ghost.exists()
    with pytest.raises(mstore.MakeupRefused):
        mstore.undo_ai_edit(env.relay, "mk-01", "dreams")
    assert _refused(parts.open_part, env.relay, "scout", "dreams")
    assert not ghost.exists()
    assert mstore.read_doc(env.relay, "mk-01", "dreams") == ""    # a read makes nothing
    assert not ghost.exists()
    # the neighbour: Scout's own soul still saves, and Make it its own lets dreams write
    mstore.write_doc(env.relay, "mk-01", "soul", "Still mine.")
    assert (env.home / "personas" / "scout" / "SOUL.md").read_text(encoding="utf-8") == "Still mine."
    parts.make_own(env.relay, "scout", "dreams")
    parts.append_dreams(env.relay, "scout", "more")
    assert not ghost.exists()


def test_gone_write_words_when_persona_missing(env):
    """A profile bound to a persona the home does not have: writes refused, no folder."""
    _new(env, "Scout")
    places.bind(env.relay, "mk-01", "scout")
    store.delete_persona(env.relay, "scout")
    places.bind(env.relay, "mk-01", "scout")               # e.g. a moved home (F4)
    with pytest.raises(mstore.MakeupRefused) as caught:
        mstore.write_doc(env.relay, "mk-01", "soul", "x")
    assert str(caught.value) == parts.missing_persona_words("scout")
    assert not (env.home / "personas" / "scout").exists()


def test_undo_delete_after_gone_write(env):
    token = _gone_share(env)
    _refused(parts.append_dreams, env.relay, "scout", "more")
    with pytest.raises(mstore.MakeupRefused):
        mstore.write_doc(env.relay, "mk-01", "dreams", "x", by_ai=True)
    back = store.undo_delete(env.relay, token["trash"])
    assert back["id"] == "banyan" and back["name"] == "Banyan"
    assert (env.home / "personas" / "banyan" / "DREAMS.md").read_text(encoding="utf-8") == "Grow wide."
    assert store.get_persona(env.relay, "scout")["parts"]["dreams"]["state"] == "ok"
    # an empty folder left by an older build does not shadow it either
    token = store.delete_persona(env.relay, "banyan")
    (env.home / "personas" / "banyan").mkdir()
    assert store.undo_delete(env.relay, token["trash"])["id"] == "banyan"
    # ...but a folder with something in it is never removed: the deleted one comes back as (2)
    token = store.delete_persona(env.relay, "banyan")
    (env.home / "personas" / "banyan").mkdir()
    (env.home / "personas" / "banyan" / "note.txt").write_text("x", encoding="utf-8")
    assert store.undo_delete(env.relay, token["trash"])["id"] == "banyan-2"


def test_gone_source_ai_save_refused(env):
    _gone_share(env)
    results = []
    barrier = threading.Barrier(2)

    def ai_save():
        barrier.wait()
        try:
            mstore.write_doc(env.relay, "mk-01", "dreams", "AI text", by_ai=True)
            results.append("written")
        except mstore.MakeupRefused as refused:
            results.append(str(refused))

    def append():
        barrier.wait()
        try:
            parts.append_dreams(env.relay, "scout", "appended")
            results.append("written")
        except PersonaRefused as refused:
            results.append(str(refused))
    threads = [threading.Thread(target=ai_save), threading.Thread(target=append)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)
    assert results == [GONE_WORDS, GONE_WORDS]
    assert not (env.home / "personas" / "banyan").exists()


# --- F3: Copy of and Make it its own never lose the persona's own files ---------

def _two(env):
    _new(env, "Banyan")
    _new(env, "Scout")
    (env.home / "personas" / "banyan" / "SOUL.md").write_text("Banyan soul.", encoding="utf-8")
    return env.home / "personas" / "scout"


def test_copy_into_empty(env):
    scout = _two(env)
    assert not (scout / "SOUL.md").exists()
    token = parts.copy_part(env.relay, "scout", "soul", "banyan")
    assert (scout / "SOUL.md").read_text(encoding="utf-8") == "Banyan soul."
    assert token["words"] == "Copied Banyan's soul. Undo"            # nothing of its own to keep
    view = store.get_persona(env.relay, "scout")["parts"]["soul"]
    assert view["source"] == "copy" and view["of"] == "banyan"
    parts.undo_copy(env.relay, token)
    assert not (scout / "SOUL.md").exists()                          # as it was: no soul yet
    assert store.get_persona(env.relay, "scout")["parts"]["soul"]["source"] == "own"


def test_copy_keeps_old_soul(env, monkeypatch):
    scout = _two(env)
    (scout / "SOUL.md").write_text("Scout's own soul.", encoding="utf-8")
    token = parts.copy_part(env.relay, "scout", "soul", "banyan")
    assert token["words"] == "Copied Banyan's soul. Your old soul is kept -- Undo"
    assert (scout / "SOUL.md").read_text(encoding="utf-8") == "Banyan soul."
    view = parts.undo_copy(env.relay, token)
    assert (scout / "SOUL.md").read_text(encoding="utf-8") == "Scout's own soul."
    assert view["parts"]["soul"]["source"] == "own"
    # the route answers with the words and the token, and Undo takes the token
    from server.routes import persona as route  # noqa: F401
    h = _call(env, monkeypatch, "POST", "/api/persona/personas/scout/part",
              {"part": "soul", "source": "copy", "with": "banyan"})[1]
    reply = h.reply()
    assert h.status == 200 and reply["words"].startswith("Copied Banyan's soul.")
    h = _call(env, monkeypatch, "POST", "/api/persona/undo", {"undo": reply["undo"]})[1]
    assert h.status == 200 and (scout / "SOUL.md").read_text(encoding="utf-8") == "Scout's own soul."


def test_copy_undo_once(env):
    scout = _two(env)
    (scout / "SOUL.md").write_text("Scout's own soul.", encoding="utf-8")
    token = parts.copy_part(env.relay, "scout", "soul", "banyan")
    parts.undo_copy(env.relay, token)
    after_first = _tree(scout)
    assert _refused(parts.undo_copy, env.relay, token) == store.UNDO_GONE
    assert _tree(scout) == after_first
    for bad in ("../../x", "20261203T000000000000Z/../..", 7):       # never a path
        assert _refused(parts.undo_copy, env.relay, dict(token, kept=bad)) == store.UNDO_GONE


def _page(diary: Path, day: str, text: str) -> Path:
    page = diary / day[:4] / day[5:7] / f"{day}.md"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(text, encoding="utf-8")
    return page


def test_diary_copy_keeps_all_pages(env):
    scout = _two(env)
    bdiary = env.home / "personas" / "banyan" / "diary"
    for i in range(1000):
        day = date.fromordinal(date(2020, 1, 1).toordinal() + i).isoformat()
        _page(bdiary, day, f"## 09:00 -- Banyan\n\nday {i}\n\n")
    own = {d: _page(scout / "diary", d, f"## 08:00 -- Scout\n\nmine {d}\n\n").read_bytes()
           for d in ("2019-05-01", "2019-05-02", "2019-05-03")}
    parts.copy_part(env.relay, "scout", "diary", "banyan")
    pages = list((scout / "diary").rglob("*.md"))
    assert len(pages) == 1003
    for d, data in own.items():
        assert (scout / "diary" / d[:4] / d[5:7] / f"{d}.md").read_bytes() == data


def test_diary_same_date_both_kept(env):
    scout = _two(env)
    _page(env.home / "personas" / "banyan" / "diary", "2026-12-01", "## 10:00 -- Banyan\n\ntheirs\n\n")
    mine = _page(scout / "diary", "2026-12-01", "## 09:00 -- Scout\n\nmine\n\n")
    before = mine.read_bytes()
    token = parts.copy_part(env.relay, "scout", "diary", "banyan")
    text = mine.read_text(encoding="utf-8")
    assert text.startswith("## 09:00 -- Scout\n\nmine\n\n")
    assert "## 10:00 -- Banyan (copied from Banyan)\n\ntheirs" in text
    parts.undo_copy(env.relay, token)
    assert mine.read_bytes() == before
    # Make it its own of a shared diary keeps a same-date page the same way
    parts.set_part(env.relay, "scout", "diary", "shared", "banyan")
    token = parts.make_own(env.relay, "scout", "diary")
    assert "theirs" in mine.read_text(encoding="utf-8") and "mine" in mine.read_text(encoding="utf-8")
    parts.undo_copy(env.relay, token)
    assert mine.read_bytes() == before
    assert store.get_persona(env.relay, "scout")["parts"]["diary"]["source"] == "shared"


def test_copy_crash_keeps_own(env, monkeypatch):
    scout = _two(env)
    bdiary = env.home / "personas" / "banyan" / "diary"
    for d in ("2026-12-01", "2026-12-02", "2026-12-03"):
        _page(bdiary, d, f"## 10:00 -- Banyan\n\n{d}\n\n")
        _page(scout / "diary", d, f"## 09:00 -- Scout\n\nmine {d}\n\n")
    (scout / "SOUL.md").write_text("Scout's own soul.", encoding="utf-8")
    before = _tree(scout / "diary")
    soul_before = (scout / "SOUL.md").read_bytes()
    calls = {"n": 0}
    real = parts.append_text

    def flaky(page, entry):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("power cut")
        return real(page, entry)
    monkeypatch.setattr(parts, "append_text", flaky)
    assert _refused(parts.copy_part, env.relay, "scout", "diary", "banyan") == store.WRITE_FAILED
    assert _tree(scout / "diary") == before                       # put back whole
    assert store.get_persona(env.relay, "scout")["parts"]["diary"]["source"] == "own"

    def broken(path, text, **kw):
        raise OSError("disk full")
    monkeypatch.setattr(parts._mstore, "atomic_write_text", broken)
    assert _refused(parts.copy_part, env.relay, "scout", "soul", "banyan") == store.WRITE_FAILED
    assert (scout / "SOUL.md").read_bytes() == soul_before


# --- F1: the move's dry run -------------------------------------------------------

def test_dry_run_nothing(env):
    plan = migrate.plan(env.relay, {})
    assert plan["state"] == "nothing" and plan["words"] == migrate.NOTHING_WORDS
    assert plan["files"] == []


def test_dry_run_torn_named(env):
    relay = _old_store(env, personalities="{torn")
    before = _tree(env.tmp)
    plan = migrate.plan(env.relay, {"mk-01": "Banyan"})
    assert any("personalities.json could not be read" in s for s in plan["unreadable"])
    assert _tree(env.tmp) == before
    assert relay.is_dir()


def test_dry_run_lists_all(env):
    lib = {"version": 1, "personalities": [
        {"id": f"p-{i}", "name": f"P {i}", "description": "", "text": f"t{i}",
         "enabled": True, "locked": False} for i in range(20)]}
    _old_store(env, personalities=lib)
    plan = migrate.plan(env.relay, {})
    listed = {Path(f["to"]).stem for f in plan["files"] if f["what"] == "personality"}
    assert listed == {f"p-{i}" for i in range(20)}


def test_dry_run_names(env):
    _old_store(env)
    plan = migrate.plan(env.relay, {"mk-01": "Banyan"})
    assert {"profile": "mk-01", "name": "Banyan", "id": "banyan"} in plan["personas"]
    _new(env, "Banyan")                                              # the name is taken now
    plan = migrate.plan(env.relay, {"mk-01": "Banyan"})
    assert {"profile": "mk-01", "name": "Banyan (2)", "id": "banyan-2"} in plan["personas"]


def test_dry_run_after_move(env):
    _old_store(env)
    migrate.run(env.relay, {"mk-01": "Banyan"})
    plan = migrate.plan(env.relay, {"mk-01": "Banyan"})
    assert plan["state"] == "already_moved" and plan["words"] == migrate.ALREADY_MOVED_WORDS
    assert plan["files"] == []


def test_dry_run_while_moving(env):
    _old_store(env)
    with migrate._RUN_LOCK:
        assert _refused(migrate.plan, env.relay, {}) == migrate.MOVING_WORDS
    assert migrate.plan(env.relay, {})["state"] == "would_move"     # the neighbour


def test_dry_run_writes_nothing(env):
    _old_store(env)
    before = _tree(env.tmp)
    plan = migrate.plan(env.relay, {"mk-01": "Banyan"})
    assert plan["state"] == "would_move"
    assert _tree(env.tmp) == before
    journal = migrate.run(env.relay, {"mk-01": "Banyan"})        # the plan is what the move did
    assert sorted(f["to"] for f in plan["files"]) == sorted(
        str(env.home / i["dst"]) for i in journal["items"] if i["what"] != "persona")


def test_dry_run_words(env, monkeypatch):
    _old_store(env)
    plan = migrate.plan(env.relay, {"mk-01": "Banyan"}, today=date(2026, 12, 4))
    assert plan["backup"] == "backup-2026-12-04" and plan["count"] == 8
    assert plan["words"] == f"Would move 8 files to {env.home}; backup backup-2026-12-04"
    sources = {f["from"] for f in plan["files"]}
    assert "makeup/mk-01/soul.md" in sources and "personalities.json" in sources
    # the person-only route answers it, and the AI is refused
    monkeypatch.setattr(migrate, "profiles_from", lambda _m: {"mk-01": "Banyan"})
    h = _call(env, monkeypatch, "GET", "/api/persona/dryrun")[1]
    assert h.status == 200 and h.reply()["plan"]["count"] == 8
    h = _call(env, monkeypatch, "POST", "/api/persona/dryrun", {"actor": "ai"})[1]
    assert h.status == 403
    from server.engine_rebuild.confinement.person_only_routes import person_only_route_for
    assert person_only_route_for("/api/persona/dryrun") == "/api/persona/dryrun"


# --- F5, F6, F7, F8, F10 ---------------------------------------------------------

def _stop_after(monkeypatch, n):
    count = {"n": 0}

    def stop(_item):
        count["n"] += 1
        if count["n"] == n:
            raise OSError("power cut")
    monkeypatch.setattr(migrate, "_after_item", stop)


def test_resume_never_binds_persons_own(env, monkeypatch):
    _old_store(env)
    _stop_after(monkeypatch, 1)                     # after the orphan's persona folder
    assert migrate.run(env.relay, {"mk-01": "Banyan"})["state"] == "running"
    monkeypatch.setattr(migrate, "_after_item", None)
    mine = _new(env, "Banyan")                      # the person makes Banyan meanwhile
    (env.home / "personas" / "banyan" / "SOUL.md").write_text("My Banyan.", encoding="utf-8")
    done = migrate.run(env.relay, {"mk-01": "Banyan"})
    assert done["state"] == "done"
    assert places.bound_persona(env.relay, "mk-01") == "banyan-2"
    assert (env.home / "personas" / "banyan-2" / "SOUL.md").read_text(encoding="utf-8") == "Calm and steady."
    assert (env.home / "personas" / "banyan" / "SOUL.md").read_text(encoding="utf-8") == "My Banyan."
    assert "Banyan was taken by a persona you made, so the moved one is Banyan (2)." in done["words"]
    assert mine["id"] == "banyan"
    migrate.undo(env.relay)
    assert (env.home / "personas" / "banyan" / "SOUL.md").read_text(encoding="utf-8") == "My Banyan."
    assert not (env.home / "personas" / "banyan-2").exists()


def test_move_undo_only_its_own(env):
    _old_store(env)
    migrate.run(env.relay, {"mk-01": "Banyan"})
    # the person deletes the moved Banyan and makes their own with the same name
    store.delete_persona(env.relay, "banyan")
    _new(env, "Banyan")
    (env.home / "personas" / "banyan" / "SOUL.md").write_text("Mine now.", encoding="utf-8")
    journal = migrate.undo(env.relay)
    assert (env.home / "personas" / "banyan" / "SOUL.md").read_text(encoding="utf-8") == "Mine now."
    orphan = next(i["id"] for i in journal["items"] if i["what"] == "persona" and i["id"] != "banyan")
    assert not (env.home / "personas" / orphan).exists()           # its own folder still goes


def test_torn_journal_resumes(env, monkeypatch):
    _old_store(env)
    _stop_after(monkeypatch, 5)
    assert migrate.run(env.relay, {"mk-01": "Banyan"})["state"] == "running"
    monkeypatch.setattr(migrate, "_after_item", None)
    journal_path = Path(env.relay) / "persona" / "migration.json"
    journal_path.write_text("{torn", encoding="utf-8")
    done = migrate.run(env.relay, {"mk-01": "Banyan"})
    assert done["state"] == "done"
    personas = sorted(p.name for p in (env.home / "personas").iterdir() if p.name != ".trash")
    assert personas == ["banyan", "id-0123456789abcdef"]           # no "(2)" duplicates
    for sub in ("roles", "personalities"):
        assert not [p for p in (env.home / sub).glob("*-2.md")]
    assert places.bound_persona(env.relay, "mk-01") == "banyan"
    assert list(journal_path.parent.glob("migration.json.torn-*"))  # the torn one kept
    migrate.undo(env.relay)                                         # and Undo still knows it all
    assert places.bound_persona(env.relay, "mk-01") is None
    assert not (env.home / "personas" / "banyan").exists()


def test_save_keeps_flags(env):
    _old_store(env, personalities={"version": 1, "personalities": [
        {"id": "quiet", "name": "Quiet", "description": "", "text": "Hush.",
         "enabled": False, "locked": False}]})
    migrate.run(env.relay, {})
    library.save_entry(env.relay, "personalities", {"name": "Quiet", "text": "Hush now."}, eid="quiet")
    meta, body = library.parse_md((env.home / "personalities" / "quiet.md").read_text(encoding="utf-8"))
    assert meta.get("enabled") == "false" and body == "Hush now."
    library.save_entry(env.relay, "personalities", {"name": "Quiet", "text": "x", "enabled": True},
                       eid="quiet")
    meta, _b = library.parse_md((env.home / "personalities" / "quiet.md").read_text(encoding="utf-8"))
    assert "enabled" not in meta                                   # on is the default


def test_locked_personality_refused(env):
    _old_store(env)
    migrate.run(env.relay, {})
    path = env.home / "personalities" / "straight-talker.md"
    before = path.read_bytes()
    words = _refused(library.save_entry, env.relay, "personalities",
                     {"name": "Straight talker", "text": "Be gentle."}, eid="straight-talker")
    assert words == mstore.personality_locked("Straight talker")
    assert path.read_bytes() == before
    # unlocking alone is allowed, then it can be edited
    library.save_entry(env.relay, "personalities",
                       {"name": "Straight talker", "text": "Be direct.", "locked": False},
                       eid="straight-talker")
    library.save_entry(env.relay, "personalities", {"name": "Straight talker", "text": "Be gentle."},
                       eid="straight-talker")
    meta, body = library.parse_md(path.read_text(encoding="utf-8"))
    assert body == "Be gentle." and meta.get("enabled") == "false" and "locked" not in meta


def test_move_undo_includes_roles_move(env):
    _old_store(env)
    migrate.run(env.relay, {})
    library.save_entry(env.relay, "roles", {"name": "Later role", "text": "mine"})   # not the move's
    library.move_roles_to_personalities(env.relay, ["game_developer", "later-role"])
    assert (env.home / "personalities" / "game_developer.md").is_file()
    migrate.undo(env.relay)
    assert not (env.home / "personalities" / "game_developer.md").exists()
    assert not (env.home / "roles" / "game_developer.md").exists()
    assert (env.home / "personalities" / "later-role.md").is_file()      # the person's own stays


def test_reveal_args_windows():
    from server.routes import persona as route
    path = r"C:\Users\Al Fig\HyperRelay\personas\a, b\SOUL.md"
    assert route.reveal_command(path, "win32") == f'explorer /select,"{path}"'
    assert route.reveal_command("/x y/a,b.md", "darwin") == ["open", "-R", "/x y/a,b.md"]
    assert route.reveal_command("/x y/a,b.md", "linux") == ["xdg-open", "/x y"]
    with pytest.raises(PersonaRefused):
        route.reveal_command('C:\\a"b\\SOUL.md', "win32")              # a quote never closes it


def test_moved_home_names_lost_bindings(env, monkeypatch):
    """F4: a moved home leaves profiles bound to ids it does not have; the answer says so."""
    _new(env, "Banyan")
    places.bind(env.relay, "mk-01", "banyan")
    places.set_home(env.relay, str(env.tmp / "elsewhere"))
    h = _call(env, monkeypatch, "GET", "/api/persona/personas")[1]
    lost = h.reply()["lost"]
    assert lost == [{"agent_id": "mk-01", "persona": "banyan",
                     "words": store.lost_binding_words("banyan", str(env.tmp / "elsewhere"))}]
    places.set_home(env.relay, str(env.home))
    assert _call(env, monkeypatch, "GET", "/api/persona/personas")[1].reply()["lost"] == []


# --- the test home wall (SUPERVISOR 2026-12-03: test servers moved sample roles into ~/HyperRelay)


def test_tests_never_use_the_persons_home():
    from server.engine_rebuild.persona import places as _pl
    home = _pl.default_home()
    assert os.environ.get(_pl.HOME_ENV), "tests/conftest.py must set the test home"
    assert home != Path.home() / _pl.HOME_FOLDER_NAME


def test_default_home_is_the_persons_folder_when_unset(monkeypatch):
    from server.engine_rebuild.persona import places as _pl
    monkeypatch.delenv(_pl.HOME_ENV, raising=False)
    assert _pl.default_home() == Path.home() / _pl.HOME_FOLDER_NAME
    monkeypatch.setenv(_pl.HOME_ENV, "   ")
    assert _pl.default_home() == Path.home() / _pl.HOME_FOLDER_NAME
