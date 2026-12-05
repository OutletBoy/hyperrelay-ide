"""config_tool.py -- HyperRelay workspace configuration reader/writer.

Exposes relay/config.json settings to the agent through a structured interface.
Credential fields (API keys, tokens, secrets) are automatically masked in read
results. Writes go through config_write_guard (configguard): a write that touches
a protected safety section (security, feature_flags) or would change, remove or
mask a saved key is refused, checked against the file as it is at the write.

ATOMIC WRITE: all config updates go through a write-then-replace sequence
to prevent file corruption if the process is interrupted mid-write.

Config path resolution order:
  1. HYPERRELAY_CONFIG_PATH environment variable (explicit override)
  2. <ctx.working_dir>/relay/config.json (default, expects project root as working_dir)
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
from typing import Any

_log = logging.getLogger(__name__)

from server.engine_rebuild import config_write_guard
from server.engine_rebuild.tool_base import BaseTool, ToolContext, ToolResult, ValidationResult
from server.engine_rebuild.utils.credential_scrubber import (
    CREDENTIAL_SUFFIXES,
    CredentialScrubber,
)

__all__ = ["ConfigTool"]

# Credential detection is delegated to the shared suffix-matcher so every
# outbound surface (read-path masking, write-path blocking, future tool
# integrations) applies identical rules. The scrubber instance is module-level
# because its state is purely configuration data and is safe to share.
_SCRUBBER = CredentialScrubber(suffixes=CREDENTIAL_SUFFIXES)

_VALID_ACTIONS = frozenset({"read", "write"})


def _config_path(ctx: ToolContext) -> str:
    """Resolve the relay/config.json path from session context or env override
    (config_write_guard holds the rule, so the guard reads the same file)."""
    return config_write_guard.config_file_path(ctx.working_dir)


def _mask_credentials(data: Any) -> Any:
    """Return a deep copy of data with all credential values redacted.

    Delegates to the shared CredentialScrubber so the read-path mask and any
    other credential-aware consumer apply identical suffix-match rules and
    emit an identical placeholder sentinel.
    """
    return _SCRUBBER.scrub(data)


def _get_nested(data: dict, path: str) -> Any:
    """Return value at dot-notation path, raising KeyError if not found."""
    current: Any = data
    for key in path.split("."):
        if not isinstance(current, dict) or key not in current:
            raise KeyError(f"path '{path}' not found in config")
        current = current[key]
    return current


def _set_nested(data: dict, path: str, value: Any) -> None:
    """Set value at dot-notation path, creating intermediate dicts as needed."""
    keys = path.split(".")
    current: Any = data
    for key in keys[:-1]:
        current = current.setdefault(key, {})
    current[keys[-1]] = value


class ConfigTool(BaseTool):
    """Read and write HyperRelay workspace settings from relay/config.json."""

    @property
    def name(self) -> str:
        return "config"

    def description(self) -> str:
        return (
            "Read or modify HyperRelay workspace configuration settings. In read mode, "
            "returns the current settings as formatted JSON -- all API keys and credentials "
            "are automatically masked. An optional 'section' parameter scopes the result to "
            "a single top-level config section (e.g. 'feature_flags', 'tools', 'summarizer'). "
            "In write mode, updates a single field identified by a dot-notation path "
            "(e.g. 'summarizer.enabled') to a new value. HyperRelay's safety settings "
            "and saved credentials cannot be written."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["read", "write"],
                    "description": (
                        "Operation to perform: 'read' to retrieve settings, "
                        "'write' to update a single field."
                    ),
                },
                "section": {
                    "type": "string",
                    "description": (
                        "Top-level config section to read (e.g. 'feature_flags', 'tools'). "
                        "Omit to read the full config. Applies to read action only."
                    ),
                },
                "field_path": {
                    "type": "string",
                    "description": (
                        "Dot-notation path to the field being written "
                        "(e.g. 'summarizer.enabled'). Required for write action."
                    ),
                },
                "value": {
                    "description": (
                        "New value to assign to the field. Required for write action. "
                        "Must be JSON-compatible (string, number, boolean, null, list, or object)."
                    ),
                },
            },
            "required": ["action"],
        }

    def non_path_params(self) -> tuple[str, ...]:
        return ("field_path",)

    def non_path_class(self) -> str:
        return (
            "field_path is a dotted address INSIDE the config document -- guarded by "
            "config_write_guard (called from check_permission and execute), not by path resolution; "
            "action, section and value are its operands"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        action = params.get("action")
        if action not in _VALID_ACTIONS:
            return ValidationResult.fail(
                f"parameter 'action' must be one of: {sorted(_VALID_ACTIONS)}"
            )
        if action == "write":
            if not params.get("field_path"):
                return ValidationResult.fail(
                    "parameter 'field_path' is required for write action"
                )
            malformed = config_write_guard.malformed_path_reason(params.get("field_path"))
            if malformed:
                return ValidationResult.fail(malformed)
            if "value" not in params:
                return ValidationResult.fail(
                    "parameter 'value' is required for write action"
                )
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:
        return params.get("action") == "read"

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        path = _config_path(ctx)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return ToolResult(
                content=(
                    f"Config file not found at '{path}'. Verify that the session "
                    "working_dir points to the project root, or set HYPERRELAY_CONFIG_PATH."
                ),
                is_error=True,
            )
        except json.JSONDecodeError as exc:
            return ToolResult(
                content=f"Config file contains invalid JSON: {exc}",
                is_error=True,
            )

        if params["action"] == "read":
            return self._execute_read(data, params)
        return self._execute_write(data, params, path)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _execute_read(self, data: dict, params: dict) -> ToolResult:
        section = params.get("section")
        if section:
            if section not in data:
                return ToolResult(
                    content=(
                        f"Section '{section}' not found. "
                        f"Available sections: {sorted(data.keys())}"
                    ),
                    is_error=True,
                )
            payload = {section: data[section]}
        else:
            payload = data

        masked = _mask_credentials(payload)
        return self._enforce_result_limit(
            ToolResult(content=json.dumps(masked, indent=2))
        )

    def _execute_write(self, data: dict, params: dict, config_path: str) -> ToolResult:
        field_path: str = params["field_path"]
        value = params["value"]

        # Door 3 of the config write guard, judged against the file as read for THIS
        # write. The model gets the rule-blind sentence (it names no switch and no
        # route); the reason goes to the log only.
        refusal = config_write_guard.refusal_reason(
            field_path, value,
            current=config_write_guard.current_value(data, field_path),
        )
        if refusal is not None:
            from server.engine_rebuild.tool_dispatcher import SAFETY_WRITE_REFUSAL_MESSAGE

            _log.warning("config_tool: write refused -- %s", refusal)
            return ToolResult(content=SAFETY_WRITE_REFUSAL_MESSAGE, is_error=True)

        try:
            _set_nested(data, field_path, value)
        except Exception as exc:
            return ToolResult(
                content=f"Failed to apply update at '{field_path}': {exc}",
                is_error=True,
            )

        # Atomic write: write to temp file in same directory, then replace.
        dir_name = os.path.dirname(config_path)
        try:
            fd, tmp_file = tempfile.mkstemp(dir=dir_name, suffix=".tmp")
            os.close(fd)  # the unique name is reserved; the trusted writer fills it
            try:
                from server.engine_rebuild.confinement.protected_integrity import write_json_trusted
                write_json_trusted(config_path, data, atomic=True, tmp=tmp_file,  # pathfloors item 13
                                   indent=2)
            except Exception as _write_exc:
                _log.warning(
                    "config_tool: atomic write to '%s' failed -- removing "
                    "temp file and re-raising: %s",
                    config_path,
                    _write_exc,
                    exc_info=True,
                )
                try:
                    os.unlink(tmp_file)
                except OSError:
                    pass
                raise
        except Exception as exc:
            return ToolResult(
                content=f"Failed to save config to '{config_path}': {exc}",
                is_error=True,
            )

        return ToolResult(
            content=f"Updated '{field_path}' successfully.",
            is_error=False,
        )
