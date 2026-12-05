"""THE CENSUS TRIPWIRE -- every numeric timeout in the live tree is accounted for.

WHAT THIS ENFORCES. A timeout in this codebase is in exactly one of two states:
SURFACED (the user can adjust or remove it, through timeout_config's registry) or
EXCLUDED (a deliberate, reasoned decision to keep it internal). There is no third
state. A new timeout landing in the tree is in neither, so the suite goes red
until somebody classifies it.

WHY IT WALKS THE TREE INSTEAD OF LISTING SITES. This repo has four recorded cases
of a hand-written enumeration coming up short -- em dashes 7 of 8, the
``window.currentChat`` writers 2 of 4, the timeouts themselves 7 of 25, and the
terminal route, which the first sweep missed BECAUSE IT LOOKED ONLY IN
``tools/``. That last miss is how a 60-second ceiling reached the user in the
first place. A hand-listed sweep reproduces the exact failure it is supposed to
prevent: it can only ever contain what its author already thought of. So this
test parses every file under ``server/`` (minus the dormant Stable engine) and
derives the site list from the source itself.

WHY AST AND NOT REGEX. A regex over source text misses a constant whose value
moved to the next line -- which is precisely the class the Planner's own sweep
missed: four provider streams carrying ``httpx.Timeout(connect=..., read=900,
...)`` across five lines each, sixteen numeric timeouts that a single-line
pattern cannot see. ``ast`` reads structure, so line breaks are irrelevant, and a
file that fails to parse raises rather than silently contributing zero sites.

THE THREE SHAPES it recognises, each proven reachable by an anti-vacuity
assertion below:
  1. a module constant     -- ``_DEFAULT_TIMEOUT_SEC = 180``
  2. a call keyword        -- ``subprocess.run(..., timeout=180)``
  3. an httpx phase kwarg  -- ``httpx.Timeout(connect=15.0, read=900.0, ...)``

Run: py -m pytest tests/sprint_timeouts/test_timeout_census_tripwire.py -v
"""
import ast
import os

import pytest

from server.engine_rebuild.timeout_config import TIMEOUT_ENTRIES

# testtiers (ADR-130): run at every merge (merge_check.PRODUCT_GUARDS).
pytestmark = pytest.mark.gate


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SWEEP_ROOT = os.path.join(REPO_ROOT, "server")

# The dormant Stable engine (ADR-024): frozen, retires at Sprint 13, and receives
# no new updates. Excluding it is a scope decision, not an oversight -- adjusting
# a timeout in code that is being retired would surface a control that governs
# nothing a user runs.
EXCLUDED_DIRS = {
    os.path.join("server", "engine"),
    "__pycache__",
}

# The httpx transport phases. ``read`` is the one a user feels (how long a slow
# but living server may take to answer); the other three bound the socket dance
# around it and are internal by design -- see the exclusion reasons below.
_HTTPX_PHASES = {"connect", "read", "write", "pool"}


class _TimeoutSite:
    __slots__ = ("relpath", "name", "value", "lineno", "shape")

    def __init__(self, relpath, name, value, lineno, shape):
        self.relpath = relpath
        self.name = name
        self.value = float(value)
        self.lineno = lineno
        self.shape = shape

    @property
    def id(self):
        """The accounting identity: file + name + value.

        Value is part of the identity ON PURPOSE. Re-tuning a surfaced default is
        a deliberate act that must also move the registry, so it should reopen the
        classification rather than slide through under an old row. It also closes
        the hole a (file, name) key would leave: a second ``timeout=60`` landing
        in a file that already declares ``timeout=300`` would otherwise inherit
        its sibling's clearance."""
        return (self.relpath, self.name, self.value)

    def __repr__(self):
        return f"{self.relpath}:{self.lineno} {self.name}={self.value:g} [{self.shape}]"


def _is_number(node):
    return isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) \
        and not isinstance(node.value, bool)


def _mentions_timeout(name):
    return "timeout" in (name or "").lower()


