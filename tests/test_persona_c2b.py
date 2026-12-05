"""persona part c2b -- Settings > Roles from the files, and the panel's per-chat pickers.

Plan: docs/PLANS/ide-chat-experience/2026-12-02-persona-redesign-the-who-it-is-panel.md
("persona-c2 -- roles as files, a persona and role per chat": its split note -- c2b is item
2 and item 3's pickers -- its Inputs table, and the "For c2b" line of "persona-c2a fix2").

The first half is the server: the role list after the move (the files, never roles.json),
a role made in the old Settings screen after the move (listed until the move brings it in,
then a file, never twice), and "Used by" counting chats. The second half drives the real
page (the real server.py on a port this PC hands out, its own relay folder and persona
home): Settings > Roles, and the Persona panel's "Use it in this chat" / "Make it
<model>'s usual" pickers at 1280 and 390 wide.

The c2 Inputs table's screen cells (the chat-pick row): reload -> test_pc2b_pick_survives_reload
(c2a's server half: test_pc2_pick_survives_reload); two devices -> test_pc2b_two_devices
(test_pc2_two_devices); save fails -> test_pc2b_pick_save_fails (test_pc2_pick_save_fails);
the words -> test_pc2b_pick_words (test_pc2_pick_words); a deleted pick said on the row ->
test_pc2b_pick_gone (test_pc2_pick_gone); none: the seat's then the profile's ->
test_pc2_read_order; torn -> test_pc2b_pick_torn (test_pc2_choice_torn).
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from server.engine_rebuild.persona import library, migrate, places
from server.engine_rebuild.persona import role_catalogue
from server.engine_rebuild.persona import store as pstore
from server.routes import shared_state as _shared_state

REPO = Path(__file__).resolve().parents[1]
TESTS = str(REPO / "tests")
OWNER = "pc2b-owner"


# ---------------------------------------------------------------------------
# The server half: fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def env(tmp_path, monkeypatch):
    relay = tmp_path / "relay"
    relay.mkdir(parents=True)
    monkeypatch.setattr(places, "default_home", lambda: tmp_path / "default-home")
    home = tmp_path / "home"
    places.set_home(str(relay), str(home))
    proj = tmp_path / "proj"
    chats = proj / "chats"
    chats.mkdir(parents=True)
    for n in (1, 2, 3):
        (chats / f"c{n}.json").write_text(json.dumps({"chat_uuid": f"u{n}", "messages": []}),
                                          encoding="utf-8")
    st = _shared_state.state
    monkeypatch.setattr(st, "relay_dir", str(relay), raising=False)
    monkeypatch.setattr(st, "chats_dir", str(chats), raising=False)
    monkeypatch.setattr(st, "active_project_root", str(proj), raising=False)
    return SimpleNamespace(tmp=tmp_path, relay=str(relay), home=home, proj=proj, chats=chats)


def _roles_json(env, roles: dict) -> None:
    (Path(env.relay) / "roles.json").write_text(json.dumps(roles), encoding="utf-8")


def _old_add(env, rid, name, text="Words."):
    """A role made in the old Settings screen: written into roles.json only."""
    path = Path(env.relay) / "roles.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    data[rid] = {"name": name, "system_instruction": text}
    path.write_text(json.dumps(data), encoding="utf-8")


def _listed(env) -> dict:
    return {e["id"]: e for e in role_catalogue.entries(env.relay, str(env.proj))}


def _rfile(env, rid) -> Path:
    return env.home / "roles" / f"{rid}.md"


class _Handler:
    def __init__(self, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else b""
        self.path = path
        self.headers = {"Content-Length": str(len(data))}
        import io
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


def _call(verb, path, body=None):
    from server import routes
    h = _Handler(path, body)
    handled = {"GET": routes.dispatch_get, "POST": routes.dispatch_post}[verb](h)
    assert handled
    return h


def _real_manager(env, monkeypatch):
    from server.agent_manager import AgentManager
    manager = AgentManager(env.relay)
    monkeypatch.setattr(_shared_state.state, "get_agent_manager", lambda *_a, **_k: manager,
                        raising=False)
    return manager


# ---------------------------------------------------------------------------
# Item 1 -- the list is the files once the move is done
# ---------------------------------------------------------------------------

def test_pc2b_list_from_files_after_move(env, monkeypatch):
    """After the move, Settings > Roles (GET /api/roles ``library``) lists the files: a moved
    role shows its FILE's name, and one whose file was deleted stays gone even though the
    old roles.json (the move's backup) still has it."""
    _roles_json(env, {"coder": {"name": "Coder", "system_instruction": "Code."},
                      "scribe": {"name": "Scribe", "system_instruction": "Write."}})
    assert migrate.run(env.relay, {})["state"] == "done"
    got = _listed(env)
    assert got["coder"]["source"] == "user" and got["coder"]["path"].endswith("coder.md")
    # the old store changes under the files (a stale tab of the old screen): not read
    _roles_json(env, {"coder": {"name": "Coder OLD", "system_instruction": "Code."},
                      "scribe": {"name": "Scribe", "system_instruction": "Write."}})
    assert _listed(env)["coder"]["name"] == "Coder"
    library.delete_entry(env.relay, "roles", "scribe")
    assert "scribe" not in _listed(env)
    _real_manager(env, monkeypatch)
    reply = _call("GET", "/api/roles").reply()
    ids = {e["id"]: e for e in reply["library"]}
    assert "scribe" not in ids and ids["coder"]["name"] == "Coder"
    assert ids["reviewer"]["read_only"] is True and ids["reviewer"]["source"] == "builtin"


def test_pc2b_builtin_words(env, monkeypatch):
    """The route carries the words a built-in row says, and the move's state for the
    words of a role not moved yet."""
    _real_manager(env, monkeypatch)
    reply = _call("GET", "/api/roles").reply()
    assert reply["builtin_words"] == "Built-in role -- read only. Duplicate to edit."
    assert reply["move_state"] == "not_started"


# ---------------------------------------------------------------------------
# Item 2 -- a role made in the old screen after the move is never hidden
# ---------------------------------------------------------------------------

def test_pc2b_old_screen_role_listed_then_brought(env):
    """A role that exists only in roles.json after the move (made in the old screen) is
    listed until the move brings it in; the next start (migrate.run) makes its file in
    adopt mode; then it is listed once, from the file, and never brought twice."""
    _roles_json(env, {"coder": {"name": "Coder", "system_instruction": "Code."}})
    migrate.run(env.relay, {})
    _old_add(env, "fresh", "Fresh one", "Fresh words.")
    got = _listed(env)
    assert got["fresh"]["source"] == "old" and got["fresh"]["name"] == "Fresh one"
    journal = migrate.run(env.relay, {})          # the next start
    assert journal["state"] == "done"
    assert _rfile(env, "fresh").is_file()
    assert "Fresh words." in _rfile(env, "fresh").read_text(encoding="utf-8")
    got = role_catalogue.entries(env.relay, str(env.proj))
    assert [e["source"] for e in got if e["id"] == "fresh"] == ["user"]
    migrate.run(env.relay, {})
    assert sorted(p.name for p in (env.home / "roles").iterdir()) == ["coder.md", "fresh.md"]
    # a brought role deleted afterwards stays deleted (the journal saw it)
    library.delete_entry(env.relay, "roles", "fresh")
    migrate.run(env.relay, {})
    assert "fresh" not in _listed(env) and not _rfile(env, "fresh").exists()


def test_pc2b_bring_reuses_identical_file(env):
    """Adopt mode: a file that already holds exactly what the bring would write (a bring
    stopped after its file, before its record) is reused, never a second copy."""
    _roles_json(env, {"coder": {"name": "Coder", "system_instruction": "Code."}})
    migrate.run(env.relay, {})
    _old_add(env, "fresh", "Fresh one", "Fresh words.")
    brought = migrate.bring_new_roles(env.relay)
    assert [b["id"] for b in brought] == ["fresh"]
    journal = json.loads((Path(env.relay) / places.SETTINGS_DIR / "migration.json")
                         .read_text(encoding="utf-8"))
    journal["items"] = [i for i in journal["items"] if i.get("id") != "fresh"]
    (Path(env.relay) / places.SETTINGS_DIR / "migration.json").write_text(
        json.dumps(journal), encoding="utf-8")
    assert [b["dst"] for b in migrate.bring_new_roles(env.relay)] == ["roles/fresh.md"]
    assert not (env.home / "roles" / "fresh-2.md").exists()


def test_pc2b_bring_keeps_the_persons_file(env):
    """A file the person made at the same id with other words is never written over: the
    old-screen role takes the next free name (the move's own rule)."""
    _roles_json(env, {"coder": {"name": "Coder", "system_instruction": "Code."}})
    migrate.run(env.relay, {})
    library.save_entry(env.relay, "roles", {"name": "Mine", "text": "my words"}, eid="fresh")
    _old_add(env, "fresh", "Fresh one", "Fresh words.")
    migrate.bring_new_roles(env.relay)
    assert "my words" in _rfile(env, "fresh").read_text(encoding="utf-8")
    assert "Fresh words." in (env.home / "roles" / "fresh-2.md").read_text(encoding="utf-8")


def test_pc2b_bring_builtin_name_is_mine(env):
    """An old-screen role with a built-in's id comes in as "<name> (mine)"."""
    migrate.run(env.relay, {})                    # nothing to move: done, no home recorded
    _old_add(env, "reviewer", "Reviewer", "Mine.")
    brought = migrate.bring_new_roles(env.relay)
    assert [b["dst"] for b in brought] == ["roles/reviewer-mine.md"]
    assert _listed(env)["reviewer-mine"]["name"] == "Reviewer (mine)"


def test_pc2b_bring_not_before_or_after_undo(env):
    """Before the move and after its Undo nothing is brought (the old store is in force,
    and the list shows its roles as before); Undo trashes what a bring made."""
    _roles_json(env, {"coder": {"name": "Coder", "system_instruction": "Code."}})
    assert migrate.bring_new_roles(env.relay) == []
    migrate.run(env.relay, {})
    _old_add(env, "fresh", "Fresh one")
    migrate.bring_new_roles(env.relay)
    migrate.undo(env.relay)
    assert not _rfile(env, "fresh").exists()
    assert migrate.bring_new_roles(env.relay) == []
    assert _listed(env)["fresh"]["source"] == "old"


def test_pc2b_bring_torn_roles_json(env):
    """A torn roles.json after the move: nothing brought, nothing raised."""
    migrate.run(env.relay, {})
    (Path(env.relay) / "roles.json").write_text("{not json", encoding="utf-8")
    assert migrate.bring_new_roles(env.relay) == []
    assert "fresh" not in _listed(env)


def test_pc2b_old_route_add_is_brought(env, monkeypatch):
    """A stale tab of the old screen adding through /api/roles/manage after the move: the
    role is brought into the files at once."""
    _real_manager(env, monkeypatch)
    _roles_json(env, {"coder": {"name": "Coder", "system_instruction": "Code."}})
    migrate.run(env.relay, {})
    h = _call("POST", "/api/roles/manage", {"action": "add", "role_id": "late",
                                            "role": {"name": "Late", "system_instruction": "L."}})
    assert h.status == 200, h.reply()
    assert _rfile(env, "late").is_file()
    assert _listed(env)["late"]["source"] == "user"


# ---------------------------------------------------------------------------
# Item 3 (server half) -- "Used by" counts chats
# ---------------------------------------------------------------------------

def _pick(env, chat, **fields):
    from server import chat_model_choice as cmc
    cmc.write_choice(str(env.chats), chat, OWNER, **fields)


def test_pc2b_chats_using(env, monkeypatch):
    """Each chat that picked a persona or role counts once (the chat's own pick, or the
    seat override's while it is on); a deleted chat and a chat made again under the same
    name never count."""
    scout = pstore.create_persona(env.relay, "Scout")["id"]
    _pick(env, "c1.json", persona=scout, role="reviewer")
    _pick(env, "c2.json", persona=scout)
    from server import chat_model_choice as cmc
    cmc.write_choice(str(env.chats), "c2.json", "other-seat", persona=scout)
    cmc.write_choice(str(env.chats), "c3.json", OWNER, seat_on=True, seat_role="reviewer")
    got = role_catalogue.chats_using(str(env.chats))
    assert got == {"persona": {scout: 2}, "role": {"reviewer": 2}}
    # c3's override switched off: its pick is kept but not in force
    cmc.write_choice(str(env.chats), "c3.json", OWNER, seat_on=False)
    assert role_catalogue.chats_using(str(env.chats))["role"] == {"reviewer": 1}
    # c2 deleted, then a new chat made under the same name: neither counts its old pick
    (env.chats / "c2.json").unlink()
    assert role_catalogue.chats_using(str(env.chats))["persona"] == {scout: 1}
    (env.chats / "c2.json").write_text(json.dumps({"chat_uuid": "new", "messages": []}),
                                       encoding="utf-8")
    assert role_catalogue.chats_using(str(env.chats))["persona"] == {scout: 1}
    _real_manager(env, monkeypatch)
    assert _call("GET", "/api/roles").reply()["chats_using"]["persona"] == {scout: 1}


def test_pc2b_chats_using_edges(env):
    """No chats folder, a torn choice file, and a huge folder: counted without a raise."""
    assert role_catalogue.chats_using("") == {"persona": {}, "role": {}}
    assert role_catalogue.chats_using(str(env.tmp / "nope")) == {"persona": {}, "role": {}}
    _pick(env, "c1.json", role="reviewer")
    from server import chat_model_choice as cmc
    cmc.choice_file_path(str(env.chats), "c2.json").parent.mkdir(parents=True, exist_ok=True)
    cmc.choice_file_path(str(env.chats), "c2.json").write_text('{"role": torn', encoding="utf-8")
    assert role_catalogue.chats_using(str(env.chats))["role"] == {"reviewer": 1}


# ---------------------------------------------------------------------------
# persona-c2b fix1 (server half) -- nothing dropped: a role's icon and colour live in its
# file's front matter, the same choices as the old Roles screen
# ---------------------------------------------------------------------------

# The old screen's choices (master's roles-editor.js P20_ROLE_ICONS / P20_ROLE_COLORS),
# in its order: the parity this fix restores.
MASTER_ICONS = ["fa-robot", "fa-user-astronaut", "fa-sitemap", "fa-cube", "fa-masks-theater",
                "fa-database", "fa-code", "fa-bug", "fa-shield-halved", "fa-palette", "fa-pen-nib",
                "fa-music", "fa-magnifying-glass", "fa-brain", "fa-flask", "fa-book", "fa-gears",
                "fa-wand-magic-sparkles", "fa-bolt", "fa-fire", "fa-graduation-cap", "fa-microchip",
                "fa-terminal", "fa-network-wired", "fa-user-secret", "fa-hammer", "fa-rocket",
                "fa-lightbulb", "fa-chart-line", "fa-spider"]
MASTER_COLORS = ["text-gray-400", "text-red-400", "text-orange-400", "text-amber-400",
                 "text-yellow-400", "text-lime-400", "text-green-400", "text-emerald-400",
                 "text-teal-400", "text-cyan-400", "text-sky-400", "text-blue-400", "text-blue-500",
                 "text-indigo-400", "text-violet-400", "text-purple-400", "text-fuchsia-400",
                 "text-pink-400", "text-rose-400", "text-gray-500"]


def _coder_file(env, text="---\nname: Coder\ndescription: Writes code.\n---\n\nCode words.\n"):
    path = _rfile(env, "coder")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_pc2bf_looks_are_the_old_screens_choices():
    """The pickers offer exactly the old screen's 30 icons and 20 colours, each with a
    label (the picker's words) and a colour's swatch value."""
    assert [i["icon"] for i in library.ROLE_ICONS] == MASTER_ICONS
    assert [c["color"] for c in library.ROLE_COLORS] == MASTER_COLORS
    assert all(i["label"] for i in library.ROLE_ICONS)
    import re
    assert all(c["label"] and re.fullmatch(r"#[0-9a-f]{6}", c["hex"]) for c in library.ROLE_COLORS)


def test_pc2bf_looks_save_only_their_lines(env):
    """Saving the icon and colour changes those two front-matter lines only: the name,
    the description and the words stay as the person wrote them; a later full save (the
    AI's or the editor's) keeps them, and so does Duplicate."""
    path = _coder_file(env)
    library.save_entry(env.relay, "roles", {"icon": "fa-bug", "color": "text-red-400"}, eid="coder")
    text = path.read_text(encoding="utf-8")
    assert "icon: fa-bug" in text and "color: text-red-400" in text
    assert "name: Coder" in text and "description: Writes code." in text and text.endswith("Code words.\n")
    got = library.get_entry(env.relay, "roles", "coder")
    assert (got["icon"], got["color"]) == ("fa-bug", "text-red-400")
    library.save_entry(env.relay, "roles", {"icon": ""}, eid="coder")      # back to the usual icon
    assert "icon:" not in path.read_text(encoding="utf-8")
    assert "color: text-red-400" in path.read_text(encoding="utf-8")
    library.save_entry(env.relay, "roles", {"icon": "fa-flask"}, eid="coder")
    library.save_entry(env.relay, "roles", {"name": "Coder", "description": "", "text": "New words."}, eid="coder")
    text = path.read_text(encoding="utf-8")
    assert "icon: fa-flask" in text and "color: text-red-400" in text and "New words." in text
    dup = library.duplicate_entry(env.relay, "roles", "coder")
    assert (dup["icon"], dup["color"]) == ("fa-flask", "text-red-400")


def test_pc2bf_looks_refused(env):
    """An icon that is not an icon name, a colour not on the list, a built-in role, a role
    with no file of the person's (a project's, or one gone) and a torn file are each
    refused in words, nothing written."""
    path = _coder_file(env)
    before = path.read_text(encoding="utf-8")
    for bad in ({"icon": 'fa-bug" onload="x'}, {"icon": "bug"}, {"icon": 7},
                {"color": "text-chartreuse-900"}, {"color": "#ff0000"}):
        with pytest.raises(places.PersonaRefused) as err:
            library.save_entry(env.relay, "roles", bad, eid="coder")
        assert "list" in str(err.value), (bad, str(err.value))
    assert path.read_text(encoding="utf-8") == before
    with pytest.raises(places.PersonaRefused) as err:
        library.save_entry(env.relay, "roles", {"icon": "fa-bug"}, eid="reviewer")
    assert str(err.value) == library.BUILTIN_READ_ONLY
    with pytest.raises(places.PersonaRefused) as err:
        library.save_entry(env.relay, "roles", {"icon": "fa-bug"}, eid="team-qa")
    assert str(err.value) == library.NO_SUCH_ENTRY and not _rfile(env, "team-qa").exists()
    torn = _rfile(env, "torn")
    torn.write_text("---\nname: Torn\n\nWords.\n", encoding="utf-8")
    with pytest.raises(places.PersonaRefused) as err:
        library.save_entry(env.relay, "roles", {"icon": "fa-bug"}, eid="torn")
    assert "---" in str(err.value)
    assert torn.read_text(encoding="utf-8") == "---\nname: Torn\n\nWords.\n"


def test_pc2bf_looks_listed(env, monkeypatch):
    """The list carries each role's icon and colour: its file's; for a role the move made
    from roles.json, the old store's until the person picks one (the move wrote no icon
    line); a role not moved yet, the old store's; one never valid, none. GET /api/roles
    carries the choices for the pickers."""
    _roles_json(env, {"coder": {"name": "Coder", "system_instruction": "Code.", "icon": "fa-bug",
                                "color": "text-red-400"},
                      "scribe": {"name": "Scribe", "system_instruction": "W.", "icon": "fa-<b>",
                                 "color": "red"}})
    migrate.run(env.relay, {})
    _roles_json(env, {"coder": {"name": "Coder", "system_instruction": "Code.", "icon": "fa-bug",
                                "color": "text-red-400"},
                      "scribe": {"name": "Scribe", "system_instruction": "W."},
                      "fresh": {"name": "Fresh", "system_instruction": "F.", "icon": "fa-flask",
                                "color": "text-teal-400"}})
    got = _listed(env)
    assert (got["coder"]["icon"], got["coder"]["color"]) == ("fa-bug", "text-red-400")
    assert (got["scribe"]["icon"], got["scribe"]["color"]) == ("", "")
    assert got["fresh"]["source"] == "old" and got["fresh"]["icon"] == "fa-flask"
    assert (got["reviewer"]["icon"], got["reviewer"]["color"]) == ("", "")
    library.save_entry(env.relay, "roles", {"icon": "fa-code", "color": "text-blue-400"}, eid="coder")
    assert (_listed(env)["coder"]["icon"], _listed(env)["coder"]["color"]) == ("fa-code", "text-blue-400")
    _real_manager(env, monkeypatch)
    reply = _call("GET", "/api/roles").reply()
    assert [i["icon"] for i in reply["looks"]["icons"]] == MASTER_ICONS
    assert [c["color"] for c in reply["looks"]["colors"]] == MASTER_COLORS
    assert {e["id"]: e["icon"] for e in reply["library"]}["coder"] == "fa-code"


# ---------------------------------------------------------------------------
# persona-c2b fix2 -- the spec review's findings (server half)
# ---------------------------------------------------------------------------

CODER_LF = "---\nname: Coder\ndescription: Writes code.\n---\n\nCode words.\n  indented line\n\n\ttab\n"
CODER_CRLF = CODER_LF.replace("\n", "\r\n")


def _bytes_after(path: Path) -> bytes:
    return path.read_bytes()


def _body(raw: bytes) -> bytes:
    """The words: everything after the front matter's closing line."""
    marker = b"---"
    first = raw.index(marker)
    close = raw.index(marker, first + 3)
    return raw[raw.index(b"\n", close) + 1:]


def test_pc2bg_partial_save_keeps_words(env):
    """Item 2: a save that leaves out ``text`` keeps the role's words byte for byte -- name
    only, description only, name and icon -- for an LF and a CRLF file, through the route;
    the description and name it leaves out are kept too; a personality's too."""
    for raw in (CODER_LF, CODER_CRLF):
        path = _rfile(env, "coder")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw.encode("utf-8"))
        words = _body(path.read_bytes())
        library.save_entry(env.relay, "roles", {"name": "Coder Two"}, eid="coder")
        assert _body(path.read_bytes()) == words
        assert b"name: Coder Two" in path.read_bytes() and b"description: Writes code." in path.read_bytes()
        library.save_entry(env.relay, "roles", {"description": "Writes tests."}, eid="coder")
        assert _body(path.read_bytes()) == words and b"name: Coder Two" in path.read_bytes()
        assert b"description: Writes tests." in path.read_bytes()
        h = _call("POST", "/api/persona/roles/coder", {"name": "Coder Three", "icon": "fa-bug"})
        assert h.status == 200, h.reply()
        got = path.read_bytes()
        assert _body(got) == words and b"icon: fa-bug" in got and b"name: Coder Three" in got
        assert library.get_entry(env.relay, "roles", "coder")["text"].startswith("Code words.")
    # a personality's name alone keeps its words too
    pers = env.home / "personalities" / "calm.md"
    pers.parent.mkdir(parents=True, exist_ok=True)
    pers.write_bytes(b"---\nname: Calm\n---\n\nStay calm.\r\nAlways.\n")
    library.save_entry(env.relay, "personalities", {"name": "Calmer"}, eid="calm")
    assert pers.read_bytes() == b"---\nname: Calmer\n---\n\nStay calm.\r\nAlways.\n"
    # a file with no front matter gets one above its words, the words kept
    bare = _rfile(env, "bare")
    bare.write_bytes(b"Just words.\r\nMore.\r\n")
    library.save_entry(env.relay, "roles", {"name": "Bare one"}, eid="bare")
    assert bare.read_bytes() == b"---\r\nname: Bare one\r\n---\r\n\r\nJust words.\r\nMore.\r\n"
    # a name-only save of a role with no file still makes it (today's rule), never a crash
    library.save_entry(env.relay, "roles", {"name": "New one"}, eid="new-one")
    assert library.get_entry(env.relay, "roles", "new-one")["name"] == "New one"


