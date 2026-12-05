# tests/test_s8_metrics.py
import json
from verification.s8.metrics import PassKResult, write_results


def test_results_roundtrip(tmp_path):
    results = [
        PassKResult(scenario_id="s7a_fork_survival", severity="data_loss",
                    k=10, trials_run=10, failures=0, mutant_discriminates=True),
        PassKResult(scenario_id="s6a_drift_clobber", severity="data_loss",
                    k=10, trials_run=3, failures=1, mutant_discriminates=True),
    ]
    out = tmp_path / "s8_results.json"
    write_results(out, results)
    data = json.loads(out.read_text())
    assert data["summary"]["data_loss"]["scenarios"] == 2
    assert data["summary"]["data_loss"]["clean"] == 1          # 10/10, zero failures
    assert data["summary"]["data_loss"]["defects"] == 1        # a halt-on-failure row
    s = {r["scenario_id"]: r for r in data["results"]}
    assert s["s6a_drift_clobber"]["failures"] == 1
