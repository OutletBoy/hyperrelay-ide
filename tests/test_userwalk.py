"""The user walk's own logic: no browser, no real key, no live provider.

tools/userwalk/walk.py decides what a night's walk REPORTS: passed, flaky,
broken, not-found or not-run, the summary line and the exit code. These
tests prove each decision both ways with fake steps and a fake walker, and
prove the fences the real run stands behind (the stand-in provider answers
yes AND no; the server's environment carries no credential and no route off
this PC; the fixture roster holds no real key). The live walk itself is the
nightly leg and the handback's evidence -- it needs Chromium, this does not.

    py -m pytest tests/test_userwalk.py -v
"""

import contextlib
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "tools", "userwalk"))

import checklist  # noqa: E402
import walk  # noqa: E402
from pages import NotFound, StepFailed  # noqa: E402

TABLE = """
| id | where | the person | what must happen |
|---|---|---|---|
| `alpha-one` | Settings | clicks A | A happens |
| `beta-two` | chat | types B | B shows |
not a row
| plain | row without an id | x | y |
"""


class _Walker(object):
    def __init__(self):
        self.errors = []
        self.evidence = "EVIDENCE"
        self.closed = 0

    def close_pages(self):
        self.closed += 1


def _walker_cm(walker):
    @contextlib.contextmanager
    def opener():
        yield walker
    return opener


def _steps(*outcomes):
    """A step that gives each outcome in turn: 'ok', 'fail', 'missing',
    'crash'."""
    queue = list(outcomes)

    def step(_walker):
        what = queue.pop(0)
        if what == "ok":
            return "it worked"
        if what == "fail":
            raise StepFailed("it did not do what it says")
        if what == "missing":
            raise NotFound("the button is not on the page")
        raise RuntimeError("the step crashed")
    return step


def _entries(*ids):
    return [checklist.Entry(i, "w", "a", "e") for i in ids]


class ChecklistTests(unittest.TestCase):

    def test_rows_with_an_id_are_entries_in_order(self):
        got = checklist.parse(TABLE)
        self.assertEqual([e.id for e in got], ["alpha-one", "beta-two"])
        self.assertEqual((got[0].where, got[0].action, got[0].expect),
                         ("Settings", "clicks A", "A happens"))

    def test_a_duplicate_id_is_refused(self):
        with self.assertRaises(ValueError) as caught:
            checklist.parse(TABLE + "| `alpha-one` | x | y | z |\n")
        self.assertIn("alpha-one", str(caught.exception))

    def test_the_real_checklist_names_only_steps_the_walk_has(self):
        ids = [e.id for e in checklist.load()]
        self.assertTrue(ids)
        with open(os.path.join(REPO, "tools", "userwalk", "walk.py"),
                  encoding="utf-8") as fh:
            registry = fh.read()
        missing = [i for i in ids if '"%s"' % i not in registry]
        self.assertEqual(missing, [], "checklist rows with no step")


class JudgeTests(unittest.TestCase):

    def run_one(self, *outcomes):
        walker = _Walker()
        entry = _entries("alpha-one")[0]
        row = walk.run_entry(entry, {"alpha-one": _steps(*outcomes)}, walker)
        return row, walker

    def test_first_time_pass_is_passed_and_not_retried(self):
        row, walker = self.run_one("ok")
        self.assertEqual(row["outcome"], walk.PASSED)
        self.assertEqual(len(row["attempts"]), 1)
        self.assertEqual(walker.closed, 1)

    def test_fail_then_pass_is_flaky_never_passed(self):
        row, _ = self.run_one("fail", "ok")
        self.assertEqual(row["outcome"], walk.FLAKY)
        self.assertIn("failed once", row["detail"])
        self.assertIn("passed on the retry", row["detail"])

    def test_fail_twice_is_broken_with_the_words(self):
        row, _ = self.run_one("fail", "fail")
        self.assertEqual(row["outcome"], walk.BROKEN)
        self.assertEqual(row["detail"], "it did not do what it says")

    def test_missing_twice_is_not_found(self):
        row, _ = self.run_one("missing", "missing")
        self.assertEqual(row["outcome"], walk.NOT_FOUND)

    def test_missing_then_failing_is_broken_not_not_found(self):
        row, _ = self.run_one("missing", "fail")
        self.assertEqual(row["outcome"], walk.BROKEN)

    def test_a_crashing_step_is_broken_and_named(self):
        row, _ = self.run_one("crash", "crash")
        self.assertEqual(row["outcome"], walk.BROKEN)
        self.assertIn("RuntimeError", row["detail"])

    def test_an_entry_with_no_step_is_not_found(self):
        row = walk.run_entry(_entries("gone-feature")[0], {}, _Walker())
        self.assertEqual(row["outcome"], walk.NOT_FOUND)
        self.assertIn("gone-feature", row["detail"])
        self.assertIn("drop the row", row["detail"])

    def test_judge_refuses_an_unretried_failure(self):
        with self.assertRaises(ValueError):
            walk.judge(("fail", "x"))