def test_pc2bg_partial_save_refusals(env):
    """A partial save refuses in words and writes nothing: a torn file, a bad name, a
    description that is not text, a locked personality's rename."""
    torn = _rfile(env, "torn")
    torn.parent.mkdir(parents=True, exist_ok=True)
    torn.write_bytes(b"---\nname: Torn\n\nWords.\n")
    with pytest.raises(places.PersonaRefused) as err:
        library.save_entry(env.relay, "roles", {"name": "Fixed"}, eid="torn")
    assert "---" in str(err.value) and torn.read_bytes() == b"---\nname: Torn\n\nWords.\n"
    path = _coder_file(env)
    before = path.read_bytes()
    for bad in ({"name": "a/b"}, {"description": 7}, {"description": "x" * 501}, {"enabled": "yes"}):
        with pytest.raises(places.PersonaRefused):
            library.save_entry(env.relay, "roles", bad, eid="coder")
    assert path.read_bytes() == before
    locked = env.home / "personalities" / "keep.md"
    locked.parent.mkdir(parents=True, exist_ok=True)
    locked.write_bytes(b"---\nname: Keep\nlocked: true\n---\n\nKept.\n")
    with pytest.raises(places.PersonaRefused):
        library.save_entry(env.relay, "personalities", {"name": "Other"}, eid="keep")
    assert locked.read_bytes() == b"---\nname: Keep\nlocked: true\n---\n\nKept.\n"
    library.save_entry(env.relay, "personalities", {"locked": False}, eid="keep")
    assert locked.read_bytes() == b"---\nname: Keep\n---\n\nKept.\n"


