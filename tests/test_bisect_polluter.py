"""Tests for the polluter finder shipped with the root-cause skill.

The script (BUNDLED-SKILLS/universal-root-cause-debugging/scripts/bisect_polluter.py) is only ever
started as a child process with `-B` (plan fold 5), never imported, and it never runs a real test
suite here: every `--cmd` points at a fake runner this file writes into a temp folder under
verification/. The fake decides pass or fail from the ids it is given and a JSON rule file, and it
appends each call's arguments to calls.jsonl so a test can count and inspect the runs.

Every guard in the script gets a negative test per operand (the "negative" tests below): the
order-dependence check (fails alone / passes after all), the pairing of way (b), the earlier-half
tie rule, the repeat agreement, the run budget, the `{tests}` token and the candidate clean-up.
"""
import sys

sys.dont_write_bytecode = True  # nothing may leave a __pycache__ under the skill

import json
import os
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / "BUNDLED-SKILLS" / "universal-root-cause-debugging"
SCRIPT = SKILL / "scripts" / "bisect_polluter.py"
TARGET = "tgt"

FAKE = r'''
import json, os, subprocess, sys, time
sys.dont_write_bytecode = True
here = os.path.dirname(os.path.abspath(__file__))
ids = sys.argv[1:]
with open(os.path.join(here, "calls.jsonl"), "a", encoding="utf-8") as fh:
    fh.write(json.dumps(ids) + "\n")
rules = json.load(open(os.path.join(here, "rules.json"), encoding="utf-8"))
target = rules["target"]
failed = []
if rules.get("hang_alone") and ids == [target]:
    marker = os.path.join(here, "grandchild-survived")
    subprocess.Popen([sys.executable, "-B", "-c",
                      "import time,sys; time.sleep(4); open(sys.argv[1],'w').write('x')", marker])
    time.sleep(120)
if rules.get("flip") and ids == [target]:
    counter = os.path.join(here, "flip-count")
    n = int(open(counter).read()) if os.path.exists(counter) else 0
    open(counter, "w").write(str(n + 1))
    if n % 2 == 0:
        failed.append(target)
for bad in rules.get("bad_always", []):
    if bad in ids:
        failed.append(bad)
for bad, unless in rules.get("bad_unless", {}).items():
    if bad in ids and ids[0] == bad and unless not in ids:
        failed.append(bad)
if target in ids and target not in failed:
    before = set(ids[:ids.index(target)])
    for group in rules.get("polluters", []):
        if set(group) <= before:
            failed.append(target)
            break
for i in ids:
    print(("FAILED " if i in failed else "PASSED ") + i)
sys.exit(1 if failed else 0)
'''


@pytest.fixture
def work():
    """A fresh folder under verification/, deleted by the test that made it."""
    base = REPO / "verification" / f"bisect tmp {uuid.uuid4().hex[:8]}"  # a space on purpose
    base.mkdir(parents=True)
    (base / "fake_runner.py").write_text(FAKE, encoding="utf-8")
    try:
        yield base
    finally:
        shutil.rmtree(base, ignore_errors=True)


def _setup(work, candidates, **rules):
    rules.setdefault("target", TARGET)
    (work / "rules.json").write_text(json.dumps(rules), encoding="utf-8")
    (work / "cands.txt").write_text("".join(c + "\n" for c in candidates), encoding="utf-8")


def _cmd(work):
    return f'"{sys.executable}" -B "{work / "fake_runner.py"}" {{tests}}'


def _run(work, *extra, cmd=None, target=TARGET, timeout=120):
    argv = [sys.executable, "-B", str(SCRIPT), "--target", target,
            "--candidates", str(work / "cands.txt"), "--cmd", cmd if cmd is not None else _cmd(work),
            "--log", str(work / "bisect.log"), *extra]
    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=timeout)


def _calls(work):
    p = work / "calls.jsonl"
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line]


def _found(proc):
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


# ------------------------------------------------------------------ finding the polluter

@pytest.mark.parametrize("way", [[], ["--fail-match", r"^FAILED tgt$"]], ids=["paired", "match"])
@pytest.mark.parametrize("pos", [0, 4, 7], ids=["first", "middle", "last"])
def test_polluter_found_at_first_middle_and_last_position(work, pos, way):
    cands = [f"t{i}" for i in range(8)]
    _setup(work, cands, polluters=[[cands[pos]]])
    out = _found(_run(work, *way))
    assert out["polluter"] == cands[pos]
    assert out["runs"] == len(_calls(work))
    assert Path(out["log"]).is_file()


def test_list_of_one(work):
    _setup(work, ["only"], polluters=[["only"]])
    out = _found(_run(work))
    assert out["polluter"] == "only"
    assert len(_calls(work)) <= 2 * (2 * 0 + 2)