def _is_httpx_timeout_call(node):
    """True for ``httpx.Timeout(...)`` and a bare ``Timeout(...)`` import alias."""
    fn = node.func
    if isinstance(fn, ast.Attribute):
        return fn.attr == "Timeout"
    return isinstance(fn, ast.Name) and fn.id == "Timeout"


def _scan_file(abspath, relpath):
    """Return every numeric timeout site in one file. Raises on a parse failure --
    a file that cannot be read must not quietly contribute zero sites."""
    with open(abspath, "r", encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), filename=abspath)

    sites = []
    for node in ast.walk(tree):
        # shape 1 -- a constant whose NAME says timeout
        if isinstance(node, ast.Assign) and _is_number(node.value):
            for tgt in node.targets:
                if isinstance(tgt, ast.Name) and _mentions_timeout(tgt.id):
                    sites.append(_TimeoutSite(relpath, tgt.id, node.value.value,
                                              node.lineno, "constant"))
        elif isinstance(node, ast.AnnAssign) and node.value is not None \
                and _is_number(node.value):
            tgt = node.target
            if isinstance(tgt, ast.Name) and _mentions_timeout(tgt.id):
                sites.append(_TimeoutSite(relpath, tgt.id, node.value.value,
                                          node.lineno, "constant"))
        # shapes 2 and 3 -- keywords
        elif isinstance(node, ast.Call):
            httpx_call = _is_httpx_timeout_call(node)
            for kw in node.keywords:
                if not _is_number(kw.value):
                    continue
                if httpx_call and kw.arg in _HTTPX_PHASES:
                    sites.append(_TimeoutSite(relpath, f"httpx.Timeout.{kw.arg}",
                                              kw.value.value, node.lineno, "httpx-phase"))
                elif _mentions_timeout(kw.arg):
                    sites.append(_TimeoutSite(relpath, kw.arg, kw.value.value,
                                              node.lineno, "keyword"))
    return sites


def _walk_tree():
    """Every timeout site under server/, minus the dormant Stable engine."""
    sites, files = [], []
    for dirpath, dirnames, filenames in os.walk(SWEEP_ROOT):
        rel_dir = os.path.relpath(dirpath, REPO_ROOT).replace("\\", "/")
        dirnames[:] = [
            d for d in dirnames
            if f"{rel_dir}/{d}" not in {e.replace("\\", "/") for e in EXCLUDED_DIRS}
            and d != "__pycache__"
        ]
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            abspath = os.path.join(dirpath, fn)
            relpath = os.path.relpath(abspath, REPO_ROOT).replace("\\", "/")
            files.append(relpath)
            sites.extend(_scan_file(abspath, relpath))
    return sites, files


# ===========================================================================
# THE ACCOUNTING TABLE
#
# One row per (file, name, value). SURFACED rows name the registry key the user
# adjusts; EXCLUDED rows carry the reason the value stays internal. A Tier-3
# exclusion is a DECISION -- the reason is the record of it, and it is written
# here rather than in a comment beside the constant so that the whole set can be
# read in one place and audited as a set.
# ===========================================================================

ACCOUNTED = {}   # site id -> the decision recorded for it

def _account(relpath, name, value, reason):
    ACCOUNTED[(relpath, name, float(value))] = reason


# --- SURFACED: the registry itself -----------------------------------------
# After this slice the consumers hold no literal of their own -- they call the
# resolver. Every shipped default lives here, once, which is what makes it a
# single source rather than a number copied beside each consumer and free to
# drift from the value the panel shows.
#
# Generated from the registry rather than typed out: a hand-written copy of the
# registry inside the test that guards the registry is the same
# enumeration-by-hand this whole file exists to replace. Same-valued entries
# collapse to one row (five entries ship 180s), so the assertion that every
# entry governs real code is made separately, and better, by
# test_every_registry_key_is_consumed_in_the_tree below -- a row here proves the
# NUMBER is accounted for, not that the DIAL is wired.
_TC = "server/engine_rebuild/timeout_config.py"
for _e in TIMEOUT_ENTRIES:
    _account(_TC, "default_timeout_seconds", _e.default_timeout_seconds,
             "SURFACED: a shipped default in timeout_config's registry -- the user "
             "adjusts or removes it from Settings.")


