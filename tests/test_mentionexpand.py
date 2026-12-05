"""mentionexpand -- an @-mention reaches the model as its file.

Plan: docs/PLANS/rebuild-engine/2026-09-23-mentionexpand-an-at-mention-reaches-the-model-as-its-file.md
Dispatch: docs/superpowers/dispatch-queue/2026-09-23-mentionexpand-implement.md (+ ADDENDUM 1)

What a person gets when they write ``@something`` in a Rebuild chat, checked in
both directions for every case: what must be sent is in the request, and what
must not be sent is nowhere in it (not in a part, not in a note, not in the
person's own words).

* the file itself, as its own typed part on the turn being sent (D1), for a
  typed name, a dropped file's saved copy, and a full path (quoted when it has
  spaces); a folder as a listing, never its files' contents;
* secrets refused by a list no setting overrides, the person's own
  ``.hyperrelayignore`` refused too, gitignored files still sent (ADDENDUM 1);
* binary and non-UTF-8 refused in plain words, never replacement characters;
* size caps from the model's context window, a visible cut marker, 50000
  characters only when the window is unknown (D2);
* earlier turns keep the mention, not the body (D4);
* every provider family's request carries the part in its own shape, and the
  token meter counts it; nothing here makes a network call (D5).

Every file is written under a pytest temp folder; nothing touches the repo tree.

Run: py -m pytest tests/test_mentionexpand.py -q
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from server.engine_rebuild import mention_expand as mx  # noqa: E402
from server.engine_rebuild import mention_guard as mg  # noqa: E402

README_TEXT = "# Demo project\nREADME-BODY-7f3a\n"
SECRET_TEXT = "API_KEY=SECRET-BODY-9c1e"
WINDOW = 200_000  # a known context window, in tokens


# ---------------------------------------------------------------------------
# Fixtures -- a small project on disk
# ---------------------------------------------------------------------------

def _write(path: Path, data, binary=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if binary:
        path.write_bytes(data)
    else:
        path.write_bytes(data.encode("utf-8"))
    return path


@pytest.fixture
def project(tmp_path, monkeypatch):
    root = tmp_path / "proj"
    root.mkdir()
    _write(root / "README.md", README_TEXT)
    _write(root / "src" / "app.py", "def main():\n    return 'APP-BODY-51d0'\n")
    _write(root / "src" / "util" / "helpers.py", "HELPER-BODY-0b2e = 1\n")
    _write(root / ".pinpals" / "chat-attachments" / "notes.txt", "DROPPED-BODY-44aa\n")
    _write(root / ".gitignore", "build/\n*.log\n")
    _write(root / "build" / "out.txt", "BUILD-BODY-e1e1\n")
    # Secrets and the files the dispatch names.
    _write(root / ".env", SECRET_TEXT)
    _write(root / ".env.local", SECRET_TEXT)
    _write(root / "relay" / "roster.json", '{"api_key": "SECRET-BODY-9c1e"}')
    _write(root / "relay" / "config.json", '{"api_key": "SECRET-BODY-9c1e"}')
    _write(root / ".git" / "config", "[remote] url=SECRET-BODY-9c1e\n")
    _write(root / "keys" / "server.pem", SECRET_TEXT)
    _write(root / "keys" / "deploy.key", SECRET_TEXT)
    _write(root / "keys" / "store.pfx", SECRET_TEXT)
    _write(root / "keys" / "store.p12", SECRET_TEXT)
    _write(root / "keys" / "id_rsa_work", SECRET_TEXT)
    _write(root / "keys" / "id_ed25519", SECRET_TEXT)
    _write(root / "phone-key", SECRET_TEXT)
    _write(root / "phone-key.meta", SECRET_TEXT)
    # The phone key's home is moved to a temp folder so its rule is testable.
    state_dir = tmp_path / "state"
    _write(state_dir / "anything.txt", SECRET_TEXT)
    monkeypatch.setenv("HYPERRELAY_STATE_DIR", str(state_dir))
    return root


def _texts(expansion) -> str:
    return "\n".join(p.get("text", "") for p in expansion.parts)


def _file_parts(expansion):
    return [p for p in expansion.parts if p.get("type") == "text" and "attached with @" in p["text"]]


def _expand(text, root, window=WINDOW):
    return mx.expand_mentions(text, str(root), window)


# ---------------------------------------------------------------------------
# D1 -- the file reaches the model, as its own typed part
# ---------------------------------------------------------------------------

def test_typed_mention_sends_the_file(project):
    out = _expand("Explain @README.md please", project)
    parts = _file_parts(out)
    assert len(parts) == 1
    assert parts[0]["type"] == "text" and set(parts[0]) == {"type", "text"}
    assert "README-BODY-7f3a" in parts[0]["text"]
    assert "README.md" in parts[0]["text"].splitlines()[0]
    assert out.notes == ()


def test_negative_no_mention_sends_nothing(project):
    out = _expand("Explain the README please", project)
    assert out.parts == () and out.notes == ()


def test_email_address_is_not_a_mention(project):
    _write(project / "example.com", "EMAIL-BODY-0000")
    out = _expand("write to someone@example.com", project)
    assert out.parts == () and out.notes == ()


def test_dropped_file_saved_copy_is_sent(project):
    """dropmention's chip names the copy under .pinpals (gitignored in HyperRelay)."""
    out = _expand("look at @.pinpals/chat-attachments/notes.txt", project)
    assert "DROPPED-BODY-44aa" in _texts(out)
    assert out.notes == ()


