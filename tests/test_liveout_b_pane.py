"""liveout part b2 -- the live output pane in a running command's card (B6).

Plan: docs/PLANS/ide-product/2026-11-26-liveout-every-command-says-what-it-does-and-shows-output-live.md
(Part b, B6, and the part b Inputs table row "the live pane").

The pane is page code, so its tests are tests/test_liveout_b_pane.js, run here under node once
per module; each test below is one of that file's tests, by name, so a mutation proof can name
the one it turns red. A missing node is a FAILURE, not a skip.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PANE_TEST = REPO_ROOT / "tests" / "test_liveout_b_pane.js"

NAMES = (
    "test_lo_pane_mounts_on_first_delta",
    "test_lo_pane_ansi_and_cr",
    "test_lo_pane_keeps_last_2000",
    "test_lo_pane_long_line_is_cut",
    "test_lo_last_output_words",
    "test_lo_quiet_note_boundary",
    "test_lo_tick_before_output",
    "test_lo_tick_sets_the_title_clock",
    "test_lo_pane_sticky_scroll",
    "test_lo_pane_open_by_click_or_enter",
    "test_lo_parallel_calls_separate",
    "test_lo_pane_gives_way_to_result",
    "test_lo_card_stop_is_turn_stop",
    "test_lo_card_stop_tries_again_when_unheard",
    "test_lo_card_stop_absent_without_the_turn_stop",
    "test_lo_pane_text_only",
    "test_lo_pane_stderr_colour",
    "test_lo_pane_skipped_note",
    "test_lo_pane_delta_before_mount",
    "test_lo_pane_follows_a_redrawn_card",
    "test_lo_pane_390px",
    "test_lo_pane_note_words_are_true",
    "test_lo_pane_phone_closed_bound",
    "test_lo_card_stop_words_from_the_stop_controller",
    "test_lo_pane_releases_lines_on_result",
    "test_lo_pane_copied_card_is_inert",
    "test_lo_pane_wired",
)


@pytest.fixture(scope="module")
def node_run() -> dict:
    node = shutil.which("node")
    assert node, ("node is not on PATH, so the live pane is never executed by anything. "
                  "Install Node and re-run; this is not a skip.")
    assert PANE_TEST.exists(), "the pane test is missing: %s" % PANE_TEST
    done = subprocess.run([node, "--test", "--test-reporter=tap", str(PANE_TEST)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=300, cwd=str(REPO_ROOT), env=dict(os.environ))
    out = done.stdout + done.stderr
    results = {}
    for ok, title in re.findall(r"^(ok|not ok) \d+ - (.*)$", out, flags=re.M):
        results[title.split(":", 1)[0].strip()] = ok == "ok"
    return {"code": done.returncode, "out": out, "results": results}


def _passed(run: dict, name: str) -> None:
    assert name in run["results"], "%s never ran under node:\n%s" % (name, run["out"][-3000:])
    assert run["results"][name], "%s failed under node:\n%s" % (name, run["out"][-6000:])


def test_lo_pane_every_node_test_is_named_here(node_run):
    assert node_run["code"] == 0, node_run["out"][-6000:]
    assert sorted(node_run["results"]) == sorted(NAMES), (
        "the node file and this list differ: %s" % sorted(set(node_run["results"]) ^ set(NAMES)))


def test_lo_pane_mounts_on_first_delta(node_run): _passed(node_run, "test_lo_pane_mounts_on_first_delta")
def test_lo_pane_ansi_and_cr(node_run): _passed(node_run, "test_lo_pane_ansi_and_cr")
def test_lo_pane_keeps_last_2000(node_run): _passed(node_run, "test_lo_pane_keeps_last_2000")
def test_lo_pane_long_line_is_cut(node_run): _passed(node_run, "test_lo_pane_long_line_is_cut")
def test_lo_last_output_words(node_run): _passed(node_run, "test_lo_last_output_words")
def test_lo_quiet_note_boundary(node_run): _passed(node_run, "test_lo_quiet_note_boundary")
def test_lo_tick_before_output(node_run): _passed(node_run, "test_lo_tick_before_output")
def test_lo_tick_sets_the_title_clock(node_run): _passed(node_run, "test_lo_tick_sets_the_title_clock")
def test_lo_pane_sticky_scroll(node_run): _passed(node_run, "test_lo_pane_sticky_scroll")
def test_lo_pane_open_by_click_or_enter(node_run): _passed(node_run, "test_lo_pane_open_by_click_or_enter")
def test_lo_parallel_calls_separate(node_run): _passed(node_run, "test_lo_parallel_calls_separate")
def test_lo_pane_gives_way_to_result(node_run): _passed(node_run, "test_lo_pane_gives_way_to_result")
def test_lo_card_stop_is_turn_stop(node_run): _passed(node_run, "test_lo_card_stop_is_turn_stop")
def test_lo_card_stop_tries_again_when_unheard(node_run): _passed(node_run, "test_lo_card_stop_tries_again_when_unheard")
def test_lo_card_stop_absent_without_the_turn_stop(node_run): _passed(node_run, "test_lo_card_stop_absent_without_the_turn_stop")
def test_lo_pane_text_only(node_run): _passed(node_run, "test_lo_pane_text_only")
def test_lo_pane_stderr_colour(node_run): _passed(node_run, "test_lo_pane_stderr_colour")
def test_lo_pane_skipped_note(node_run): _passed(node_run, "test_lo_pane_skipped_note")
def test_lo_pane_delta_before_mount(node_run): _passed(node_run, "test_lo_pane_delta_before_mount")
def test_lo_pane_follows_a_redrawn_card(node_run): _passed(node_run, "test_lo_pane_follows_a_redrawn_card")
def test_lo_pane_390px(node_run): _passed(node_run, "test_lo_pane_390px")
def test_lo_pane_wired(node_run): _passed(node_run, "test_lo_pane_wired")
def test_lo_pane_note_words_are_true(node_run): _passed(node_run, "test_lo_pane_note_words_are_true")
def test_lo_pane_phone_closed_bound(node_run): _passed(node_run, "test_lo_pane_phone_closed_bound")
def test_lo_card_stop_words_from_the_stop_controller(node_run): _passed(node_run, "test_lo_card_stop_words_from_the_stop_controller")
def test_lo_pane_releases_lines_on_result(node_run): _passed(node_run, "test_lo_pane_releases_lines_on_result")
def test_lo_pane_copied_card_is_inert(node_run): _passed(node_run, "test_lo_pane_copied_card_is_inert")
