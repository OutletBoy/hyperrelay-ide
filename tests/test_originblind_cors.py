"""originblind -- the IDE stops telling every website on the internet that it
may read the answers, and stops acting on a foreign page's requests.

Contract under test (plan
docs/PLANS/done/away-from-home/2026-09-15-originblind-any-web-page-you-open-can-read-your-local-ide.md,
the Fable ruling at its line 103):

* **Half 1 -- drop the wildcard.** ``Access-Control-Allow-Origin: *`` is a
  deliberate grant to every origin there is. The IDE's own frontend is served
  from the SAME origin and needs no CORS header at all, so the grant buys
  nothing and hands a foreign tab the reply. No shipping-code file writes it.
* **Half 2 -- refuse a foreign page's requests.** Dropping the header stops a
  page READING the reply; it does not stop the request EXECUTING. A
  cross-origin ``POST`` that qualifies as a CORS *simple request* is sent with
  no preflight and the server acts on it regardless. So a request whose
  ``Origin`` is PRESENT AND IS NOT THIS SERVER is refused outright.

>>> A request with NO ``Origin`` at all PASSES, and that is deliberate. <<<
That is ``curl``, the launchers, the loop's own probes and every other
non-browser client on this machine. Half 2 does not claim to stop a program
that is already running here; it stops a TAB.

Both polarities are live here (ADR-126): restoring the header reddens the
enforcer, and removing the Origin check reddens the refusal tests.

Every network assertion below is measured against a REAL socket answered by
the REAL ``server.py``, started on an ephemeral port in a temporary directory.
"""

import email.message
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# The header-reading tools already exist; this suite does not grow its own.
from test_phoneaccess_bind import (          # noqa: E402
    header_values,
    raw_get,
    raw_request,
    served_headers,
    status_of,
)

ALLOW_ORIGIN = "Access-Control-Allow-Origin"

#: A page that is not this IDE. Any absolute origin that is not the server's
#: own works; this one is unmistakable in a failure message.
FOREIGN_ORIGIN = "http://evil.example.com"


# ------------------------------------------------------------------ half 1
#
# THE ENFORCER (ADR-072). This is a DERIVATION over the whole shipping tree,
# not a list of the sites that happened to exist when it was written -- so it
# keeps working when files are added, split or renamed, and it reddens the
# moment anybody writes the wildcard back anywhere.

#: Everything that ships and can answer a request. Docs are prose, tests and
#: verification scripts are allowed to NAME the header in order to assert
#: about it, and tools/ is the loop's own machinery, not the IDE.
NON_SHIPPING = ("docs/", "tests/", "verification/", "tools/", "BUNDLED-SKILLS/")


def _shipping_python_files():
    """Every tracked ``.py`` file that ships as part of the IDE.

    Tracked, so a stray scratch file in the working tree cannot redden this,
    and an untracked NEW one cannot hide from it either -- an untracked file
    ships nothing.
    """
    out = subprocess.run(
        ["git", "-C", str(REPO_ROOT), "ls-files", "*.py"],
        capture_output=True, text=True, check=True,
    ).stdout.splitlines()
    assert out, "git ls-files returned nothing -- this test measured no files at all"
    return [p for p in out if not p.startswith(NON_SHIPPING)]


def test_no_shipping_code_hands_the_reply_to_every_origin():
    """>>> POLARITY A: put ``Access-Control-Allow-Origin: *`` back anywhere in
    shipping code and this test goes red. <<<

    The denominator is named rather than assumed: the failure message says how
    many files were inspected, so an absence claim here is re-runnable.
    """
    files = _shipping_python_files()
    offenders = []
    for rel in files:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            if "send_header" in line and ALLOW_ORIGIN in line:
                offenders.append("%s:%d: %s" % (rel, number, line.strip()))
    assert not offenders, (
        "shipping code writes %s on %d line(s), inspected %d tracked .py files:\n  %s"
        % (ALLOW_ORIGIN, len(offenders), len(files), "\n  ".join(offenders))
    )


def test_no_shipping_code_answers_a_preflight_for_everyone():
    """The preflight was the half the first census MISSED -- ``do_OPTIONS`` sat
    in ``server.py`` at the repo ROOT while the search was scoped to the
    ``server/`` DIRECTORY, and it answered 200 for every path.

    ``Allow-Methods``/``Allow-Headers`` only ever mean something next to an
    ``Allow-Origin``; with no origin granted they are a promise to nobody.
    """
    files = _shipping_python_files()
    offenders = []
    for rel in files:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            if "send_header" in line and re.search(
                r"Access-Control-(Allow-Methods|Allow-Headers|Max-Age|Allow-Credentials)", line
            ):
                offenders.append("%s:%d: %s" % (rel, number, line.strip()))
    assert not offenders, (
        "shipping code still answers a CORS preflight, inspected %d tracked .py files:\n  %s"
        % (len(files), "\n  ".join(offenders))
    )


#: A sentence inside a docstring that puts CORS next to a header.
CORS_SENTENCE = re.compile(r"[^.\n]*\bCORS\b[^.\n]*head[^.\n]*", re.IGNORECASE)

#: What turns one of those into a DENIAL. ``send_json_response`` says "NO CORS
#: HEADER", ``refuse_another_page`` says "write NO CORS header of any kind";
#: both are accurate and neither may be flagged.
DENIES_IT = re.compile(r"\b(no|not|never|without|nothing|none)\b", re.IGNORECASE)


def test_no_shipping_docstring_still_advertises_a_cors_header():
    """>>> POLARITY B OF THE SAME GRANT: the code stopped writing the header
    in 2026-09-16's census, and two docstrings went on advertising it. <<<

    A maintainer reads the docstring, not the census. ``telegram.py`` said
    "Send JSON response with CORS headers" for a function that writes
    ``Content-Type`` and nothing else, so the file claimed a grant the IDE had
    already withdrawn -- and somebody trusting it would have removed the
    "duplicate" origin check instead of the stale sentence.

    >>> THIS IS A DERIVATION, NOT THE LIST OF SITES THAT EXISTED TODAY. <<<
    That is the whole finding it comes from: the F5 fix landed at ONE of three
    sites because the enumeration stopped at the site the finding pointed at
    (CQ2 finding 3, ADR-072). Anything written tomorrow is inspected too.

    >>> THE DOCSTRING, NOT THE SENTENCE, IS THE UNIT OF DENIAL. <<< The two
    corrected sites QUOTE the old claim in order to explain the correction --
    "the docstring said 'with CORS headers' until 2026-09-16" -- and a
    sentence-by-sentence rule reads that quotation as the claim itself and
    flags the very fix it exists to protect. A docstring that states NO CORS
    HEADER cannot leave a reader believing one is written, whatever else it
    quotes.

    ``tests/test_corslint.py`` is the gate: it fails the run when a shipping
    docstring grants a CORS header the function does not write, and it
    reads a docstring-level denial as clean. This test asserts the one rule
    over CORS-sentence shape; the gate compares grant against write.
    """
    import ast

    files = _shipping_python_files()
    offenders, inspected = [], 0
    for rel in files:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            doc = ast.get_docstring(node)
            if not doc:
                continue
            inspected += 1
            sentences = CORS_SENTENCE.findall(doc)
            if not sentences or any(DENIES_IT.search(s) for s in sentences):
                continue
            offenders.append("%s:%d %s(): %s"
                             % (rel, node.lineno, node.name, sentences[0].strip()))
    assert inspected, "no docstrings were inspected at all"
    assert not offenders, (
        "%d docstring sentence(s) still advertise a CORS header, out of %d "
        "documented functions in %d tracked shipping .py files:\n  %s"
        % (len(offenders), inspected, len(files), "\n  ".join(offenders))
    )