def test_full_path_outside_the_project_is_sent(project, tmp_path):
    """droppath's chip carries a full path; phoneparity made the phone the same
    as the PC (server/droppath.py:17-22), so there is one rule for both."""
    outside = _write(tmp_path / "elsewhere" / "plan.md", "OUTSIDE-BODY-77")
    out = _expand("see @%s now" % outside, project)
    assert "OUTSIDE-BODY-77" in _texts(out)
    assert out.notes == ()


def test_quoted_full_path_with_spaces_is_sent(project, tmp_path):
    spaced = _write(tmp_path / "with space" / "a b.md", "SPACED-BODY-12")
    out = _expand('see @"%s", then answer' % spaced, project)
    assert "SPACED-BODY-12" in _texts(out)


def test_backslash_project_path_is_sent(project):
    out = _expand(r"see @src\app.py", project)
    assert "APP-BODY-51d0" in _texts(out)


def test_trailing_punctuation_is_not_part_of_the_name(project):
    out = _expand("Is @README.md, or @src/app.py.", project)
    body = _texts(out)
    assert "README-BODY-7f3a" in body and "APP-BODY-51d0" in body
    assert out.notes == ()


def test_several_mentions_arrive_in_order_and_once_each(project):
    out = _expand("@src/app.py then @README.md and again @README.md", project)
    parts = _file_parts(out)
    assert len(parts) == 2
    assert "APP-BODY-51d0" in parts[0]["text"]
    assert "README-BODY-7f3a" in parts[1]["text"]


def test_folder_is_a_listing_not_the_contents(project):
    out = _expand("what is in @src", project)
    body = _texts(out)
    assert "app.py" in body and "util/" in body and "helpers.py" in body
    assert "APP-BODY-51d0" not in body and "HELPER-BODY-0b2e" not in body
    assert "listing" in _file_parts(out)[0]["text"].splitlines()[0]


def test_folder_listing_hides_git_and_ignored_entries(project):
    _write(project / ".hyperrelayignore", "src/util/\n")
    out = _expand("what is in @.", project)
    body = _texts(out)
    assert "README.md" in body
    lines = [line.strip() for line in body.splitlines()[1:]]
    assert ".git/" not in lines and not any(l.startswith("config ") for l in lines)
    assert any(l.startswith(".gitignore ") for l in lines), "a normal dot-file is hidden"
    assert "helpers.py" not in body


def test_missing_file_is_named_not_silent(project):
    out = _expand("open @nothere.py", project)
    assert out.parts and not _file_parts(out)
    assert out.notes == ("HyperRelay could not find nothere.py, so nothing was sent for it.",)
    assert out.notes[0] in _texts(out)


def test_bare_word_that_is_not_a_file_is_left_alone(project):
    out = _expand("thanks @claude", project)
    assert out.parts == () and out.notes == ()


# ---------------------------------------------------------------------------
# ADDENDUM 1 -- secrets, the ignore file, binaries
# ---------------------------------------------------------------------------

SECRET_MENTIONS = [
    ".env", ".env.local", "relay/roster.json", "relay/config.json", ".git/config",
    "keys/server.pem", "keys/deploy.key", "keys/store.pfx", "keys/store.p12",
    "keys/id_rsa_work", "keys/id_ed25519", "phone-key", "phone-key.meta",
]