def test_run_count_stays_within_the_printed_bound(work):
    cands = [f"t{i}" for i in range(13)]
    _setup(work, cands, polluters=[["t12"]])
    out = _found(_run(work))
    # ceil(log2(13)) = 4 -> 2*4+2 = 10 judged runs, doubled for the paired way
    assert out["runs"] <= 20


# ------------------------------------------------------------------ not order-dependent

def test_negative_target_fails_alone_exits_2(work):
    _setup(work, ["a", "b"], polluters=[[]])  # an empty group: the target always fails
    proc = _run(work)
    assert proc.returncode == 2
    assert "not order-dependent" in proc.stderr
    assert proc.stdout.strip() == ""


def test_negative_target_passes_after_all_exits_2(work):
    _setup(work, ["a", "b", "c"], polluters=[])
    proc = _run(work)
    assert proc.returncode == 2
    assert "not order-dependent" in proc.stderr


# ------------------------------------------------------------------ two tests needed together

def test_pair_that_only_fails_together_exits_1(work):
    _setup(work, ["a", "p1", "b", "c", "p2", "d"], polluters=[["p1", "p2"]])
    proc = _run(work)
    assert proc.returncode == 1, proc.stderr
    out = json.loads(proc.stdout)
    assert out["polluter"] is None
    assert {"p1", "p2"} <= set(out["remaining"])
    assert "together" in proc.stderr


def test_negative_both_halves_fail_keeps_the_earlier_and_logs_it(work):
    _setup(work, ["p1", "x", "p2", "y"], polluters=[["p1"], ["p2"]])
    out = _found(_run(work))
    assert out["polluter"] == "p1"
    assert "both halves" in (work / "bisect.log").read_text(encoding="utf-8")


# ------------------------------------------------------------------ a candidate failing by itself

def test_negative_candidate_failing_alone_never_named_paired_way_exits_2(work):
    _setup(work, ["bad", "x", "p", "y"], polluters=[["p"]], bad_always=["bad"])
    proc = _run(work)
    assert proc.returncode == 2
    assert "fail on their own" in proc.stderr
    assert "bad" not in proc.stdout


def test_negative_candidate_failing_alone_never_named_match_way(work):
    _setup(work, ["bad", "x", "p", "y"], polluters=[["p"]], bad_always=["bad"])
    out = _found(_run(work, "--fail-match", r"^FAILED tgt$"))
    assert out["polluter"] == "p"


def test_negative_pairing_rejects_a_half_whose_run_fails_without_the_target(work):
    # `bad` fails when it runs first unless `p` is in the run: the whole list passes without the
    # target, but the half [bad] fails with or without it. Judged by exit code alone, [bad] would
    # win the earlier-half tie; the paired run must reject it.
    _setup(work, ["bad", "p"], polluters=[["p"]], bad_unless={"bad": "p"})
    out = _found(_run(work))
    assert out["polluter"] == "p"


# ------------------------------------------------------------------ repeat

def test_negative_repeat_disagreement_exits_3(work):
    _setup(work, ["a", "p"], polluters=[["p"]], flip=True)
    proc = _run(work, "--repeat", "2")
    assert proc.returncode == 3
    assert "unstable" in proc.stderr
    assert "flaky" in proc.stderr


def test_repeat_with_a_stable_runner_still_finds_the_polluter(work):
    _setup(work, ["a", "p", "b"], polluters=[["p"]])
    out = _found(_run(work, "--repeat", "2"))
    assert out["polluter"] == "p"
    assert out["runs"] == len(_calls(work))


# ------------------------------------------------------------------ dry run and budget

def test_dry_run_runs_nothing_and_prints_the_bound(work):
    _setup(work, [f"t{i}" for i in range(8)], polluters=[["t3"]])
    proc = _run(work, "--dry-run", "--fail-match", "FAILED tgt")
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["worst_case_runs"] == 2 * 3 + 2
    assert out["first_command"][-1] == TARGET
    assert _calls(work) == []
    paired = json.loads(_run(work, "--dry-run").stdout)
    assert paired["worst_case_runs"] == 2 * (2 * 3 + 2)
    repeated = json.loads(_run(work, "--dry-run", "--repeat", "3").stdout)
    assert repeated["worst_case_runs"] == 3 * 2 * (2 * 3 + 2)
    assert _calls(work) == []


def test_max_runs_refusal(work):
    _setup(work, [f"t{i}" for i in range(8)], polluters=[["t3"]])
    proc = _run(work, "--max-runs", "5")
    assert proc.returncode == 2
    assert "--max-runs" in proc.stderr
    assert _calls(work) == []