#: ``do_GET``/``do_POST``/... -- the name ``http.server`` builds from the
#: method token, which is upper-case. Deliberately NOT ``do_`` alone: this repo
#: has ordinary functions called ``do_reindex`` and ``do_music_generation``
#: that are nothing to do with HTTP.
VERB_METHOD = re.compile(r"^do_[A-Z]+$")


def _verb_handlers(rel, text):
    """Every ``do_VERB`` definition in one file, with the class that owns it.

    Recursive rather than top-level-only, so a handler nested inside another
    class or defined inside a factory is still seen.
    """
    import ast

    try:
        tree = ast.parse(text)
    except SyntaxError as exc:                      # pragma: no cover - a broken tree
        raise AssertionError("could not parse %s: %s" % (rel, exc))

    found = []

    def walk(node, owner):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.ClassDef):
                walk(child, child.name)
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if VERB_METHOD.match(child.name):
                    found.append(
                        (owner, child.name, ast.get_source_segment(text, child) or "")
                    )
                walk(child, owner)
            else:
                walk(child, owner)

    walk(tree, "<module>")
    return found


def test_every_verb_ANY_handler_class_answers_is_guarded():
    """>>> THE SET OF GUARDED VERBS IS DERIVED, NOT LISTED (ADR-072). <<<

    Four ``do_*`` methods carry the check today. The failure this guards
    against is the FIFTH: someone adds ``do_PUT`` or ``do_PATCH`` next year,
    every test here still passes, and the new verb answers every website in
    the browser.

    >>> AND THE VERB NEED NOT BE ADDED TO ``server.py``. <<< The class that
    answers requests is ``RelayHandler(PhoneAccessMixin, SimpleHTTPRequestHandler)``
    (``server.py:134``), so a ``do_PUT`` written into ``PhoneAccessMixin`` in
    ``server/phoneaccess.py`` would be answered by the real server and would
    be INVISIBLE to an enforcer that reads ``server.py`` alone. That was this
    test's own blind spot until 2026-09-16 (CQ finding F4), so it now reads
    every shipping file that defines a verb at all.

    ``do_HEAD`` is inherited from ``SimpleHTTPRequestHandler`` and is defined
    in no file here, so it is out of scope: it serves static bytes, writes no
    CORS header, and returns no body.
    """
    files = _shipping_python_files()

    # An enforcer that silently measured nothing would pass forever. These two
    # files are where a verb can actually be added today; if the sweep stops
    # covering them, this test says so instead of going quietly green.
    for required in ("server.py", "server/phoneaccess.py"):
        assert required in files, (
            "%s is not in the swept file set (%d files) -- the sweep lost the "
            "place a new verb would be written" % (required, len(files))
        )

    #: A verb may opt out only by name, here, with the reason written down.
    EXEMPT = {
        # (none today -- every verb any shipping class defines is guarded)
    }

    seen, unguarded = [], []
    for rel in files:
        text = (REPO_ROOT / rel).read_text(encoding="utf-8", errors="replace")
        if "def do_" not in text:                   # cheap skip; AST is the decider
            continue
        for owner, name, body in _verb_handlers(rel, text):
            where = "%s::%s.%s" % (rel, owner, name)
            seen.append(where)
            if where in EXEMPT:
                continue
            if "origin_guard.guard(self)" not in body:
                unguarded.append(where)

    assert seen, (
        "found no do_VERB handlers anywhere in %d shipping files -- this test "
        "measured nothing" % len(files)
    )
    assert not unguarded, (
        "%d verb handler(s) answer with no origin check and no exemption: %s "
        "(inspected %d shipping .py files; verbs found: %s)"
        % (len(unguarded), ", ".join(unguarded), len(files), ", ".join(seen))
    )


# ------------------------------------------------- F3: what a GET can reach
#
# A GET is not safe by virtue of being a GET, so the writes a GET can reach
# are enumerated -- and the enumeration is DERIVED here rather than copied out
# of a handback, because a hand-counted census is a timestamp.

#: Write-ish primitives. ``replace`` is handled separately below: ``str.replace``
#: is everywhere and is not a write.
WRITE_CALLS = {
    "makedirs", "mkdir", "remove", "unlink", "rmdir", "rename", "rmtree",
    "copy", "copy2", "copyfile", "move", "write_text", "write_bytes",
    "run", "Popen", "call", "check_call", "check_output", "system", "spawn",
}

#: >>> THE ANSWER TO F3, AND IT IS THREE, NOT TWO. <<<
#: Every write a GET request can reach, with the reason each is allowed to
#: stand. R1 reported two because its scan read each GET function's OWN body;
#: the third lives in a helper whose name begins ``_post_`` and is called by a
#: GET route, so no scan of ``handle_get``/``_get_*`` bodies could see it.
GET_REACHABLE_WRITES = {
    ("server/routes/chat.py", "_get_chats", "makedirs"):
        "os.makedirs(..., exist_ok=True) -- idempotent, creates the chats dir",
    ("server/routes/claude_code_mgmt.py", "_get_version", "run"):
        "subprocess.run([claude, '--version']) -- THE reason GET is guarded",
    ("server/routes/sre_prompts.py", "_post_sre_prompts_list", "mkdir"):
        "GET /api/sre-prompts/list -> _post_sre_prompts_list -> "
        "prompts_dir.mkdir(parents=True, exist_ok=True) -- idempotent, and the "
        "one a body-only scan cannot see",
}


def _write_calls_in(node):
    """Write-ish primitives directly inside one function body."""
    import ast

    hits = []
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Call):
            continue
        func = sub.func
        name = func.attr if isinstance(func, ast.Attribute) else (
            func.id if isinstance(func, ast.Name) else "")
        if name in WRITE_CALLS:
            hits.append(name)
        elif name == "replace":
            # ``os.replace(src, dst)`` and ``Path.replace(target)`` move a file.
            # ``"a\\b".replace("\\", "/")`` does not, and the routes package is
            # full of it. The receiver and the arity tell them apart.
            receiver = getattr(getattr(func, "value", None), "id", "")
            if receiver in ("os", "shutil") or len(sub.args) == 1:
                hits.append(name)
        elif name == "open":
            modes = list(sub.args[1:2]) + [k.value for k in sub.keywords if k.arg == "mode"]
            for arg in modes:
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str) \
                        and any(c in arg.value for c in "wax+"):
                    hits.append("open(%r)" % arg.value)
    return hits


