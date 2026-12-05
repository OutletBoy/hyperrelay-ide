"""R4-a transport tripwire -- the pinned-IP fetch must carry the real hostname
for TLS (SNI + certificate validation) while the socket stays pinned.

Root cause this guards (2026-07-23, LA live-verify): ``_follow_with_validation``
rewrites the URL to the SSRF-verified IP (anti-DNS-rebinding) and sent only an
HTTP ``Host`` header -- so TLS handshook against the bare IP and EVERY https
fetch failed (``SSLV3_ALERT_HANDSHAKE_FAILURE`` on SNI-required CDNs,
``CERTIFICATE_VERIFY_FAILED: IP address mismatch`` elsewhere). The fix adds the
``sni_hostname`` request extension (httpx/httpcore-documented) at the single GET
site. These tests capture the outgoing request via ``httpx.MockTransport`` --
no network, no DNS.
"""

import httpx

from server.engine_rebuild.tools.web_fetch import WebFetchTool
from server.engine_rebuild.utils.ssrf_guard import SsrfValidation


def _verdict(host: str, ip: str, scheme: str = "https", port=None) -> SsrfValidation:
    return SsrfValidation(
        rejection=None, resolved_ip=ip, scheme=scheme, host=host, port=port,
    )


def _capture_client(captured: list) -> httpx.Client:
    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, text="ok")

    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)


def test_pinned_fetch_carries_sni_hostname_and_host_header():
    """The request must go to the PINNED IP (no re-resolve window) while BOTH
    the Host header AND the TLS sni_hostname carry the real hostname -- the
    tripwire discriminates the exact R4-a fix: drop the extensions kwarg and
    the sni_hostname assertion fails."""
    captured: list[httpx.Request] = []
    tool = WebFetchTool()
    with _capture_client(captured) as client:
        response, verdict = tool._follow_with_validation(
            client,
            "https://api.example.org/data.json",
            _verdict("api.example.org", "203.0.113.7"),
        )
    assert response.status_code == 200
    assert len(captured) == 1
    request = captured[0]
    # (1) socket target stays the verified IP -- the pinning is NOT undone.
    assert request.url.host == "203.0.113.7"
    # (2) the remote server still sees the real hostname.
    assert request.headers["Host"] == "api.example.org"
    # (3) TLS gets the real hostname for SNI + certificate validation.
    assert request.extensions.get("sni_hostname") == "api.example.org"


def test_pinned_fetch_preserves_port_in_url_but_bare_host_for_sni():
    """A non-default port rides the pinned URL's netloc; sni_hostname must stay
    the BARE hostname (an SNI value never carries a port)."""
    captured: list[httpx.Request] = []
    tool = WebFetchTool()
    with _capture_client(captured) as client:
        tool._follow_with_validation(
            client,
            "https://api.example.org:8443/data.json",
            _verdict("api.example.org", "203.0.113.7", port=8443),
        )
    request = captured[0]
    assert request.url.host == "203.0.113.7"
    assert request.url.port == 8443
    assert request.extensions.get("sni_hostname") == "api.example.org"
