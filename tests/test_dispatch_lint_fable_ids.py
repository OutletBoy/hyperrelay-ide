"""The dispatch lint admits each Fable id in service and demands a fable-reason line for every one."""
import importlib.util
import pathlib

_P = pathlib.Path(__file__).resolve().parents[1] / "tools" / "dispatch_profile_lint.py"
_spec = importlib.util.spec_from_file_location("dispatch_profile_lint_fable", _P)
lint = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(lint)


def _sheet(model, reason=None):
    lines = ["---", "model: %s" % model]
    if reason:
        lines.append("fable-reason: %s" % reason)
    lines.append("---")
    return "\n".join(lines) + "\nbody\n"


def test_fable_5_2_with_reason_passes():
    assert lint.check_model(_sheet("claude-fable-5-2", "the writing is the deliverable")) == []


def test_fable_5_2_without_reason_refused():
    said = lint.check_model(_sheet("claude-fable-5-2"))
    assert said and "fable-reason" in said[0]


def test_retired_fable_ids_refused_even_with_reason():
    # the LA 2026-11-27 22:23: Fable 5.2 only; the others are retired in our loop
    for old in ("claude-fable-5-1", "claude-fable-5"):
        said = lint.check_model(_sheet(old, "a reason"))
        assert said and "NOT A CURRENT CLAUDE ID" in said[0], old


def test_unknown_fable_id_refused():
    said = lint.check_model(_sheet("claude-fable-9-9", "x"))
    assert said and "NOT A CURRENT CLAUDE ID" in said[0]


def test_opus_needs_no_reason():
    assert lint.check_model(_sheet("claude-opus-5-5")) == []