# --- EXCLUDED (Tier 3): internal liveness probes ---------------------------
# Raising a probe does not unblock work; it only makes a dead endpoint take
# longer to be reported as dead. Every one of these answers "is this thing
# reachable?", never "run my work".
_PROBE = ("EXCLUDED: internal liveness probe -- answers 'is this endpoint "
          "reachable', never 'run my work'. Raising it only makes a failure "
          "slower to report, so surfacing it would sell the user a dial that "
          "makes their experience worse.")
for _p, _n, _v in [
    ("server/engine_rebuild/capabilities/adapters/anthropic.py", "_TIMEOUT", 10.0),
    # sf-1b: the Azure deployments listing; a failure degrades to a typed name.
    ("server/engine_rebuild/capabilities/adapters/azure_openai.py", "_TIMEOUT", 15.0),
    # modelcache: one key's background model listing; a failure keeps the
    # saved list and is retried later, it never blocks the user's work.
    ("server/engine_rebuild/capabilities/model_list_refresh.py",
     "PER_KEY_TIMEOUT_SECONDS", 45.0),
    ("server/engine_rebuild/capabilities/adapters/bare.py", "_TIMEOUT", 10.0),
    ("server/engine_rebuild/capabilities/adapters/google.py", "_TIMEOUT", 30.0),
    ("server/engine_rebuild/capabilities/adapters/local.py", "_TIMEOUT", 5.0),
    ("server/engine_rebuild/capabilities/adapters/xai.py", "_TIMEOUT", 10.0),
    ("server/engine_rebuild/capabilities/detection.py", "_TIMEOUT", 30.0),
    ("server/engine_rebuild/capabilities/local_probe.py", "_DEFAULT_PROBE_TIMEOUT", 1.0),
    ("server/engine_rebuild/capabilities/local_probe.py", "_EXPLICIT_PROBE_TIMEOUT", 3.0),
    ("server/routes/agent_probe.py", "_PROBE_TIMEOUT_SECONDS", 30.0),
]:
    _account(_p, _n, _v, _PROBE)

# --- EXCLUDED (Tier 3): the transport phases around the user's read --------
# httpx reads a bare float as a BLANKET across connect / read / write / pool, so
# a single user-facing number would spend the whole budget on a DEAD HOST during
# connect, having sent nothing. Splitting the phases is what lets an unroutable
# host fail in ~10s while a slow-but-alive server still gets the user's full
# read budget. These three phases are the half that stays ours; the read phase of
# each of these clients is surfaced. The lesson is recorded in the comments at
# web_fetch.py and responses_delegate_search.py -- and repeating it here is
# deliberate, because the tempting "simplification" is to collapse them back.
_PHASE = ("EXCLUDED: a transport phase around the user's read budget. httpx "
          "reads a bare float as a blanket over all four phases, so folding "
          "these into the surfaced control would spend the whole budget on a "
          "dead host's connect and send nothing. The read phase IS surfaced.")
for _p, _n, _v in [
    ("server/engine_rebuild/tools/web_fetch.py", "_CONNECT_TIMEOUT", 10.0),
    ("server/engine_rebuild/tools/web_fetch.py", "_WRITE_TIMEOUT", 10.0),
    ("server/engine_rebuild/tools/web_fetch.py", "_POOL_TIMEOUT", 10.0),
    ("server/engine_rebuild/providers/gemini_grounding.py", "_CONNECT_TIMEOUT", 10.0),
    ("server/engine_rebuild/providers/gemini_grounding.py", "_WRITE_TIMEOUT", 10.0),
    ("server/engine_rebuild/providers/gemini_grounding.py", "_POOL_TIMEOUT", 10.0),
    # websearch S5 (2026-11-14): Anthropic search now reads web_search_read for
    # its READ leg, like Gemini grounding; its blanket 45 s float is gone.
    ("server/engine_rebuild/providers/anthropic_native_search.py", "_CONNECT_TIMEOUT", 10.0),
    ("server/engine_rebuild/providers/anthropic_native_search.py", "_WRITE_TIMEOUT", 10.0),
    ("server/engine_rebuild/providers/anthropic_native_search.py", "_POOL_TIMEOUT", 10.0),
    ("server/engine_rebuild/providers/responses_delegate_search.py", "_CONNECT_TIMEOUT", 10.0),
    ("server/engine_rebuild/providers/responses_delegate_search.py", "_WRITE_TIMEOUT", 10.0),
    ("server/engine_rebuild/providers/responses_delegate_search.py", "_POOL_TIMEOUT", 10.0),
]:
    _account(_p, _n, _v, _PHASE)