def test_negative_max_runs_at_the_bound_is_allowed(work):
    _setup(work, [f"t{i}" for i in range(8)], polluters=[["t3"]])
    out = _found(_run(work, "--max-runs", "16"))
    assert out["polluter"] == "t3"


# ------------------------------------------------------------------ input checks

def test_tests_token_missing_from_cmd_exits_2(work):
    _setup(work, ["a", "p"], polluters=[["p"]])
    proc = _run(work, cmd=f'"{sys.executable}" -B "{work / "fake_runner.py"}"')
    assert proc.returncode == 2
    assert "{tests}" in proc.stderr
    assert _calls(work) == []


def test_empty_candidate_file_exits_2(work):
    _setup(work, [], polluters=[])
    proc = _run(work)
    assert proc.returncode == 2
    assert "no candidates" in proc.stderr


def test_target_in_candidates_is_removed_and_warned(work):
    _setup(work, ["a", TARGET, "p"], polluters=[["p"]])
    proc = _run(work)
    out = _found(proc)
    assert out["polluter"] == "p"
    assert "removed" in proc.stderr
    assert all(call.count(TARGET) <= 1 for call in _calls(work))


def test_negative_candidates_only_the_target_exits_2(work):
    _setup(work, [TARGET], polluters=[])
    proc = _run(work)
    assert proc.returncode == 2
    assert "no candidates" in proc.stderr


def test_duplicate_ids_kept_once_and_warned(work):
    _setup(work, ["a", "p", "a", "p", "b"], polluters=[["p"]])
    proc = _run(work)
    out = _found(proc)
    assert out["polluter"] == "p"
    assert "duplicate" in proc.stderr
    assert all(len(call) == len(set(call)) for call in _calls(work))


def test_ids_with_spaces_passed_as_single_arguments(work):
    spaced = "tests/test x.py::test_y[a b]"
    _setup(work, ["a", spaced, "b"], polluters=[[spaced]])
    out = _found(_run(work))
    assert out["polluter"] == spaced
    assert any(spaced in call for call in _calls(work))


def test_quoted_path_with_spaces_is_one_token(work):
    # the work folder's name holds a space and _cmd quotes it; the dry run shows the tokens
    _setup(work, ["a"], polluters=[["a"]])
    proc = _run(work, "--dry-run")
    first = json.loads(proc.stdout)["first_command"]
    assert first[2] == str(work / "fake_runner.py")
    assert first[3:] == [TARGET]


@pytest.mark.skipif(os.name != "nt", reason="the Windows split rule (posix=False) only")
def test_unquoted_windows_path_survives(work):
    _setup(work, ["a"], polluters=[["a"]])
    proc = _run(work, "--dry-run", cmd=r"C:\x\y.exe --flag {tests}")
    first = json.loads(proc.stdout)["first_command"]
    assert first == [r"C:\x\y.exe", "--flag", TARGET]


def test_stdin_is_never_read(work):
    _setup(work, ["a", "p"], polluters=[["p"]])
    argv = [sys.executable, "-B", str(SCRIPT), "--target", TARGET, "--candidates",
            str(work / "cands.txt"), "--cmd", _cmd(work), "--log", str(work / "bisect.log")]
    proc = subprocess.run(argv, input="garbage\n" * 100, capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["polluter"] == "p"


# ------------------------------------------------------------------ timeouts

def test_hanging_child_killed_at_the_timeout(work):
    _setup(work, ["a", "p"], polluters=[["p"]], hang_alone=True)
    start = time.monotonic()
    proc = _run(work, "--call-timeout", "2")
    elapsed = time.monotonic() - start
    assert elapsed < 60
    assert proc.returncode == 2  # a timed-out run counts as failed: the target "fails alone"
    assert "timed out" in (work / "bisect.log").read_text(encoding="utf-8")
    time.sleep(max(0.0, 6 - (time.monotonic() - start)))  # past the grandchild's 4 s sleep
    assert not (work / "grandchild-survived").exists(), "the child's own child outlived the kill"


# ------------------------------------------------------------------ help and hygiene

def test_help_exits_0():
    proc = subprocess.run([sys.executable, "-B", str(SCRIPT), "--help"], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0
    assert "--fail-match" in proc.stdout and "--repeat" in proc.stdout


def test_no_line_starts_with_the_words_the_lint_reads_as_an_input_wait():
    for line in SCRIPT.read_text(encoding="utf-8").splitlines():
        word = line.strip().split(" ", 1)[0].lower()
        assert word not in ("read", "pause"), line


def test_zz_no_pycache_under_the_skill_after_the_suite():
    assert not list(SKILL.rglob("__pycache__"))