class ReportTests(unittest.TestCase):

    def test_all_passed_exits_zero(self):
        report = walk.run(_entries("a", "b"), {"a": _steps("ok"),
                                               "b": _steps("ok")},
                          _walker_cm(_Walker()), now="T")
        self.assertEqual(walk.exit_code(report), walk.EXIT_PASS)
        self.assertEqual(walk.summary_line(report),
                         "USERWALK: 2 passed, 0 broken, 0 flaky, 0 not-found, "
                         "0 not-run of 2")
        self.assertEqual(report["evidence"], "EVIDENCE")

    def test_a_flaky_entry_alone_makes_the_walk_fail(self):
        report = walk.run(_entries("a", "b"), {"a": _steps("ok"),
                                               "b": _steps("fail", "ok")},
                          _walker_cm(_Walker()), now="T")
        self.assertEqual(report["counts"][walk.FLAKY], 1)
        self.assertEqual(walk.exit_code(report), walk.EXIT_FINDINGS)

    def test_broken_and_not_found_are_counted(self):
        report = walk.run(_entries("a", "b", "c"),
                          {"a": _steps("fail", "fail"),
                           "b": _steps("missing", "missing")},
                          _walker_cm(_Walker()), now="T")
        self.assertIn("1 broken", walk.summary_line(report))
        self.assertIn("2 not-found", walk.summary_line(report))
        self.assertEqual(walk.exit_code(report), walk.EXIT_FINDINGS)

    def test_a_server_that_will_not_start_is_not_run_exit_two(self):
        def opener():
            raise RuntimeError("the IDE did not start: port in use")
        report = walk.run(_entries("a", "b"), {"a": _steps("ok")}, opener,
                          now="T")
        self.assertEqual([e["outcome"] for e in report["entries"]],
                         [walk.NOT_RUN, walk.NOT_RUN])
        self.assertIn("did not start", report["entries"][0]["detail"])
        self.assertEqual(walk.exit_code(report), walk.EXIT_COULD_NOT_RUN)
        self.assertIn("THE WALK COULD NOT RUN", walk.summary_line(report))
        self.assertNotEqual(report["counts"][walk.PASSED], 2)


class MainTests(unittest.TestCase):

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="hr-userwalk-test-")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def test_an_unreadable_checklist_is_could_not_run(self):
        report = os.path.join(self.dir, "r.json")
        code = walk.main(["--report", report, "--checklist",
                          os.path.join(self.dir, "missing.md"),
                          "--evidence", os.path.join(self.dir, "ev")])
        self.assertEqual(code, walk.EXIT_COULD_NOT_RUN)
        with open(report, encoding="utf-8") as fh:
            saved = json.load(fh)
        self.assertIn("could not be read", saved["could_not_run"])

    def test_an_empty_checklist_is_could_not_run(self):
        path = os.path.join(self.dir, "empty.md")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("# nothing here\n")
        code = walk.main(["--report", os.path.join(self.dir, "r.json"),
                          "--checklist", path,
                          "--evidence", os.path.join(self.dir, "ev")])
        self.assertEqual(code, walk.EXIT_COULD_NOT_RUN)

    def test_evidence_keeps_only_the_newest_run(self):
        root = os.path.join(self.dir, "ev")
        os.makedirs(os.path.join(root, "run-old"))
        os.makedirs(os.path.join(root, "keep-me"))
        path = walk.fresh_evidence(root)
        self.assertEqual(sorted(os.listdir(root)),
                         sorted(["keep-me", os.path.basename(path)]))