for _stream in ("deepseek_stream", "openai_stream", "responses_stream", "xai_stream"):
    _account(f"server/engine_rebuild/{_stream}.py", "httpx.Timeout.connect", 15.0, _PHASE)
    _account(f"server/engine_rebuild/{_stream}.py", "httpx.Timeout.write", 30.0, _PHASE)
    _account(f"server/engine_rebuild/{_stream}.py", "httpx.Timeout.pool", 30.0, _PHASE)

# --- EXCLUDED (Tier 3): named one-offs, each for its own reason -------------
_account("server/engine_rebuild/confinement/a3_client.py", "A3_REVIEW_TIMEOUT_S", 20.0,
         "SURFACED as 'a3_review'. The constant survives as the documented shipped "
         "default and is pinned by tests/test_a3_client.py; the consumer resolves "
         "at call time, not from the signature default.")


_account("server/engine_rebuild/worktree_manager.py", "_SUBPROCESS_TIMEOUT_SEC", 60.0,
         "EXCLUDED: bounds internal git plumbing (worktree add/remove/list), not "
         "user work. A git command that hangs past a minute here is broken, not slow.")

_account("server/engine_rebuild/env_snapshot.py", "timeout", 5.0,
         "EXCLUDED: a startup environment probe that reads local tool versions. It "
         "runs before any user work and must not delay session start.")

for _v in (5.0, 8.0):
    _account("server/routes/claude_code_mgmt.py", "timeout", _v,
             "EXCLUDED: local CLI presence and version checks for the Claude Code "
             "integration. Answers 'is it installed', never 'run my work'.")

_account("server/phonemode_tailscale.py", "CLI_TIMEOUT_SEC", 4.0,
         "EXCLUDED: bounds the 'tailscale' CLI calls phone mode's detection runs "
         "every time the panel opens -- the same class as the Claude Code presence "
         "checks above. It answers 'is Tailscale installed and ready on this PC', "
         "never 'run my work', so raising it could only make a missing or wedged "
         "CLI take longer to be reported as missing, with the panel held shut for "
         "the whole wait. A dial here would sell the user a control whose only "
         "effect is a slower panel.")

# --- EXCLUDED (Tier 3): the PC voice (localvoice), classified by gatered ------
# Whether the start / download / install limits should become settings for slow
# PCs is a product candidate (docs/PLANS/ide-product/README.md, "From gatered"),
# never decided inside a merge-gate fix: a surfaced row is a user-visible change.
_account("server/localvoice/engine.py", "START_TIMEOUT_S", 180.0,
         "EXCLUDED: the ceiling on the PC voice engine's model load (20.7 s measured "
         "on a busy PC, so ~9x headroom). It is a stuck-start detector, not a budget "
         "for the user's work: 'no limit' would hold the Speech guide open forever on "
         "a wedged worker. Slow-PC setting filed as a product candidate.")
_account("server/localvoice/engine.py", "SPEAK_TIMEOUT_S", 120.0,
         "EXCLUDED: a stuck-sentence detector. One reply part (at most 4000 characters, "
         "~1.3 s warm) that takes this long means the worker is stuck; it is stopped, "
         "the person gets a plain error and the next request starts a fresh one.")