@pytest.mark.gate
def test_every_write_a_GET_can_reach_is_known_and_named():
    """>>> A GET IS NOT SAFE BY VIRTUE OF BEING A GET. <<<

    ``GET /api/claude-code/status`` runs ``claude --version`` as a subprocess
    on this machine. That single fact is why the API is guarded on GET as well
    as on the writing verbs, and this test keeps the list of what a GET can
    reach honest: a new write behind a GET route reddens it, with the site
    named, so somebody decides about it instead of nobody noticing.

    It follows ONE level of local helper as well as each GET function's own
    body -- the level R1's census missed.
    """
    import ast

    routes = REPO_ROOT / "server" / "routes"
    modules, get_funcs, all_funcs = {}, [], {}
    for path in sorted(routes.glob("*.py")):
        rel = "server/routes/%s" % path.name
        text = path.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(text)
        except SyntaxError as exc:                  # pragma: no cover
            raise AssertionError("could not parse %s: %s" % (rel, exc))
        modules[rel] = tree
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                all_funcs[(rel, node.name)] = node
                if node.name == "handle_get" or node.name.startswith("_get_"):
                    get_funcs.append((rel, node))

    assert len(modules) > 40 and len(get_funcs) > 100, (
        "the census collapsed: %d route modules, %d GET-side functions"
        % (len(modules), len(get_funcs))
    )

    reached = {}
    for rel, node in get_funcs:
        for name in _write_calls_in(node):
            reached[(rel, node.name, name)] = True
        called = {
            (s.func.attr if isinstance(s.func, ast.Attribute)
             else s.func.id if isinstance(s.func, ast.Name) else "")
            for s in ast.walk(node) if isinstance(s, ast.Call)
        }
        for helper_name in called:
            helper = all_funcs.get((rel, helper_name))
            if helper is None or helper is node:
                continue
            for name in _write_calls_in(helper):
                reached[(rel, helper.name, name)] = True

    known = set(GET_REACHABLE_WRITES)
    new = sorted(set(reached) - known)
    gone = sorted(known - set(reached))
    assert not new and not gone, (
        "the writes a GET can reach have changed (inspected %d GET-side "
        "functions across %d route modules).\n"
        "  NEW, nobody has decided about these: %s\n"
        "  GONE, delete them from GET_REACHABLE_WRITES: %s"
        % (len(get_funcs), len(modules), new or "(none)", gone or "(none)")
    )
    assert len(reached) == 3, "expected exactly 3, measured %d: %s" % (
        len(reached), sorted(reached))


# ------------------------------------------------------------------ half 2
#
# THE GUARD'S OWN RULES, measured directly. These need no socket: the guard
# reads two headers and asks the kernel for the port it is answering on.


class _Peer:
    """The connection the guard asks where this request actually ARRIVED.

    Not a mock of the thing under test -- it stands in for the KERNEL, which
    is the one thing a unit test cannot have. The values used below are the
    values a real socket returns: ``127.0.0.1`` for a loopback bind, this
    machine's LAN address when a phone reaches the exposed bind, a link-local
    IPv6 address with its zone index attached.

    >>> IT NEVER RETURNS A NAME. That is the whole rule in one sentence. <<<
    """

    def __init__(self, port, arrived_on="127.0.0.1"):
        self._port = port
        self._arrived_on = arrived_on

    def getsockname(self):
        return (self._arrived_on, self._port)


class _Request:
    """A request shaped the way ``http.server`` shapes one.

    ``arrived_on`` is the kernel's answer; the headers are the caller's
    claims. Keeping them apart in the fixture is deliberate -- every test
    below can make them DISAGREE, which is exactly what a DNS rebind does.
    """

    def __init__(self, port=8080, arrived_on="127.0.0.1", **headers):
        self.connection = _Peer(port, arrived_on)
        self.headers = email.message.Message()
        for name, value in headers.items():
            if value is not None:
                self.headers[name.replace("_", "-")] = value


#: The shape ``server/phonemode_tailscale.detect_tailscale`` returns when this
#: machine has no tailnet identity. Copied from its ``TAILSCALE_ABSENT`` rather
#: than invented, so the fixture has PRODUCTION'S shape and not a convenient
#: one.
NO_TAILNET = {"installed": False, "ready": False, "name": None,
              "address": None, "source": None, "name_source": None}

#: What this machine actually reported on 2026-09-16, measured by
#: ``verification/originblind_r2_anywhere_url_probe.py``. The name is what
#: phone mode PRINTS in the "from anywhere" bookmark.
A_TAILNET = {"installed": True, "ready": True,
             "name": "rain-extractor.tailnet-redacted.ts.net",
             "address": "100.110.68.19", "source": "cli", "name_source": "cli"}


@pytest.fixture(autouse=True)
def no_tailnet_by_default(monkeypatch):
    """>>> EVERY UNIT TEST HERE DECIDES ITS OWN MACHINE. <<<

    Without this the guard would shell out to ``tailscale`` from inside the
    test process, so the result would depend on whether the machine running
    the suite happens to be signed in -- and a security test whose answer
    depends on the host it runs on is not a test. Each test that wants a
    tailnet says so.
    """
    from server import origin_guard
    monkeypatch.setattr(origin_guard, "_detect_tailscale", lambda: dict(NO_TAILNET))
    origin_guard.reset_name_cache()
    yield
    origin_guard.reset_name_cache()


def _with_tailnet(monkeypatch, info=None, counter=None):
    from server import origin_guard

    def detect():
        if counter is not None:
            counter.append(1)
        return dict(info if info is not None else A_TAILNET)

    monkeypatch.setattr(origin_guard, "_detect_tailscale", detect)
    origin_guard.reset_name_cache()


def _from_another_page(**kwargs):
    from server.origin_guard import request_is_from_another_page
    return request_is_from_another_page(_Request(**kwargs))


def test_a_request_with_no_origin_is_not_a_page_and_passes():
    """>>> curl, the launchers and the loop's own probes live here. <<<

    A browser puts ``Origin`` on every cross-origin state-changing request it
    makes. A client that sends none is not a tab, and breaking it would break
    the loop that runs this repo.
    """
    assert _from_another_page() is False


def test_the_ide_own_page_passes_in_every_spelling_of_this_machine():
    """``localhost`` and ``127.0.0.1`` are the same door and the person uses
    both. A check that knows only one of them locks the human out of their own
    IDE, which is a worse defect than the one being fixed.
    """
    for origin in ("http://localhost:8080", "http://127.0.0.1:8080", "http://[::1]:8080"):
        assert _from_another_page(port=8080, Origin=origin) is False, origin


