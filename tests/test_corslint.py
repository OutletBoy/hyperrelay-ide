"""corslint -- a pytest gate for the F5 class: a shipping docstring that
advertises a CORS header the function never writes.

This is the replacement for
``verification/originblind_r3_docstring_header_sweep.py``, which is not on
disk, was never tracked (``verification/`` is gitignored), exited 0 on every
run, could not read negation (it flagged the repairs), and derived its repo
root by counting parent directories so a copy in an evidence folder inspected
the wrong tree.

THREE THINGS THIS FILE PROVES, EVERY RUN:

  1. ``test_positive_control_flags_an_affirmative_grant_the_body_does_not_write``
     -- an in-memory function whose docstring grants
     ``Access-Control-Allow-Origin`` while the body writes only
     ``Content-Type`` is a HIT. If the detector pattern is replaced with one
     that can never match, THIS test fails the run. Never skips.
  2. ``test_shipping_tree_has_no_cors_grant_without_a_write`` -- the actual
     gate over tracked shipping ``.py`` files. Reports its denominator
     (files inspected, functions with a docstring) and fails if that
     denominator is implausibly small. A file with no docstring is not
     counted as inspected-and-clean.
  3. ``test_real_denial_sites_are_not_flagged`` -- the sites that
     currently DENY writing a CORS header must not be hits. The old script
     flagged four of the original six.

Repo root is found by walking up from this file (or a given start) until
``server.py`` and ``server/origin_guard.py`` both exist -- a marker, not
``parents[1]``. The shipping set is ``git ls-files -- *.py`` minus
non-shipping prefixes, which is a shape that can see files sitting directly
in ``server/`` (the ``server/**/*.py`` pathspec cannot).

Run: py -m pytest tests/test_corslint.py -v
"""

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Marker, floors, shipping filter.
# ---------------------------------------------------------------------------

#: Walk-up markers. Both must exist so a random directory named ``server.py``
#: is not enough, and so ``server/origin_guard.py`` -- the file the
#: ``server/**/*.py`` pathspec is blind to -- is part of the root check.
_ROOT_MARKERS = ("server.py", "server/origin_guard.py")

NON_SHIPPING_PREFIXES = (
    "docs/", "tests/", "verification/", "tools/", "BUNDLED-SKILLS/",
)

#: Floor on files that actually contributed a docstring. 43 was the vacuous
#: evidence-directory scan; a gate that inspects nothing must not pass.
MIN_FILES_WITH_DOCSTRING = 80

#: Floor on functions (not files) that had a docstring. A scan that opens
#: hundreds of files and finds no documented function is the same defect.
MIN_FUNCTIONS_WITH_DOCSTRING = 200

#: The denial sites, by (relpath, name). Line numbers drift; the disk
#: wins. ``<module>`` is a module docstring. There were six until
#: telegramretire (2026-09-22) deleted ``server/routes/telegram.py`` and its
#: two, so four remain.
DENIAL_SITES = (
    ("server/origin_guard.py", "refuse_another_page"),
    ("server/routes/handler_utils.py", "<module>"),
    ("server/routes/handler_utils.py", "send_json_response"),
    ("server/routes/phonemode.py", "<module>"),
)

#: In-memory offender. Present every run so a detector that matches nothing
#: fails the suite rather than passing over a clean tree.
POSITIVE_CONTROL_SOURCE = '''\
def send_ok(handler):
    """Send JSON and write Access-Control-Allow-Origin: * on the reply."""
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()
'''

DENIAL_SOURCE = '''\
def refuse_another_page(handler):
    """Answer 403 and write NO CORS header of any kind."""
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()
'''

HISTORY_SOURCE = '''\
def send_ok(handler):
    """It used to write Access-Control-Allow-Origin: * on every reply."""
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()
'''

QUOTED_REPAIR_SOURCE = '''\
def _send_json(handler, data, status=200):
    """Send a JSON response: status, Content-Type, body.

    >>> NO CORS HEADER. The docstring said "with CORS headers" until
    2026-09-16 and had not written one since the wildcard was removed.
    """
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()
'''

