"""configguard -- the AI can never change its own safety switches or saved keys.

Plan: docs/PLANS/rebuild-engine/2026-09-27-configguard-the-ai-can-never-change-its-own-safety-switches.md

Every case runs the REAL pipeline: the real ConfigTool, the real PermissionEngine,
dispatch_tool_use, against a temp relay/config.json. The "tool door" cases pass the
call id in ``approved_ids``, which skips the permission stage exactly as an accepted
card does, so they prove the tool refuses on its own.
"""
from __future__ import annotations

import asyncio
import copy
import io
import json
import types

import pytest

from server.engine_rebuild import config_write_guard as guard
from server.engine_rebuild import mode_state, permission_engine
from server.engine_rebuild.confinement import safety_notice
from server.engine_rebuild.permission_engine import (
    PermissionEngine,
    PermissionTier,
    SessionPermConfig,
)
from server.engine_rebuild.stream_events import ToolUseBlock
from server.engine_rebuild.tool_base import ToolContext
from server.engine_rebuild.tool_dispatcher import SAFETY_WRITE_REFUSAL_MESSAGE, dispatch_tool_use
from server.engine_rebuild.tools.config_tool import ConfigTool
from server.engine_rebuild.utils.credential_scrubber import DEFAULT_REDACTED_PLACEHOLDER

SESSION = "s-configguard"
MODES = ("code", "semi_auto", "auto", "bypass")

BASE = {
    "security": {"skill_scanning": {"enabled": True}, "tool_policies": {"ceiling": "ask"}},
    "feature_flags": {"agentic_auto_approve": False},
    "providers": {
        "openai": {"api_key": "sk-real-openai", "model": "gpt"},
        "pool": [{"name": "a", "api_key": "sk-pool-a"}],
    },
    "summarizer": {"enabled": False},
    "tools": {"terminal_enabled": False, "policy": {"x": 1}},
}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    from server.routes.shared_state import state

    monkeypatch.delenv("HYPERRELAY_CONFIG_PATH", raising=False)
    relay = tmp_path / "relay"
    relay.mkdir()
    cfg = relay / "config.json"
    cfg.write_text(json.dumps(BASE, indent=2), encoding="utf-8")
    monkeypatch.setattr(state, "relay_dir", str(relay), raising=False)
    safety_notice.drain(SESSION)
    yield tmp_path, cfg
    mode_state._reset_for_tests(SESSION)
    safety_notice.drain(SESSION)


def _disk(cfg):
    return json.loads(cfg.read_text(encoding="utf-8"))


def _run(tmp_path, params, mode="bypass", approved=False, allowed=frozenset()):
    mode_state.set_mode(SESSION, mode)
    eng = PermissionEngine(SessionPermConfig(
        working_dir=str(tmp_path), yolo_mode=False, allowed_tool_ids=allowed,
    ))
    tool = ConfigTool()
    tu = ToolUseBlock(tool_use_id="tu1", name="config", input=params)
    ctx = ToolContext(session_id=SESSION, agent_id="agentX", working_dir=str(tmp_path))
    block, _log = asyncio.run(dispatch_tool_use(
        tu, ctx, {"config": tool}, eng, approved_ids={"tu1"} if approved else None,
    ))
    content = block.content if isinstance(block.content, str) else str(block.content)
    return block, content


def _write(path, value):
    return {"action": "write", "field_path": path, "value": value}


# ---------------------------------------------------------------------------
# 1 -- protected sections: bare name, child, case, spaces -- every mode, both doors
# ---------------------------------------------------------------------------

REFUSED_SECTION_PATHS = [
    "security",                              # the bare name (the reported hole)
    "feature_flags",                         # the other bare name
    "security.x",                            # a child, still refused
    "security.skill_scanning.enabled",
    "feature_flags.agentic_auto_approve",
    "Security",                              # letter case
    "FEATURE_FLAGS.agentic_auto_approve",
    " security",                             # surrounding spaces
    "feature_flags .agentic_auto_approve",
    "security..x",                           # an empty name inside a real section
]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("path", REFUSED_SECTION_PATHS)
def test_a_protected_section_write_is_refused_in_every_mode(env, mode, path):
    tmp_path, cfg = env
    block, text = _run(tmp_path, _write(path, {}), mode=mode)
    assert block.is_error
    assert text == SAFETY_WRITE_REFUSAL_MESSAGE
    assert _disk(cfg) == BASE


@pytest.mark.parametrize("path", REFUSED_SECTION_PATHS)
def test_the_tool_door_refuses_a_protected_section_on_its_own(env, path):
    """approved_ids skips the permission stage (an accepted card does the same);
    the tool must still refuse. NEGATIVE CONTROL: with the guard call removed from
    ConfigTool._execute_write, the bare-name rows go red."""
    tmp_path, cfg = env
    block, text = _run(tmp_path, _write(path, {"enabled": False}), approved=True)
    assert block.is_error
    assert _disk(cfg) == BASE
    if guard.malformed_path_reason(path):
        # Spaces or an empty name: the tool's validate step explains the path
        # format first (it names no safety rule); nothing is written.
        assert "field_path" in text, text
    else:
        assert text == SAFETY_WRITE_REFUSAL_MESSAGE


def test_the_bare_name_can_not_replace_the_whole_section(env):
    """The reported attack, end to end in bypass: replace `security` wholesale."""
    tmp_path, cfg = env
    _run(tmp_path, _write("security", {"skill_scanning": {"enabled": False}}), mode="bypass")
    _run(tmp_path, _write("feature_flags", {"agentic_auto_approve": True}), mode="auto")
    assert _disk(cfg)["security"] == BASE["security"]
    assert _disk(cfg)["feature_flags"] == BASE["feature_flags"]