def test_pc2bg_crlf_kept(env):
    """Item 3: an icon or colour pick (and the Off switch) keeps a CRLF file CRLF: only the
    lines it sets change; every other byte stays."""
    path = _rfile(env, "coder")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(CODER_CRLF.encode("utf-8"))
    library.save_entry(env.relay, "roles", {"icon": "fa-bug"}, eid="coder")
    library.save_entry(env.relay, "roles", {"color": "text-red-400"}, eid="coder")
    library.save_entry(env.relay, "roles", {"enabled": False}, eid="coder")
    raw = path.read_bytes()
    assert raw == (b"---\r\nname: Coder\r\ndescription: Writes code.\r\nicon: fa-bug\r\ncolor: text-red-400\r\n"
                   b"enabled: false\r\n---\r\n\r\nCode words.\r\n  indented line\r\n\r\n\ttab\r\n"), raw
    library.save_entry(env.relay, "roles", {"icon": "", "enabled": True}, eid="coder")
    assert path.read_bytes() == (b"---\r\nname: Coder\r\ndescription: Writes code.\r\ncolor: text-red-400\r\n"
                                 b"enabled: true\r\n---\r\n\r\nCode words.\r\n  indented line\r\n\r\n\ttab\r\n")


def test_pc2bg_move_writes_looks(env, monkeypatch):
    """Item 4: the move writes a moved role's icon and colour into its file (one not on the
    list is left out), so Open shows them and Duplicate keeps them; a role the move wrote
    before (no look lines) is still the move's own when the move is done again (never a
    "-2"), and its Duplicate keeps the old screen's look."""
    _roles_json(env, {"coder": {"name": "Coder", "system_instruction": "Code.", "icon": "fa-bug",
                                "color": "text-red-400"},
                      "odd": {"name": "Odd", "system_instruction": "O.", "icon": "fa-<b>", "color": "red"}})
    migrate.run(env.relay, {})
    text = _rfile(env, "coder").read_text(encoding="utf-8")
    assert "icon: fa-bug" in text and "color: text-red-400" in text and text.endswith("Code.")
    assert "icon:" not in _rfile(env, "odd").read_text(encoding="utf-8")
    dup = library.duplicate_entry(env.relay, "roles", "coder")
    assert (dup["icon"], dup["color"]) == ("fa-bug", "text-red-400")
    # a file as the move wrote it before this fix (no look lines), journal torn: adopted, never "-2"
    _rfile(env, "coder").write_bytes(b"---\nname: Coder\n---\n\nCode.")
    library.delete_entry(env.relay, "roles", dup["id"])
    (Path(env.relay) / places.SETTINGS_DIR / "migration.json").write_text("{torn", encoding="utf-8")
    migrate.run(env.relay, {})
    assert sorted(p.name for p in (env.home / "roles").iterdir()) == ["coder.md", "odd.md"]
    # the legacy file's Duplicate, through the route, keeps the look the list shows
    _real_manager(env, monkeypatch)
    h = _call("POST", "/api/persona/roles/coder/duplicate", {})
    assert h.status == 200, h.reply()
    assert (h.reply()["entry"]["icon"], h.reply()["entry"]["color"]) == ("fa-bug", "text-red-400")


def test_pc2bg_off_role(env, monkeypatch):
    """Item 5: a role switched off in roles.json stays off -- the move writes ``enabled:
    false``; Settings > Roles gets it (``library_off``) with ``enabled`` False; the role
    lists the selectors and the panel's picker read leave it out, and so do the AI's list
    and use_role; switching it on brings it back everywhere. An old role not moved yet
    that is off is listed off too, and its switch works through the persona route."""
    _real_manager(env, monkeypatch)
    _roles_json(env, {"coder": {"name": "Coder", "system_instruction": "Code."},
                      "quiet": {"name": "Quiet", "system_instruction": "Q.", "enabled": False}})
    migrate.run(env.relay, {})
    assert "enabled: false" in _rfile(env, "quiet").read_text(encoding="utf-8")
    assert "enabled" not in _rfile(env, "coder").read_text(encoding="utf-8")
    assert "quiet" not in _listed(env)
    every = {e["id"]: e for e in role_catalogue.entries(env.relay, str(env.proj), include_off=True)}
    assert every["quiet"]["enabled"] is False and every["coder"]["enabled"] is True
    reply = _call("GET", "/api/roles").reply()
    assert "quiet" not in {e["id"] for e in reply["library"]}
    assert [e["id"] for e in reply["library_off"]] == ["quiet"]
    assert "quiet" not in {e["id"] for e in _call("GET", "/api/persona/roles").reply()["entries"]}
    assert "quiet" not in (role_catalogue.prompt_lines(env.relay, str(env.proj)) or "")
    assert role_catalogue.find(env.relay, "quiet", str(env.proj)) is None
    h = _call("POST", "/api/persona/roles/quiet/switch", {"on": True})
    assert h.status == 200, h.reply()
    assert "enabled: true" in _rfile(env, "quiet").read_text(encoding="utf-8")
    assert "quiet" in {e["id"] for e in _call("GET", "/api/roles").reply()["library"]}
    assert "quiet" in {e["id"] for e in _call("GET", "/api/persona/roles").reply()["entries"]}
    assert "quiet" in (role_catalogue.prompt_lines(env.relay, str(env.proj)) or "")
    # a file the move wrote before this fix (no Off line): roles.json's Off still holds,
    # until the person switches it on (said in the file: its On holds over roles.json)
    _rfile(env, "quiet").write_text("---\nname: Quiet\n---\n\nQ.", encoding="utf-8")
    assert "quiet" not in _listed(env)
    assert _call("POST", "/api/persona/roles/quiet/switch", {"on": True}).status == 200
    assert "quiet" in _listed(env)
    assert _call("POST", "/api/persona/roles/quiet/switch", {"on": False}).status == 200
    assert "enabled: false" in _rfile(env, "quiet").read_text(encoding="utf-8") and "quiet" not in _listed(env)
    # an old role not moved yet (after the move's Undo), off in roles.json
    migrate.undo(env.relay)
    reply = _call("GET", "/api/roles").reply()
    assert [(e["id"], e["source"]) for e in reply["library_off"]] == [("quiet", "old")]
    h = _call("POST", "/api/persona/roles/quiet/switch", {"on": True})
    assert h.status == 200, h.reply()
    assert json.loads((Path(env.relay) / "roles.json").read_text(encoding="utf-8"))["quiet"]["enabled"] is True
    assert "quiet" in {e["id"] for e in _call("GET", "/api/roles").reply()["library"]}
    h = _call("POST", "/api/persona/roles/quiet/switch", {"on": "yes"})
    assert h.status == 400
    assert _call("POST", "/api/persona/roles/reviewer/switch", {"on": False}).status == 403


def _undone(env, roles):
    _roles_json(env, roles)
    migrate.run(env.relay, {})
    migrate.undo(env.relay)


def test_pc2bg_bring_one(env, monkeypatch):
    """Item 1 (server): after the move's Undo, "Move into your roles folder" brings that one
    role in now -- its words, icon, colour and Off -- and nothing else; it is listed once
    (from its file); a second bring is refused; the next full move never makes it twice;
    Undo trashes the file it made and the row is "Not moved yet" again."""
    _real_manager(env, monkeypatch)
    _undone(env, {"coder": {"name": "Coder", "system_instruction": "Code.", "icon": "fa-bug"},
                  "scribe": {"name": "Scribe", "system_instruction": "Write."}})
    assert _listed(env)["coder"]["source"] == "old"
    h = _call("POST", "/api/persona/roles/coder/bring", {})
    assert h.status == 200, h.reply()
    reply = h.reply()
    assert reply["entry"]["id"] == "coder" and reply["undo"]["kind"] == "bring_role"
    text = _rfile(env, "coder").read_text(encoding="utf-8")
    assert "icon: fa-bug" in text and text.endswith("Code.")
    assert not _rfile(env, "scribe").exists()
    got = role_catalogue.entries(env.relay, str(env.proj))
    assert [e["source"] for e in got if e["id"] == "coder"] == ["user"]
    assert _call("POST", "/api/persona/roles/coder/bring", {}).status == 400
    assert migrate.run(env.relay, {}, again=True)["state"] == "done"
    assert sorted(p.name for p in (env.home / "roles").iterdir()) == ["coder.md", "scribe.md"]
    migrate.undo(env.relay)
    assert _rfile(env, "coder").is_file()          # its own action: the move's Undo leaves it
    h = _call("POST", "/api/persona/undo", {"undo": reply["undo"]})
    assert h.status == 200, h.reply()
    assert not _rfile(env, "coder").exists() and _listed(env)["coder"]["source"] == "old"
    assert _call("POST", "/api/persona/undo", {"undo": reply["undo"]}).status == 400


def test_pc2bg_bring_one_adopt_rules(env, monkeypatch):
    """The bring keeps the move's rules: a file already holding exactly its words is reused
    (and Undo leaves it); the person's own file at that name is never written over (it
    takes "-2", and the old row goes -- nothing listed twice); a built-in's name is
    "(mine)"; an id that is not an old role is refused."""
    _real_manager(env, monkeypatch)
    _undone(env, {"coder": {"name": "Coder", "system_instruction": "Code."},
                  "fresh": {"name": "Fresh", "system_instruction": "New."},
                  "rev": {"name": "Reviewer", "system_instruction": "Mine."}})
    same = library.old_role_md({"name": "Coder", "system_instruction": "Code."}, "Coder", Path(env.relay))
    _rfile(env, "coder").write_bytes(same.encode("utf-8"))
    assert _listed(env)["coder"]["source"] == "user"     # a file has the id: no old row
    library.save_entry(env.relay, "roles", {"name": "My fresh", "text": "my words"}, eid="fresh")
    reply = _call("POST", "/api/persona/roles/fresh/bring", {})
    assert reply.status == 400                         # the file at its id is listed, not the old role
    _rfile(env, "fresh").unlink()
    (env.home / "roles" / "fresh.md").write_text("---\nname: Other\n---\n\nOther words.", encoding="utf-8")
    roles = json.loads((Path(env.relay) / "roles.json").read_text(encoding="utf-8"))
    roles["fresh2"] = {"name": "Fresh 2", "system_instruction": "Other."}
    _roles_json(env, roles)
    # the old role "fresh2" -> a person's file "fresh2.md" with other words: it takes fresh2-2
    (env.home / "roles" / "fresh2.md").write_text("---\nname: Mine\n---\n\nMine.", encoding="utf-8")
    assert _listed(env)["fresh2"]["source"] == "user"
    reviewer = _call("POST", "/api/persona/roles/rev/bring", {}).reply()
    assert reviewer["entry"]["id"] == "rev-mine" and reviewer["entry"]["name"] == "Reviewer (mine)"
    assert [e["id"] for e in role_catalogue.entries(env.relay, str(env.proj)) if e["source"] == "old"] == []
    # the person's own file at the bring's name is kept; the bring takes "-2"
    (env.home / "roles" / "rev-mine.md").unlink()
    _call("POST", "/api/persona/undo", {"undo": reviewer["undo"]})
    (env.home / "roles" / "rev-mine.md").write_text("---\nname: Mine too\n---\n\nX.", encoding="utf-8")
    again = _call("POST", "/api/persona/roles/rev/bring", {}).reply()
    assert again["entry"]["id"] == "rev-mine-2"
    assert "X." in (env.home / "roles" / "rev-mine.md").read_text(encoding="utf-8")
    assert "rev" not in {e["id"] for e in role_catalogue.entries(env.relay, str(env.proj))
                         if e["source"] == "old"}
    assert _call("POST", "/api/persona/undo", {"undo": again["undo"]}).status == 200
    assert not (env.home / "roles" / "rev-mine-2.md").exists()
    assert "X." in (env.home / "roles" / "rev-mine.md").read_text(encoding="utf-8")
    # a file already holding exactly what the bring writes is reused, and its Undo leaves it
    exact = library.old_role_md({"name": "Reviewer", "system_instruction": "Mine."}, "Reviewer (mine)",
                                Path(env.relay))
    (env.home / "roles" / "rev-mine.md").write_bytes(exact.encode("utf-8"))
    reused = _call("POST", "/api/persona/roles/rev/bring", {}).reply()
    assert reused["entry"]["id"] == "rev-mine" and not (env.home / "roles" / "rev-mine-2.md").exists()
    assert _call("POST", "/api/persona/undo", {"undo": reused["undo"]}).status == 200
    assert (env.home / "roles" / "rev-mine.md").read_bytes() == exact.encode("utf-8")
    assert _listed(env)["rev"]["source"] == "old"
    for bad in ("nope", "default", "Bad%20Id"):
        assert _call("POST", "/api/persona/roles/%s/bring" % bad, {}).status in (400, 404)