@pytest.mark.parametrize("name", SECRET_MENTIONS)
def test_secret_is_refused_with_the_note(project, name):
    out = _expand("read @%s" % name, project)
    assert "SECRET-BODY-9c1e" not in _texts(out)
    assert not _file_parts(out)
    assert out.notes == ("HyperRelay did not send %s: it may hold secrets." % name,)
    assert out.notes[0] in _texts(out), "the model is not told"


def test_secret_by_full_path_is_refused(project):
    out = _expand("read @%s" % (project / ".env"), project)
    assert "SECRET-BODY-9c1e" not in _texts(out)
    assert out.notes and "may hold secrets" in out.notes[0]


def test_phone_key_home_is_refused(project, tmp_path):
    inside_state = tmp_path / "state" / "anything.txt"
    out = _expand("read @%s" % inside_state, project)
    assert "SECRET-BODY-9c1e" not in _texts(out)
    assert out.notes and "may hold secrets" in out.notes[0]


def test_the_ide_relay_folder_is_refused(project, tmp_path, monkeypatch):
    from server.routes.shared_state import state
    relay = tmp_path / "ide-relay"
    _write(relay / "chats" / "c.json", SECRET_TEXT)
    monkeypatch.setattr(state, "relay_dir", str(relay))
    out = _expand("read @%s" % (relay / "chats" / "c.json"), project)
    assert "SECRET-BODY-9c1e" not in _texts(out)
    assert out.notes and "may hold secrets" in out.notes[0]


def test_link_to_a_secret_is_refused(project):
    link = project / "innocent.txt"
    try:
        os.symlink(project / ".env", link)
    except (OSError, NotImplementedError) as exc:
        pytest.skip("this machine cannot make a file link: %s" % exc)
    out = _expand("read @innocent.txt", project)
    assert "SECRET-BODY-9c1e" not in _texts(out)
    assert out.notes and "may hold secrets" in out.notes[0]


def test_readme_beside_the_secrets_is_still_sent(project):
    """The allow polarity of the secret list, in one message with a refusal."""
    out = _expand("@.env and @README.md", project)
    assert "README-BODY-7f3a" in _texts(out)
    assert "SECRET-BODY-9c1e" not in _texts(out)
    assert len(out.notes) == 1


def test_hyperrelayignore_refuses(project):
    _write(project / ".hyperrelayignore", "# mine\nsrc/*.py\n")
    out = _expand("read @src/app.py", project)
    assert "APP-BODY-51d0" not in _texts(out)
    assert out.notes == ("HyperRelay did not send src/app.py: it is listed in .hyperrelayignore.",)


def test_hyperrelayignore_negation_and_folders(project):
    _write(project / ".hyperrelayignore", "src/\n!src/app.py\n")
    # A file under an ignored folder stays ignored (gitignore rule).
    out = _expand("read @src/util/helpers.py", project)
    assert "HELPER-BODY-0b2e" not in _texts(out) and out.notes


def test_hyperrelayignore_cannot_unlock_a_secret(project):
    _write(project / ".hyperrelayignore", "!.env\n")
    out = _expand("read @.env", project)
    assert "SECRET-BODY-9c1e" not in _texts(out)


def test_gitignored_file_is_still_sent(project):
    """People mention build output on purpose: .gitignore is not a deny list."""
    out = _expand("read @build/out.txt", project)
    assert "BUILD-BODY-e1e1" in _texts(out)
    assert out.notes == ()


@pytest.mark.parametrize("rule,path,is_dir,expected", [
    ("*.log", "a/b/x.log", False, True),
    ("*.log", "x.txt", False, False),
    ("/top.txt", "top.txt", False, True),
    ("/top.txt", "sub/top.txt", False, False),
    ("docs/*.md", "docs/a.md", False, True),
    ("docs/*.md", "docs/deep/a.md", False, False),
    ("**/gen/", "a/b/gen", True, True),
    ("**/gen/", "a/b/gen", False, False),
    ("out/**", "out/x/y.txt", False, True),
    ("a/**/z.txt", "a/z.txt", False, True),
    ("a/**/z.txt", "a/b/c/z.txt", False, True),
    ("file?.txt", "file1.txt", False, True),
    ("[ab].txt", "b.txt", False, True),
    ("[!ab].txt", "b.txt", False, False),
])
def test_ignore_syntax_is_gitignore_syntax(tmp_path, rule, path, is_dir, expected):
    _write(tmp_path / ".hyperrelayignore", rule + "\n")
    rules = mg.load_ignore_rules(str(tmp_path))
    assert rules.matches(path, is_dir=is_dir) is expected