_account("server/localvoice/engine.py", "timeout", 5.0,
         "EXCLUDED: shutdown bookkeeping in Engine.stop -- how long to wait for the "
         "worker to exit after its stdin closes, then after the kill. Never the "
         "person's work; raising it only makes stopping the voice slower.")
_account("server/localvoice/setup_jobs.py", "NET_TIMEOUT_S", 30.0,
         "EXCLUDED: urlopen's per-socket-operation stall limit for the pinned, "
         "hash-checked downloads -- it bounds one silent read, not the whole "
         "download, so a slow but moving download is never cut; only a dead "
         "connection fails, and Cancel is honoured between blocks.")
_account("server/engine_rebuild/tools/win_tree.py", "_WAIT_TIMEOUT", 258,
         "EXCLUDED: not a duration -- the Win32 WAIT_TIMEOUT status code (0x102) "
         "that WaitForSingleObject returns; Stop's tree-ending compares against "
         "it. Nothing waits 258 of anything.")


# ===========================================================================
# The tests
# ===========================================================================

@pytest.fixture(scope="module")
def swept():
    return _walk_tree()


# --- anti-vacuity: prove the sweep actually reads the tree ------------------

def test_sweep_reads_a_substantial_number_of_files(swept):
    """A scanner that returned nothing would pass every accounting assertion
    below while sweeping nothing at all."""
    _, files = swept
    assert len(files) > 100, f"only {len(files)} python files swept -- the walk is broken"


def test_sweep_finds_a_substantial_number_of_sites(swept):
    sites, _ = swept
    assert len(sites) > 25, f"only {len(sites)} timeout sites found -- the scanner is blind"


def test_sweep_reaches_every_subtree(swept):
    """The 7.1-floor above catches a scanner that read NOTHING. It cannot catch
    one that read only part of the tree -- and reading only part of the tree is
    the EXACT miss that let the terminal route's 60-second ceiling reach the
    user: the first census looked in tools/ and stopped. Anchoring on a known
    site in each distinct subtree converts 'the sweep read something' into 'the
    sweep reached all of it'."""
    _, files = swept
    for anchor in [
        "server/engine_rebuild/tools/repl_tool.py",              # tools/
        "server/routes/terminal.py",                             # routes/ -- the miss
        "server/engine_rebuild/capabilities/adapters/xai.py",    # nested capabilities/
        "server/engine_rebuild/providers/gemini_grounding.py",   # providers/
        "server/engine_rebuild/confinement/a3_client.py",        # confinement/
        "server/image_engine.py",                                # server/ root
    ]:
        assert anchor in files, f"the walk never reached {anchor}"


def test_sweep_recognises_all_three_shapes(swept):
    """Without this, mutation proof (b) could not distinguish 'the sweep saw the
    new timeout and rejected it' from 'the sweep never looked at that shape'.
    Each shape is a different way a timeout can arrive in a file."""
    sites, _ = swept
    shapes = {s.shape for s in sites}
    assert "constant" in shapes, "no module-constant timeouts recognised"
    assert "keyword" in shapes, "no call-keyword timeouts recognised"
    assert "httpx-phase" in shapes, "no httpx.Timeout phase kwargs recognised"


def test_sweep_sees_multiline_httpx_timeout_blocks(swept):
    """The class the Planner's own single-line sweep missed entirely: four
    provider streams each declaring their phases across five lines. Sixteen
    numeric timeouts, invisible to a line-oriented pattern.

    Anchored on connect=15, not on the read phase: this slice moved every read
    phase behind the resolver, so read is no longer a literal anywhere. The
    surviving phase literals are what prove the scanner still reads a multi-line
    call -- if this ever drops below four, the scanner has regressed to
    line-matching and that whole class is invisible again."""
    sites, _ = swept
    multiline = [s for s in sites
                 if s.name == "httpx.Timeout.connect" and s.value == 15.0]
    assert len(multiline) >= 4, (
        f"expected the four provider streams' multi-line phase blocks, found {multiline}"
    )