def test_the_phone_on_the_house_wifi_is_this_server_too():
    """>>> THE POLARITY THAT OUTRANKS THE FIX. <<<

    The exposed bind answers on a LAN address, the phone loads its page FROM
    that address, and every request it then makes carries that address as its
    ``Origin``. A guard that recognised only loopback would refuse the human
    their own phone.

    The phone is admitted because the KERNEL says this connection arrived on
    ``192.168.1.50`` -- not because any header said so. No ``Host`` header is
    sent here at all, which is the point: the rule does not read one.
    """
    assert _from_another_page(
        port=8080, arrived_on="192.168.1.50", Origin="http://192.168.1.50:8080"
    ) is False


def test_a_rebound_name_pointed_at_this_machine_is_not_this_server():
    """>>> DNS REBINDING. THIS IS THE SHAPE THAT SANK R1. <<<

    The attacker serves their page on the IDE's port number and repoints the
    name at ``127.0.0.1``. The browser then sends ``Host`` AND ``Origin`` both
    carrying that name, HONESTLY -- it really is where the page came from and
    really is where the browser aimed. Nothing is forged, so "page JavaScript
    cannot forge these headers" is true and buys nothing: the two headers
    agree by construction, and a rule that compares them to each other passes.

    The kernel is not fooled. It answered this connection on ``127.0.0.1``,
    and ``evil.example.com`` is not that address.
    """
    assert _from_another_page(
        port=8080,
        arrived_on="127.0.0.1",
        Origin="http://evil.example.com:8080",
        Host="evil.example.com:8080",
    ) is True


def test_a_rebound_name_is_refused_on_the_exposed_bind_too():
    """The same shape while the IDE is exposed for the phone. The kernel says
    the connection arrived on the LAN address; the name is still not it.
    """
    assert _from_another_page(
        port=8080,
        arrived_on="192.168.1.50",
        Origin="http://evil.example.com:8080",
        Host="evil.example.com:8080",
    ) is True


def test_reaching_the_ide_by_a_NAME_is_refused_ON_PURPOSE():
    """>>> THIS REFUSAL IS A DECISION, NOT A BUG. Read this before fixing it. <<<

    An mDNS name (``hyperrelay.local``), a hosts-file entry, a router-assigned
    name -- each resolves to this machine and each is refused, because the
    kernel reports an ADDRESS and a name is not one. There is no way to admit
    a name that does not also admit a REBOUND name: to this server the two
    requests are byte-identical.

    The trade was priced and taken on 2026-09-16: a hole that writes IDE
    state, flips PHONE MODE on and runs a subprocess outranks a convenience.
    **The phone is untouched** -- the URL it is handed is an IPv4 literal
    built from this same ``getsockname()`` (``server/phoneaccess.py``
    ``lan_ip()``), so the phone's ``Origin`` is an address and matches.

    If name access is ever wanted it is an ADDITIVE allow-list entry naming
    that one name -- never a return to comparing ``Origin`` against ``Host``.
    """
    for name in ("hyperrelay.local", "my-pc", "ide.home.arpa"):
        assert _from_another_page(
            port=8080,
            arrived_on="192.168.1.50",
            Origin="http://%s:8080" % name,
            Host="%s:8080" % name,
        ) is True, name


def test_the_from_anywhere_bookmark_the_ide_PRINTS_still_works(monkeypatch):
    """>>> THE TOO-TIGHT FAILURE THE KERNEL RULE WOULD OTHERWISE INTRODUCE. <<<

    Phone mode's "from anywhere" URL is built NAME-FIRST from this machine's
    own Tailscale identity (``server/phonemode.py`` ``urls()`` reads
    ``tailscale.get("name") or tailscale.get("address")``). Measured live on
    2026-09-16 that URL is
    ``http://rain-extractor.tailnet-redacted.ts.net:<port>/?k=...`` -- a NAME. A rule
    that refused every name would 403 every call the page behind the IDE's own
    printed bookmark makes, which is a shipped affordance broken, not a trade
    anybody priced.

    So exactly that name is admitted, and only on the address that vouched for
    it. The three negatives beside this test are what keep it narrow.
    """
    _with_tailnet(monkeypatch)
    assert _from_another_page(
        port=8080,
        arrived_on="100.110.68.19",
        Origin="http://rain-extractor.tailnet-redacted.ts.net:8080",
        Host="rain-extractor.tailnet-redacted.ts.net:8080",
    ) is False


def test_that_same_name_is_refused_when_the_request_arrived_somewhere_else(monkeypatch):
    """>>> THE CLAUSE THAT KEEPS THE ALLOW-LIST FROM BEING A HOLE. <<<

    The name counts only on the interface whose owner vouched for it. Arriving
    on loopback -- which is where the DNS-rebinding shape arrives -- the very
    same name is refused, so the entry can never be reached by a rebind.
    """
    _with_tailnet(monkeypatch)
    for arrived in ("127.0.0.1", "192.168.1.50"):
        assert _from_another_page(
            port=8080,
            arrived_on=arrived,
            Origin="http://rain-extractor.tailnet-redacted.ts.net:8080",
            Host="rain-extractor.tailnet-redacted.ts.net:8080",
        ) is True, arrived


def test_a_DIFFERENT_name_on_the_tailnet_address_is_still_refused(monkeypatch):
    """The entry is one exact name, not a pattern and not a suffix match. A
    neighbouring tailnet name, and an attacker's name, are both refused.
    """
    _with_tailnet(monkeypatch)
    for name in ("someone-else.tailnet-redacted.ts.net", "evil.example.com",
                 "rain-extractor.tailnet-redacted.ts.net.evil.example.com"):
        assert _from_another_page(
            port=8080,
            arrived_on="100.110.68.19",
            Origin="http://%s:8080" % name,
            Host="%s:8080" % name,
        ) is True, name


def test_a_machine_with_no_tailnet_admits_no_name_at_all(monkeypatch):
    """The default. Nothing is granted unless this machine itself reports an
    identity, so a PC without Tailscale has exactly the rule without it.
    """
    assert _from_another_page(
        port=8080,
        arrived_on="10.0.0.37",
        Origin="http://rain-extractor.tailnet-redacted.ts.net:8080",
    ) is True


def test_a_detection_that_blows_up_admits_nobody(monkeypatch):
    """Fails CLOSED. A subprocess that hangs, a binary that vanishes, a shape
    that will not parse -- none of them may turn into an admission.
    """
    from server import origin_guard

    def explode():
        raise RuntimeError("tailscale went away mid-answer")

    monkeypatch.setattr(origin_guard, "_detect_tailscale", explode)
    origin_guard.reset_name_cache()
    assert _from_another_page(
        port=8080,
        arrived_on="100.110.68.19",
        Origin="http://rain-extractor.tailnet-redacted.ts.net:8080",
    ) is True


# ------------------------- R3: the name has to be provably THIS machine's
#
# Everything above hands ``origin_guard`` a detection answer already made. The
# tests here start one step earlier, at the DOCUMENT the Tailscale command
# prints, because that is where the name the allow-list holds is actually
# decided -- and a document from a real machine carries a name for this PC
# *and one for every peer it can see*.

