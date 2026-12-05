"""
Pydantic V1->V2 migration guard for state_schema.py + llm_bridge.py.

Two jobs:
  (1) WARNINGS GONE: reloading either module emits NO PydanticDeprecatedSince20
      warning (the class-based `Config` -> ConfigDict and @validator ->
      @field_validator migration). RED before the fix, GREEN after.
  (2) BEHAVIOR PRESERVED (the oracle): the role validator, the frozen
      StateTransition, and the extra="allow" models behave IDENTICALLY before
      and after the migration. These pass on BOTH sides of the change -- they
      exist to catch a behavior-altering migration, not the deprecation.
"""
import os
import subprocess
import sys

import pytest
from pydantic import ValidationError

# Repo root = parent of this tests/ dir; subprocess imports run from here so the
# `server` package resolves.
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _import_in_fresh_process(module_name):
    """Import `module_name` in a clean subprocess with PydanticDeprecatedSince20
    promoted to an error. Returns the CompletedProcess.

    A fresh process is the strongest oracle for "does importing this module emit
    the deprecation": it is immune to suite import ordering / __warningregistry__
    dedup / other tests reloading the same module (the reload approach was
    fragile under the full -k suite). Exit 0 + 'CLEAN' on stdout == no
    Pydantic V2 deprecation fired at class-definition time.
    """
    code = (
        "import warnings\n"
        "from pydantic import PydanticDeprecatedSince20\n"
        "warnings.simplefilter('error', PydanticDeprecatedSince20)\n"
        f"import {module_name}\n"
        "print('CLEAN')\n"
    )
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
    )


# ---- (1) warnings gone -------------------------------------------------------

def test_state_schema_no_pydantic_v2_deprecation():
    proc = _import_in_fresh_process("server.core.state_schema")
    assert proc.returncode == 0 and "CLEAN" in proc.stdout, (
        "state_schema.py still emits a Pydantic V2 deprecation on import:\n"
        + proc.stderr
    )


def test_llm_bridge_no_pydantic_v2_deprecation():
    proc = _import_in_fresh_process("server.engine.llm_bridge")
    assert proc.returncode == 0 and "CLEAN" in proc.stdout, (
        "llm_bridge.py still emits a Pydantic V2 deprecation on import:\n"
        + proc.stderr
    )


# ---- (2) behavior preserved: the role validator oracle -----------------------

VALID_ROLES = ["user", "assistant", "system", "model", "function", "tool"]
INVALID_ROLES = ["admin", "User", "AI", "", "developer", "tool ", "Assistant"]


@pytest.mark.parametrize("role", VALID_ROLES)
def test_llm_message_accepts_valid_role(role):
    from server.engine.llm_bridge import LLMMessage
    msg = LLMMessage(role=role, content="hello")
    assert msg.role == role


@pytest.mark.parametrize("role", INVALID_ROLES)
def test_llm_message_rejects_invalid_role(role):
    from server.engine.llm_bridge import LLMMessage
    with pytest.raises(ValidationError):
        LLMMessage(role=role, content="hello")


# ---- (2) behavior preserved: Config semantics --------------------------------

def test_state_transition_is_frozen():
    from server.core.state_schema import StateTransition, AgentState
    st = StateTransition(
        from_state=AgentState.IDLE,
        to_state=AgentState.THINKING,
        reason="unit test",
    )
    with pytest.raises(ValidationError):
        st.reason = "mutated"  # frozen=True must still reject assignment


def test_llm_request_allows_extra_fields():
    from server.engine.llm_bridge import LLMRequest
    req = LLMRequest(prompt="hi", provider_specific_option="ok")
    assert req.provider_specific_option == "ok"


def test_agent_config_allows_extra_fields():
    from server.engine.llm_bridge import AgentConfig
    cfg = AgentConfig(id="x", role_id="planner", color="#fff")
    assert cfg.role_id == "planner"
    assert cfg.color == "#fff"
