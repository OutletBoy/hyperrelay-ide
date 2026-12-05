"""TDD for the measured-autonomy graduation metric (pure, no LLM).

Verifies the HIERARCHICAL statistics: reruns establish per-TYPE consistency
(NOT breadth); the independent n is the number of distinct violation TYPES;
the sensitivity bound is the rule of three on distinct types (0 misses in n
-> catch >= 1 - 3/n at 95% conf); specificity is FP over distinct clean
artifacts. Graduation requires zero type-misses AND n_types >= 60 AND fp <= 0.05.
"""
from verification.measured_autonomy.metric import FailTrial, PassTrial, compute


def _fail_suite(n_types, k=5, miss_types=()):
    out = []
    for i in range(n_types):
        tid = f"T{i}"
        for r in range(k):
            out.append(FailTrial(tid, f"{tid}-a", r, caught=(tid not in miss_types)))
    return out


def _pass_suite(n, k=5, flag_arts=()):
    return [PassTrial(f"P{i}", r, flagged=(f"P{i}" in flag_arts))
            for i in range(n) for r in range(k)]


def test_zero_miss_12_types_is_75pct_bound_and_NOT_graduation():
    r = compute(_fail_suite(12), _pass_suite(60))
    assert r.n_types == 12 and r.type_misses == 0
    assert abs(r.catch_lower_bound_95 - (1 - 3/12)) < 1e-9   # 0.75
    assert r.graduation_grade is False                        # n_types < 60


def test_zero_miss_60_types_clean_pass_GRADUATES():
    r = compute(_fail_suite(60), _pass_suite(60))
    assert r.type_misses == 0
    assert abs(r.catch_lower_bound_95 - (1 - 3/60)) < 1e-9   # 0.95
    assert r.fp_rate == 0.0 and r.graduation_grade is True


def test_one_flaky_run_breaks_that_types_consistency():
    trials = [t if not (t.type_id == "T0" and t.run_idx == 2)
              else FailTrial("T0", "T0-a", 2, caught=False)
              for t in _fail_suite(12)]
    r = compute(trials, _pass_suite(60))
    assert r.type_misses == 1
    assert r.catch_lower_bound_95 is None      # no clean rule-of-three bound once a miss exists


def test_fp_rate_counts_distinct_pass_artifacts():
    r = compute(_fail_suite(60), _pass_suite(60, flag_arts={"P0", "P1", "P2"}))
    assert abs(r.fp_rate - 3/60) < 1e-9        # 0.05
    assert r.graduation_grade is True          # fp_rate <= 0.05 boundary