def test_pc2bg_delete_old_with_undo(env, monkeypatch):
    """Item 1 (server): Delete of a "Not moved yet" role takes it out of roles.json (the old
    screen's delete, recorded in its history), the models that used it answer with no role;
    Undo puts the role back whole and gives those models it again."""
    (Path(env.relay) / "roster.json").write_text(json.dumps({"agents": [
        {"id": "a1", "name": "A1", "provider": "anthropic", "model": "claude-opus-5-5", "enabled": True,
         "role_id": "coder", "parameters": {}}], "active_agent_id": "a1"}), encoding="utf-8")
    _undone(env, {"coder": {"name": "Coder", "system_instruction": "Code.", "icon": "fa-bug",
                            "color": "text-red-400", "enabled": False}})
    manager = _real_manager(env, monkeypatch)   # made before roles.json changes again: it re-reads
    _old_add(env, "late", "Late")              # roles.json changed under the manager (a hand edit)
    aid = "a1"
    h = _call("POST", "/api/persona/roles/coder/delete", {"source": "old"})
    assert h.status == 200, h.reply()
    token = h.reply()["undo"]
    left = json.loads((Path(env.relay) / "roles.json").read_text(encoding="utf-8"))
    assert "coder" not in left and "late" in left      # read fresh: the hand edit is kept
    assert "coder" not in {e["id"] for e in role_catalogue.entries(env.relay, None, include_off=True)}
    if aid:
        assert manager.get_agent(aid)["role_id"] == "default"
    h = _call("POST", "/api/persona/undo", {"undo": token})
    assert h.status == 200, h.reply()
    back = json.loads((Path(env.relay) / "roles.json").read_text(encoding="utf-8"))["coder"]
    assert (back["name"], back["system_instruction"], back["icon"], back["color"], back["enabled"]) == (
        "Coder", "Code.", "fa-bug", "text-red-400", False)
    if aid:
        assert manager.get_agent(aid)["role_id"] == "coder"
    assert _call("POST", "/api/persona/undo", {"undo": token}).status == 400
    # a role that is not an old row is never deleted from roles.json this way
    assert _call("POST", "/api/persona/roles/nope/delete", {"source": "old"}).status in (400, 404)


def test_pc2bg_old_words(env, monkeypatch):
    """Item 1 (Open): a "Not moved yet" role's words, read from roles.json on disk as the
    move would write them (its prompt file's when it has one) -- never the old store's
    stale copy or a default of the same id; a role with a file, or none, is refused."""
    _real_manager(env, monkeypatch)
    prompts = Path(env.relay) / "prompts"
    prompts.mkdir(parents=True, exist_ok=True)
    (prompts / "scribe.md").write_bytes(b"From the file.\n")
    _undone(env, {"coder": {"name": "Coder", "system_instruction": "Code words.\nLine two."},
                  "scribe": {"name": "Scribe", "system_instruction": "Inline.", "prompt_file": "scribe.md"}})
    h = _call("GET", "/api/persona/roles/coder/old")
    assert h.status == 200, h.reply()
    assert (h.reply()["entry"]["text"], h.reply()["entry"]["name"]) == ("Code words.\nLine two.", "Coder")
    assert _call("GET", "/api/persona/roles/scribe/old").reply()["entry"]["text"] == "From the file.\n"
    assert _call("POST", "/api/persona/roles/coder/bring", {}).status == 200
    assert _call("GET", "/api/persona/roles/coder/old").status == 400
    assert _call("GET", "/api/persona/roles/nope/old").status == 400
    assert _call("GET", "/api/persona/roles/..%2Fx/old").status in (400, 404)


def test_pc2bg_dead_roles_read_gone():
    """Item 8: the panel no longer reads roles.json's ``roles`` (nothing reads P.roles)."""
    js = (REPO / "js" / "components" / "makeup-panel" / "makeup-panel.js").read_text(encoding="utf-8")
    assert "M.call('/api/roles')" not in js and "P.roles" not in js
    for name in os.listdir(REPO / "js" / "components" / "makeup-panel"):
        text = (REPO / "js" / "components" / "makeup-panel" / name).read_text(encoding="utf-8")
        assert "P.roles" not in text, name


def test_pc2bg_guides_say_it():
    """Item 9: the guides and the tutorial say what Settings > Roles does now."""
    store = (REPO / "docs" / "Master-Project-Guide" / "rebuild" / "backend" / "prompt" / "persona-store.md").read_text(encoding="utf-8")
    for word in ("icon:", "color:", "enabled: false", "looks", "chats_using", "bring_new_roles",
                 "library_off", "/bring", "/switch"):
        assert word in store, word
    dialog = (REPO / "docs" / "Master-Project-Guide" / "rebuild" / "frontend" / "settings-dialog.md").read_text(encoding="utf-8")
    for name in ("TUTORIAL.md", "skills/hyperrelay-tutorial/SKILL-rebuild.md"):
        text = (REPO / name).read_text(encoding="utf-8")
        start = text.find("Settings > Roles")
        assert start != -1, name
        for word in ("icon", "colour", "Change history", "Move into your roles folder", "Off"):
            assert word in text, (name, word)
    for word in ("Move into your roles folder", "Off", "Change history", "Icon and colour"):
        assert word in dialog, word


# ===========================================================================
# The page half: Settings > Roles and the panel's pickers, in the real page
# ===========================================================================

sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, TESTS)

from cdp.driver import Chrome, find_chrome  # noqa: E402
import test_persona_b2_panel as b2          # noqa: E402  (helpers only; its tests are not re-collected)

PHONE, DESKTOP = b2.PHONE, b2.DESKTOP
SHOTS = REPO / "docs" / "superpowers" / "handbacks" / "persona-c2b-shots"
BUILTIN_WORDS = "Built-in role -- read only. Duplicate to edit."
_api, _q, _has, _wait, _text, _click, _type, _choose = (b2._api, b2._q, b2._has, b2._wait, b2._text,
                                                        b2._click, b2._type, b2._choose)
_stub, _unstub, _calls, _row = b2._stub, b2._unstub, b2._calls, b2._row


@pytest.fixture(scope="module")
def world():
    if find_chrome() is None:
        pytest.skip("no Chromium-family browser on this machine")
    tmp = tempfile.mkdtemp(prefix="hr-pc2b-")
    userdata = os.path.join(tmp, "userdata")
    relay = os.path.join(userdata, "relay")
    os.makedirs(relay)
    project = b2._make_project(tmp)
    with open(os.path.join(relay, "last_opened.json"), "w", encoding="utf-8") as fh:
        json.dump({"last_project": project}, fh)
    with open(os.path.join(relay, "roster.json"), "w", encoding="utf-8") as fh:
        json.dump({"agents": b2.AGENTS, "active_agent_id": "claude-a"}, fh)
    srv = b2._Server(project, userdata)
    srv.start()
    try:
        yield {"server": srv, "relay": relay, "tmp": tmp, "project": project, "home": srv.persona_home}
    finally:
        srv.stop()
        shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture(scope="module")
def browser(world):
    with Chrome() as chrome:
        yield chrome


def _fresh(world):
    b2._fresh(world)
    for name in ("roles.json",):
        path = os.path.join(world["relay"], name)
        if os.path.exists(path):
            os.remove(path)


def _old_roles(world, roles):
    """roles.json on disk, as the old Settings screen leaves it."""
    with open(os.path.join(world["relay"], "roles.json"), "w", encoding="utf-8") as fh:
        json.dump(roles, fh)


def _move(world):
    got = _api(world, "POST", "/api/persona/move", {"again": True})
    assert got["ok"] and got["move"]["state"] == "done", got


def _open_roles(browser):
    browser.eval("window.MakeupPanel && window.MakeupPanel.close && window.MakeupPanel.close()")
    browser.eval("window.settingsModal.open({section: 'behaviour', settingId: 'behaviour.roles'})")
    _wait(browser, '[data-setting-id="behaviour.roles"] [data-rl][data-rl-ready="1"]', timeout=25)


def _open_roles_phone(browser):
    """The phone's way in: the bar's Settings, then Behaviour (the sheet's second level)."""
    browser.eval("document.getElementById('hr-bar-settings').click()")
    browser.wait_for("document.body.getAttribute('data-sheet') === 'settings'", timeout=15)
    _click(browser, '#hr-sheet-body button[data-settings-section="behaviour"]')
    _wait(browser, '[data-setting-id="behaviour.roles"] [data-rl][data-rl-ready="1"]', timeout=25)
    # The sheet draws the open section once more when the settings stores' lists land
    # (settings-phone-sheet.js redrawWhenPrimed), which draws Settings > Roles anew: wait for
    # that redraw (it comes once, or not at all), then for the screen that stays.
    browser.eval("document.querySelector('[data-rl]').setAttribute('data-pc2b-first', '1')")
    end = time.time() + 3
    while time.time() < end and browser.eval("!!document.querySelector('[data-rl][data-pc2b-first]')"):
        time.sleep(0.2)
    _wait(browser, '[data-setting-id="behaviour.roles"] [data-rl][data-rl-ready="1"]', timeout=25)
    browser.eval("document.querySelector('[data-rl]').scrollIntoView()")


SHOT_CEILING = 1_000_000   # a tracked file stays under 1 MB (TrackedFileSizeTests), never an allowlist row


def _shot(browser, name, sel=None):
    """The viewport, or (*sel*) only the part of it that element covers -- a crop keeps a
    shot about its subject and under the ceiling."""
    import base64
    SHOTS.mkdir(parents=True, exist_ok=True)
    params = {"format": "png", "captureBeyondViewport": False}
    if sel:
        box = browser.eval("""(function(){var r=%s.getBoundingClientRect();
          var x=Math.max(0,r.left), y=Math.max(0,r.top);
          return {x:x, y:y, width:Math.min(window.innerWidth,r.right)-x,
                  height:Math.min(window.innerHeight,r.bottom)-y, scale:1};})()""" % _q(sel))
        assert box["width"] > 0 and box["height"] > 0, (sel, box)
        params["clip"] = box
    blob = base64.b64decode(browser.send("Page.captureScreenshot", params)["data"])
    assert len(blob) < SHOT_CEILING, (name, len(blob))
    (SHOTS / name).write_bytes(blob)