COMMENT_SOURCE = '''\
def send_ok(handler):
    # write Access-Control-Allow-Origin: * on the reply
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()
'''

NO_DOCSTRING_SOURCE = '''\
def send_ok(handler):
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()
'''


class Hit:
    def __init__(self, relpath, lineno, name, reason):
        self.relpath = relpath
        self.lineno = lineno
        self.name = name
        self.reason = reason

    def __repr__(self):
        return "Hit(%r, %d, %r, %r)" % (
            self.relpath, self.lineno, self.name, self.reason,
        )


class ScanResult:
    def __init__(self, files_seen, files_inspected, functions_with_docstring,
                 hits):
        self.files_seen = files_seen
        self.files_inspected = files_inspected
        self.functions_with_docstring = functions_with_docstring
        self.hits = hits  # list of Hit


# ---------------------------------------------------------------------------
# Detector. AFFIRMATIVE_GRANT is the one name the blindness test monkeypatches.
# ---------------------------------------------------------------------------

#: Present-tense GRANT, not "the header string appears". The old script's
#: ``\bCORS\b[^.\n]*head`` matched "NO CORS HEADER" and flagged the repair.
#: This pattern cannot: it wants "with CORS headers" or a write/send/set of
#: an Access-Control-* name. A bare mention, a comment, or a denial does
#: not match.
AFFIRMATIVE_GRANT = re.compile(
    r"(?i)"
    r"(?:"
    r"(?:with|including)\s+(?:standard\s+)?CORS\s+headers?"
    r"|"
    r"(?:set|sets|send|sends|write|writes|add|adds|include|includes|"
    r"emit|emits)\s+(?:an?\s+)?`*Access-Control-[\w-]+"
    r")"
)

#: The docstring, not the sentence, is the unit of denial. A repaired site
#: quotes the old "with CORS headers" claim while stating NO CORS HEADER;
#: the denial is the contract.
_DOCSTRING_DENIES = re.compile(
    r"(?is)"
    r"(?:"
    r"\bno\s+cors\s+header"
    r"|"
    r"nothing\s+here\s+writes"
    r"|"
    r"does\s+not\s+write\s+(?:an?\s+)?(?:cors\s+header|`*access-control)"
    r"|"
    r"never\s+writes\s+(?:an?\s+)?(?:cors\s+header|`*access-control)"
    r")"
)

#: History is not a promise. "It used to write Access-Control-..." contains
#: the grant verb ``write``; without this, the HISTORY fixture is a hit.
_HISTORY = re.compile(
    r"(?is)"
    r"(?:"
    r"used\s+to\s+write"
    r"|"
    r"the\s+docstring\s+said"
    r"|"
    r"until\s+\d{4}-\d{2}-\d{2}"
    r"|"
    r"as\s+of\s+\d{4}-\d{2}-\d{2}"
    r"|"
    r"header is gone"
    r"|"
    r"removed\s+tree-wide"
    r"|"
    r"no\s+longer\s+(?:writes|sends|sets)"
    r")"
)


def classify_docstring(doc):
    """Return True if ``doc`` currently promises a CORS header is written."""
    if not doc:
        return False
    if _DOCSTRING_DENIES.search(doc):
        return False
    if _HISTORY.search(doc):
        return False
    if AFFIRMATIVE_GRANT is None:
        return False
    return bool(AFFIRMATIVE_GRANT.search(doc))


def _module_constants(tree):
    found = {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        if not (isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)):
            continue
        for target in node.targets:
            if isinstance(target, ast.Name):
                found[target.id] = node.value.value
    return found


def _headers_and_calls(fn_node, constants):
    written, called = set(), set()
    for child in ast.walk(fn_node):
        if not isinstance(child, ast.Call):
            continue
        target = child.func
        name = getattr(target, "attr", None) or getattr(target, "id", None)
        if name == "send_header" and child.args:
            first = child.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                written.add(first.value)
            elif isinstance(first, ast.Name) and first.id in constants:
                written.add(constants[first.id])
        elif name:
            called.add(name)
    return written, called


