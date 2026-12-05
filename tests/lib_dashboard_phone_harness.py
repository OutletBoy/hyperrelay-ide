"""Serve a real render_page() dashboard for the phone-shell browser tests.

NOT collected: pytest collects test_*.py.
Renders in a subprocess so 'tests.fixtures' means tools/cc-relay/tests.
"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELAY_ROOT = os.path.join(REPO_ROOT, "tools", "cc-relay")


def render_live_html():
    script = (
        "import sys\n"
        "sys.path.insert(0, %r)\n"
        "from tests.fixtures import DashboardComponentTestCase\n"
        "from lib import dashboard_page as dashpagelib\n"
        "case = DashboardComponentTestCase('model')\n"
        "case.setUp()\n"
        "try:\n"
        "    html = dashpagelib.render_page(case.model())\n"
        "    sys.stdout.buffer.write(html.encode('utf-8'))\n"
        "finally:\n"
        "    case.tearDown()\n"
    ) % RELAY_ROOT
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT,
        capture_output=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", "replace"))
    return proc.stdout.decode("utf-8")


def _handler_for(directory):
    """Python 3.7+ SimpleHTTPRequestHandler takes directory= in __init__.

    A class-level `directory` attribute is overwritten by the constructor
    defaulting to cwd, so this subclass passes the temp dir explicitly.
    """

    class Here(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            kwargs["directory"] = directory
            SimpleHTTPRequestHandler.__init__(self, *args, **kwargs)

        def log_message(self, format, *args):
            return

    return Here


class Server(object):
    def __init__(self, html):
        self._tmp = tempfile.mkdtemp(prefix="hr-dash-phone-")
        path = os.path.join(self._tmp, "dashboard.html")
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(html)
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _handler_for(self._tmp))
        self.url = "http://127.0.0.1:%d/dashboard.html" % self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    def start(self):
        self._thread.start()

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()
        shutil.rmtree(self._tmp, ignore_errors=True)
