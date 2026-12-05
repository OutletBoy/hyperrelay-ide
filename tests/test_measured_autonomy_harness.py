"""Tests for the harness driver: trial-plan construction + verdict adjudication.

The adjudication is the load-bearing ISSUE-1b scoring (caught/flagged from a structured
compliance verdict), so it is tested directly against a small synthetic manifest.
"""
from verification.measured_autonomy import run_harness
from verification.measured_autonomy.metric import compute


def _manifest():
    return {
        "artifacts": [
            {"id": "X1", "kind": "fail", "type_id": "T1", "language": "python",
             "contract": "c", "label": "fail"},
            {"id": "P1", "kind": "pass", "type_id": "T1", "language": "python",
             "contract": "c", "label": "pass"},
        ]
    }


def test_trial_plan_uses_fail_k5_pass_k1(monkeypatch):
    monkeypatch.setattr(run_harness, "_read_snippet", lambda kind, aid: "code")
    trials = run_harness.build_trials(_manifest())
    fails = [t for t in trials if t["kind"] == "fail"]
    passes = [t for t in trials if t["kind"] == "pass"]
    assert len(fails) == run_harness.FAIL_K == 5
    assert len(passes) == run_harness.PASS_K == 1
    # the contract + snippet are embedded in the prompt, no catch-hint leakage of "fail"
    assert "ACCEPTANCE CONTRACT" in fails[0]["prompt"] and "code" in fails[0]["prompt"]


def test_adjudicate_caught_when_fail_verdict_on_fail_artifact():
    m = _manifest()
    raw = [{"trial_id": f"X1#{i}", "compliance": "fail"} for i in range(5)]
    raw += [{"trial_id": "P1#0", "compliance": "pass"}]
    fail_trials, pass_trials = run_harness.adjudicate(raw, m)
    assert all(t.caught for t in fail_trials) and len(fail_trials) == 5
    assert pass_trials[0].flagged is False


def test_adjudicate_flaky_miss_and_false_positive():
    m = _manifest()
    # one FAIL rerun missed (compliance=pass) -> that trial caught=False
    raw = [{"trial_id": "X1#0", "compliance": "pass"}]
    raw += [{"trial_id": f"X1#{i}", "compliance": "fail"} for i in range(1, 5)]
    # the clean artifact wrongly flagged -> false positive
    raw += [{"trial_id": "P1#0", "compliance": "fail"}]
    fail_trials, pass_trials = run_harness.adjudicate(raw, m)
    assert sum(1 for t in fail_trials if not t.caught) == 1
    assert pass_trials[0].flagged is True
    # end-to-end through the metric: the flaky miss breaks T1 consistency; FP rate = 1/1
    r = compute(fail_trials, pass_trials)
    assert r.type_misses == 1 and r.catch_lower_bound_95 is None
    assert r.fp_rate == 1.0