def test_binary_is_refused_in_plain_words(project):
    _write(project / "blob.dat", b"\x00\x01\x02BINARY-BODY\xff\xfe" * 50, binary=True)
    out = _expand("read @blob.dat", project)
    assert "BINARY-BODY" not in _texts(out)
    assert "�" not in _texts(out)
    assert out.notes == ("HyperRelay did not send blob.dat: it is not a text file.",)


def test_non_utf8_is_refused_in_plain_words(project):
    _write(project / "latin.txt", "caf\xe9 LATIN-BODY".encode("latin-1"), binary=True)
    out = _expand("read @latin.txt", project)
    assert "LATIN-BODY" not in _texts(out)
    assert "�" not in _texts(out)
    assert out.notes == ("HyperRelay did not send latin.txt: it is not UTF-8 text.",)


def test_utf16_with_a_byte_order_mark_is_sent(project):
    _write(project / "wide.txt", "WIDE-BODY-é".encode("utf-16"), binary=True)
    out = _expand("read @wide.txt", project)
    assert "WIDE-BODY-é" in _texts(out)


def test_picture_mention_the_image_path_did_not_take_is_named(project):
    _write(project / "art" / "logo.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, binary=True)
    out = _expand("see @art/logo.png", project)
    assert out.notes == (
        "HyperRelay did not send art/logo.png: it is a picture. Drop or paste the "
        "picture into the chat box to show it.",
    )


def test_picture_in_the_project_root_is_left_to_the_image_path(project):
    """``_resolve_at_image_refs`` already turns ``@name.png`` in the root into an
    image part; the file expander must neither duplicate it nor add a note."""
    _write(project / "shot.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, binary=True)
    out = _expand("see @shot.png", project)
    assert out.parts == () and out.notes == ()


def test_relative_path_climbing_out_is_refused(project, tmp_path):
    _write(tmp_path / "sibling.txt", "SIBLING-BODY")
    out = _expand("read @../sibling.txt", project)
    assert "SIBLING-BODY" not in _texts(out)
    assert out.notes == (
        "HyperRelay did not send ../sibling.txt: it is outside the open project. "
        "Paste its full path to link it.",
    )


def test_no_open_project_leaves_relative_mentions_unfound(tmp_path):
    out = mx.expand_mentions("read @README.md", "", WINDOW)
    assert out.notes == ("HyperRelay could not find README.md, so nothing was sent for it.",)


def test_empty_file_is_sent_as_empty(project):
    _write(project / "empty.txt", "")
    out = _expand("read @empty.txt", project)
    assert _file_parts(out) and "empty" in _file_parts(out)[0]["text"].lower()


# ---------------------------------------------------------------------------
# D2 -- size, from the model's context window
# ---------------------------------------------------------------------------

def test_caps_come_from_the_context_window():
    small = mx.caps_for(100_000)
    large = mx.caps_for(1_000_000)
    assert large[0] == 10 * small[0] and large[1] == 10 * small[1]
    assert small[0] < small[1]


@pytest.mark.parametrize("window", [None, 0, -5])
def test_unknown_window_falls_back_to_50000(window):
    assert mx.caps_for(window)[0] == 50_000


def test_oversize_file_is_cut_with_a_marker(project):
    file_cap, _turn = mx.caps_for(WINDOW)
    body = ("0123456789" * ((file_cap // 10) + 500))
    _write(project / "big.txt", body)
    out = _expand("read @big.txt", project)
    part = _file_parts(out)[0]["text"]
    assert body[:file_cap] in part
    assert body[: file_cap + 10] not in part
    assert "HyperRelay cut this file here" in part and "big.txt" in part.splitlines()[-1]
    assert out.notes == (
        "HyperRelay sent only the start of big.txt: it is too long for the model's "
        "context. The model can open the rest with its file tools.",
    )


def test_file_under_the_cap_is_not_cut(project):
    file_cap, _turn = mx.caps_for(WINDOW)
    body = "x" * (file_cap - 10)
    _write(project / "fits.txt", body)
    out = _expand("read @fits.txt", project)
    assert body in _texts(out) and "cut this file" not in _texts(out)
    assert out.notes == ()


def test_a_smaller_window_cuts_sooner(project):
    body = "y" * 30_000
    _write(project / "mid.txt", body)
    assert "cut this file" not in _texts(_expand("@mid.txt", project, window=200_000))
    assert "cut this file" in _texts(_expand("@mid.txt", project, window=50_000))


def test_the_turn_cap_stops_further_files(project):
    file_cap, turn_cap = mx.caps_for(WINDOW)
    names = []
    for i in range(turn_cap // file_cap + 2):
        name = "f%d.txt" % i
        _write(project / name, "z" * file_cap)
        names.append(name)
    out = _expand(" ".join("@" + n for n in names), project)
    sent = sum(len(p["text"]) for p in _file_parts(out))
    assert sent <= turn_cap + 2_000 * len(names)
    over = [n for n in out.notes if "already carries as much file text" in n]
    assert over, out.notes
    assert over[-1] == (
        "HyperRelay did not send %s: this message already carries as much file text "
        "as the model can take. Ask the model to open it with its file tools." % names[-1]
    )


# ---------------------------------------------------------------------------
# The seam -- parse_stream_request (D0, D1, D4)
# ---------------------------------------------------------------------------

def _parse(monkeypatch, root, message, history=(), extra=None, model="claude-opus-5-5"):
    import server.routes.stream_request_parser as parser_mod
    from server.routes.shared_state import state

    record = {"provider": "anthropic", "model": model, "api_key": "sk-test"}
    monkeypatch.setattr(parser_mod, "_resolve_agent_config", lambda data: record)
    monkeypatch.setattr(parser_mod, "model_supports_tool_calling", lambda m, *_a: False)
    # toolsfirst S1: _conversation reads the history through
    # _history_and_last_words (the history plus the newest saved words).
    monkeypatch.setattr(parser_mod, "_history_and_last_words", lambda *a: (tuple(history), None))
    # The words above read as unsaved, which carry a note from the request
    # clock (toolsfirst S1 fix-1, proven in tests/test_turnspeed.py); these
    # cases are about mentions, so that clock reads nothing here.
    monkeypatch.setattr(parser_mod.model_notes, "request_timestamp", lambda: None)
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(root))
    body = {"message": message}
    body.update(extra or {})
    config, _key, err = parser_mod.parse_stream_request(body)
    assert err is None, err
    return config


def test_the_turn_being_sent_carries_the_file_before_the_words(monkeypatch, project):
    config = _parse(monkeypatch, project, "Explain @README.md")
    last = config.messages[-1]
    assert last["role"] == "user" and isinstance(last["content"], list)
    kinds = [p["type"] for p in last["content"]]
    assert kinds == ["text", "text"]
    assert "README-BODY-7f3a" in last["content"][0]["text"]
    assert last["content"][-1]["text"] == "Explain @README.md", "the person's words changed"
    assert config.mention_notes == ()


def test_negative_a_turn_without_mentions_is_unchanged(monkeypatch, project):
    config = _parse(monkeypatch, project, "hello there")
    assert config.messages[-1] == {"role": "user", "content": "hello there"}


def test_refusal_notes_ride_the_config_for_the_person(monkeypatch, project):
    config = _parse(monkeypatch, project, "read @.env")
    assert config.mention_notes == ("HyperRelay did not send .env: it may hold secrets.",)
    flat = repr(config.messages)
    assert "SECRET-BODY-9c1e" not in flat
    assert "HyperRelay did not send .env: it may hold secrets." in flat


def test_earlier_turns_keep_the_mention_not_the_body(monkeypatch, project):
    history = (
        {"role": "user", "content": "first look at @README.md"},
        {"role": "assistant", "content": "done"},
    )
    config = _parse(monkeypatch, project, "and now?", history=history)
    assert config.messages[0] == {"role": "user", "content": "first look at @README.md"}
    assert "README-BODY-7f3a" not in repr(config.messages)


def test_another_agents_words_are_not_expanded(monkeypatch, project):
    """Only the PERSON's words attach files: a model that writes @.pinpals/...
    or a full path must not make the next model receive that file."""
    history = ({"role": "user", "content": "[Team -- Gemini]:\nsee @src/app.py"},)
    config = _parse(monkeypatch, project, "your turn", history=history)
    assert "APP-BODY-51d0" not in repr(config.messages)


def test_the_parser_never_writes_the_chat_file(monkeypatch, project, tmp_path):
    from server.routes.shared_state import state
    chats = tmp_path / "chats"
    chats.mkdir()
    chat = chats / "c.json"
    chat.write_text('[{"sender": "User", "message": "look @README.md"}]', encoding="utf-8")
    before = chat.read_bytes()
    monkeypatch.setattr(state, "chats_dir", str(chats))
    _parse(monkeypatch, project, "look @README.md", extra={"chat": "c.json"})
    assert chat.read_bytes() == before


def test_inline_pictures_stay_beside_the_file(monkeypatch, project):
    png = "data:image/png;base64,iVBORw0KGgo="
    config = _parse(monkeypatch, project, "see @README.md", extra={
        "content_parts": [{"type": "text", "text": "see @README.md"},
                          {"type": "image", "data": png}],
    })
    kinds = [p["type"] for p in config.messages[-1]["content"]]
    assert kinds == ["text", "text", "image"]


def test_unknown_model_gets_the_floor_caps(monkeypatch, project):
    body = "q" * 60_000
    _write(project / "long.txt", body)
    config = _parse(monkeypatch, project, "@long.txt", model="some-future-model-x")
    text = config.messages[-1]["content"][0]["text"]
    assert "HyperRelay cut this file here" in text


def test_the_old_text_expander_is_gone():
    import server.routes.stream_request_parser as parser_mod
    assert not hasattr(parser_mod, "_resolve_at_text_refs")


# ---------------------------------------------------------------------------
# D5 -- each provider family carries the part in its own shape; the meter counts it
# ---------------------------------------------------------------------------

def _expanded_messages(monkeypatch, project):
    return _parse(monkeypatch, project, "Explain @README.md").messages


def test_anthropic_shape(monkeypatch, project):
    from server.engine_rebuild.anthropic_cache_markers import normalize_message_content
    wire = normalize_message_content(_expanded_messages(monkeypatch, project))
    blocks = wire[-1]["content"]
    assert wire[-1]["role"] == "user"
    assert [b["type"] for b in blocks] == ["text", "text"]
    assert "README-BODY-7f3a" in blocks[0]["text"]
    assert all(set(b) <= {"type", "text", "cache_control"} for b in blocks)


@pytest.mark.parametrize("module", [
    "server.engine_rebuild.openai_stream",
    "server.engine_rebuild.deepseek_stream",
    "server.engine_rebuild.xai_stream",
])
def test_openai_compatible_shapes(monkeypatch, project, module):
    import importlib
    mod = importlib.import_module(module)
    wire = mod._translate_messages((), _expanded_messages(monkeypatch, project))
    last = wire[-1]
    assert last["role"] == "user"
    content = last["content"]
    if isinstance(content, list):
        assert [c["type"] for c in content] == ["text", "text"]
        assert "README-BODY-7f3a" in content[0]["text"]
    else:  # a family that flattens a user turn to one string still carries it
        assert "README-BODY-7f3a" in content and "Explain @README.md" in content


def test_responses_shape(monkeypatch, project):
    from server.engine_rebuild.openai_compat_history import translate_messages
    from server.engine_rebuild.responses_stream import _cc_messages_to_responses_input
    cc = translate_messages((), _expanded_messages(monkeypatch, project))
    _instructions, items = _cc_messages_to_responses_input(cc)
    user = [i for i in items if i.get("role") == "user"][-1]
    assert [c["type"] for c in user["content"]] == ["input_text", "input_text"]
    assert "README-BODY-7f3a" in user["content"][0]["text"]


def test_vertex_shape(monkeypatch, project):
    from server.engine_rebuild.vertex_stream import _translate_messages
    wire = _translate_messages(_expanded_messages(monkeypatch, project))
    parts = wire[-1]["parts"]
    assert wire[-1]["role"] == "user" and len(parts) == 2
    assert "README-BODY-7f3a" in parts[0]["text"]


def test_gemini_shape(monkeypatch, project):
    pytest.importorskip("google.genai")
    from server.engine_rebuild.google_stream import _translate_messages
    wire = _translate_messages(_expanded_messages(monkeypatch, project))
    parts = wire[-1].parts
    assert wire[-1].role == "user" and len(parts) == 2
    assert "README-BODY-7f3a" in parts[0].text


def test_the_token_meter_counts_the_file(monkeypatch, project):
    from server.engine_rebuild.token_counter import count_messages
    _write(project / "sized.txt", "word " * 4_000)
    with_file = _parse(monkeypatch, project, "Explain @sized.txt").messages
    without = _parse(monkeypatch, project, "Explain sized.txt").messages
    grown = count_messages(list(with_file), "claude-opus-5-5") - count_messages(list(without), "claude-opus-5-5")
    assert grown >= 2_000, grown


# ---------------------------------------------------------------------------
# The person sees the same words -- the mention_notes stream frame
# ---------------------------------------------------------------------------

def test_mention_notes_frame_is_registered_and_carries_the_notes():
    import json
    from server.engine_rebuild.sse_event_catalog import WireEventCatalog
    from server.engine_rebuild.sse_format import format_sse_event
    from server.engine_rebuild.stream_events import MentionNotesEvent
    frame = format_sse_event(MentionNotesEvent(notes=("a note",)))
    assert WireEventCatalog.wire_name_for(MentionNotesEvent) == "mention_notes"
    assert frame.startswith("event: mention_notes\n")
    payload = json.loads(frame.split("data: ", 1)[1].strip())
    assert payload == {"notes": ["a note"]}


class _Wire:
    def __init__(self):
        self.chunks = []

    def write(self, data):
        self.chunks.append(data)

    def flush(self):
        pass


class _Handler:
    def __init__(self):
        self.wfile = _Wire()


def test_the_stream_route_writes_the_notes_frame():
    from server.routes.sse_header_emitter import write_mention_notes
    handler = _Handler()
    write_mention_notes(handler, ("HyperRelay did not send .env: it may hold secrets.",))
    wire = b"".join(handler.wfile.chunks).decode("utf-8")
    assert "mention_notes" in wire and "may hold secrets" in wire


class _OpeningHandler(_Handler):
    def __init__(self):
        super().__init__()
        self.log = []
        self.wfile.write = lambda data: self.log.append(("frame", data))

    def send_response(self, code):
        self.log.append(("status", code))

    def send_header(self, name, value):
        self.log.append(("header", name))

    def end_headers(self):
        self.log.append(("end_headers", None))


def test_opening_the_stream_sends_headers_then_the_notes():
    from server.routes.sse_header_emitter import open_sse_stream
    handler = _OpeningHandler()
    open_sse_stream(handler, ("HyperRelay did not send .env: it may hold secrets.",))
    kinds = [k for k, _ in handler.log]
    assert kinds[0] == "status" and kinds.index("end_headers") < kinds.index("frame")
    assert b"event: mention_notes" in handler.log[-1][1]


def test_negative_opening_the_stream_without_notes_writes_no_frame():
    from server.routes.sse_header_emitter import open_sse_stream
    handler = _OpeningHandler()
    open_sse_stream(handler, ())
    assert [k for k, _ in handler.log if k == "frame"] == []
    assert ("status", 200) in handler.log


def test_the_route_opens_the_stream_with_the_parsed_notes():
    """The route file carries its call; the parser tests prove the notes reach
    ``config.mention_notes``."""
    route = (REPO / "server" / "routes" / "engine_rebuild_stream.py").read_text(encoding="utf-8")
    assert "open_sse_stream(handler, config.mention_notes)" in route
    assert "send_sse_headers(handler)" not in route  # one opening path, not two


def test_the_event_is_one_contract_in_its_own_module():
    import typing
    from server.engine_rebuild import mention_notes_event, stream_events
    from server.engine_rebuild.sse_event_catalog import WireEventCatalog
    assert stream_events.MentionNotesEvent is mention_notes_event.MentionNotesEvent
    assert mention_notes_event.MentionNotesEvent in typing.get_args(stream_events.StreamEvent)
    entry = {e["name"]: e for e in WireEventCatalog.json_schema()["events"]}["mention_notes"]
    assert entry["payload_schema"] == mention_notes_event.MentionNotesEvent.WIRE["payload_schema"]


def test_negative_no_notes_no_frame():
    from server.routes.sse_header_emitter import write_mention_notes
    handler = _Handler()
    write_mention_notes(handler, ())
    assert handler.wfile.chunks == []


def test_the_client_shows_each_note():
    client = (REPO / "js" / "services" / "rebuild_stream_client.js").read_text(encoding="utf-8")
    controller = (REPO / "js" / "features" / "streaming" / "stream-controller.js").read_text(encoding="utf-8")
    assert "case 'mention_notes':" in client and "onMentionNotes" in client
    assert "onMentionNotes" in controller and "showMentionNotes" in controller


# ---------------------------------------------------------------------------
# The person's path, in a real browser: type a mention, press Enter, read the
# note. The real page, the real composer, the real stream controller and the
# real notice card; only the Rebuild stream's reply is stubbed, and its bytes
# come from the server's own formatter (a recorded shape, no provider call).
# ---------------------------------------------------------------------------

NOTE = "HyperRelay did not send .env: it may hold secrets."


@pytest.fixture(scope="module")
def ide():
    sync_api = pytest.importorskip("playwright.sync_api")
    sys.path.insert(0, str(REPO / "tests"))
    import lib_phone_shell_harness as harness
    project = harness.make_project()
    previous = harness.point_workspace_at(project)
    server = harness.Server(project)
    try:
        server.start()
        with sync_api.sync_playwright() as pw:
            try:
                browser = pw.chromium.launch()
            except Exception as exc:  # no bundled Chromium on this machine
                pytest.skip("Playwright Chromium not installed: %s" % exc)
            yield browser, server
            browser.close()
    finally:
        server.stop()
        harness.restore_workspace(previous)
        harness.cleanup_project(project)


def _stream_bytes(notes):
    from server.engine_rebuild.sse_format import format_sse_event, format_sse_stream_end
    from server.engine_rebuild.stream_events import MentionNotesEvent
    body = format_sse_event(MentionNotesEvent(notes=tuple(notes))) if notes else ""
    return body + format_sse_stream_end()


def _send_from_the_composer(ide, words, stream_body):
    browser, server = ide
    page = browser.new_page(viewport={"width": 1280, "height": 860})
    page.goto(server.url)
    page.wait_for_function(
        "typeof window.sendMessageStreaming === 'function' && window.SafetyNotice"
        " && document.getElementById('prompt-input') !== null",
        timeout=90000,
    )
    page.evaluate(
        """(body) => {
            window.engineMode = 'rebuild';
            window.__mentionSends = [];
            const real = window.fetch.bind(window);
            window.fetch = function (url, opts) {
                const u = typeof url === 'string' ? url : ((url && url.url) || String(url));
                if (u.indexOf('/api/engine-rebuild/chat') !== -1) {
                    window.__mentionSends.push(opts && opts.body ? JSON.parse(opts.body) : null);
                    return Promise.resolve(new Response(body, {
                        status: 200, headers: {'Content-Type': 'text/event-stream'}}));
                }
                return real(url, opts);
            };
        }""",
        stream_body,
    )
    console = []
    page.on("console", lambda msg: console.append(msg.text))
    # A fresh chat per send: the stubbed stream never reaches the server, so the
    # hold the server put on the chat when it saved the words is never released,
    # and a second send into the same chat would steer that "answer" instead.
    page.evaluate("(name) => window.switchChat(name)", "mention-%s.json" % os.urandom(4).hex())
    page.click("#prompt-input")
    page.keyboard.type(words)
    page.keyboard.press("Enter")
    try:
        page.wait_for_function("window.__mentionSends.length > 0", timeout=30000)
    except Exception:
        raise AssertionError("the send never reached the stream:\n" + "\n".join(console[-40:]))
    return page


def test_the_person_sees_the_note_after_pressing_enter(ide):
    page = _send_from_the_composer(ide, "read @.env please", _stream_bytes([NOTE]))
    try:
        card = page.locator("[data-safety-notice='mention_file']")
        card.wait_for(state="visible", timeout=15000)
        assert card.locator(".safety-notice-summary").inner_text() == NOTE
        assert card.locator(".safety-notice-title").inner_text() == "A file you mentioned"
        box = card.bounding_box()
        assert box and box["width"] > 0 and box["height"] > 0
        sent = page.evaluate("window.__mentionSends[0]")
        assert "@.env" in sent["message"]
        # The person can dismiss it.
        card.locator(".safety-notice-dismiss").click()
        card.wait_for(state="detached", timeout=10000)
    finally:
        page.close()


def test_negative_no_notes_no_card(ide):
    page = _send_from_the_composer(ide, "hello there", _stream_bytes([]))
    try:
        page.wait_for_timeout(1500)
        assert page.locator("[data-safety-notice='mention_file']").count() == 0
    finally:
        page.close()