class FenceTests(unittest.TestCase):

    def test_the_server_environment_carries_no_credential(self):
        import ide
        env = ide.server_env({"OPENAI_API_KEY": "sk-real", "GH_TOKEN": "t",
                              "AWS_SECRET_ACCESS_KEY": "s", "PATH": "p",
                              "HTTPS_PROXY": "http://corp:3128"})
        self.assertNotIn("OPENAI_API_KEY", env)
        self.assertNotIn("GH_TOKEN", env)
        self.assertNotIn("AWS_SECRET_ACCESS_KEY", env)
        self.assertEqual(env["PATH"], "p")
        self.assertEqual(env["HTTPS_PROXY"], ide.DEAD_PROXY)
        self.assertEqual(env["NO_PROXY"], "127.0.0.1,localhost")

    def test_the_fixture_roster_points_only_at_the_stub(self):
        import ide
        roster = ide.fixture_roster("http://127.0.0.1:5")
        for agent in roster["agents"]:
            self.assertTrue(agent["base_url"].startswith("http://127.0.0.1:5/"))
            self.assertTrue(agent["api_key"].startswith("hrwalk-fixture-"))

    def test_the_saved_roster_is_read_across_the_servers_file_swap(self):
        """nightlyred: an open landing inside the server's os.replace is
        refused for milliseconds on Windows; the read waits it out, and a
        refusal that lasts is still raised (never read as an empty roster)."""
        import builtins
        import ide
        server = ide.Ide("http://127.0.0.1:5")
        real_open = builtins.open
        refusals = {"left": 2}

        def swapping(path, *a, **k):
            if path == server.roster_path and refusals["left"]:
                refusals["left"] -= 1
                raise PermissionError(13, "Permission denied", path)
            return real_open(path, *a, **k)
        try:
            builtins.open = swapping
            self.assertTrue(server.roster()["agents"])
            self.assertEqual(refusals["left"], 0)
            refusals["left"] = 10 ** 6
            with self.assertRaises(PermissionError):
                server.roster()
        finally:
            builtins.open = real_open
            server.close()

    def test_a_server_that_exits_is_a_named_failure_and_cleans_up(self):
        import ide
        server = ide.Ide("http://127.0.0.1:5")
        data = server.data
        self.assertTrue(os.path.isfile(server.roster_path))
        try:
            with self.assertRaises(RuntimeError) as caught:
                server.start(timeout=30, argv=[
                    sys.executable, "-c",
                    "print('walk-test: cannot bind'); raise SystemExit(3)"])
        finally:
            server.close()
        self.assertIn("exited before it listened", str(caught.exception))
        self.assertIn("walk-test: cannot bind", str(caught.exception))
        self.assertFalse(os.path.exists(data))

    def test_the_stub_says_yes_on_good_and_no_on_reject(self):
        import stub

        def get(url, key=True):
            req = urllib.request.Request(url, headers={
                "Authorization": "Bearer hrwalk-fixture-x"} if key else {})
            try:
                with urllib.request.urlopen(req, timeout=10) as resp:
                    return resp.status, json.loads(resp.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                return exc.code, None

        with stub.Stub() as s:
            status, body = get(s.url + "/good/v1/models")
            self.assertEqual(status, 200)
            self.assertEqual(body["data"][0]["id"], stub.MODEL)
            self.assertEqual(get(s.url + "/reject/v1/models")[0], 401)
            self.assertEqual(get(s.url + "/elsewhere")[0], 404)
            self.assertEqual([c["path"] for c in s.calls],
                             ["/good/v1/models", "/reject/v1/models",
                              "/elsewhere"])
            self.assertTrue(s.calls[0]["key_sent"])


if __name__ == "__main__":
    unittest.main()