def lint_source(source, relpath="in-memory.py"):
    """Scan one Python source string. Returns a ScanResult."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return ScanResult(0, 0, 0, [])

    constants = _module_constants(tree)
    funcs = [
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    ]
    direct, calls, docs, lines = {}, {}, {}, {}
    for node in funcs:
        written, called = _headers_and_calls(node, constants)
        direct[node.name] = written
        calls[node.name] = called
        docs[node.name] = ast.get_docstring(node)
        lines[node.name] = node.lineno

    def reachable(name, seen=None):
        seen = set() if seen is None else seen
        if name in seen:
            return set()
        seen.add(name)
        found = set(direct.get(name, set()))
        for other in calls.get(name, set()):
            if other in direct:
                found |= reachable(other, seen)
        return found

    hits = []
    functions_with_docstring = 0
    file_has_doc = False

    mod_doc = ast.get_docstring(tree)
    if mod_doc:
        file_has_doc = True
        if classify_docstring(mod_doc):
            hits.append(Hit(
                relpath, 1, "<module>",
                "module docstring grants a CORS header; no module-level write",
            ))

    for node in funcs:
        doc = docs[node.name]
        if not doc:
            continue
        functions_with_docstring += 1
        file_has_doc = True
        if not classify_docstring(doc):
            continue
        writes = reachable(node.name)
        cors_written = [h for h in writes if h.startswith("Access-Control")]
        if not cors_written:
            hits.append(Hit(
                relpath, node.lineno, node.name,
                "docstring grants a CORS header; body writes %s"
                % (sorted(writes) or "nothing"),
            ))

    return ScanResult(
        1, 1 if file_has_doc else 0, functions_with_docstring, hits,
    )


def find_repo_root(start=None):
    """Walk up from ``start`` (default: this file) until the markers exist."""
    start = Path(start or __file__).resolve()
    here = start if start.is_dir() else start.parent
    for candidate in [here, *here.parents]:
        if all((candidate / marker).exists() for marker in _ROOT_MARKERS):
            return candidate
    raise RuntimeError(
        "corslint: could not find repo root from %s (markers %s)"
        % (start, _ROOT_MARKERS)
    )


def shipping_python_files(root):
    """Tracked shipping ``.py`` paths, posix-separated, relative to ``root``.

    Pathspec: ``git ls-files -- *.py`` then drop NON_SHIPPING_PREFIXES.
    """
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "--", "*.py"],
        capture_output=True, text=True, check=True,
    )
    files = []
    for raw in out.stdout.splitlines():
        if not raw:
            continue
        rel = raw.replace("\\", "/")
        if rel.startswith(NON_SHIPPING_PREFIXES):
            continue
        files.append(rel)
    return files


def scan_shipping(root):
    """Scan every tracked shipping ``.py`` file under ``root``."""
    files_seen = 0
    files_inspected = 0
    functions_with_docstring = 0
    hits = []
    for rel in shipping_python_files(root):
        path = Path(root) / rel
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        one = lint_source(text, relpath=rel)
        if not one.files_seen:
            continue
        files_seen += 1
        files_inspected += one.files_inspected
        functions_with_docstring += one.functions_with_docstring
        hits.extend(one.hits)
    return ScanResult(
        files_seen, files_inspected, functions_with_docstring, hits,
    )


def assert_plausible_denominator(result):
    """Fail if the scan inspected an implausibly small set."""
    assert result.files_inspected >= MIN_FILES_WITH_DOCSTRING, (
        "corslint denominator is implausibly small: files_inspected=%d "
        "(floor %d) functions_with_docstring=%d (floor %d) -- a gate that "
        "inspects nothing is not a gate"
        % (result.files_inspected, MIN_FILES_WITH_DOCSTRING,
           result.functions_with_docstring, MIN_FUNCTIONS_WITH_DOCSTRING)
    )
    assert result.functions_with_docstring >= MIN_FUNCTIONS_WITH_DOCSTRING, (
        "corslint denominator is implausibly small: files_inspected=%d "
        "(floor %d) functions_with_docstring=%d (floor %d) -- a gate that "
        "inspects nothing is not a gate"
        % (result.files_inspected, MIN_FILES_WITH_DOCSTRING,
           result.functions_with_docstring, MIN_FUNCTIONS_WITH_DOCSTRING)
    )


# ---------------------------------------------------------------------------
# 1. Positive control -- in-memory, every run, never skips.
# ---------------------------------------------------------------------------

def test_positive_control_flags_an_affirmative_grant_the_body_does_not_write():
    result = lint_source(POSITIVE_CONTROL_SOURCE, relpath="plant.py")
    assert result.hits, (
        "corslint went blind: the planted affirmative grant was not flagged"
    )
    names = [h.name for h in result.hits]
    assert "send_ok" in names, result.hits


def test_replacing_the_detector_with_a_never_match_fails_the_positive_control(
        monkeypatch):
    """CQ3 F2: a detector that matches nothing must fail the run, not pass
    quietly over a clean tree (or over a planted offender)."""
    monkeypatch.setattr(
        sys.modules[__name__], "AFFIRMATIVE_GRANT", re.compile(r"(?!x)x"),
    )
    result = lint_source(POSITIVE_CONTROL_SOURCE, relpath="plant.py")
    assert not result.hits, (
        "sanity: a never-matching pattern must not flag the plant, or this "
        "test cannot prove the positive control is live: %s" % (result.hits,)
    )
    with pytest.raises(AssertionError, match="went blind"):
        assert result.hits, (
            "corslint went blind: the planted affirmative grant was not flagged"
        )


# ---------------------------------------------------------------------------
# 2. Negation, history, comments, empty docstrings.
# ---------------------------------------------------------------------------

def test_a_docstring_that_denies_writing_a_cors_header_is_clean():
    result = lint_source(DENIAL_SOURCE, relpath="origin_guard.py")
    assert result.hits == [], result.hits
    assert result.files_inspected == 1
    assert result.functions_with_docstring == 1


def test_a_quoted_repair_that_says_no_cors_header_is_clean():
    """The docstring, not the sentence, is the unit of denial. Quoting the
    old 'with CORS headers' claim while stating NO CORS HEADER is the
    repair the old script flagged as the offence."""
    result = lint_source(QUOTED_REPAIR_SOURCE, relpath="telegram.py")
    assert result.hits == [], result.hits


def test_history_used_to_write_is_not_a_promise():
    result = lint_source(HISTORY_SOURCE, relpath="history.py")
    assert result.hits == [], result.hits


def test_a_comment_is_not_a_docstring_and_is_not_flagged():
    result = lint_source(COMMENT_SOURCE, relpath="comment.py")
    assert result.hits == [], result.hits
    assert result.functions_with_docstring == 0
    assert result.files_inspected == 0


def test_a_file_with_no_docstrings_is_not_counted_as_inspected_and_clean():
    result = lint_source(NO_DOCSTRING_SOURCE, relpath="bare.py")
    assert result.files_seen == 1
    assert result.files_inspected == 0
    assert result.functions_with_docstring == 0
    assert result.hits == [], result.hits


def test_module_docstring_denial_is_clean():
    source = '''\
"""Nothing here writes a CORS header. It used to write
Access-Control-Allow-Origin: * on every reply.
"""

def send_json_response(handler, data, status=200):
    """Send a JSON response: status, Content-Type, Content-Length, body."""
    handler.send_header("Content-Type", "application/json")
    handler.end_headers()
'''
    result = lint_source(source, relpath="handler_utils.py")
    assert result.hits == [], result.hits
    assert result.files_inspected == 1


# ---------------------------------------------------------------------------
# 3. Root by marker, search shape, denominator.
# ---------------------------------------------------------------------------

def test_repo_root_is_found_by_marker_not_by_counting_parents(tmp_path):
    """The old script used parents[1]. Copied into
    docs/superpowers/handbacks/<evidence>/ it inspected that folder.
    Walking up until the markers exist still finds the real root."""
    (tmp_path / "server.py").write_text("# marker\n", encoding="utf-8")
    server_dir = tmp_path / "server"
    server_dir.mkdir()
    (server_dir / "origin_guard.py").write_text("# marker\n", encoding="utf-8")
    nested = (tmp_path / "docs" / "superpowers" / "handbacks"
              / "2026-09-16-evidence")
    nested.mkdir(parents=True)
    copied = nested / "copied_corslint.py"
    copied.write_text("# a copy of this test\n", encoding="utf-8")

    found = find_repo_root(copied)
    assert found.resolve() == tmp_path.resolve(), found
    # parents[1] of the evidence folder is docs/superpowers/handbacks --
    # the exact wrong tree the old script scanned.
    wrong = copied.resolve().parents[1]
    assert found.resolve() != wrong.resolve()
    assert wrong.name == "handbacks"


def test_implausibly_small_denominator_fails():
    empty = ScanResult(
        files_seen=0, files_inspected=0, functions_with_docstring=0, hits=[],
    )
    with pytest.raises(AssertionError, match="denominator"):
        assert_plausible_denominator(empty)
    tiny = ScanResult(
        files_seen=43, files_inspected=43, functions_with_docstring=10,
        hits=[],
    )
    with pytest.raises(AssertionError, match="denominator"):
        assert_plausible_denominator(tiny)


def test_shipping_set_includes_origin_guard_and_server_py():
    """Search-shape pin: ``server/**/*.py`` is blind to files sitting
    directly in ``server/``, and the file it missed on the first census
    was ``server/origin_guard.py``. This pathspec must see it, and the
    repo-root ``server.py``."""
    root = find_repo_root()
    files = shipping_python_files(root)
    assert "server/origin_guard.py" in files, (
        "corslint search shape is blind to server/origin_guard.py -- "
        "inspected %d paths" % len(files)
    )
    assert "server.py" in files, files[:20]


def test_shipping_set_does_not_include_this_test_file():
    root = find_repo_root()
    files = shipping_python_files(root)
    assert "tests/test_corslint.py" not in files
    assert "tests/test_originblind_cors.py" not in files


# ---------------------------------------------------------------------------
# 4. The live gate.
# ---------------------------------------------------------------------------

def test_shipping_tree_has_no_cors_grant_without_a_write(capsys):
    root = find_repo_root()
    result = scan_shipping(root)
    denominator = (
        "corslint denominator: files_seen=%d files_inspected=%d "
        "functions_with_docstring=%d hits=%d"
        % (result.files_seen, result.files_inspected,
           result.functions_with_docstring, len(result.hits))
    )
    with capsys.disabled():
        print(denominator)
    assert_plausible_denominator(result)
    assert not result.hits, (
        "corslint: %d shipping docstring(s) grant a CORS header the function "
        "does not write, out of %d documented functions in %d inspected "
        "files:\n  %s"
        % (len(result.hits), result.functions_with_docstring,
           result.files_inspected,
           "\n  ".join("%s:%d %s(): %s" % (h.relpath, h.lineno, h.name,
                                            h.reason)
                       for h in result.hits))
    )


def test_real_denial_sites_are_not_flagged():
    """The single most important check in this slice. The old script
    flagged four of the original six. Names, not line numbers -- the disk wins."""
    root = find_repo_root()
    result = scan_shipping(root)
    hit_keys = set((h.relpath, h.name) for h in result.hits)
    flagged = [site for site in DENIAL_SITES if site in hit_keys]
    assert flagged == [], (
        "corslint flagged denial site(s) as the offence (the old script's "
        "defect): %s" % (flagged,)
    )
    # And they must have been INSPECTED, not skipped. A gate that never
    # looks at them also flags none of them.
    inspected_keys = _documented_names(root)
    missing = [site for site in DENIAL_SITES if site not in inspected_keys]
    assert missing == [], (
        "corslint did not inspect denial site(s) %s -- a skip is not a "
        "clean. Documented names sample: %s"
        % (missing, sorted(inspected_keys)[:20])
    )


def _documented_names(root):
    """(relpath, name) pairs the live scan would consider. Defined here so
    the RED commit can collect; GREEN's scan_shipping fills the same set
    by construction. Re-parses so a stub scan_shipping cannot fake it."""
    names = set()
    try:
        files = shipping_python_files(root)
    except AssertionError:
        return names
    for rel in files:
        text = (Path(root) / rel).read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        if ast.get_docstring(tree):
            names.add((rel, "<module>"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if ast.get_docstring(node):
                    names.add((rel, node.name))
    return names