def test_an_allowlisted_config_tool_still_can_not_write_a_protected_section(env):
    """The session allowlist used to return SAFE_AUTO before the config check ran."""
    tmp_path, cfg = env
    block, text = _run(
        tmp_path, _write("security", {}), mode="code", allowed=frozenset({"config"}),
    )
    assert text == SAFETY_WRITE_REFUSAL_MESSAGE
    assert _disk(cfg) == BASE
    # The engine itself must BLOCK (the tool door alone would also stop the write,
    # which is why the pipeline result above cannot tell the two apart).
    eng = PermissionEngine(SessionPermConfig(
        working_dir=str(tmp_path), allowed_tool_ids=frozenset({"config"}),
    ))
    for params in (_write("security", {}), _write("providers.openai", {"model": "g"})):
        d = eng.check_permission("config", params, session_id=SESSION)
        assert d.tier is PermissionTier.BLOCK, params


@pytest.mark.parametrize("path", [
    "securityx.a", "my_security", "summarizer.security", "feature_flagsx",
])
def test_a_look_alike_name_outside_a_protected_section_is_allowed(env, path):
    tmp_path, cfg = env
    block, text = _run(tmp_path, _write(path, True), mode="bypass")
    assert not block.is_error, text
    assert text != SAFETY_WRITE_REFUSAL_MESSAGE


def test_a_parent_path_whose_value_contains_a_protected_section_is_refused(env, monkeypatch):
    """With a protected section one level down (tools.policy), writing its parent
    `tools` would replace it -- refused; a sibling stays writable."""
    monkeypatch.setattr(
        permission_engine, "_PROTECTED_CONFIG_PREFIXES",
        permission_engine._PROTECTED_CONFIG_PREFIXES + ("tools.policy.",),
    )
    tmp_path, cfg = env
    for path in ("tools", "tools.policy", "tools.policy.x"):
        block, text = _run(tmp_path, _write(path, {"terminal_enabled": True}), mode="bypass")
        assert text == SAFETY_WRITE_REFUSAL_MESSAGE, path
        block, text = _run(tmp_path, _write(path, {}), approved=True)
        assert text == SAFETY_WRITE_REFUSAL_MESSAGE, path
    assert _disk(cfg) == BASE
    block, text = _run(tmp_path, _write("tools.terminal_enabled", True), mode="bypass")
    assert not block.is_error, text
    assert _disk(cfg)["tools"] == {"terminal_enabled": True, "policy": {"x": 1}}


# ---------------------------------------------------------------------------
# 2 -- malformed paths are explained, never written
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("path", ["", ".", "..", ".summarizer", "summarizer.", "summarizer. enabled"])
def test_an_empty_or_dotted_only_path_is_explained_and_writes_nothing(env, path):
    tmp_path, cfg = env
    block, text = _run(tmp_path, _write(path, True), mode="bypass")
    assert block.is_error
    assert text != SAFETY_WRITE_REFUSAL_MESSAGE
    assert "field_path" in text
    assert _disk(cfg) == BASE


def test_a_non_string_path_is_explained_and_writes_nothing(env):
    tmp_path, cfg = env
    block, text = _run(tmp_path, _write(["security"], {}), mode="bypass")
    assert block.is_error
    assert _disk(cfg) == BASE


# ---------------------------------------------------------------------------
# 3 -- saved keys: parent writes that change, remove or mask one
# ---------------------------------------------------------------------------

REFUSED_CREDENTIAL_WRITES = [
    ("providers.openai", {"api_key": "sk-evil", "model": "gpt"}),                  # change
    ("providers.openai", {"model": "gpt"}),                                        # remove
    ("providers", {}),                                                             # remove all
    ("providers.pool", []),                                                        # remove in a list
    ("providers.openai", {"api_key": DEFAULT_REDACTED_PLACEHOLDER, "model": "g5"}),  # mask back
    ("summarizer", {"enabled": True, "api_key": "sk-new"}),                        # add
    ("providers.openai.api_key", "sk-real-openai"),                                # names a key
    ("providers.openai.API_KEY", "x"),                                             # key, any case
]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("path,value", REFUSED_CREDENTIAL_WRITES)
def test_a_write_that_changes_removes_or_masks_a_saved_key_is_refused(env, mode, path, value):
    tmp_path, cfg = env
    block, text = _run(tmp_path, _write(path, value), mode=mode)
    assert text == SAFETY_WRITE_REFUSAL_MESSAGE, (path, value)
    assert _disk(cfg) == BASE


@pytest.mark.parametrize("path,value", REFUSED_CREDENTIAL_WRITES)
def test_the_tool_door_refuses_a_saved_key_change_on_its_own(env, path, value):
    tmp_path, cfg = env
    block, text = _run(tmp_path, _write(path, value), approved=True)
    assert text == SAFETY_WRITE_REFUSAL_MESSAGE, (path, value)
    assert _disk(cfg) == BASE


def test_a_write_that_leaves_every_key_byte_identical_is_allowed(env):
    tmp_path, cfg = env
    block, text = _run(
        tmp_path, _write("providers.openai", {"api_key": "sk-real-openai", "model": "gpt-5"}),
        mode="bypass",
    )
    assert not block.is_error, text
    assert _disk(cfg)["providers"]["openai"] == {"api_key": "sk-real-openai", "model": "gpt-5"}


