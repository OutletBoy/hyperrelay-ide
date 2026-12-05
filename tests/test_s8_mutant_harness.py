# tests/test_s8_mutant_harness.py
"""The mutant harness must itself discriminate: a real mutant -> the scenario
goes RED (caught); a no-op mutant -> the harness reports NON-discriminating
(the scenario stays GREEN, so the 'proof' would be hollow)."""
from verification.s8.mutant_harness import prove_discriminates, MutantVerdict


def test_real_mutant_is_caught():
    state = {"buggy": False}
    def apply_mutant(): state["buggy"] = True
    def restore(): state["buggy"] = False
    def run_scenario():
        # GREEN when not buggy; RED (raises) when buggy
        if state["buggy"]:
            raise AssertionError("scenario detects the bug")
    v = prove_discriminates(apply_mutant, restore, run_scenario)
    assert isinstance(v, MutantVerdict)
    assert v.discriminates is True          # RED-under-mutant, GREEN-restored
    assert v.red_under_mutant is True and v.green_restored is True


def test_noop_mutant_is_flagged_non_discriminating():
    def apply_mutant(): pass                 # changes nothing
    def restore(): pass
    def run_scenario(): pass                 # always GREEN
    v = prove_discriminates(apply_mutant, restore, run_scenario)
    assert v.discriminates is False          # never went RED -> proves nothing
    assert v.red_under_mutant is False
