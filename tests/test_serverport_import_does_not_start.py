"""serverport -- READING server.py must never START server.py.

>>> THE INCIDENT THIS FILE EXISTS FOR, 2026-09-16 <<<

A worker was told, in writing, never to bind port 8080. It never tried to. It
loaded ``server.py`` in-process to read the routes for a census -- and until
this slice, ``server.py`` had **no** ``if __name__ == "__main__":`` guard and
called ``serve_forever()`` in its module body. Loading the file WAS starting
the IDE. ``allow_reuse_address`` is 1 on that server class, so it did not even
fail loudly: it took 127.0.0.1:8080 off the IDE the human was using, served
their browser for three minutes, and left nothing listening when the reader
exited.

**A prohibition is only worth the mechanism behind it.** "Do not bind the port"
is not a rule a careful reader can keep while reading the file binds it. The
mechanism is the guard, and this file is what keeps it.

WHAT IS MEASURED, AND WHY IT IS MEASURED IN CHILD PROCESSES:

* the reader RETURNS and binds NOTHING (the census worker's exact move);
* it returns even when the port it would have taken is ALREADY HELD, and the
  holder still owns the socket afterwards -- so a version that merely failed
  loudly instead of stealing cannot pass;
* THE CONTROL (ADR-126): the same reader, against the same file with the guard
  and only the guard neutralised, DOES take the port. Without that, a green
  here could mean "the guard works" or "server.py stopped importing at all".

Every case runs in its own process. In-process would be worthless twice over:
``server.py``'s module body starts threads and reads config, and a control
sharing a process with the subject is not a control.

>>> NO TEST HERE EVER TOUCHES PORT 8080. Every port is one the OS handed out
    seconds earlier. The human's IDE is never a participant. <<<

The three children are started TOGETHER by one module-scoped fixture, because
``server.py``'s module body takes several seconds to run and three of them in
series would be a minute nobody wants in the default suite.
"""

import ast
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SERVER_PY = REPO_ROOT / "server.py"

#: The guard itself. Written once, here, so the control below mutates the real
#: text of the real file rather than a retyped copy of it.
GUARD_LINE = 'if __name__ == "__main__":'

#: How long a reader may take to come back. server.py's module body is heavy
#: (engines, watchers, a boot scan) and measured at about 8 seconds on this
#: machine; the limit is the failure's patience, not the expected cost.
READER_LIMIT_SEC = 180.0

#: A reader: ``server.py`` loaded in-process under a name that is not
#: ``__main__``, which is exactly what an import does and exactly what the
#: census worker did. ``--host``/``--port`` are passed the way a launcher
#: passes them, so the file has every chance to bind if it is going to.
READER_SOURCE = '''
import pathlib, sys, types, webbrowser
repo, port, mode, guard = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4]
sys.path.insert(0, repo)
# server.py opens a browser 1.5s after it binds. A suite that popped browser
# windows would be trash; nothing on the bind path is touched by this.
webbrowser.open = lambda *a, **k: True
webbrowser.open_new = lambda *a, **k: True
webbrowser.open_new_tab = lambda *a, **k: True
src = pathlib.Path(repo, "server.py").read_text(encoding="utf-8", errors="replace")
if mode == "mutant":
    # ANCHORED AT COLUMN 0, and that is not fussiness. A plain str.replace()
    # hit the FIRST occurrence of this text in the file, which is inside
    # main()'s own docstring -- it edited prose, left the real guard standing,
    # and the control passed anyway because the module body was binding the
    # port on its own. A control that shares its outcome with the subject is
    # not a control. The real guard is the only one of these at column 0.
    import re as _re
    src, _hits = _re.subn(r"(?m)^%s$" % _re.escape(guard), "if True:", src, count=1)
    assert _hits == 1, (
        "the control could not find the guard to remove, so it proves nothing"
    )
    assert _re.search(r"(?m)^if True:$", src), (
        "the control's edit did not land at module level, so it proves nothing"
    )
sys.argv = ["server.py", "--host", "127.0.0.1", "--port", port]
mod = types.ModuleType("server_read_not_launched")
mod.__file__ = str(pathlib.Path(repo, "server.py"))
print("READER-START", flush=True)
exec(compile(src, mod.__file__, "exec"), mod.__dict__)
print("READER-RETURNED", flush=True)
'''