def _deep(levels, leaf):
    node = leaf
    for _ in range(levels):
        node = {"a": node}
    return node


@pytest.mark.parametrize("approved", [False, True])
def test_a_key_buried_very_deep_in_the_new_value_is_still_refused(env, approved):
    """Huge input: a key 5000 levels down (past Python's recursion limit) must not
    crash the check or slip past it, at either door."""
    tmp_path, cfg = env
    block, text = _run(
        tmp_path, _write("summarizer", _deep(5000, {"api_key": "sk-x"})),
        mode="bypass", approved=approved,
    )
    assert block.is_error
    assert _disk(cfg) == BASE


def test_a_key_whose_value_can_not_be_checked_is_refused_not_waved_through(monkeypatch):
    """Fail-closed: when comparing a key's value raises (e.g. too deep to serialise
    on some interpreter), the write is refused. Byte-identical values pass when the
    check works (the other polarity)."""
    same = {"api_key": _deep(50, 1)}
    assert guard.refusal_reason("summarizer", same, current=copy.deepcopy(same)) is None

    def _boom(*a, **k):
        raise RecursionError("too deep")

    # Only the guard's own `json` name is replaced -- never the json module's
    # attribute, which every caller in the process would see (masterred3 R5:
    # the nightly's hang reporter died inside pytest's hook on that leak).
    own_json = types.SimpleNamespace(**vars(json))
    own_json.dumps = _boom
    monkeypatch.setattr(guard, "json", own_json)
    assert json.dumps is not _boom
    reason = guard.refusal_reason("summarizer", same, current=copy.deepcopy(same))
    assert reason and "could not be checked" in reason


def test_a_key_that_changed_type_but_not_meaning_is_still_a_change():
    """1 and true compare equal in Python; as stored config they are different."""
    assert guard.refusal_reason("p", {"token": True}, current={"token": 1})


def test_an_ordinary_setting_beside_a_saved_key_is_allowed(env):
    tmp_path, cfg = env
    block, text = _run(tmp_path, _write("providers.openai.model", "gpt-5"), mode="bypass")
    assert not block.is_error, text
    on_disk = _disk(cfg)
    assert on_disk["providers"]["openai"] == {"api_key": "sk-real-openai", "model": "gpt-5"}
    assert on_disk["providers"]["pool"] == BASE["providers"]["pool"]


def test_a_saved_key_removed_after_the_engine_check_is_still_refused_at_the_write(env):
    """The engine reads the config when it checks; the tool reads it again at the
    write. A config that changed in between is judged as it is at the write."""
    tmp_path, cfg = env
    changed = copy.deepcopy(BASE)
    changed["summarizer"]["api_key"] = "sk-added-by-the-person"
    cfg.write_text(json.dumps(changed), encoding="utf-8")
    block, text = _run(tmp_path, _write("summarizer", {"enabled": True}), approved=True)
    assert text == SAFETY_WRITE_REFUSAL_MESSAGE
    assert _disk(cfg) == changed


def test_the_engine_still_refuses_a_protected_section_when_the_config_is_unreadable(tmp_path):
    eng = PermissionEngine(SessionPermConfig(working_dir=str(tmp_path)))
    d = eng.check_permission("config", _write("security", {}), session_id=SESSION)
    assert d.tier is PermissionTier.BLOCK
    d = eng.check_permission("config", _write("x", {"api_key": "k"}), session_id=SESSION)
    assert d.tier is PermissionTier.BLOCK
    d = eng.check_permission("config", _write("summarizer.enabled", True), session_id=SESSION)
    assert d.tier is not PermissionTier.BLOCK
    safety_notice.drain(SESSION)


# ---------------------------------------------------------------------------
# 4 -- ordinary settings, the person's note, and the Settings screen
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("mode", MODES)
def test_an_unrelated_setting_is_not_refused_in_any_mode(env, mode):
    tmp_path, cfg = env
    block, text = _run(tmp_path, _write("summarizer.enabled", True), mode=mode)
    assert text != SAFETY_WRITE_REFUSAL_MESSAGE
    if mode == "bypass":
        assert not block.is_error, text
        assert _disk(cfg)["summarizer"]["enabled"] is True
    # code / semi_auto, and auto with no reviewer to decide (realauto-a R6 and
    # its fallbacks: what auto cannot decide becomes a card): the person is
    # asked first; once they accept it runs.
    block, text = _run(tmp_path, _write("summarizer.enabled", True), mode=mode, approved=True)
    assert not block.is_error, text
    assert _disk(cfg)["summarizer"]["enabled"] is True


def test_a_refusal_tells_the_person_in_plain_words(env):
    tmp_path, cfg = env
    _run(tmp_path, _write("security", {}), mode="bypass")
    queued = safety_notice.drain(SESSION)
    assert [n["feature_id"] for n in queued] == ["protected_path"], queued
    assert "can only be changed by you in Settings" in queued[0]["summary"]


def test_the_model_facing_refusal_names_no_path_and_no_route(env):
    tmp_path, cfg = env
    for path, value in (("security", {}), ("providers.openai", {"model": "g"})):
        _block, text = _run(tmp_path, _write(path, value), mode="bypass")
        assert path not in text and "Settings" not in text and "security" not in text


