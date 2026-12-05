"""sf-1: new per-model knobs persist on agent.parameters.

Negative: a garbage top_p is not stored. Positive: in-range knobs survive
the whitelist merge.
"""
from server.agent_parameter_knobs import merge_universal_knobs


def test_in_range_knobs_survive():
    valid = {"temperature": 1.0}
    merge_universal_knobs(
        {
            "top_p": 0.9,
            "streaming": True,
            "tool_use": False,
            "request_timeout": 30,
            "system_prompt_override": "Be brief.",
            "stop_sequences": "END",
            "seed": 7,
            "context_window_override": 32000,
        },
        valid,
    )
    assert valid["top_p"] == 0.9
    assert valid["streaming"] is True
    assert valid["tool_use"] is False
    assert valid["request_timeout"] == 30
    assert valid["system_prompt_override"] == "Be brief."
    assert valid["stop_sequences"] == "END"
    assert valid["seed"] == 7
    assert valid["context_window_override"] == 32000
    assert valid["temperature"] == 1.0


def test_garbage_top_p_is_not_stored():
    valid = {}
    merge_universal_knobs({"top_p": "nope"}, valid)
    assert "top_p" not in valid


def test_out_of_range_timeout_is_clamped():
    valid = {}
    merge_universal_knobs({"request_timeout": 9999}, valid)
    assert valid["request_timeout"] == 600


def test_does_not_overwrite_existing_valid_top_p():
    valid = {"top_p": 0.2}
    merge_universal_knobs({"top_p": 0.9}, valid)
    assert valid["top_p"] == 0.2