def _until(check, timeout=15.0, what=""):
    """Poll a condition read from disk or the server until it holds (fails with *what*)."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if check():
            return
        time.sleep(0.1)
    raise AssertionError("not reached in %ss: %s" % (timeout, what))


def _rl(rid):
    return '[data-rl] [data-rl-row="%s"]' % rid


def _active_path(browser):
    return browser.eval("(document.getElementById('active-tab-name') || {getAttribute: function(){return '';}})"
                        ".getAttribute('data-full-path') || ''")


def _choice(world, chat):
    import urllib.parse
    return _api(world, "GET", "/api/chat-model-choice?chat=" + urllib.parse.quote(chat))["choices"].get("claude-a", {})


def _bound(world):
    return _api(world, "GET", "/api/persona/personas?agent_id=claude-a")["bound"]


def _agent_role(world):
    return [a for a in _api(world, "GET", "/api/agents?include_disabled=true")["agents"]
            if a["id"] == "claude-a"][0].get("role_id")


def _toast(browser):
    return _text(browser, "[data-mkp-toast-text]") or ""


def _wait_toast(browser, words, timeout=15):
    browser.wait_for("(function(){var n=%s;return !!n && n.textContent.indexOf(%s) !== -1;})()"
                     % (_q("[data-mkp-toast-text]"), json.dumps(words)), timeout=timeout)


def _panel(browser, world, chat="pick chat", size=DESKTOP, role="default"):
    b2._load(browser, world, size, role=role)
    if size == DESKTOP:
        b2._new_chat(browser, chat)
        b2._open_chip(browser)
        b2._persona_tab(browser)
        return ""
    b2._new_chat(browser, chat)
    b2._pick_agent(browser, "claude-a")
    browser.eval("document.getElementById('hr-bar-model').click()")
    _wait(browser, '#hr-sheet-body [data-mkp][data-ready="1"]', timeout=20)
    _click(browser, '#hr-sheet-body [data-mkp-acc="who"]')
    _wait(browser, '#hr-sheet-body [data-pp][data-pp-ready="1"]')
    return "#hr-sheet-body "


def _two_personas(world):
    b2._persona(world, "Banyan", bind="claude-a")
    b2._persona(world, "Scout")


def _height(browser, sel):
    return browser.eval("(function(){var n=%s;return n ? n.getBoundingClientRect().height : -1;})()" % _q(sel))


# --------------------------------------------------------------- item 1: Settings > Roles

def test_pc2b_settings_roles_list(world, browser):
    """Settings > Roles is the same list as the panel, from the files: built-in roles (read
    only, with their words), yours, the project's; a moved role whose file was deleted is
    not listed although roles.json still has it; a role made in the old screen since the
    move is listed until the next start brings it in."""
    _fresh(world)
    _old_roles(world, {"coder": {"name": "Coder", "system_instruction": "Code."},
                       "scribe": {"name": "Scribe", "system_instruction": "Write."}})
    _move(world)
    assert _api(world, "POST", "/api/persona/roles/scribe/delete", {})["ok"]
    _old_roles(world, {"coder": {"name": "Coder", "system_instruction": "Code."},
                       "scribe": {"name": "Scribe", "system_instruction": "Write."},
                       "fresh": {"name": "Fresh one", "system_instruction": "New."}})
    b2._write(os.path.join(world["project"], ".hyperrelay-shared", "roles", "team-qa.md"),
              "---\nname: Team QA\n---\n\nCheck it.\n")
    b2._load(browser, world)
    _open_roles(browser)
    assert browser.eval("%s.getAttribute('data-rl-source')" % _q(_rl("reviewer"))) == "builtin"
    assert BUILTIN_WORDS in _text(browser, _rl("reviewer") + " [data-rl-words]")
    assert not _has(browser, _rl("reviewer") + " [data-rl-delete]")
    assert browser.eval("%s.getAttribute('data-rl-source')" % _q(_rl("coder"))) == "user"
    assert browser.eval("%s.getAttribute('data-rl-source')" % _q(_rl("team-qa"))) == "project"
    assert not _has(browser, _rl("scribe"))
    assert browser.eval("%s.getAttribute('data-rl-source')" % _q(_rl("fresh"))) == "old"
    assert "next time HyperRelay starts" in _text(browser, _rl("fresh"))
    groups = browser.eval("Array.prototype.map.call(document.querySelectorAll('[data-rl] [data-rl-group]'),"
                          "function(g){return g.getAttribute('data-rl-group');})")
    assert groups == ["builtin", "user", "project", "old"], groups
    # the panel lists the same roles
    ids = {e["id"] for e in _api(world, "GET", "/api/roles")["library"]}
    shown = set(browser.eval("Array.prototype.map.call(document.querySelectorAll('[data-rl] [data-rl-row]'),"
                             "function(r){return r.getAttribute('data-rl-row');})"))
    assert shown == ids, (shown, ids)
    b2._close_settings(browser)


def test_pc2b_settings_roles_open_dup_reveal(world, browser):
    """Open puts the role's file in the editor (Settings closes); Duplicate to edit makes
    the person's own copy of a built-in and opens it editable; Show in folder asks the
    server to reveal that file."""
    _fresh(world)
    _old_roles(world, {"coder": {"name": "Coder", "system_instruction": "Code."}})
    _move(world)
    b2._load(browser, world)
    _open_roles(browser)
    _click(browser, _rl("coder") + " [data-rl-open]")
    browser.wait_for("(document.getElementById('active-tab-name') || {getAttribute:function(){return ''}})"
                     ".getAttribute('data-full-path') && /coder\\.md$/i.test(document.getElementById("
                     "'active-tab-name').getAttribute('data-full-path'))", timeout=60)
    assert not browser.eval("!!document.querySelector('[data-rl]') && document.querySelector('[data-rl]').offsetParent !== null")
    _open_roles(browser)
    _click(browser, _rl("reviewer") + " [data-rl-dup]")
    browser.wait_for("/reviewer-my-copy\\.md$/i.test((document.getElementById('active-tab-name') || "
                     "{getAttribute:function(){return ''}}).getAttribute('data-full-path') || '')", timeout=60)
    assert browser.eval("window.editorInstance.getOption(monaco.editor.EditorOption.readOnly)") is False
    assert (Path(world["home"]) / "roles" / "reviewer-my-copy.md").is_file()
    _open_roles(browser)
    assert _has(browser, _rl("reviewer-my-copy"))
    _stub(browser, "/api/persona/reveal", 200, {"ok": True}, "POST")
    _click(browser, _rl("coder") + " [data-rl-reveal]")
    browser.wait_for("window.__mkpCalls.some(function(c){return c.url.indexOf('/api/persona/reveal') !== -1;})",
                     timeout=10)
    sent = _calls(browser, "/api/persona/reveal", "POST")[-1]["body"]
    assert sent["path"].endswith("coder.md"), sent
    _unstub(browser)
    b2._close_settings(browser)


def test_pc2b_settings_roles_delete_undo_new(world, browser):
    """Delete asks first, moves the file to the trash, and Undo brings it back; New role
    makes a file of the person's own and opens it; an empty name is refused in words."""
    _fresh(world)
    _old_roles(world, {"coder": {"name": "Coder", "system_instruction": "Code."}})
    _move(world)
    coder = Path(world["home"]) / "roles" / "coder.md"
    b2._load(browser, world)
    _open_roles(browser)
    _click(browser, _rl("coder") + " [data-rl-delete]")
    assert "trash" in _text(browser, _rl("coder") + " [data-rl-confirm]")
    assert coder.is_file()
    _click(browser, _rl("coder") + " [data-rl-confirm-yes]")
    _wait(browser, "[data-rl] [data-rl-done] [data-rl-undo]")
    assert not coder.exists() and not _has(browser, _rl("coder"))
    _click(browser, "[data-rl] [data-rl-undo]")
    _wait(browser, _rl("coder"))
    assert coder.is_file()
    _click(browser, "[data-rl] [data-rl-new]")
    _click(browser, "[data-rl] [data-rl-create]")
    assert "name" in (_text(browser, "[data-rl] [data-rl-new-error]") or "").lower()
    _type(browser, "[data-rl] [data-rl-new-name]", "Test writer")
    _click(browser, "[data-rl] [data-rl-create]")
    browser.wait_for("/test-writer\\.md$/i.test((document.getElementById('active-tab-name') || "
                     "{getAttribute:function(){return ''}}).getAttribute('data-full-path') || '')", timeout=60)
    assert (Path(world["home"]) / "roles" / "test-writer.md").is_file()


def test_pc2b_settings_roles_load_fails(world, browser):
    """The list cannot be read: words and Try again, nothing else drawn."""
    _fresh(world)
    b2._load(browser, world)
    _stub(browser, "/api/roles", 500, {"error": "The disk said no."}, "GET")
    _open_roles_raw = ("window.settingsModal.open({section: 'behaviour', settingId: 'behaviour.roles'})")
    browser.eval(_open_roles_raw)
    _wait(browser, "[data-rl] [data-rl-error]", timeout=25)
    assert "could not be read" in _text(browser, "[data-rl] [data-rl-error]")
    _unstub(browser)
    _click(browser, "[data-rl] [data-rl-retry]")
    _wait(browser, _rl("reviewer"))
    b2._close_settings(browser)


def test_pc2b_settings_roles_phone(world, browser):
    """390 wide: the list fits, every button is a 44 px target, and there is no Show in
    folder (a phone has no file manager)."""
    _fresh(world)
    _old_roles(world, {"coder": {"name": "Coder", "system_instruction": "Code."}})
    _move(world)
    b2._load(browser, world, PHONE)
    _open_roles_phone(browser)
    small = browser.eval("""Array.prototype.filter.call(document.querySelectorAll('[data-rl] button'),
      function(b){var r=b.getBoundingClientRect(); return r.width > 0 && r.height < 44;}).length""")
    assert small == 0
    assert not _has(browser, _rl("coder") + " [data-rl-reveal]")
    over = browser.eval("""(function(){var root=document.querySelector('[data-rl]'), edge=root.getBoundingClientRect().right;
      return Array.prototype.filter.call(root.querySelectorAll('*'), function(n){
        return n.getBoundingClientRect().right > edge + 1;}).map(function(n){
        return n.tagName + '.' + n.className + ' ' + Math.round(n.getBoundingClientRect().right) + '>' + Math.round(edge);});})()""")
    assert over == [], over
    assert browser.eval("document.querySelector('[data-rl]').getBoundingClientRect().right <= window.innerWidth + 1")
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")


# ------------------------------------------------------- item 3: the panel's pickers

def test_pc2b_use_in_this_chat(world, browser):
    """Picking a persona in a chat uses it in THIS chat only ("Using Scout in this chat."
    with Undo): the chat's pick is saved on the server, the model's usual persona is not
    changed; Undo puts the chat back on the usual."""
    _fresh(world)
    _two_personas(world)
    _panel(browser, world, "use chat")
    chat = browser.eval("window.currentChat")
    _choose(browser, '[data-pp-row="persona"] [data-pp-pick]', "scout")
    _wait_toast(browser, "Using Scout in this chat.")
    assert _has(browser, "[data-mkp-toast] [data-mkp-undo]")
    assert _choice(world, chat).get("persona") == "scout"
    assert _bound(world) == "banyan"
    assert _text(browser, '[data-pp-row="persona"] [data-pp-pick] option:checked') == "Scout"
    note = _text(browser, '[data-pp-pick-note="persona"]')
    assert "this chat only" in note and "Banyan" in note, note
    assert _text(browser, '[data-pp-make-usual="persona"]') == "Make it Claude's usual"
    _shot(browser, "panel-use-in-this-chat-1280.png", "[data-mkp]")
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")
    browser.wait_for("%s.value === 'banyan'" % _q('[data-pp-row="persona"] [data-pp-pick]'), timeout=15)
    assert "persona" not in _choice(world, chat)
    assert _bound(world) == "banyan"


def test_pc2b_make_usual(world, browser):
    """"Make it Claude's usual" keeps the old every-chat meaning: the model's persona is
    Scout in every chat that has not picked its own, and this chat follows it; Undo puts
    both back."""
    _fresh(world)
    _two_personas(world)
    _panel(browser, world, "usual chat")
    chat = browser.eval("window.currentChat")
    _choose(browser, '[data-pp-row="persona"] [data-pp-pick]', "scout")
    _wait(browser, '[data-pp-make-usual="persona"]')
    _click(browser, '[data-pp-make-usual="persona"]')
    _wait_toast(browser, "Scout is Claude's usual persona now")
    assert _bound(world) == "scout"
    assert "persona" not in _choice(world, chat)
    assert not _has(browser, '[data-pp-make-usual="persona"]')
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")
    browser.wait_for("%s !== null" % _q('[data-pp-make-usual="persona"]'), timeout=15)
    assert _bound(world) == "banyan" and _choice(world, chat).get("persona") == "scout"


def test_pc2b_role_in_this_chat(world, browser):
    """The role picker: "Use it in this chat" for the role too, the model's role kept; Make
    it Claude's usual sets the model's role; Back to Claude's usual clears the chat's."""
    _fresh(world)
    _two_personas(world)
    _panel(browser, world, "role pick chat", role="worker")
    chat = browser.eval("window.currentChat")
    _choose(browser, _row("role") + " [data-pp-role]", "reviewer")
    _wait_toast(browser, "Using the role Reviewer in this chat.")
    assert _choice(world, chat).get("role") == "reviewer"
    assert _agent_role(world) == "worker"
    _click(browser, '[data-pp-back-usual="role"]')
    _wait_toast(browser, "This chat uses Claude's usual role again.")
    assert "role" not in _choice(world, chat)
    assert browser.eval("%s.value" % _q(_row("role") + " [data-pp-role]")) == "worker"
    _choose(browser, _row("role") + " [data-pp-role]", "default")
    _wait_toast(browser, "Using no role in this chat.")
    assert _choice(world, chat).get("role") == "default"
    _click(browser, '[data-pp-make-usual="role"]')
    _wait_toast(browser, "Claude's usual role now")
    assert _agent_role(world) == "default" and "role" not in _choice(world, chat)


def test_pc2b_profile_scope_is_every_chat(world, browser):
    """"Save to this profile" keeps the pick every-chat (the old meaning), never a chat pick."""
    _fresh(world)
    _two_personas(world)
    _panel(browser, world, "profile chat")
    chat = browser.eval("window.currentChat")
    _click(browser, '[data-mkp-scope-pick="profile"]')
    _choose(browser, '[data-pp-row="persona"] [data-pp-pick]', "scout")
    _wait_toast(browser, "Scout is Claude's persona now, in every chat.")
    assert _bound(world) == "scout" and "persona" not in _choice(world, chat)