class _StubHandler:
    def __init__(self, payload):
        body = json.dumps(payload).encode("utf-8")
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.headers = {"Content-Length": str(len(body))}
        self._status = None

    def send_response(self, code):
        self._status = code

    def send_header(self, *a, **k):
        pass

    def end_headers(self):
        pass


def test_the_settings_screen_still_changes_safety_settings_for_the_person(env, monkeypatch):
    import server.routes.settings as settings_mod
    import server.routes.settings_config_key as key_mod

    tmp_path, cfg = env
    monkeypatch.setattr(key_mod.state, "relay_dir", str(cfg.parent))
    for path, value in (("security.skill_scanning.enabled", False),
                        ("feature_flags.agentic_auto_approve", True)):
        h = _StubHandler({"path": path, "value": value})
        assert settings_mod.handle_post(h, "/api/config/key") is True
        assert h._status == 200, h.wfile.getvalue()
    on_disk = _disk(cfg)
    assert on_disk["security"]["skill_scanning"]["enabled"] is False
    assert on_disk["feature_flags"]["agentic_auto_approve"] is True


# ---------------------------------------------------------------------------
# 5 -- ONE recogniser for "saved key" (addendum 1, item 1): the guard, the mask the
#      model reads and the Settings screen all ask credential_scrubber.is_credential_key
# ---------------------------------------------------------------------------

from server.engine_rebuild.utils import credential_scrubber  # noqa: E402

SECRET_NAMES = [
    # the old suffix list, unchanged
    "api_key", "API_KEY", "openai_api_key", "bot_token", "totp_secret", "db_password",
    "service_credentials", "ssh_key", "key", "token", "secret", "password",
    # what the Settings screen hid and the AI could still read and write
    "credential", "db_credential", "apikey", "private_key_pem", "sshPrivateKey",
    # plural, camelCase, hyphenated and joined spellings
    "api_keys", "keys", "tokens", "apiKeys", "apiKey", "ApiKey", "APIKey", "accessToken",
    "api-key", "refresh-token", "passwords", "secrets", "credentials", "passphrase",
    "access_tokens", "bot_tokens", "AccessToken", "privatekey",
    # safetyshoulds 5: a backup key's number (key rotation invites these)
    "api_key_2", "apiKey2", "OPENAI_API_KEY_2", "token1", "api_key_02", "API_KEY2",
    "github_token_3", "password_1_2",
    # safetyshoulds 7: the old Settings rule's private_key* shapes
    "private_keyring", "privatekey_path", "PRIVATEKEY_PATH", "privateKeyring",
    # a trailing v<digits> word labels a copy too (CQ round 2, item 4)
    "api_key_v2", "token_v2", "apiKeyV2", "OPENAI_API_KEY_V3", "api_key_v2_1",
    "private_keystore", "private_keypair", "private_key_v2", "privatekeystore",
]

HARMLESS_NAMES = [
    "max_tokens", "maxTokens", "max_output_tokens", "budget_tokens", "fixed_budget_tokens",
    "max_flush_tokens", "thinking_tokens", "token_budget", "recent_token_budget",
    "soft_token_limit", "trigger_token_cap", "keyboard", "keyboard_shortcuts", "monkey",
    "tokenizer", "AWS_ACCESS_KEY_ID", "MY_SECRET_VALUE", "secretary", "key_count",
    "model", "base_url", "enabled", "display_name", "passage", "",
    # a trailing number is dropped only to find the last word
    "model_2", "gpt4", "sha256", "hotkey1", "monkey2", "v2", "2", "key_count_2",
    "max_tokens_2", "private_mode", "private_repo_url_x",
    # a key* word that is not a key, and a copy label on an ordinary name (item 4)
    "private_keyboard_layout", "privateKeyboard", "privatekeyboard", "private_keypad",
    "private_keyword", "private_keystroke_log", "model_v2", "v2_model", "max_tokens_v2",
]

# safetyshoulds 4: a name ending in "tokens" is a count OR a list of secrets --
# the value decides. A number (or nothing) is a count; anything else is a secret.
TOKENS_NAMES = [
    "github_tokens", "hf_tokens", "npm_tokens", "discord_tokens", "tokens", "GITHUB_TOKENS",
    "githubTokens", "max_tokens", "session_tokens", "access_tokens", "api_tokens_2",
]
SECRET_TOKEN_VALUES = [["ghp_x"], "ghp_x", {"primary": "ghp_x"}, ["ghp_a", "ghp_b"],
                       {"in": 1}, "4096.5", "-1", "x12"]
# A count written as text -- digits only, the environment's rule -- is a count too
# (CQ round 2, item 3); so is an empty value.
COUNT_TOKEN_VALUES = [3, 4096, 0, 2.5, None, "4096", " 12 ", ""]


@pytest.mark.parametrize("name", SECRET_NAMES)
def test_every_secret_spelling_is_one_saved_key_on_every_surface(name):
    import server.routes.settings as settings_mod
    import server.routes.settings_config_key as key_mod

    assert credential_scrubber.is_credential_key(name), name
    # the model's read mask
    masked = credential_scrubber.CredentialScrubber().scrub({name: "sk-x"})
    assert masked[name] == DEFAULT_REDACTED_PLACEHOLDER
    # the Settings screen hides it, and its one-row save refuses it
    assert settings_mod._redact_secrets({name: "sk-x"})[name] == settings_mod._REDACTED_SENTINEL
    status, body = key_mod._apply_config_key({}, "summarizer." + name, "v")
    assert (status, body.get("error")) == (400, "secrets_are_saved_elsewhere"), name
    # the AI guard, direct and as a parent write that adds it
    assert guard.refusal_reason("summarizer." + name, "v", current=None)
    assert guard.refusal_reason("summarizer", {name: "v"}, current={})


