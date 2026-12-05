"""Universal per-model knobs that persist on agent.parameters (sf-1).

AgentManager._validate_parameters is a whitelist. New roster knobs with no
prior storage (top_p for most providers, streaming, tool_use, timeout,
system-prompt override, stop sequences, seed, context-window override)
would be stripped on save. This helper copies them onto the validated
dict so they land under the existing per-model object.
"""
from __future__ import annotations

from typing import Any


def _clamp_float(raw: Any, lo: float, hi: float) -> float | None:
    try:
        n = float(raw)
    except (TypeError, ValueError):
        return None
    if n != n:  # NaN
        return None
    return max(lo, min(hi, n))


def _clamp_int(raw: Any, lo: int, hi: int) -> int | None:
    try:
        n = int(raw)
    except (TypeError, ValueError):
        return None
    return max(lo, min(hi, n))


def merge_universal_knobs(params: dict, valid: dict) -> dict:
    """Copy sf-1 knobs from params into valid. Does not overwrite keys already set."""
    if not isinstance(params, dict) or not isinstance(valid, dict):
        return valid

    if "top_p" not in valid and "top_p" in params:
        tp = _clamp_float(params["top_p"], 0.0, 1.0)
        if tp is not None:
            valid["top_p"] = tp

    if "streaming" not in valid and "streaming" in params:
        valid["streaming"] = bool(params["streaming"])

    if "tool_use" not in valid and "tool_use" in params:
        valid["tool_use"] = bool(params["tool_use"])

    if "request_timeout" not in valid and "request_timeout" in params:
        to = _clamp_int(params["request_timeout"], 1, 600)
        if to is not None:
            valid["request_timeout"] = to

    if "system_prompt_override" not in valid and "system_prompt_override" in params:
        valid["system_prompt_override"] = str(params["system_prompt_override"])

    if "stop_sequences" not in valid and "stop_sequences" in params:
        raw = params["stop_sequences"]
        if isinstance(raw, list):
            valid["stop_sequences"] = [str(s) for s in raw if str(s).strip()][:32]
        else:
            valid["stop_sequences"] = str(raw)

    if "seed" not in valid and "seed" in params:
        if params["seed"] is None or params["seed"] == "":
            pass
        else:
            seed = _clamp_int(params["seed"], 0, 2147483647)
            if seed is not None:
                valid["seed"] = seed

    if "context_window_override" not in valid and "context_window_override" in params:
        cw = _clamp_int(params["context_window_override"], 1024, 2_000_000)
        if cw is not None:
            valid["context_window_override"] = cw

    # settingslift S5: Longest reply's mode (auto / max / custom); the number
    # rides the existing max_tokens key. roster_defaults.longest_reply_tokens
    # is the reader.
    if "max_tokens_mode" not in valid and params.get("max_tokens_mode") in ("auto", "max", "custom"):
        valid["max_tokens_mode"] = params["max_tokens_mode"]

    # aimakeup-a: the AI's make-up, normalised by its one reader (never raises)
    # and written back as its plain dict; text over 50,000 is cut by the reader.
    if "makeup" not in valid and "makeup" in params:
        from server.engine_rebuild.makeup import makeup_to_dict, parse_makeup
        valid["makeup"] = makeup_to_dict(parse_makeup(params["makeup"]))

    if "roster_order" not in valid and "roster_order" in params:
        order = _clamp_int(params["roster_order"], 0, 10_000)
        if order is not None:
            valid["roster_order"] = order

    return valid