def test_pc2b_pick_gone(world, browser):
    """A persona this chat picked was deleted: the row says so and shows the usual one."""
    _fresh(world)
    _two_personas(world)
    _panel(browser, world, "gone chat")
    chat = browser.eval("window.currentChat")
    _choose(browser, '[data-pp-row="persona"] [data-pp-pick]', "scout")
    _wait_toast(browser, "Using Scout in this chat.")
    # persona d1: a persona in use asks first; confirmed, as the panel's Delete anyway sends
    assert _api(world, "POST", "/api/persona/personas/scout/delete", {"confirm": True})["ok"]
    _click(browser, '[data-mkp] [data-mkp-tab="model"]')
    b2._persona_tab(browser)
    _wait(browser, '[data-pp-pick-gone="persona"]')
    said = _text(browser, '[data-pp-pick-gone="persona"]')
    assert said == "The persona picked for this chat ('scout') is gone, so it uses Banyan.", said
    assert browser.eval("%s.value" % _q('[data-pp-row="persona"] [data-pp-pick]')) == "banyan"
    assert _choice(world, chat).get("persona") == "scout"   # nothing written by a read


def test_pc2b_pick_torn(world, browser):
    """A torn model-choice.json: the row says the chat uses the usual picks; a pick rewrites it."""
    _fresh(world)
    _two_personas(world)
    b2._load(browser, world)
    b2._new_chat(browser, "torn chat")
    chat = browser.eval("window.currentChat")
    from server import chat_model_choice as cmc
    assert _api(world, "POST", "/api/chat-model-choice",
                {"chat": chat, "agent_id": "gem-b", "persona": "banyan"}).get("words")
    found = [str(f.parent) for f in Path(world["tmp"]).rglob(chat) if f.is_file()]
    assert len(found) == 1, found
    path = cmc.choice_file_path(found[0], chat)
    assert path.is_file()
    b2._write(str(path), "{torn")
    b2._open_chip(browser)
    b2._persona_tab(browser)
    _wait(browser, "[data-pp-pick-torn]")
    assert "could not be read" in _text(browser, "[data-pp-pick-torn]")
    _choose(browser, '[data-pp-row="persona"] [data-pp-pick]', "scout")
    _wait_toast(browser, "Using Scout in this chat.")
    assert _choice(world, chat).get("persona") == "scout"


def test_pc2b_pick_save_fails(world, browser):
    """The save fails: the row goes back to what the server has, with the server's words."""
    _fresh(world)
    _two_personas(world)
    _panel(browser, world, "fail chat")
    chat = browser.eval("window.currentChat")
    words = "This chat's pick could not be saved because the disk refused the write. Nothing was changed."
    _stub(browser, "/api/chat-model-choice", 500, {"error": words}, "POST")
    _choose(browser, '[data-pp-row="persona"] [data-pp-pick]', "scout")
    _wait(browser, '[data-pp-row="persona"] [data-mkp-error]')
    assert words in _text(browser, '[data-pp-row="persona"] [data-mkp-error]')
    assert browser.eval("%s.value" % _q('[data-pp-row="persona"] [data-pp-pick]')) == "banyan"
    assert not _has(browser, "[data-mkp-toast] [data-mkp-undo]")
    _unstub(browser)
    assert "persona" not in _choice(world, chat)


def test_pc2b_pick_survives_reload(world, browser):
    """A reload: the chat's pick is read back from the server."""
    _fresh(world)
    _two_personas(world)
    _panel(browser, world, "reload chat")
    chat = browser.eval("window.currentChat")
    _choose(browser, _row("role") + " [data-pp-role]", "reviewer")
    _wait_toast(browser, "Using the role Reviewer in this chat.")
    b2._load(browser, world)
    browser.eval("window.switchChat(%s)" % json.dumps(chat))
    browser.wait_for("window.currentChat === %s" % json.dumps(chat), timeout=15)
    b2._open_chip(browser)
    b2._persona_tab(browser)
    assert browser.eval("%s.value" % _q(_row("role") + " [data-pp-role]")) == "reviewer"
    assert _has(browser, '[data-pp-make-usual="role"]')


def test_pc2b_two_devices(world, browser):
    """Two devices: the other device's later pick shows on this one's next read."""
    _fresh(world)
    _two_personas(world)
    b2._persona(world, "Sage")
    _panel(browser, world, "two chat")
    chat = browser.eval("window.currentChat")
    _choose(browser, '[data-pp-row="persona"] [data-pp-pick]', "scout")
    _wait_toast(browser, "Using Scout in this chat.")
    assert _api(world, "POST", "/api/chat-model-choice",
                {"chat": chat, "agent_id": "claude-a", "persona": "sage"}).get("words")
    _click(browser, '[data-mkp] [data-mkp-tab="model"]')
    b2._persona_tab(browser)
    browser.wait_for("%s.value === 'sage'" % _q('[data-pp-row="persona"] [data-pp-pick]'), timeout=15)


def test_pc2b_pick_words(world, browser):
    """The words the person sees: the toast, the row's note, and Used by counting chats
    (a persona and a role no other test picks, so the counts start at none)."""
    _fresh(world)
    _two_personas(world)
    b2._persona(world, "Wren")
    made = _api(world, "POST", "/api/persona/roles", {"name": "Words scribe", "text": "Write it down."})
    assert made.get("ok"), made
    _panel(browser, world, "words chat")
    chat = browser.eval("window.currentChat")
    b2._new_chat(browser, "words other")
    other = browser.eval("window.currentChat")
    assert _api(world, "POST", "/api/chat-model-choice",
                {"chat": other, "agent_id": "gem-b", "persona": "wren"}).get("words")
    browser.eval("window.switchChat(%s)" % json.dumps(chat))
    browser.wait_for("window.currentChat === %s" % json.dumps(chat), timeout=15)
    b2._open_chip(browser)
    b2._persona_tab(browser)
    note = _text(browser, '[data-pp-pick-note="persona"]')
    assert note == "A pick here is for this chat only. Claude's usual is Banyan.", note
    _choose(browser, '[data-pp-row="persona"] [data-pp-pick]', "wren")
    _wait_toast(browser, "Using Wren in this chat.")
    assert _toast(browser) == "Using Wren in this chat."
    used = '[data-pp-row="persona"] [data-pp-used]'
    browser.wait_for("%s && %s.textContent.indexOf('2 chats') !== -1" % (_q(used), _q(used)), timeout=15)
    assert _text(browser, used) == "Used by: 2 chats"
    assert _text(browser, '[data-pp-pick-note="persona"] small') == "Used in this chat only. Claude's usual is Banyan."
    _choose(browser, _row("role") + " [data-pp-role]", "words-scribe")
    _wait_toast(browser, "Using the role Words scribe in this chat.")
    browser.wait_for("%s && %s.textContent === 'Used by: 1 chat'" % (_q('[data-pp-role-used]'), _q('[data-pp-role-used]')),
                     timeout=15)


def test_pc2b_phone_pickers(world, browser):
    """390 wide: the role pick in the phone sheet is this chat's, its toast and Undo and
    "Make it Claude's usual" are 44 px targets."""
    _fresh(world)
    _two_personas(world)
    pre = _panel(browser, world, "phone chat", PHONE)
    chat = browser.eval("window.currentChat")
    _choose(browser, pre + _row("role") + " [data-pp-role]", "reviewer")
    _wait_toast(browser, "Using the role Reviewer in this chat.")
    assert _choice(world, chat).get("role") == "reviewer"
    assert _height(browser, "[data-mkp-toast] [data-mkp-undo]") >= 44
    assert _height(browser, pre + '[data-pp-make-usual="role"]') >= 44
    assert _height(browser, pre + _row("role") + " [data-pp-role]") >= 44
    _shot(browser, "panel-role-in-this-chat-390.png")
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")
    browser.wait_for("%s.value === 'default'" % _q(pre + _row("role") + " [data-pp-role]"), timeout=15)
    assert "role" not in _choice(world, chat)
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")


# ------------------------------------- persona-c2b fix1: nothing dropped, one list everywhere

def _attr_list(browser, sel, attr):
    return browser.eval("Array.prototype.map.call(document.querySelectorAll(%s), function(n){"
                        "return n.getAttribute(%s);})" % (json.dumps(sel), json.dumps(attr)))


def _colour_of(browser, sel):
    return browser.eval("(function(){var n=%s;return n ? getComputedStyle(n).color : null;})()" % _q(sel))


def _coder_moved(world, extra=None):
    roles = {"coder": {"name": "Coder", "system_instruction": "Code."}}
    roles["coder"].update(extra or {})
    _old_roles(world, roles)
    _move(world)
    return Path(world["home"]) / "roles" / "coder.md"


def test_pc2bf_icon_colour_saved(world, browser):
    """Icon and colour on Settings > Roles (item 1): a role of the person's own has the
    old screen's pickers -- its 30 icons and 20 colours; a pick is saved in the role's file
    at once (its words kept), shown on the row, said with Undo, and still there after a
    reload; a save that fails is said on the row and changes nothing; a built-in's are
    read only (no picker)."""
    _fresh(world)
    coder = _coder_moved(world)
    b2._load(browser, world)
    _open_roles(browser)
    assert not _has(browser, _rl("reviewer") + " [data-rl-look]")
    assert _has(browser, _rl("reviewer") + " [data-rl-icon]")
    assert not _has(browser, _rl("coder") + " [data-rl-pick-icon]")      # closed until asked
    _click(browser, _rl("coder") + " [data-rl-look]")
    _wait(browser, _rl("coder") + ' [data-rl-pick-icon="fa-bug"]')
    assert browser.eval("%s.getAttribute('aria-expanded')" % _q(_rl("coder") + " [data-rl-look]")) == "true"
    assert _attr_list(browser, _rl("coder") + " [data-rl-pick-icon]", "data-rl-pick-icon") == MASTER_ICONS
    assert _attr_list(browser, _rl("coder") + " [data-rl-pick-color]", "data-rl-pick-color") == MASTER_COLORS
    assert "Bug" in _attr_list(browser, _rl("coder") + " [data-rl-pick-icon]", "aria-label")
    _click(browser, _rl("coder") + ' [data-rl-pick-icon="fa-bug"]')
    _until(lambda: "icon: fa-bug" in coder.read_text(encoding="utf-8"), what="icon: fa-bug in coder.md")
    _wait(browser, _rl("coder") + ' [data-rl-icon="fa-bug"]')
    assert browser.eval("%s.getAttribute('aria-pressed')" % _q(_rl("coder") + ' [data-rl-pick-icon="fa-bug"]')) == "true"
    _click(browser, _rl("coder") + ' [data-rl-pick-color="text-red-400"]')
    _until(lambda: "color: text-red-400" in coder.read_text(encoding="utf-8"), what="color line")
    _wait(browser, _rl("coder") + " [data-rl-look-done] [data-rl-look-undo]")
    assert "Red" in _text(browser, _rl("coder") + " [data-rl-look-done]")
    assert _colour_of(browser, _rl("coder") + " [data-rl-icon]") == "rgb(248, 113, 113)"
    assert coder.read_text(encoding="utf-8").rstrip().endswith("Code.")
    browser.eval("%s.scrollIntoView({block: 'center'})" % _q(_rl("coder")))
    _shot(browser, "settings-roles-1280.png", '[data-setting-id="behaviour.roles"]')
    _click(browser, _rl("coder") + " [data-rl-look-undo]")
    _until(lambda: "color:" not in coder.read_text(encoding="utf-8"), what="the colour undone")
    assert "icon: fa-bug" in coder.read_text(encoding="utf-8")
    _stub(browser, "/api/persona/roles/coder", 500, {"error": "The disk said no."}, "POST")
    _click(browser, _rl("coder") + ' [data-rl-pick-icon="fa-flask"]')
    browser.wait_for("(function(){var n=%s;return n && !n.hidden && n.textContent.indexOf('disk said no') !== -1;})()"
                     % _q(_rl("coder") + " [data-rl-say]"), timeout=15)
    assert _has(browser, _rl("coder") + ' [data-rl-icon="fa-bug"]')
    assert "fa-flask" not in coder.read_text(encoding="utf-8")
    _unstub(browser)
    b2._load(browser, world)
    _open_roles(browser)
    assert _has(browser, _rl("coder") + ' [data-rl-icon="fa-bug"]')
    b2._close_settings(browser)