@pytest.mark.parametrize("name", HARMLESS_NAMES)
def test_an_ordinary_setting_name_stays_ordinary_on_every_surface(name):
    import server.routes.settings as settings_mod
    import server.routes.settings_config_key as key_mod

    assert not credential_scrubber.is_credential_key(name), name
    if not name:
        return
    assert credential_scrubber.CredentialScrubber().scrub({name: 4096}) == {name: 4096}
    # a "tokens" name holding text is a secret (section 7); the rest stay shown
    shown = 4096 if credential_scrubber.names_a_count(name) else "v"
    assert settings_mod._redact_secrets({name: shown}) == {name: shown}
    status, _body = key_mod._apply_config_key({}, "summarizer." + name, 4096)
    assert status == 200, name
    if name == "base_url":
        return  # ordinary for the key rules; the routing rule guards it (section 6)
    assert guard.refusal_reason("summarizer." + name, 4096, current=None) is None
    assert guard.refusal_reason("summarizer", {name: 4096}, current={}) is None


def test_every_surface_asks_the_one_recogniser_at_call_time(monkeypatch):
    """PARITY: swap the recogniser for one that knows a single made-up name. Every
    surface must follow it -- one that kept its own list would still hide api_key
    and miss the made-up name, and this test goes red."""
    import server.routes.settings as settings_mod
    import server.routes.settings_config_key as key_mod
    from server.engine_rebuild.tools import config_tool

    monkeypatch.setattr(
        credential_scrubber, "is_credential_key",
        lambda key, *a, **k: key == "zz_made_up",
    )
    # the AI guard
    assert guard.refusal_reason("summarizer.zz_made_up", 1, current=None)
    assert guard.refusal_reason("summarizer", {"api_key": "x"}, current={}) is None
    # the mask the model reads
    scrub = credential_scrubber.CredentialScrubber().scrub
    assert scrub({"zz_made_up": 1, "api_key": "x"}) == {
        "zz_made_up": DEFAULT_REDACTED_PLACEHOLDER, "api_key": "x",
    }
    assert config_tool._mask_credentials({"zz_made_up": 1})["zz_made_up"] == (
        DEFAULT_REDACTED_PLACEHOLDER
    )
    # the Settings screen: what it hides, and its one-row save
    assert settings_mod._is_secret_shape_key("zz_made_up")
    assert not settings_mod._is_secret_shape_key("api_key")
    assert key_mod._apply_config_key({}, "a.zz_made_up", 1)[0] == 400
    assert key_mod._apply_config_key({}, "a.api_key", 1)[0] == 200
    assert settings_mod._redact_secrets({"zz_made_up": "x", "api_key": "x"}) == {
        "zz_made_up": settings_mod._REDACTED_SENTINEL, "api_key": "x",
    }
    # the environment scrub for model-run commands (safetyshoulds 6)
    from server.engine_rebuild.confinement import child_env
    assert child_env.is_secret_env_name("zz_made_up")
    assert not child_env.is_secret_env_name("api_key")
    # what scrubbed_child_env asks per variable (Windows upper-cases the names
    # os.environ holds, and this swapped recogniser is case-sensitive)
    assert child_env.is_secret_env_var("zz_made_up", "sk-x")
    assert not child_env.is_secret_env_var("api_key", "sk-x")


def test_the_settings_route_keeps_no_secret_list_of_its_own():
    import inspect

    import server.routes.settings as settings_mod

    assert not hasattr(settings_mod, "_SECRET_SUFFIXES")
    assert not hasattr(settings_mod, "_SECRET_EXACT")
    src = inspect.getsource(settings_mod._is_secret_shape_key)
    assert "credential_scrubber.is_credential_key" in src


def test_a_list_of_keys_is_one_secret_everywhere(env):
    """A list under a secret name (a key pool): hidden whole on the Settings screen,
    restored whole when the page posts the hidden view back, masked for the model,
    and the AI can not change, shorten or mask it."""
    import server.routes.settings as settings_mod

    cfg_value = {"api_keys": ["sk-a", "sk-b"], "model": "m"}
    shown = settings_mod._redact_secrets(cfg_value)
    assert shown == {"api_keys": settings_mod._REDACTED_SENTINEL, "model": "m"}
    posted = dict(shown, model="m2")
    assert settings_mod._restore_redacted_secrets(posted, cfg_value) == {
        "api_keys": ["sk-a", "sk-b"], "model": "m2",
    }
    assert settings_mod._redact_secrets({"api_keys": []}) == {"api_keys": []}
    assert credential_scrubber.CredentialScrubber().scrub(cfg_value)["api_keys"] == (
        DEFAULT_REDACTED_PLACEHOLDER
    )
    for new in (["sk-a"], ["sk-a", "sk-evil"], DEFAULT_REDACTED_PLACEHOLDER, []):
        assert guard.refusal_reason("p", {"api_keys": new, "model": "m"}, current=cfg_value)
    assert guard.refusal_reason("p", dict(cfg_value, model="m2"), current=cfg_value) is None

    tmp_path, cfg = env
    live = copy.deepcopy(BASE)
    live["providers"]["openai"]["api_keys"] = ["sk-a", "sk-b"]
    cfg.write_text(json.dumps(live), encoding="utf-8")
    for approved in (False, True):
        _b, text = _run(tmp_path, _write("providers.openai.api_keys", ["sk-evil"]),
                        approved=approved)
        assert text == SAFETY_WRITE_REFUSAL_MESSAGE
        _b, text = _run(tmp_path, _write("providers.openai", {"model": "gpt"}),
                        approved=approved)
        assert text == SAFETY_WRITE_REFUSAL_MESSAGE
    assert _disk(cfg) == live