#: This PC, and a machine that is merely on the same tailnet. Redacted
#: placeholders: the real tailnet suffix is not written to disk anywhere in
#: this repo (the scrub at a6a08e00). The first two are read off ``A_TAILNET``
#: rather than retyped, so the document these tests build and the identity the
#: rest of the file asserts about cannot drift apart.
OWN_TAILNET_NAME = A_TAILNET["name"]
OWN_TAILNET_ADDRESS = A_TAILNET["address"]
PEER_TAILNET_NAME = "someone-elses-laptop.tailnet-redacted.ts.net"
PEER_TAILNET_ADDRESS = "100.64.9.9"


def _status_json(peer_first):
    """A ``tailscale status --json`` document, with the blocks in a stated order.

    >>> THE ORDER IS THE WHOLE POINT. <<< The real document is a JSON object,
    and the order its keys are serialised in belongs to Tailscale, not to us.
    Nothing in this repo can pin it, so both orders are built here and the
    guard is required to answer identically to the two.

    Names carry the trailing dot a fully-qualified name really has, so the
    stripping stays measured too.
    """
    own = ("Self", {"DNSName": OWN_TAILNET_NAME + ".",
                    "TailscaleIPs": [OWN_TAILNET_ADDRESS]})
    peer = ("Peer", {"nodekey:6162636465": {
        "DNSName": PEER_TAILNET_NAME + ".",
        "TailscaleIPs": [PEER_TAILNET_ADDRESS]}})
    blocks = [peer, own] if peer_first else [own, peer]
    return json.dumps(dict([("BackendState", "Running")] + blocks))


def _a_cli():
    """A resolver that found the command line. The path is never run: every
    test here substitutes the runner as well."""
    return r"C:\Program Files\Tailscale\tailscale.exe"


def _tailscale_reporting(status_text, address=OWN_TAILNET_ADDRESS):
    """What PRODUCTION's detection makes of that document.

    The real ``detect_tailscale`` and the real ``_self_name`` run here. Only
    the two places the module touches the world -- the command runner and the
    binary resolver -- are substituted, so what is measured is the parse.
    """
    from server.phonemode_tailscale import detect_tailscale

    answers = {
        "tailscale ip -4": address + "\n",
        "tailscale status --json": status_text,
    }
    return detect_tailscale(
        run=lambda args: answers.get(" ".join(args)),
        cli=_a_cli,
        addresses=list,
    )


@pytest.mark.parametrize("peer_first", [False, True])
def test_the_name_this_machine_admits_is_its_OWN_and_never_a_peers(monkeypatch, peer_first):
    """>>> THE ALLOW-LIST ENTRY MUST BE THIS PC'S NAME, WHATEVER ORDER
    TAILSCALE PRINTS ITS DOCUMENT IN. <<<

    ``peer_first=True`` is the failing shape: a document whose FIRST
    ``DNSName`` belongs to somebody else's laptop. Taking the first match put
    a NEIGHBOUR's name in the allow-list and left the owner's own bookmark
    403ing -- both halves are asserted below, because a fix that merely
    stopped admitting the peer would still have broken the owner.

    ``peer_first=False`` is not a spare fixture, it is the other polarity: it
    proves this test measures the ORDER of the document and not simply that
    the guard refuses everything. A ONE-key document would prove neither, and
    that is why there is not one here.
    """
    text = _status_json(peer_first=peer_first)
    assert (text.index('"Peer"') < text.index('"Self"')) is peer_first, (
        "the fixture does not have the shape this test is named for"
    )

    info = _tailscale_reporting(text)
    assert info["name"] == OWN_TAILNET_NAME, (
        "detection named %r as this machine; the document says this machine is "
        "%r and that %r is a peer" % (info["name"], OWN_TAILNET_NAME, PEER_TAILNET_NAME)
    )
    assert info["name_source"] == "cli"

    _with_tailnet(monkeypatch, info=info)
    assert _from_another_page(
        port=8080, arrived_on=OWN_TAILNET_ADDRESS,
        Origin="http://%s:8080" % OWN_TAILNET_NAME,
    ) is False, "the owner's own from-anywhere bookmark was refused"
    assert _from_another_page(
        port=8080, arrived_on=OWN_TAILNET_ADDRESS,
        Origin="http://%s:8080" % PEER_TAILNET_NAME,
    ) is True, "another machine on the tailnet was admitted to this IDE"


@pytest.mark.parametrize("peer_first", [False, True])
def test_the_bookmark_the_IDE_PRINTS_and_the_name_it_ADMITS_are_one_name(monkeypatch, peer_first):
    """>>> THE PROPERTY THAT ACTUALLY MATTERS, TIED AT BOTH ENDS. <<<

    Phone mode PRINTS a "from anywhere" bookmark built name-first from this
    same detection answer (``server/phonemode.py`` ``urls()``), and the guard
    ADMITS from the same answer. One source, so the two cannot disagree: if
    the name were ever wrong, the IDE would hand somebody a bookmark it then
    refuses, and there is no test either side of the seam that would say so.

    Asserted here as an equality between what is printed and what is admitted,
    AND that the agreed name is this machine's own -- agreement alone is a
    property both implementations have, and on a peer-first document both
    would agree on the PEER.

    No socket is opened: an armed launcher gate makes the switch report ON
    without a second listener, which is the same path a ``--host 0.0.0.0``
    start takes.
    """
    from urllib.parse import urlsplit

    from server.phoneaccess import PhoneAccessGate
    from server.phonemode import PhoneMode

    info = _tailscale_reporting(_status_json(peer_first=peer_first))

    gate = PhoneAccessGate("0.0.0.0", token="key-for-this-test",
                           session="session-for-this-test")
    assert gate.armed, "the gate did not arm, so nothing below is the shipped path"
    mode = PhoneMode(handler_cls=None, port=8080, launcher_gate=gate,
                     detect=lambda: dict(info))
    _wifi, anywhere, _ts = mode.urls()
    assert anywhere, "phone mode printed no from-anywhere bookmark to compare"
    printed = urlsplit(anywhere).hostname

    _with_tailnet(monkeypatch, info=info)
    from server.origin_guard import names_answered_on
    admitted = names_answered_on(OWN_TAILNET_ADDRESS)

    assert admitted == frozenset([printed]), (
        "the IDE prints %r and admits %r -- one of those two is a bookmark "
        "that 403s" % (printed, sorted(admitted))
    )
    assert printed == OWN_TAILNET_NAME, (
        "printed and admitted agree on %r, which is not this machine" % (printed,)
    )