def test_pc2bf_icon_colour_shown(world, browser):
    """Each row shows its role's icon in its colour (item 1): a file's own; a role the move
    made from roles.json, the icon the old screen gave it; a role not moved yet, the old
    store's; a built-in, the usual robot. The icon is beside the name, never the only sign."""
    _fresh(world)
    _coder_moved(world, {"icon": "fa-bug", "color": "text-red-400"})
    _old_roles(world, {"coder": {"name": "Coder", "system_instruction": "Code.", "icon": "fa-bug",
                                 "color": "text-red-400"},
                       "fresh": {"name": "Fresh one", "system_instruction": "New.", "icon": "fa-flask",
                                 "color": "text-teal-400"}})
    b2._write(os.path.join(world["home"], "roles", "mine.md"),
              "---\nname: Mine\nicon: fa-rocket\ncolor: text-violet-400\n---\n\nWords.\n")
    b2._load(browser, world)
    _open_roles(browser)
    assert _has(browser, _rl("coder") + ' [data-rl-icon="fa-bug"]')
    assert _colour_of(browser, _rl("coder") + " [data-rl-icon]") == "rgb(248, 113, 113)"
    assert _has(browser, _rl("fresh") + ' [data-rl-icon="fa-flask"]')
    assert _colour_of(browser, _rl("fresh") + " [data-rl-icon]") == "rgb(45, 212, 191)"
    assert _has(browser, _rl("mine") + ' [data-rl-icon="fa-rocket"]')
    assert _colour_of(browser, _rl("mine") + " [data-rl-icon]") == "rgb(167, 139, 250)"
    assert _has(browser, _rl("reviewer") + ' [data-rl-icon="fa-robot"]')
    assert browser.eval("%s.getAttribute('aria-hidden')" % _q(_rl("mine") + " [data-rl-icon]")) == "true"
    assert "Mine" in _text(browser, _rl("mine") + " .pl-head")
    assert not _has(browser, _rl("fresh") + " [data-rl-look]")          # not a file yet
    assert not _has(browser, _rl("team-qa") + " [data-rl-look]")        # the team's file: open it to change it
    b2._close_settings(browser)


def _audit(world, entries):
    path = os.path.join(world["relay"], "role_audit.log.jsonl")
    if entries is None:
        if os.path.exists(path):
            os.remove(path)
        return
    b2._write(path, "".join(json.dumps(e) + "\n" for e in entries))


def test_pc2bf_audit_list_shown(world, browser):
    """The change history (GET /api/roles/audit) is back on Settings > Roles (item 1):
    closed until asked, newest first, each line saying when, what, which role, by whom and
    why; an empty history says so; a failed read says so with Try again."""
    _fresh(world)
    _audit(world, [{"ts": "2026-11-30T10:00:00+00:00", "actor": "user", "action": "create", "role_id": "coder",
                    "reason": ""}, 3, None,          # lines that are not entries are left out, never a crash
                   {"ts": "2026-12-01T09:30:00+00:00", "actor": "ai", "action": "delete", "role_id": "scribe",
                    "reason": "asked to tidy up"}])
    b2._load(browser, world)
    _open_roles(browser)
    assert not _has(browser, "[data-rl] [data-rl-audit-row]")
    toggle = "[data-rl] [data-rl-audit-toggle]"
    assert browser.eval("%s.getAttribute('aria-expanded')" % _q(toggle)) == "false"
    _click(browser, toggle)
    _wait(browser, "[data-rl] [data-rl-audit-row]")
    assert browser.eval("%s.getAttribute('aria-expanded')" % _q(toggle)) == "true"
    rows = browser.eval("Array.prototype.map.call(document.querySelectorAll('[data-rl] [data-rl-audit-row]'),"
                        "function(r){return r.textContent.replace(/\\s+/g,' ').trim();})")
    assert len(rows) == 2, rows
    assert "scribe" in rows[0] and "Deleted" in rows[0] and "the AI" in rows[0] and "asked to tidy up" in rows[0]
    assert "coder" in rows[1] and "Made" in rows[1] and "you" in rows[1]
    assert "2026" in rows[0]
    _click(browser, toggle)
    assert not _has(browser, "[data-rl] [data-rl-audit-row]")
    _audit(world, None)
    _click(browser, toggle)
    _wait(browser, "[data-rl] [data-rl-audit-empty]")
    assert "No role changes" in _text(browser, "[data-rl] [data-rl-audit-empty]")
    _click(browser, toggle)
    _stub(browser, "/api/roles/audit", 500, {"error": "The disk said no."}, "GET")
    _click(browser, toggle)
    _wait(browser, "[data-rl] [data-rl-audit-error]")
    assert "could not be read" in _text(browser, "[data-rl] [data-rl-audit-error]")
    _unstub(browser)
    _audit(world, [{"ts": "2026-12-02T08:00:00+00:00", "actor": "user", "action": "update", "role_id": "coder"}])
    _click(browser, "[data-rl] [data-rl-audit-retry]")
    _wait(browser, "[data-rl] [data-rl-audit-row]")
    assert "Changed" in _text(browser, "[data-rl] [data-rl-audit-row]")
    _audit(world, None)
    b2._close_settings(browser)


def test_pc2bf_phone_looks_and_history(world, browser):
    """390 wide: the pickers and the history fit the screen and every button is a 44 px
    target; a tap on a colour saves it."""
    _fresh(world)
    coder = _coder_moved(world)
    _audit(world, [{"ts": "2026-11-30T10:00:00+00:00", "actor": "user", "action": "create", "role_id": "coder"}])
    b2._load(browser, world, PHONE)
    _open_roles_phone(browser)
    _click(browser, _rl("coder") + " [data-rl-look]")
    _wait(browser, _rl("coder") + ' [data-rl-pick-color="text-green-400"]')
    _click(browser, "[data-rl] [data-rl-audit-toggle]")
    _wait(browser, "[data-rl] [data-rl-audit-row]")
    small = browser.eval("""Array.prototype.filter.call(document.querySelectorAll('[data-rl] button'),
      function(b){var r=b.getBoundingClientRect(); return r.width > 0 && (r.height < 44 || r.width < 44);}).length""")
    assert small == 0
    over = browser.eval("""(function(){var root=document.querySelector('[data-rl]'), edge=root.getBoundingClientRect().right;
      return Array.prototype.filter.call(root.querySelectorAll('*'), function(n){
        return n.getBoundingClientRect().right > edge + 1;}).map(function(n){
        return n.tagName + '.' + n.className;});})()""")
    assert over == [], over
    _click(browser, _rl("coder") + ' [data-rl-pick-color="text-green-400"]')
    _until(lambda: "color: text-green-400" in coder.read_text(encoding="utf-8"), what="the tapped colour")
    browser.eval("%s.scrollIntoView({block: 'start'})" % _q(_rl("coder")))
    _shot(browser, "settings-roles-390.png")
    _audit(world, None)
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")


def test_pc2bf_quick_picks_and_another_device(world, browser):
    """A pick sends only the line it changes: two picks made at once both land, and a colour
    picked on another device is kept when this (older) screen then picks an icon."""
    _fresh(world)
    coder = _coder_moved(world)
    b2._load(browser, world)
    _open_roles(browser)
    _click(browser, _rl("coder") + " [data-rl-look]")
    _wait(browser, _rl("coder") + ' [data-rl-pick-icon="fa-bug"]')
    browser.eval("(function(){%s.click(); %s.click(); return true;})()"
                 % (_q(_rl("coder") + ' [data-rl-pick-icon="fa-bug"]'), _q(_rl("coder") + ' [data-rl-pick-color="text-red-400"]')))
    _until(lambda: ("icon: fa-bug" in coder.read_text(encoding="utf-8")
                    and "color: text-red-400" in coder.read_text(encoding="utf-8")), what="both quick picks")
    _wait(browser, _rl("coder") + ' [data-rl-icon="fa-bug"]')
    assert _api(world, "POST", "/api/persona/roles/coder", {"color": "text-blue-400"})["ok"]   # the other device
    _click(browser, _rl("coder") + ' [data-rl-pick-icon="fa-flask"]')
    _until(lambda: "icon: fa-flask" in coder.read_text(encoding="utf-8"), what="the icon pick")
    text = coder.read_text(encoding="utf-8")
    assert "color: text-blue-400" in text and "Code." in text, text
    b2._close_settings(browser)


def _selector_options(browser, sel):
    return browser.eval("Array.prototype.map.call(document.querySelectorAll(%s), function(o){"
                        "return [o.value, o.textContent.trim(), o.selected];})" % json.dumps(sel + " option"))


def _agent_card_options(browser):
    """Settings' model card role select (settings-ui.js renderAgentList), drawn into a host
    of its own so the open page is not touched."""
    browser.eval("""(async function(){var h=document.createElement('div'); h.id='settings-tab-content';
      h.setAttribute('data-pc2bf-host',''); document.body.appendChild(h);
      await window.renderAgentList(window._cachedAgents); return true;})()""")
    sel = "[data-pc2bf-host] select[onchange^=\"updateAgentRole('claude-a'\"]"
    got = _selector_options(browser, sel)
    browser.eval("document.querySelector('[data-pc2bf-host]').remove()")
    return got


def _hub_options(browser):
    """The mode hub's Role row (llm-controls-section.js), mounted in a host of its own."""
    browser.eval("""(function(){var h=document.createElement('div'); h.setAttribute('data-pc2bf-hub','');
      document.body.appendChild(h); window.LlmControlsSection.mount(h); return true;})()""")
    _wait(browser, "[data-pc2bf-hub] #mch-role-select", timeout=20)
    got = _selector_options(browser, "[data-pc2bf-hub] #mch-role-select")
    browser.eval("document.querySelector('[data-pc2bf-hub]').remove()")
    return got


def test_pc2bf_selector_same_list(world, browser):
    """One list everywhere (item 2): the model card's role select and the mode hub's Role
    row list the same roles as Settings > Roles (the catalogue): a built-in is there, a
    moved role whose file was deleted is not, though roles.json still has it; No role is
    an option; a pick that is in no list is kept and said, never shown as another role."""
    _fresh(world)
    _old_roles(world, {"coder": {"name": "Coder", "system_instruction": "Code."},
                       "scribe": {"name": "Scribe", "system_instruction": "Write."}})
    _move(world)
    assert _api(world, "POST", "/api/persona/roles/scribe/delete", {})["ok"]
    ids = sorted(e["id"] for e in _api(world, "GET", "/api/roles")["library"])
    assert "reviewer" in ids and "scribe" not in ids
    b2._load(browser, world, role="coder")
    browser.eval("window.switchTarget && window.switchTarget('claude-a')")
    for got in (_agent_card_options(browser), _hub_options(browser)):
        values = [v for v, _t, _s in got]
        assert values[:3] == ["__auto__", "__summarizer__", "default"], values
        assert sorted(values[3:]) == ids, (values, ids)
        assert [t for v, t, _s in got if v == "default"] == ["No role"]
        assert [v for v, _t, s in got if s] == ["coder"]
    b2._load(browser, world, role="gone-role")
    browser.eval("window.switchTarget && window.switchTarget('claude-a')")
    for got in (_agent_card_options(browser), _hub_options(browser)):
        picked = [(v, t) for v, t, s in got if s]
        assert picked == [("gone-role", "gone-role (not found)")], got
    b2._role(world, "claude-a", "default")


def test_pc2bf_registry_words():
    """Item 3: the settings search's words for Roles say what the screen is now."""
    js = (REPO / "js" / "components" / "settings" / "settings-registry.js").read_text(encoding="utf-8")
    start = js.index("d('behaviour.roles'")
    entry = js[start:js.index("})", start)]
    assert "Personalities like Coder" not in entry
    for word in ("file", "icon", "colour", "history"):
        assert word in entry, word
    for kw in ("'icon'", "'colour'", "'color'", "'history'", "'audit'"):
        assert kw in entry, kw


# ===========================================================================
# persona-c2b fix2, the page half: the "Not moved yet" row's actions, the Off switch,
# the persona's usual setup on "Make it Claude's usual", names drawn as text
# ===========================================================================

def _undone_world(world, roles):
    """roles.json moved to files, then the move undone: every role is "Not moved yet"."""
    _old_roles(world, roles)
    _move(world)
    got = _api(world, "POST", "/api/persona/move/undo", {})
    assert got.get("ok"), got


def _old_json(world):
    with open(os.path.join(world["relay"], "roles.json"), encoding="utf-8") as fh:
        return json.load(fh)


OLD_TWO = {"coder": {"name": "Coder", "system_instruction": "Code words.\nLine two.",
                     "icon": "fa-bug", "color": "text-red-400"},
           "scribe": {"name": "Scribe", "system_instruction": "Write."}}