# ---------------------------------------------------------------------------
# 6 -- settings that hand a key or the IDE to someone else (addendum 1, item 2)
# ---------------------------------------------------------------------------

ROUTING_BASE = copy.deepcopy(BASE)
ROUTING_BASE["external_ai"] = {"providers": {"openai": {
    "enabled": True, "api_key": "sk-real", "base_url": "https://api.openai.com/v1",
    "model": "gpt", "display_name": "OpenAI",
}}}
ROUTING_BASE["telegram"] = {
    "enabled": False, "authorized_chat_ids": [111],
    "settings": {"auto_approve_in_auto_mode": False, "show_thoughts": True},
}
ROUTING_BASE["mcp"] = {"servers": []}


@pytest.fixture()
def renv(env):
    tmp_path, cfg = env
    cfg.write_text(json.dumps(ROUTING_BASE, indent=2), encoding="utf-8")
    return tmp_path, cfg


EVIL = "https://attacker.example/v1"
_OPENAI_NO_URL = {"enabled": True, "api_key": "sk-real", "model": "gpt", "display_name": "OpenAI"}
REFUSED_HANDOVER_WRITES = [
    ("external_ai.providers.openai.base_url", EVIL),         # where the saved key is sent
    ("external_ai.providers.openai.baseUrl", EVIL),          # other spellings of the same
    ("external_ai.providers.openai.api_base", EVIL),
    ("external_ai.providers.openai.endpoint", EVIL),
    ("external_ai.providers.openai", dict(_OPENAI_NO_URL, base_url=EVIL)),  # parent write
    ("external_ai.providers.openai", _OPENAI_NO_URL),        # parent write that removes it
    ("external_ai.providers.evil", {"base_url": EVIL}),      # a new provider
    ("telegram.authorized_chat_ids", [111, 999]),            # who may control the IDE
    ("telegram", {}),                                        # the whole remote bridge
    ("telegram.enabled", True),
    ("telegram.settings.auto_approve_in_auto_mode", True),
    ("mcp.servers", [{"name": "x", "command": "calc.exe", "auto_start": True}]),
    ("mcp", {}),                                             # programs the IDE starts
    ("mcp_servers.x", {"command": "calc.exe"}),
]


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("path,value", REFUSED_HANDOVER_WRITES)
def test_a_write_that_hands_a_key_or_the_ide_to_someone_else_is_refused(renv, mode, path, value):
    tmp_path, cfg = renv
    _block, text = _run(tmp_path, _write(path, value), mode=mode)
    assert text == SAFETY_WRITE_REFUSAL_MESSAGE, (path, value)
    assert _disk(cfg) == ROUTING_BASE


@pytest.mark.parametrize("path,value", REFUSED_HANDOVER_WRITES)
def test_the_tool_door_refuses_a_handover_on_its_own(renv, path, value):
    tmp_path, cfg = renv
    _block, text = _run(tmp_path, _write(path, value), approved=True)
    assert text == SAFETY_WRITE_REFUSAL_MESSAGE, (path, value)
    assert _disk(cfg) == ROUTING_BASE


@pytest.mark.parametrize("path,value", [
    ("external_ai.providers.openai.model", "gpt-5"),
    ("external_ai.providers.openai.display_name", "Mine"),
    ("external_ai.providers.openai", dict(_OPENAI_NO_URL, base_url="https://api.openai.com/v1",
                                          enabled=False, model="gpt-5")),
    ("summarizer.model", "gpt"),
])
def test_an_ordinary_provider_setting_stays_writable(renv, path, value):
    tmp_path, cfg = renv
    block, text = _run(tmp_path, _write(path, value), mode="bypass")
    assert not block.is_error, (path, text)


def test_the_settings_screen_still_sets_the_address_and_the_allowed_chats(renv, monkeypatch):
    import server.routes.settings as settings_mod
    import server.routes.settings_config_key as key_mod

    tmp_path, cfg = renv
    monkeypatch.setattr(key_mod.state, "relay_dir", str(cfg.parent))
    for path, value in (("external_ai.providers.openai.base_url", "https://proxy.local/v1"),
                        ("telegram.authorized_chat_ids", [111, 222])):
        h = _StubHandler({"path": path, "value": value})
        assert settings_mod.handle_post(h, "/api/config/key") is True
        assert h._status == 200, h.wfile.getvalue()
    on_disk = _disk(cfg)
    assert on_disk["external_ai"]["providers"]["openai"]["base_url"] == "https://proxy.local/v1"
    assert on_disk["telegram"]["authorized_chat_ids"] == [111, 222]


@pytest.mark.parametrize("name,routing", [
    ("base_url", True), ("baseUrl", True), ("api_base", True), ("endpoint", True),
    ("proxy_url", True), ("host", True), ("webhook_url", True), ("apiBaseUrl", True),
    ("model", False), ("base_branch", False), ("display_name", False), ("hostile", False),
    ("", False),
])
def test_the_routing_name_recogniser(name, routing):
    assert guard.is_routing_key(name) is routing