def test_a_status_document_that_will_not_parse_names_nobody(monkeypatch):
    """>>> A DOCUMENT THAT IS NOT A DOCUMENT IS A FAILURE, NOT A NAME. <<<

    A truncated answer still CONTAINS a ``DNSName`` -- a peer's, here -- so a
    pattern hunted over the text finds one and the allow-list ends up naming
    somebody else's laptop out of a reply that was never a status document at
    all. Parsing has no such path: there is nothing to fall back to.

    It fails the way an unreachable command line fails, which is the honest
    report: nobody established a name.
    """
    from server.phonemode_tailscale import TAILSCALE_NAME_UNREACHABLE

    whole = _status_json(peer_first=True)
    cut = whole[:whole.index('"Self"')]
    assert PEER_TAILNET_NAME in cut, "the cut document carries no name to be fooled by"
    with pytest.raises(ValueError):
        json.loads(cut)

    info = _tailscale_reporting(cut)
    assert info["name"] is None, (
        "an unparseable answer was read as the name %r" % (info["name"],)
    )
    assert info["name_source"] == TAILSCALE_NAME_UNREACHABLE
    assert info["ready"] is True, "the ADDRESS still carries the code"

    _with_tailnet(monkeypatch, info=info)
    from server.origin_guard import names_answered_on
    assert names_answered_on(OWN_TAILNET_ADDRESS) == frozenset()
    for name in (OWN_TAILNET_NAME, PEER_TAILNET_NAME):
        assert _from_another_page(
            port=8080, arrived_on=OWN_TAILNET_ADDRESS,
            Origin="http://%s:8080" % name,
        ) is True, name


def test_a_status_document_with_no_self_name_is_absent_not_unreachable():
    """The other polarity of the one above: the command ANSWERED, with a real
    document that simply carries no name for this PC. That is a finding, not a
    failure, and the two must not arrive looking alike -- ``absent`` is what
    sends the panel to the address, ``unreachable`` is what says nobody was
    asked.
    """
    from server.phonemode_tailscale import TAILSCALE_NAME_ABSENT

    info = _tailscale_reporting(
        json.dumps({"BackendState": "Running", "Self": {"HostName": "this-pc"}})
    )
    assert info["name"] is None
    assert info["name_source"] == TAILSCALE_NAME_ABSENT


def test_the_machine_is_asked_once_not_once_per_request(monkeypatch):
    """>>> ASKING COSTS A SUBPROCESS. <<< Without the cache a foreign page
    aiming at the tailnet address could make the IDE spawn a process per
    request, which is a worse defect than the one the allow-list closes.
    """
    calls = []
    _with_tailnet(monkeypatch, counter=calls)
    for _ in range(5):
        _from_another_page(
            port=8080, arrived_on="100.110.68.19",
            Origin="http://someone-else.tailnet-redacted.ts.net:8080")
    assert len(calls) == 1, "detection ran %d times for 5 requests" % len(calls)


def test_a_foreign_page_on_loopback_never_reaches_the_subprocess(monkeypatch):
    """The common attack shape arrives on loopback, and loopback never has a
    printed name -- so it is decided without asking the machine anything.

    >>> THE ORIGIN CARRIES THE LISTENER'S PORT, AND THAT IS WHAT MAKES THIS A
    CONTROL RATHER THAN A NAME. <<< ``origin_is_this_server`` compares the
    port BEFORE it ever asks which names this interface answers to. Sent with
    a bare ``http://evil.example.com``, this test returned on ``80 != 8080``
    and never reached the loopback short-circuit it is named for: CQ2 deleted
    that short-circuit and this test stayed green (2026-09-16, finding 2).

    An attacker serves on the IDE's own port by construction -- that is the
    whole of the rebinding shape -- so the port is not a detail of the fixture,
    it is the realistic case. With it, deleting the short-circuit takes the
    count below from 0 to 1 and this test reddens.
    """
    calls = []
    _with_tailnet(monkeypatch, counter=calls)
    assert _from_another_page(
        port=8080, arrived_on="127.0.0.1",
        Origin="%s:8080" % FOREIGN_ORIGIN) is True
    assert calls == [], "a foreign loopback request spawned detection"


def test_ipv6_loopback_is_this_machine_in_either_spelling():
    """``::1`` is loopback whichever way it is written, and the guard settles
    that with ``ipaddress`` rather than a list of spellings.
    """
    for origin in ("http://[::1]:8080", "http://[0:0:0:0:0:0:0:1]:8080"):
        assert _from_another_page(
            port=8080, arrived_on="::1", Origin=origin
        ) is False, origin


def test_a_link_local_ipv6_address_keeps_its_owner_despite_the_scope_id():
    """>>> The zone index is the trap. <<<

    On this machine ``getsockname()`` reports a link-local IPv6 address WITH
    its zone index -- ``fe80::1%12`` -- because the zone is what tells the
    kernel which interface it means. A browser's ``Origin`` never carries one;
    the zone is meaningless anywhere but here. Comparing the two raw would
    refuse the human on their own address, so the scope is stripped first.
    """
    assert _from_another_page(
        port=8080, arrived_on="fe80::1%12", Origin="http://[fe80::1]:8080"
    ) is False


def test_a_DIFFERENT_link_local_address_is_still_somebody_else():
    """The negative beside the test above: stripping the zone must not turn
    the comparison into "any link-local address will do".
    """
    assert _from_another_page(
        port=8080, arrived_on="fe80::1%12", Origin="http://[fe80::2]:8080"
    ) is True


def test_a_foreign_page_is_refused():
    """>>> POLARITY B: delete the Origin check and this goes red. <<<"""
    assert _from_another_page(port=8080, Origin=FOREIGN_ORIGIN) is True


def test_a_sandboxed_frame_calling_itself_null_is_refused():
    """``Origin: null`` is what a sandboxed iframe and a ``data:`` URL send. It
    is PRESENT and it is NOT this server, so it is refused rather than waved
    through as "no origin".
    """
    assert _from_another_page(port=8080, Origin="null") is True


def test_another_local_server_on_another_port_is_a_different_origin():
    """A dev server the person is running at ``localhost:3000`` is loopback and
    is still SOMEBODY ELSE. The port is compared against the one the kernel
    says this request arrived on, never against what the caller claims.
    """
    assert _from_another_page(port=8080, Origin="http://localhost:3000") is True


def test_the_host_header_cannot_admit_anyone_because_it_is_never_read():
    """A foreign origin arriving while ``Host`` names this server.

    R1 compared ``Origin`` against ``Host`` and this case still failed for it,
    because the two DISAGREE here. The rebind test above is the one that
    mattered -- there they agree. Both shapes are refused now for the same
    reason: ``Host`` is not consulted at all.

    The port is spelled out so this measures the HOST comparison. Without it
    the origin would be refused for its port alone and this test would pass
    while the host rule was broken.
    """
    assert _from_another_page(
        port=8080,
        arrived_on="192.168.1.50",
        Origin="http://evil.example.com:8080",
        Host="192.168.1.50:8080",
    ) is True


def test_https_on_the_same_host_and_port_is_a_different_origin():
    """The browser's own rule: scheme is part of the origin. This listener
    speaks plain http and nothing in this repo wraps a socket in TLS.
    """
    assert _from_another_page(port=8080, Origin="https://localhost:8080") is True