def test_no_read_phase_literal_survives_in_a_surfaced_client(swept):
    """The read phase is the user's, everywhere it exists. A literal read budget
    reappearing in any client means a ceiling went back to being ours without
    anyone deciding that -- the exact regression this slice undoes."""
    sites, _ = swept
    literal_reads = [s for s in sites if s.name in ("httpx.Timeout.read", "_READ_TIMEOUT")]
    assert not literal_reads, (
        "a read budget is hardcoded again instead of resolved:\n  "
        + "\n  ".join(repr(s) for s in literal_reads)
    )


# --- the tripwire itself ---------------------------------------------------

def test_every_timeout_in_the_tree_is_accounted_for(swept):
    """THE TRIPWIRE. A new numeric timeout anywhere under server/ fails here
    until it is either surfaced in the registry or excluded with a reason."""
    sites, _ = swept
    unaccounted = [s for s in sites if s.id not in ACCOUNTED]
    assert not unaccounted, (
        "unclassified timeout(s) found in the live tree. Each must be either "
        "SURFACED (add it to timeout_config.TIMEOUT_ENTRIES and wire its consumer "
        "to resolve_timeout) or EXCLUDED (add a row to ACCOUNTED stating why it "
        "stays internal):\n  "
        + "\n  ".join(repr(s) for s in sorted(unaccounted, key=lambda s: (s.relpath, s.lineno)))
    )


def test_the_accounting_table_carries_no_stale_rows(swept):
    """The reverse direction. A row whose site has been deleted or re-tuned is a
    claim about code that no longer exists, and a table full of those rots into
    the hand-written list this test replaced."""
    sites, _ = swept
    live = {s.id for s in sites}
    stale = [k for k in ACCOUNTED if k not in live]
    assert not stale, (
        "accounting row(s) matching nothing in the tree -- delete them or fix the "
        "path/name/value:\n  " + "\n  ".join(repr(k) for k in sorted(stale))
    )


def test_every_accounting_row_states_a_real_reason():
    """A one-word reason is an omission wearing a decision's clothes."""
    for site_id, reason in ACCOUNTED.items():
        assert len(reason.strip()) > 40, (
            f"{site_id} is accounted for without a real reason: {reason!r}"
        )
        assert reason.startswith(("SURFACED", "EXCLUDED")), (
            f"{site_id}'s reason does not declare which state it is in: {reason!r}"
        )


def _resolver_keys_used_in_tree():
    """Every literal key passed to resolve_timeout() anywhere under server/."""
    used = set()
    for dirpath, dirnames, filenames in os.walk(SWEEP_ROOT):
        rel_dir = os.path.relpath(dirpath, REPO_ROOT).replace("\\", "/")
        dirnames[:] = [d for d in dirnames
                       if f"{rel_dir}/{d}" != "server/engine" and d != "__pycache__"]
        for fn in filenames:
            if not fn.endswith(".py"):
                continue
            with open(os.path.join(dirpath, fn), "r", encoding="utf-8") as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                f = node.func
                name = f.id if isinstance(f, ast.Name) else getattr(f, "attr", None)
                if name != "resolve_timeout" or not node.args:
                    continue
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str):
                    used.add(first.value)
    return used


def test_every_registry_key_is_consumed_in_the_tree():
    """A registry entry nothing calls is a dial wired to no code -- a control the
    panel offers, the user sets, and which changes nothing at all. Asserted by
    finding the actual resolve_timeout(<key>) call rather than by trusting the
    accounting table, which only proves the NUMBER was classified."""
    used = _resolver_keys_used_in_tree()
    missing = [e.key for e in TIMEOUT_ENTRIES if e.key not in used]
    assert not missing, (
        f"registry entries with no resolve_timeout() call behind them: {missing}"
    )


def test_no_consumer_resolves_a_key_the_registry_does_not_define():
    """The opposite drift: a consumer asking for a key that was renamed or
    removed silently resolves to no limit, which is the loudest possible default
    arriving in the quietest possible way."""
    keys = {e.key for e in TIMEOUT_ENTRIES}
    unknown = sorted(_resolver_keys_used_in_tree() - keys)
    assert not unknown, f"consumers resolve unknown timeout key(s): {unknown}"