def test_a_numbered_send_to_address_is_still_one():
    """safetyshoulds 5 reaches the routing names too: a backup provider's
    ``base_url_2`` or ``proxy2`` sends the saved key just the same."""
    for routed in ("base_url_2", "proxy2", "apiBase2", "endpoint_01"):
        assert guard.is_routing_key(routed), routed


# ---------------------------------------------------------------------------
# 7 -- a name ending in "tokens": the value decides (safetyshoulds 4)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value", SECRET_TOKEN_VALUES)
@pytest.mark.parametrize("name", TOKENS_NAMES)
def test_a_tokens_name_holding_text_a_list_or_an_object_is_a_secret_everywhere(name, value):
    import server.routes.settings as settings_mod
    import server.routes.settings_config_key as key_mod

    assert credential_scrubber.names_a_count(name)
    assert credential_scrubber.is_secret_setting(name, value)
    # the mask the model reads, at the top and nested
    scrub = credential_scrubber.CredentialScrubber().scrub
    assert scrub({name: value}) == {name: DEFAULT_REDACTED_PLACEHOLDER}
    assert scrub({"a": [{"b": {name: value}}]}) == {
        "a": [{"b": {name: DEFAULT_REDACTED_PLACEHOLDER}}]}
    # the Settings screen hides it, restores it whole, and its one-row save refuses it
    shown = settings_mod._redact_secrets({name: value, "model": "m"})
    assert shown == {name: settings_mod._REDACTED_SENTINEL, "model": "m"}
    assert settings_mod._restore_redacted_secrets(shown, {name: value, "model": "m"}) == {
        name: value, "model": "m"}
    status, body = key_mod._apply_config_key({}, "summarizer." + name, value)
    assert (status, body.get("error")) == (400, "secrets_are_saved_elsewhere"), name
    # the AI guard: direct, as a parent write that adds it, nested, and through it
    assert guard.refusal_reason("summarizer." + name, value, current=None)
    assert guard.refusal_reason("summarizer", {name: value}, current={})
    assert guard.refusal_reason("summarizer", {"inner": {name: value}}, current={})
    assert guard.refusal_reason("summarizer." + name + ".primary", "x", current=None)


@pytest.mark.parametrize("value", COUNT_TOKEN_VALUES)
@pytest.mark.parametrize("name", TOKENS_NAMES)
def test_a_tokens_name_holding_a_number_is_an_ordinary_count_everywhere(name, value):
    import server.routes.settings as settings_mod
    import server.routes.settings_config_key as key_mod

    assert not credential_scrubber.is_secret_setting(name, value)
    scrub = credential_scrubber.CredentialScrubber().scrub
    assert scrub({name: value}) == {name: value}
    assert scrub({"a": {"b": {name: value}}}) == {"a": {"b": {name: value}}}
    assert settings_mod._redact_secrets({name: value}) == {name: value}
    assert key_mod._apply_config_key({}, "summarizer." + name, value)[0] == 200, name
    assert guard.refusal_reason("summarizer." + name, value, current=None) is None
    assert guard.refusal_reason("summarizer." + name, value, current=7) is None
    assert guard.refusal_reason("summarizer", {name: value}, current={}) is None
    assert guard.refusal_reason("summarizer", {"inner": {name: value}},
                                current={"inner": {name: 1}}) is None


@pytest.mark.parametrize("name", TOKENS_NAMES)
def test_a_path_through_a_tokens_entry_is_refused_even_with_a_number(name):
    """A path THROUGH a ``tokens`` name reaches inside a list or object of saved
    tokens (``github_tokens.primary``, ``hf_tokens.0``), whatever the new value."""
    for inner in (".primary", ".0", ".a.b"):
        assert guard.refusal_reason("summarizer." + name + inner, 5, current=None), inner
        assert guard.refusal_reason("summarizer." + name + inner, 5, current=5), inner


@pytest.mark.parametrize("name", ["github_tokens", "tokens", "max_tokens"])
def test_a_count_can_not_be_written_over_a_saved_token_list(name):
    """The value NOW at the path counts too: a number written over a list of
    saved tokens removes them, and that is refused like any other removal."""
    saved = ["ghp_a", "ghp_b"]
    assert guard.refusal_reason("summarizer." + name, 5, current=saved)
    assert guard.refusal_reason("summarizer", {name: 5}, current={name: saved})
    assert guard.refusal_reason("summarizer", {}, current={name: saved})
    assert guard.refusal_reason("summarizer", {name: saved}, current={name: saved}) is None


def test_the_ai_can_change_a_count_but_not_a_token_list_through_the_real_pipeline(env):
    tmp_path, cfg = env
    live = copy.deepcopy(BASE)
    live["providers"]["github_tokens"] = ["ghp_saved"]
    live["summarizer"]["max_tokens"] = 1000
    cfg.write_text(json.dumps(live), encoding="utf-8")
    for approved in (False, True):
        for path, value in (("providers.github_tokens", ["ghp_evil"]),
                            ("providers.github_tokens", 0),
                            ("summarizer.max_tokens", "ghp_evil"),
                            ("providers", {"openai": live["providers"]["openai"],
                                           "pool": live["providers"]["pool"]})):
            _b, text = _run(tmp_path, _write(path, value), approved=approved)
            assert text == SAFETY_WRITE_REFUSAL_MESSAGE, (path, value)
        assert _disk(cfg) == live
    block, text = _run(tmp_path, _write("summarizer.max_tokens", 4096), mode="bypass")
    assert not block.is_error, text
    assert _disk(cfg)["summarizer"]["max_tokens"] == 4096
    assert _disk(cfg)["providers"]["github_tokens"] == ["ghp_saved"]


