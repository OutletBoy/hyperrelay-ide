# tests/test_s8_runner.py
"""The k-loop must HALT on the first failure (anti-Goodhart, spec §7) -- a synthetic
scenario that fails deterministically on trial N proves the loop stops at N, not k."""
from verification.s8.runner import run_passk


def test_loop_halts_on_first_failure():
    calls = {"n": 0}
    def run_trial():
        calls["n"] += 1
        if calls["n"] == 3:                 # fail deterministically on trial 3
            raise AssertionError("trial 3 fails")
    r = run_passk("synthetic", "data_loss", k=10,
                  run_trial=run_trial, reset=lambda: None, mutant_discriminates=True)
    assert r.trials_run == 3                 # HALTED at 3, did NOT run all 10
    assert r.failures == 1
    assert calls["n"] == 3                   # the loop stopped calling run_trial


def test_clean_scenario_runs_all_k():
    r = run_passk("clean", "data_loss", k=10,
                  run_trial=lambda: None, reset=lambda: None, mutant_discriminates=True)
    assert r.trials_run == 10 and r.failures == 0


def test_reset_runs_before_every_trial():
    order = []
    run_passk("clean", "data_loss", k=3,
              run_trial=lambda: order.append("trial"),
              reset=lambda: order.append("reset"), mutant_discriminates=True)
    assert order == ["reset", "trial", "reset", "trial", "reset", "trial"]