def _free_port():
    """A port the OS has just handed out. Never 8080, and asserted so."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    assert port != 8080, "the OS handed out the IDE's own port; refusing to use it"
    return port


def _listening(port, timeout=0.5):
    sock = socket.socket()
    sock.settimeout(timeout)
    try:
        sock.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def _stop(proc):
    """Stop the child BY THE PID WE STARTED. Never by image name."""
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=30)


class _Reader:
    def __init__(self, name, port, mode, workdir, reader_py):
        self.name = name
        self.port = port
        self.log = workdir / ("%s.log" % name)
        self._handle = open(self.log, "wb")
        self.bound_after = None
        self.returned_after = None
        self.proc = subprocess.Popen(
            [sys.executable, str(reader_py), str(REPO_ROOT), str(port), mode,
             GUARD_LINE],
            cwd=str(REPO_ROOT), stdout=self._handle,
            stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
        )

    @property
    def output(self):
        if not self.log.exists():
            return ""
        return self.log.read_text(encoding="utf-8", errors="replace")

    def close(self):
        _stop(self.proc)
        if not self._handle.closed:
            self._handle.close()

    def tail(self, count=2500):
        return self.output[-count:]


@pytest.fixture(scope="module")
def readers(tmp_path_factory):
    """Three readers, started together, plus a socket one of them must not take.

    Returns ``(by_name, holder_still_holds)``.
    """
    workdir = tmp_path_factory.mktemp("serverport")
    reader_py = workdir / "reader.py"
    reader_py.write_text(READER_SOURCE, encoding="ascii")

    quiet_port, held_port, mutant_port = _free_port(), _free_port(), _free_port()

    # The stand-in for the human's running IDE: an ordinary listening socket,
    # already holding the port the reader is told to use.
    holder = socket.socket()
    holder.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    holder.bind(("127.0.0.1", held_port))
    holder.listen(8)

    cases = [
        _Reader("quiet", quiet_port, "asis", workdir, reader_py),
        _Reader("held", held_port, "asis", workdir, reader_py),
        _Reader("mutant", mutant_port, "mutant", workdir, reader_py),
    ]
    try:
        started = time.time()
        while time.time() - started < READER_LIMIT_SEC:
            waiting = 0
            for case in cases:
                if case.returned_after is not None:
                    continue
                # The held case is never asked "is something listening": the
                # holder always is. ITS discriminator is whose socket it still
                # is afterwards, measured below.
                if case.name != "held" and case.bound_after is None:
                    if _listening(case.port):
                        case.bound_after = time.time() - started
                if case.bound_after is not None:
                    # A reader that bound is SETTLED: it is inside
                    # serve_forever() and is never coming back. Waiting out the
                    # limit for it would make the control -- which binds every
                    # time, on purpose -- cost three minutes of every run.
                    continue
                if "READER-RETURNED" in case.output:
                    case.returned_after = time.time() - started
                    continue
                if case.proc.poll() is not None:
                    case.returned_after = False       # died without returning
                    continue
                waiting += 1
            if not waiting:
                break
            time.sleep(0.5)

        # Has the holder still got its own socket, after the reader has been
        # and gone? Answered by talking over it, not by asking the OS.
        holder_still_holds = False
        try:
            holder.setblocking(False)
            while True:                     # drain anything queued by a poll
                try:
                    stale, _ = holder.accept()
                    stale.close()
                except (BlockingIOError, OSError):
                    break
            holder.setblocking(True)
            holder.settimeout(10)
            probe = socket.socket()
            probe.settimeout(10)
            probe.connect(("127.0.0.1", held_port))
            accepted, _addr = holder.accept()
            accepted.sendall(b"HELD-BY-THE-ORIGINAL-HOLDER")
            accepted.close()
            holder_still_holds = probe.recv(64) == b"HELD-BY-THE-ORIGINAL-HOLDER"
            probe.close()
        except OSError:
            holder_still_holds = False

        yield {case.name: case for case in cases}, holder_still_holds
    finally:
        for case in cases:
            case.close()
        holder.close()


# --------------------------------------------------- the control comes first


def test_the_control_without_the_guard_the_reader_does_take_the_port(readers):
    """>>> THE NEGATIVE CONTROL (ADR-126). The two tests below mean nothing
    without it. <<<

    The guard, and only the guard, is taken out of a copy of the real file. If
    that reader does NOT bind, then this harness cannot see a bind at all and
    every green below is decoration.
    """
    by_name, _ = readers
    mutant = by_name["mutant"]
    assert mutant.bound_after is not None, (
        "with the __main__ guard removed, reading server.py did NOT take port "
        "%d -- so this file cannot detect the defect it exists to detect. Its "
        "output:\n%s" % (mutant.port, mutant.tail())
    )
    assert mutant.returned_after is False or mutant.returned_after is None, (
        "the reader with no guard RETURNED, which means it never reached "
        "serve_forever() and the control measured something else"
    )


def test_reading_server_py_returns_and_binds_nothing(readers):
    """``py -c "import server"`` -- the census worker's exact move -- comes back.

    Both halves matter: it RETURNS (a reader that hangs in serve_forever is the
    defect), and NOTHING is listening on the port it was handed.
    """
    by_name, _ = readers
    quiet = by_name["quiet"]
    assert quiet.returned_after, (
        "reading server.py never returned within %.0fs, which is what "
        "serve_forever() at module level looks like. Its output:\n%s"
        % (READER_LIMIT_SEC, quiet.tail())
    )
    assert quiet.bound_after is None, (
        "reading server.py BOUND port %d. Reading a file is not starting a "
        "server." % quiet.port
    )
    assert not _listening(quiet.port), (
        "something is listening on %d after the reader exited" % quiet.port
    )


def test_reading_server_py_with_the_port_already_held_does_not_take_the_socket(readers):
    """The case that cost the human their IDE.

    ``allow_reuse_address`` means a second bind to a held port SUCCEEDS on
    Windows and quietly displaces the first. So "it would have failed anyway"
    is not a defence: the reader must return WITHOUT raising and the original
    holder must still own the socket.
    """
    by_name, holder_still_holds = readers
    held = by_name["held"]
    assert held.returned_after, (
        "with the port already held, reading server.py did not return. It must "
        "neither bind nor blow up. Its output:\n%s" % held.tail()
    )
    assert "Traceback" not in held.output, (
        "reading server.py with the port held raised instead of returning:\n%s"
        % held.tail()
    )
    assert holder_still_holds, (
        "the socket on %d no longer answers for the process that opened it -- "
        "the reader took it, which is exactly the 2026-09-16 incident"
        % held.port
    )


# ------------------------------------------- the same properties, read at source
#
# These cost nothing and fail at the edit rather than eight seconds into a
# child process, which is worth having beside the measured ones.


def _server_py_ast():
    return ast.parse(SERVER_PY.read_text(encoding="utf-8", errors="replace"))


def _nodes_inside_functions(tree):
    inside = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in ast.walk(node):
                inside.add(id(child))
    return inside


def test_the_bind_and_serve_forever_live_inside_a_function_not_in_the_module_body():
    tree = _server_py_ast()
    inside = _nodes_inside_functions(tree)
    interesting = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
        if name in ("ThreadingHTTPServer", "serve_forever"):
            interesting.append((name, node))
    assert interesting, "server.py no longer binds or serves anything at all"
    for name, node in interesting:
        assert id(node) in inside, (
            "server.py calls %s() in its MODULE BODY (line %d). Importing the "
            "module would start the IDE again." % (name, node.lineno)
        )


def test_server_py_has_a_main_guard_that_calls_main():
    tree = _server_py_ast()
    guards = [
        node for node in tree.body
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "__name__"
    ]
    assert len(guards) == 1, (
        "expected exactly one `%s` in server.py, found %d" % (GUARD_LINE, len(guards))
    )
    called = [
        getattr(node.func, "id", None)
        for node in ast.walk(guards[0])
        if isinstance(node, ast.Call)
    ]
    assert "main" in called, "the guard no longer calls main(): %r" % (called,)
    # AT COLUMN 0, because that is what the control mutates. The same text
    # also appears inside main()'s docstring, and for a while that prose was
    # the only thing the control was editing.
    assert "\n" + GUARD_LINE in SERVER_PY.read_text(encoding="utf-8", errors="replace"), (
        "the guard the control above mutates is not in the file at column 0, "
        "so the control is mutating prose"
    )


def test_server_py_defines_the_port_exactly_once():
    """The duplicate that made a knob meaningless, kept gone.

    ``PORT = 8080`` used to be assigned TWICE at module level, with a comment
    explaining which of the two the bind site happened to read. A ``--port``
    added to the loser would have passed every obvious test and changed
    nothing.
    """
    tree = _server_py_ast()

    # EVERY assignment to PORT anywhere in the file, with the function it sits
    # in. This used to look only at ``tree.body``; once the startup moved into
    # ``_build_runtime()`` that search could have found ZERO and still have
    # been written as "exactly one at module level".
    owners = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for child in ast.walk(node):
                owners.setdefault(id(child), node.name)

    assignments = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "PORT" for t in node.targets)
    ]
    where = [(owners.get(id(node), "<module body>"), node.lineno, node)
             for node in assignments]

    # 1. The DEFINITION: one, from the command line, and never in the module
    #    body -- reading the file must not parse anyone's argv.
    defined = [w for w in where
               if isinstance(w[2].value, ast.Call)
               and getattr(w[2].value.func, "id", None) == "resolve_bind_port"]
    assert len(defined) == 1, (
        "server.py defines PORT from the command line %d times (%r). One "
        "definition, or a knob can land on the one nobody reads."
        % (len(defined), [(w[0], w[1]) for w in defined])
    )
    assert defined[0][0] != "<module body>", (
        "PORT is resolved in server.py's MODULE BODY. It belongs inside the "
        "startup, which only a launcher reaches: resolving it at import makes "
        "a READER parse its own argv and exit on a --port it never passed."
    )

    # 2. THE ONLY OTHER ONE is the readback in main(), which replaces the
    #    request with what the socket really got. --port 0 depends on it.
    others = [(w[0], w[1]) for w in where if w is not defined[0]]
    assert [owner for owner, _line in others] == ["main"], (
        "PORT is assigned somewhere unexpected. The only reassignment allowed "
        "is the bound-port readback in main(); found %r" % (others,)
    )