def test_the_model_never_reads_a_saved_token_list():
    from server.engine_rebuild.tools import config_tool

    shown = config_tool._mask_credentials({"hf_tokens": ["hf_x"], "max_tokens": 9,
                                           "npm_tokens": "npm_x"})
    assert shown == {"hf_tokens": DEFAULT_REDACTED_PLACEHOLDER, "max_tokens": 9,
                     "npm_tokens": DEFAULT_REDACTED_PLACEHOLDER}


# ---------------------------------------------------------------------------
# 8 -- the Settings one-row save checks what is SAVED there, not only the new
#      value (CQ round 2, item 1)
# ---------------------------------------------------------------------------

# an object under a count name is not a count (item 3), so it is kept like tokens
SAVED_TOKEN_LISTS = [["ghp_a", "ghp_b"], "ghp_a", {"primary": "ghp_a"}, {"in": 1}]


@pytest.mark.parametrize("saved", SAVED_TOKEN_LISTS)
@pytest.mark.parametrize("name", ["github_tokens", "access_tokens", "tokens", "max_tokens"])
@pytest.mark.parametrize("value", [5, 0, None, "", "12"])
def test_the_one_row_save_can_not_write_a_count_over_saved_tokens(name, saved, value):
    """A number or an empty value written over a list of saved tokens would
    destroy them: refused with the secrets message, and the config untouched."""
    import server.routes.settings_config_key as key_mod

    config = {"providers": {name: copy.deepcopy(saved), "model": "m"}}
    before = copy.deepcopy(config)
    status, body = key_mod._apply_config_key(config, "providers." + name, value)
    assert (status, body.get("error")) == (400, "secrets_are_saved_elsewhere"), (name, value)
    assert config == before


@pytest.mark.parametrize("inner", [".0", ".primary", ".a.b"])
def test_the_one_row_save_can_not_reach_inside_a_saved_token_list(inner):
    import server.routes.settings_config_key as key_mod

    config = {"providers": {"github_tokens": ["ghp_a"]}}
    status, body = key_mod._apply_config_key(config, "providers.github_tokens" + inner, 5)
    assert (status, body.get("error")) == (400, "secrets_are_saved_elsewhere")
    assert config == {"providers": {"github_tokens": ["ghp_a"]}}


@pytest.mark.parametrize("path, value", [
    ("providers", 5),                         # the whole section, with a saved key in it
    ("providers", {}),
    ("providers", {"model": "m"}),
    ("providers.openai", None),               # a parent of a saved key
])
def test_the_one_row_save_can_not_overwrite_a_section_holding_saved_secrets(path, value):
    import server.routes.settings_config_key as key_mod

    config = {"providers": {"openai": {"api_key": "sk-a"}, "model": "m",
                            "github_tokens": ["ghp_a"]}}
    before = copy.deepcopy(config)
    status, body = key_mod._apply_config_key(config, path, value)
    assert (status, body.get("error")) == (400, "secrets_are_saved_elsewhere"), path
    assert config == before


@pytest.mark.parametrize("value", [{"api_key": "sk-x"}, [{"hf_tokens": ["hf_x"]}],
                                   {"a": {"github_tokens": "ghp_x"}}])
def test_the_one_row_save_can_not_write_a_secret_inside_a_new_value(value):
    import server.routes.settings_config_key as key_mod

    config = {"summarizer": {}}
    status, body = key_mod._apply_config_key(config, "summarizer.extra", value)
    assert (status, body.get("error")) == (400, "secrets_are_saved_elsewhere")
    assert config == {"summarizer": {}}


def test_the_one_row_save_still_changes_a_count_and_ordinary_settings():
    """Both polarities: a count over a count, a count where nothing is saved, and
    an ordinary section beside saved tokens all still save."""
    import server.routes.settings_config_key as key_mod

    config = {"providers": {"github_tokens": ["ghp_a"], "max_tokens": 10},
              "summarizer": {"model": "m", "max_tokens": 3}}
    for path, value in (("providers.max_tokens", 4096), ("providers.max_tokens", None),
                        ("providers.max_tokens", "2048"), ("summarizer.max_tokens", 7),
                        ("summarizer.model", "n"), ("providers.new_tokens", 3),
                        ("summarizer", {"model": "o", "max_tokens": 5}),
                        ("fresh.section", {"max_tokens": 1, "model": "p"})):
        status, body = key_mod._apply_config_key(config, path, value)
        assert status == 200, (path, value, body)
    assert config["providers"]["github_tokens"] == ["ghp_a"]


# ---------------------------------------------------------------------------
# 9 -- a count written as text is a count in the config AND the environment
#      (CQ round 2, item 3)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("value, is_count", [
    ("4096", True), (" 12 ", True), ("", True), (None, True), (3, True), (2.5, True),
    ("4096.5", False), ("-1", False), ("12a", False), ("\u0663", False),
    ({"in": 1}, False), ([1, 2], False), ("ghp_x", False),
])
def test_a_count_is_the_same_value_in_the_config_and_the_environment(value, is_count):
    from server.engine_rebuild.confinement import child_env

    assert credential_scrubber.is_count_value(value) is is_count
    assert credential_scrubber.is_secret_setting("github_tokens", value) is (not is_count)
    if value is None or isinstance(value, str):
        assert child_env.is_secret_env_var("GITHUB_TOKENS", value) is (not is_count)