def test_an_origin_that_will_not_parse_is_refused():
    """Fails CLOSED. An unusual shape refuses rather than admits."""
    for origin in ("http://localhost:notaport", "@@@", "http://"):
        assert _from_another_page(port=8080, Origin=origin) is True, origin


def test_the_browsers_own_word_for_where_it_came_from_is_a_second_check():
    """``Sec-Fetch-Site`` catches the shapes that carry no ``Origin`` at all --
    an ``<img src>`` or a ``<script src>`` pointed at this IDE from another
    page. It is a SECOND check: a client that omits it is not trusted any more
    for the omission.
    """
    assert _from_another_page(port=8080, Sec_Fetch_Site="cross-site") is True
    assert _from_another_page(port=8080, Sec_Fetch_Site="same-site") is True
    assert _from_another_page(port=8080, Sec_Fetch_Site="same-origin") is False
    assert _from_another_page(port=8080, Sec_Fetch_Site="none") is False


# ------------------------------------------------- the real server, live
#
# Everything above reads code or calls a function. Everything below is
# answered by the real server.py over a real socket.


class _LiveIDE:
    """The real ``server.py``, on an ephemeral port, in a throwaway directory.

    ``--port 0`` asks the machine for any free port, so this can never take
    the port off a running IDE. The working directory is a temporary one
    because ``server.py`` writes its ``relay/`` tree into the directory it was
    started from.

    The browser is stopped at the source: ``server.py`` opens one 1.5 s after
    it binds, and a test suite that opens a browser tab on the human's desktop
    every time it runs is a defect of its own.
    """

    def __init__(self, tmp_path):
        self.cwd = tmp_path
        self.proc = None
        self.port = None
        self.host = None
        self.log = tmp_path / "server.out"

    def __enter__(self):
        launcher = (
            "import sys, webbrowser, runpy;"
            "webbrowser.open = lambda *a, **k: True;"
            "sys.argv = ['server.py', '--port', '0'];"
            "runpy.run_path(r'%s', run_name='__main__')" % (REPO_ROOT / "server.py")
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT)
        env["PYTHONIOENCODING"] = "utf-8"
        self.handle = open(self.log, "w", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            [sys.executable, "-c", launcher],
            cwd=str(self.cwd), env=env,
            stdout=self.handle, stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
        )
        deadline = time.time() + 180
        pattern = re.compile(r"Hyper-Relay Server running on ([^\s:]+):(\d+)")
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise AssertionError(
                    "server.py exited before it bound:\n%s"
                    % self.log.read_text(encoding="utf-8", errors="replace")[-4000:]
                )
            found = pattern.search(self.log.read_text(encoding="utf-8", errors="replace"))
            if found:
                self.host, self.port = found.group(1), int(found.group(2))
                break
            time.sleep(0.5)
        else:
            raise AssertionError(
                "server.py never printed its bind line within 180s:\n%s"
                % self.log.read_text(encoding="utf-8", errors="replace")[-4000:]
            )
        assert self.port != 8080, "this suite must never bind the human's own port"
        self._wait_until_answering()
        return self

    def _wait_until_answering(self):
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                sock = socket.create_connection((self.host, self.port), timeout=3)
                sock.close()
                return
            except OSError:
                time.sleep(0.3)
        raise AssertionError(
            "bound on %s:%s but never accepted a connection" % (self.host, self.port)
        )

    def origin(self):
        return "http://%s:%d" % (self.host, self.port)

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.handle.close()
        return False


@pytest.fixture(scope="module")
def live_ide(tmp_path_factory):
    with _LiveIDE(tmp_path_factory.mktemp("originblind-ide")) as ide:
        yield ide


def _body_of(raw):
    return raw.split("\r\n\r\n", 1)[1]


def test_a_no_origin_loopback_get_passes_and_answers(live_ide):
    """>>> THE LOOP'S OWN PATH. ``curl`` sends no ``Origin``; breaking this
    breaks every probe and both launchers. <<<
    """
    raw = raw_get(live_ide.host, live_ide.port, "/api/health")
    assert status_of(raw) == 200, raw[:400]
    body = json.loads(_body_of(raw))
    assert body["status"] == "ok", body


def test_the_answer_no_longer_invites_every_origin_to_read_it(live_ide):
    """Half 1, measured off the wire rather than off the source."""
    raw = raw_get(live_ide.host, live_ide.port, "/api/health")
    assert header_values(raw, ALLOW_ORIGIN) == [], served_headers(raw)


def test_the_ide_own_page_still_gets_a_real_answer(live_ide):
    """>>> THE POLARITY THAT OUTRANKS THE FIX. <<< The IDE's own frontend sends
    its own origin; it must be answered exactly as before.
    """
    raw = raw_get(
        live_ide.host, live_ide.port, "/api/health",
        headers={"Origin": live_ide.origin(), "Sec-Fetch-Site": "same-origin"},
    )
    assert status_of(raw) == 200, raw[:400]
    body = json.loads(_body_of(raw))
    assert body["status"] == "ok", body


def test_the_ide_own_page_may_still_change_state(live_ide):
    """A same-origin POST is not refused. Without this the guard could be
    refusing every POST there is and the tests above would not notice.
    """
    raw = raw_request(
        "POST", live_ide.host, live_ide.port, "/api/ide/state",
        headers={"Origin": live_ide.origin(), "Sec-Fetch-Site": "same-origin"},
    )
    assert status_of(raw) != 403, raw[:400]


def test_a_foreign_page_may_not_change_state(live_ide):
    """>>> THE HALF THAT MATTERS FOR WRITES, over a real socket. <<<

    The request is the one a page on another website can send with no
    preflight at all.
    """
    raw = raw_request(
        "POST", live_ide.host, live_ide.port, "/api/ide/state",
        headers={"Origin": FOREIGN_ORIGIN},
    )
    assert status_of(raw) == 403, raw[:400]


def test_a_foreign_page_may_not_press_the_phone_mode_switch(live_ide):
    """The endpoint the CQ reviewer proved a web page could press."""
    raw = raw_request(
        "POST", live_ide.host, live_ide.port, "/api/phonemode/on",
        headers={"Origin": FOREIGN_ORIGIN},
    )
    assert status_of(raw) == 403, raw[:400]


def test_a_foreign_page_may_not_read_the_api_either(live_ide):
    """A GET is not safe by virtue of being a GET: ``/api/claude-code/status``
    runs a subprocess on this machine.
    """
    raw = raw_get(
        live_ide.host, live_ide.port, "/api/config",
        headers={"Origin": FOREIGN_ORIGIN},
    )
    assert status_of(raw) == 403, raw[:400]


def test_a_foreign_page_may_not_delete_anything(live_ide):
    raw = raw_request(
        "DELETE", live_ide.host, live_ide.port, "/api/user_rules",
        headers={"Origin": FOREIGN_ORIGIN},
    )
    assert status_of(raw) == 403, raw[:400]