def _walk_old_row(world, browser):
    """Open (its words, read only), Move into your roles folder (with Undo) and Delete
    (asks first, with Undo) on "Not moved yet" rows -- each read back from disk."""
    coder = Path(world["home"]) / "roles" / "coder.md"
    for rid in ("coder", "scribe"):
        assert browser.eval("%s.getAttribute('data-rl-source')" % _q(_rl(rid))) == "old", rid
        for act in ("data-rl-open", "data-rl-bring", "data-rl-delete"):
            assert _has(browser, _rl(rid) + " [%s]" % act), (rid, act)
    assert _text(browser, _rl("coder") + " [data-rl-bring]") == "Move into your roles folder"
    # Open: the words in the row, read only; a second tap closes them
    _click(browser, _rl("coder") + " [data-rl-open]")
    _wait(browser, _rl("coder") + " [data-rl-old-words]")
    words = _text(browser, _rl("coder") + " [data-rl-old-words]")
    assert "Code words." in words and "Line two." in words, words
    assert browser.eval("%s.getAttribute('aria-expanded')" % _q(_rl("coder") + " [data-rl-open]")) == "true"
    assert not _has(browser, _rl("coder") + " textarea, " + _rl("coder") + " [contenteditable]")
    _click(browser, _rl("coder") + " [data-rl-open]")
    browser.wait_for("!%s" % _q(_rl("coder") + " [data-rl-old-words]"), timeout=10)
    # Move into your roles folder: that one role, a file now; roles.json untouched; Undo
    _click(browser, _rl("coder") + " [data-rl-bring]")
    _wait(browser, "[data-rl] [data-rl-done] [data-rl-undo]")
    assert "roles folder" in _text(browser, "[data-rl] [data-rl-done]")
    _until(coder.is_file, what="coder.md made")
    _wait(browser, _rl("coder") + '[data-rl-source="user"]')
    text = coder.read_text(encoding="utf-8")
    assert "icon: fa-bug" in text and "Code words." in text, text
    assert not (Path(world["home"]) / "roles" / "scribe.md").exists()
    assert browser.eval("document.querySelectorAll(%s).length" % json.dumps(_rl("coder"))) == 1
    assert "coder" in _old_json(world)
    _click(browser, "[data-rl] [data-rl-done] [data-rl-undo]")
    _until(lambda: not coder.exists(), what="coder.md back in the trash")
    _wait(browser, _rl("coder") + '[data-rl-source="old"]')
    # Delete: asks first, out of roles.json, Undo puts it back
    _click(browser, _rl("scribe") + " [data-rl-delete]")
    assert "undo" in _text(browser, _rl("scribe") + " [data-rl-confirm]").lower()
    assert "scribe" in _old_json(world)
    _click(browser, _rl("scribe") + " [data-rl-confirm-yes]")
    _wait(browser, "[data-rl] [data-rl-done] [data-rl-undo]")
    browser.wait_for("!%s" % _q(_rl("scribe")), timeout=10)
    assert "scribe" not in _old_json(world)
    _click(browser, "[data-rl] [data-rl-done] [data-rl-undo]")
    _wait(browser, _rl("scribe") + '[data-rl-source="old"]')
    assert _old_json(world)["scribe"]["system_instruction"] == "Write."


def test_pc2bg_old_row_actions(world, browser):
    """Item 1 (1280): after the move's Undo, a "Not moved yet" row has Open, "Move into
    your roles folder" and Delete, each working; a failed bring is said on the row."""
    _fresh(world)
    _undone_world(world, OLD_TWO)
    b2._load(browser, world)
    _open_roles(browser)
    _walk_old_row(world, browser)
    _stub(browser, "/api/persona/roles/coder/bring", 400, {"error": "The disk said no."}, "POST")
    _click(browser, _rl("coder") + " [data-rl-bring]")
    browser.wait_for("(function(){var n=%s;return n && !n.hidden && n.textContent.indexOf('disk said no') !== -1;})()"
                     % _q(_rl("coder") + " [data-rl-say]"), timeout=15)
    assert not (Path(world["home"]) / "roles" / "coder.md").exists()
    _unstub(browser)
    # its words cannot be read: said in the row; a second tap closes it, a third reads again
    _stub(browser, "/api/persona/roles/scribe/old", 500, {"error": "The disk said no."}, "GET")
    _click(browser, _rl("scribe") + " [data-rl-open]")
    browser.wait_for("(function(){var n=%s;return n && n.textContent.indexOf('disk said no') !== -1;})()"
                     % _q(_rl("scribe") + " .pl-warn"), timeout=15)
    _unstub(browser)
    _click(browser, _rl("scribe") + " [data-rl-open]")
    _click(browser, _rl("scribe") + " [data-rl-open]")
    _wait(browser, _rl("scribe") + " [data-rl-old-words]")
    assert "Write." in _text(browser, _rl("scribe") + " [data-rl-old-words]")
    _click(browser, _rl("scribe") + " [data-rl-open]")
    _click(browser, _rl("coder") + " [data-rl-open]")
    _wait(browser, _rl("coder") + " [data-rl-old-words]")
    browser.eval("%s.scrollIntoView({block: 'start'})" % _q('[data-rl] [data-rl-group="old"]'))
    _shot(browser, "settings-roles-1280.png", '[data-rl] [data-rl-group="old"]')
    b2._close_settings(browser)


def test_pc2bg_old_row_actions_phone(world, browser):
    """Item 1 and the Off switch at 390: the same three actions and the switch, every
    button a 44 px target, nothing past the edge."""
    _fresh(world)
    _undone_world(world, OLD_TWO)
    b2._load(browser, world, PHONE)
    _open_roles_phone(browser)
    assert _has(browser, _rl("coder") + " [data-rl-switch]")
    small = browser.eval("""Array.prototype.filter.call(document.querySelectorAll('[data-rl] button'),
      function(b){var r=b.getBoundingClientRect(); return r.width > 0 && (r.height < 44 || r.width < 44);})
      .map(function(b){return b.outerHTML.slice(0, 80);})""")
    assert small == [], small
    _walk_old_row(world, browser)
    over = browser.eval("""(function(){var root=document.querySelector('[data-rl]'), edge=root.getBoundingClientRect().right;
      return Array.prototype.filter.call(root.querySelectorAll('*'), function(n){
        return n.getBoundingClientRect().right > edge + 1;}).map(function(n){return n.tagName + '.' + n.className;});})()""")
    assert over == [], over
    _click(browser, _rl("coder") + " [data-rl-open]")
    _wait(browser, _rl("coder") + " [data-rl-old-words]")
    browser.eval("%s.scrollIntoView({block: 'start'})" % _q(_rl("coder")))
    _shot(browser, "settings-roles-390.png", '[data-rl] [data-rl-group="old"]')
    browser.eval("window.PhoneShell.closeSheet && window.PhoneShell.closeSheet()")


def _panel_roles(browser):
    return [v for v, _t, _s in _selector_options(browser, "[data-pp-role]")]


def test_pc2bg_off_switch(world, browser):
    """Item 5: a role off in roles.json stays off after the move -- Settings > Roles shows
    it Off with a switch; both selectors and the panel's picker leave it out; switching it
    on brings it back everywhere, and off again takes it out. A project role that is off is
    shown Off with no switch (the team's file)."""
    _fresh(world)
    _old_roles(world, {"coder": {"name": "Coder", "system_instruction": "Code."},
                       "quiet": {"name": "Quiet", "system_instruction": "Q.", "enabled": False}})
    _move(world)
    quiet = Path(world["home"]) / "roles" / "quiet.md"
    assert "enabled: false" in quiet.read_text(encoding="utf-8")
    b2._write(os.path.join(world["project"], ".hyperrelay-shared", "roles", "team-off.md"),
              "---\nname: Team off\nenabled: false\n---\n\nT.\n")

    def offered(want):
        b2._load(browser, world)
        browser.eval("window.switchTarget && window.switchTarget('claude-a')")
        for got in (_agent_card_options(browser), _hub_options(browser)):
            values = [v for v, _t, _s in got]
            assert ("quiet" in values) is want and "coder" in values and "team-off" not in values, values
        _panel(browser, world, "off chat %s" % want)
        _wait(browser, "[data-pp-role]")
        values = _panel_roles(browser)
        assert ("quiet" in values) is want and "coder" in values and "team-off" not in values, values

    offered(False)
    _open_roles(browser)
    sw = _rl("quiet") + " [data-rl-switch]"
    assert browser.eval("%s.getAttribute('role')" % _q(sw)) == "switch"
    assert browser.eval("%s.getAttribute('aria-checked')" % _q(sw)) == "false"
    assert "Off" in _text(browser, _rl("quiet"))
    assert browser.eval("%s.getAttribute('aria-checked')" % _q(_rl("coder") + " [data-rl-switch]")) == "true"
    assert "Off" in _text(browser, _rl("team-off")) and not _has(browser, _rl("team-off") + " [data-rl-switch]")
    assert not _has(browser, _rl("reviewer") + " [data-rl-switch]")
    _click(browser, sw)
    _until(lambda: "enabled: true" in quiet.read_text(encoding="utf-8"), what="quiet switched on")
    browser.wait_for("%s.getAttribute('aria-checked') === 'true'" % _q(sw), timeout=10)
    assert quiet.read_text(encoding="utf-8").rstrip().endswith("Q.")
    offered(True)
    _open_roles(browser)
    _click(browser, sw)
    _until(lambda: "enabled: false" in quiet.read_text(encoding="utf-8"), what="quiet switched off")
    browser.wait_for("%s.getAttribute('aria-checked') === 'false'" % _q(sw), timeout=10)
    # a switch that fails is said on the row and changes nothing
    _stub(browser, "/api/persona/roles/coder/switch", 500, {"error": "The disk said no."}, "POST")
    _click(browser, _rl("coder") + " [data-rl-switch]")
    browser.wait_for("(function(){var n=%s;return n && !n.hidden && n.textContent.indexOf('disk said no') !== -1;})()"
                     % _q(_rl("coder") + " [data-rl-say]"), timeout=15)
    assert browser.eval("%s.getAttribute('aria-checked')" % _q(_rl("coder") + " [data-rl-switch]")) == "true"
    _unstub(browser)
    b2._close_settings(browser)
    offered(False)


def test_pc2bg_make_usual_brings_setup(world, browser):
    """Item 6: "Make it Claude's usual" for a persona picked in a chat brings its usual
    personality and role to the model, as a pick in profile scope does; Undo puts the
    persona, the personality and the role back."""
    _fresh(world)
    _two_personas(world)
    pers = [e["id"] for e in _api(world, "GET", "/api/persona/personalities")["entries"]]
    assert pers, "no personality to use"
    got = _api(world, "POST", "/api/persona/personas/scout/usual", {"usual": {"personality": pers[0], "role": "reviewer"}})
    assert got.get("ok"), got

    def profile_personality():
        prof = _api(world, "GET", "/api/makeup/claude-a/effective")["profile"].get("personality") or {}
        return prof.get("id") if prof.get("on") else None

    was_pers = profile_personality()
    assert was_pers != pers[0]
    _panel(browser, world, "usual setup chat")
    _choose(browser, '[data-pp-row="persona"] [data-pp-pick]', "scout")
    _wait(browser, '[data-pp-make-usual="persona"]')
    _click(browser, '[data-pp-make-usual="persona"]')
    _wait_toast(browser, "Scout is Claude's usual persona now")
    assert _bound(world) == "scout"
    assert _agent_role(world) == "reviewer"
    assert profile_personality() == pers[0]
    assert "usual setup came with it" in _toast(browser)
    _click(browser, "[data-mkp-toast] [data-mkp-undo]")
    _until(lambda: _bound(world) == "banyan", what="the persona put back")
    _until(lambda: _agent_role(world) == "default", what="the role put back")
    assert profile_personality() == was_pers


def test_pc2bg_names_drawn_as_text(world, browser):
    """Item 7: a project role named like markup is drawn as text by the model card's role
    select, the mode hub's Role row and Settings > Roles -- nothing runs."""
    _fresh(world)
    bad = "<img src=x onerror=window.__x=1>"
    b2._write(os.path.join(world["project"], ".hyperrelay-shared", "roles", "xss.md"),
              "---\nname: %s\n---\n\nX.\n" % bad)
    b2._load(browser, world)
    browser.eval("delete window.__x")
    browser.eval("window.switchTarget && window.switchTarget('claude-a')")
    for got in (_agent_card_options(browser), _hub_options(browser)):
        assert [t for v, t, _s in got if v == "xss"] == [bad], got
    _open_roles(browser)
    assert _text(browser, _rl("xss") + " strong") == bad
    assert not _has(browser, "[data-rl] img")
    time.sleep(0.5)
    assert browser.eval("typeof window.__x") == "undefined"
    b2._close_settings(browser)