def test_the_refusal_does_not_leak_the_answer_in_its_error_body(live_ide):
    """``send_json_error`` inherits whatever ``send_json_response`` does. An
    error body that a foreign page can read is still a leak.
    """
    raw = raw_request(
        "POST", live_ide.host, live_ide.port, "/api/ide/state",
        headers={"Origin": FOREIGN_ORIGIN},
    )
    assert header_values(raw, ALLOW_ORIGIN) == [], served_headers(raw)


def test_the_preflight_no_longer_says_yes_to_every_path(live_ide):
    """``do_OPTIONS`` used to answer 200 with ``Allow-Origin: *``,
    ``Allow-Methods: GET, POST, DELETE, OPTIONS`` and ``Allow-Headers:
    Content-Type`` for EVERY path -- so a foreign page was not even confined
    to the simple-request shapes.
    """
    raw = raw_request(
        "OPTIONS", live_ide.host, live_ide.port, "/api/ide/state",
        headers={"Origin": FOREIGN_ORIGIN},
    )
    assert header_values(raw, ALLOW_ORIGIN) == [], served_headers(raw)
    assert header_values(raw, "Access-Control-Allow-Methods") == [], served_headers(raw)
    assert header_values(raw, "Access-Control-Allow-Headers") == [], served_headers(raw)


def test_the_ide_page_itself_still_loads(live_ide):
    """>>> The human cannot restart to find out. The page has to serve. <<<"""
    raw = raw_get(live_ide.host, live_ide.port, "/")
    assert status_of(raw) == 200, raw[:400]
    assert "<html" in raw.lower(), raw[:400]


def test_a_link_from_another_site_still_opens_the_ide(live_ide):
    """>>> A navigation is not a fetch. <<< Clicking a link to the IDE from
    anywhere -- a chat app, a bookmark bar, the QR code on the phone -- sends
    ``Sec-Fetch-Site: cross-site`` with NO ``Origin``. The guard covers the
    API, not the document, precisely so this keeps working.
    """
    raw = raw_get(
        live_ide.host, live_ide.port, "/",
        headers={"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "navigate"},
    )
    assert status_of(raw) == 200, raw[:400]
    assert "<html" in raw.lower(), raw[:400]


# --------------------------------------------- R2: the two shapes CQ proved
#
# Both of these were answered 200 by R1's guard. Both are measured here
# against the real server over a real socket, because both are defeats of a
# PREDICATE, and a predicate is only ever wrong on the wire.


def _send_lines(host, port, request_line, headers, body=b""):
    """One literal request line plus exactly the headers named -- no more.

    ``raw_request`` writes its own ``Host`` header, so it cannot send a
    request whose ``Host`` is a name this machine does not answer to. A DNS
    rebind is exactly that request, so this suite sends it itself.
    """
    lines = [request_line]
    head = dict(headers)
    head.setdefault("Content-Length", str(len(body)))
    lines += ["%s: %s" % (k, v) for k, v in head.items()]
    lines += ["Connection: close", "", ""]
    sock = socket.create_connection((host, port), timeout=20)
    try:
        sock.sendall("\r\n".join(lines).encode("utf-8") + body)
        out = []
        while True:
            chunk = sock.recv(65536)
            if not chunk:
                break
            out.append(chunk)
            if len(b"".join(out)) > 200000:
                break
        return b"".join(out).decode("utf-8", "replace")
    finally:
        sock.close()


def test_a_rebound_page_may_not_change_state(live_ide):
    """>>> THE ATTACK THAT DEFEATED R1, ON THE WIRE. <<<

    ``Host`` and ``Origin`` both carry a name the attacker owns, on this
    server's port, and the browser means both of them honestly. R1's guard
    compared the two to each other, found them equal, and let this write IDE
    state. CORS never enters it -- after a rebind the browser calls this
    same-origin, so dropping ``Access-Control-Allow-Origin`` does not help
    either.
    """
    evil = "evil.example.com:%d" % live_ide.port
    raw = _send_lines(
        live_ide.host, live_ide.port,
        "POST /api/ide/state HTTP/1.1",
        {"Host": evil, "Origin": "http://" + evil,
         "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
        body=b'{"activeFile": "rebind.txt"}',
    )
    assert status_of(raw) == 403, raw[:400]


def test_a_rebound_page_may_not_press_the_phone_mode_switch(live_ide):
    """The rebound shape against the switch that EXPOSES the IDE to the wifi.
    CQ turned phone mode on this way against a real server.
    """
    evil = "evil.example.com:%d" % live_ide.port
    raw = _send_lines(
        live_ide.host, live_ide.port,
        "POST /api/phonemode/on HTTP/1.1",
        {"Host": evil, "Origin": "http://" + evil,
         "Sec-Fetch-Site": "same-origin", "Content-Type": "application/json"},
        body=b"{}",
    )
    assert status_of(raw) == 403, raw[:400]


def test_a_rebound_page_may_not_run_the_subprocess(live_ide):
    """``GET /api/claude-code/status`` runs ``claude --version``. CQ read the
    version and the CLI path off this machine through the rebound shape.
    """
    evil = "evil.example.com:%d" % live_ide.port
    raw = _send_lines(
        live_ide.host, live_ide.port,
        "GET /api/claude-code/status HTTP/1.1",
        {"Host": evil, "Origin": "http://" + evil, "Sec-Fetch-Site": "same-origin"},
    )
    assert status_of(raw) == 403, raw[:400]


def test_an_absolute_form_request_line_is_guarded_like_any_other(live_ide):
    """>>> THE GUARD AND THE GUARDED THING MUST TEST THE SAME STRING. <<<

    RFC 7230 section 5.3.2 allows an absolute-form request target, and
    ``BaseHTTPRequestHandler`` hands it to the handler unchanged. R1's guard
    asked ``self.path.startswith('/api/')`` -- False for this line -- while
    the dispatcher asked ``urlparse(path).path`` -- ``/api/config``, matched.
    Guard skipped, route served.
    """
    for authority in ("evil.example.com", "%s:%d" % (live_ide.host, live_ide.port)):
        raw = _send_lines(
            live_ide.host, live_ide.port,
            "GET http://%s/api/config HTTP/1.1" % authority,
            {"Host": "%s:%d" % (live_ide.host, live_ide.port),
             "Origin": FOREIGN_ORIGIN, "Sec-Fetch-Site": "cross-site"},
        )
        assert status_of(raw) == 403, (authority, raw[:400])
        assert "providers" not in raw, (authority, raw[:400])


def test_the_absolute_form_still_serves_the_owner(live_ide):
    """The negative beside it: normalising the target must not start refusing
    a shape that carries no foreign origin at all. A proxy, or ``curl
    --request-target``, still gets its answer.
    """
    raw = _send_lines(
        live_ide.host, live_ide.port,
        "GET http://%s:%d/api/health HTTP/1.1" % (live_ide.host, live_ide.port),
        {"Host": "%s:%d" % (live_ide.host, live_ide.port)},
    )
    assert status_of(raw) == 200, raw[:400]
    assert json.loads(_body_of(raw))["status"] == "ok", raw[:400]
