"""web_fetch.py -- HTTP content retrieval tool for the Rebuild engine."""
from __future__ import annotations

import logging
import urllib.parse
from http import HTTPStatus
from html.parser import HTMLParser
from pathlib import Path

import httpx

from server.engine_rebuild.timeout_config import resolve_timeout
from server.engine_rebuild.confinement.egress import (
    EgressPolicy,
    host_of as _host_of,
    display_host as _display_host,
    novel_refusal_text as _novel_refusal_text,     # webreach D4: true per mode
    posture_refusal_text as _posture_refusal_text,
)
from server.engine_rebuild.tool_base import (
    BaseTool,
    ToolContext,
    ToolResult,
    ValidationResult,
)
from server.engine_rebuild.utils.ssrf_guard import (
    SsrfValidation,
    build_pinned_request,
    validate_outbound_url,
)

logger = logging.getLogger(__name__)

__all__ = ["WebFetchTool"]


# Redirect ceiling applied to every outbound fetch. Five hops is enough to
# traverse legitimate shortener/CDN chains while stopping loop-and-bounce
# attacks that try to walk a bounded allow list into a private target. The
# ceiling is enforced in the manual redirect loop below; httpx's built-in
# redirect following is disabled so every hop is re-validated through the
# SSRF guard before any new socket is opened.
_MAX_REDIRECTS: int = 5

# Request timeout in seconds for a single outbound fetch.
# LA-directed 2026-07-26 (the 3-minute tool floor), as a GRANULAR transport
# timeout rather than a raised blanket -- mirroring
# providers/responses_delegate_search.py, whose own comment records the same
# lesson from e6ce5e5.
#
# httpx reads a bare float as a BLANKET across connect / read / write / pool, so
# a single 180.0 would spend three minutes on a DEAD HOST during the connect
# phase, having sent nothing. Splitting the phases is strictly better than either
# value it replaces: an unroutable host now fails in ~10s -- FASTER than the
# original 30s blanket -- while a slow-but-alive page gets the full 180s the
# directive asked for. There is no trade left to tune.
#
# Per-hop, not per-fetch: this tool sets follow_redirects=False and walks the
# chain itself so every hop re-enters the SSRF guard (see _http_client_factory),
# so the read budget applies to EACH hop. Worst case is bounded by
# _MAX_REDIRECTS + 1 responses; connect=10 is what keeps a chain of dead hops
# cheap.
_CONNECT_TIMEOUT: float = 10.0
_WRITE_TIMEOUT: float = 10.0
_POOL_TIMEOUT: float = 10.0

# HTTP status codes that carry a Location header and require re-validation
# of the redirect target through the SSRF guard. 304 Not Modified is
# deliberately excluded even though it can set Location -- it is a cache
# directive, not a redirect.
_REDIRECT_STATUSES: frozenset[int] = frozenset({301, 302, 303, 307, 308})


# HTML void elements (WHATWG HTML "void elements"): they never have an end tag,
# so they can never OPEN a region. A void tag in the skip set would raise the
# skip depth with nothing to lower it -- one <meta charset=utf-8> used to hide
# the whole body. Closed set, fixed by the HTML standard.
_VOID_ELEMENTS: frozenset[str] = frozenset({
    "area", "base", "br", "col", "embed", "hr", "img", "input", "link",
    "meta", "param", "source", "track", "wbr",
})

# Status at or above this is an HTTP error: its body is the server's error page,
# never the content the caller asked for.
_ERROR_STATUS_FLOOR: int = 400
# Characters of an error page's text quoted back so the model can see why.
_ERROR_SNIPPET_CHARS: int = 300
# Longest server-chosen reason phrase quoted back (only for codes with no
# standard phrase; the phrase is untrusted text from the server).
_REASON_CHARS: int = 60

# Returned (as a success) when a page was fetched but has no readable text.
_NO_TEXT_NOTE: str = (
    "(The page was fetched successfully but contained no readable text. If it is "
    "a web page, it may build its content with JavaScript, which this tool does "
    "not run.)"
)


# Tags a browser keeps inside an open <head> (WHATWG "in head" insertion mode,
# plus html/head, which it ignores there). Any OTHER start tag, or visible text,
# arriving while the head is open ends the head and starts the body -- HTML lets
# a page omit both </head> and <body>. Closed set, fixed by the HTML standard.
_HEAD_CONTENT_TAGS: frozenset[str] = frozenset({
    "base", "basefont", "bgsound", "head", "html", "link", "meta", "noframes",
    "noscript", "script", "style", "template", "title",
})
# End tags that close an open head (WHATWG "in head": head, body, html, br).
_HEAD_CLOSING_END_TAGS: frozenset[str] = frozenset({"head", "body", "html", "br"})

# Most hidden regions tracked BY NAME at once. A hostile page can nest 100k
# unclosed tags; past the cap further regions are only COUNTED, so memory and
# the per-end-tag search stay bounded. Beyond the cap, names are no longer
# known: each hidden-region end tag closes one counted region.
_MAX_OPEN_SKIPS: int = 256


class _TextExtractor(HTMLParser):
    """Converts an HTML document to plain text by discarding non-visible elements.

    The head is tracked the way a browser tracks it: it opens at the first <head>
    (only if the body has not started), and closes at </head>, at <body>, at any
    start tag that does not belong in a head, or at visible text arriving directly
    inside it. Once the head has closed or the body has started, a later <head>
    is ignored.

    Other hidden regions (script, style, noscript, template, title) are a STACK of
    open tags, not a bare counter: an end tag closes the nearest matching open
    region (and anything left unclosed inside it); a stray end tag with no open
    match is ignored, so it cannot unwind a different region. Void and self-closed
    tags never open a region. The stack holds at most ``_MAX_OPEN_SKIPS`` names;
    deeper regions are counted in ``_overflow`` (see the constant).
    """

    _SKIP_TAGS = frozenset({"script", "style", "noscript", "template", "title"})

    def __init__(self) -> None:
        super().__init__()
        self._open_skips: list[str] = []
        self._overflow = 0  # hidden regions open beyond the cap, counted only
        self._head_open = False
        self._head_base = 0  # hidden-region depth when the head opened
        self._head_allowed = True  # False once a head was seen or the body started
        self._chunks: list[str] = []

    def _depth(self) -> int:
        return len(self._open_skips) + self._overflow

    def _truncate(self, depth: int) -> None:
        """Close every hidden region above ``depth``."""
        if depth >= _MAX_OPEN_SKIPS:
            self._overflow = depth - _MAX_OPEN_SKIPS
        else:
            del self._open_skips[depth:]
            self._overflow = 0

    def _open_skip(self, tag: str) -> None:
        if len(self._open_skips) < _MAX_OPEN_SKIPS:
            self._open_skips.append(tag)
        else:
            self._overflow += 1

    def _close_skip(self, tag: str) -> None:
        """Close the nearest open region named ``tag``; a stray end tag changes nothing.

        Inside an open head, only regions opened in that head can close.
        """
        floor = self._head_base if self._head_open else 0
        if self._overflow:
            if self._depth() > floor:
                self._overflow -= 1
            return
        if tag not in self._open_skips:  # stray: bounded scan, no copy
            return
        for idx in range(len(self._open_skips) - 1, floor - 1, -1):
            if self._open_skips[idx] == tag:
                del self._open_skips[idx:]
                return

    def _close_head(self) -> None:
        # Regions left unclosed inside the head end with it.
        self._truncate(self._head_base)
        self._head_open = False

    def _at_head_level(self) -> bool:
        return self._head_open and self._depth() == self._head_base

    def _start(self, tag: str) -> None:
        """Head/body transitions for a start tag (open or self-closed)."""
        if tag == "head":
            if self._head_allowed:
                self._head_open = True
                self._head_allowed = False
                self._head_base = self._depth()
            return
        if tag in _HEAD_CONTENT_TAGS:
            return
        # A body-only tag: the body has started. It closes an open head unless it
        # sits inside a hidden region opened in that head (<noscript><p>), which
        # is that region's content -- except <body>, which always closes the head.
        self._head_allowed = False
        if self._head_open and (tag == "body" or self._at_head_level()):
            self._close_head()

    def handle_starttag(self, tag: str, attrs) -> None:  # noqa: ARG002
        tag = tag.lower()
        self._start(tag)
        if tag in self._SKIP_TAGS and tag not in _VOID_ELEMENTS:
            self._open_skip(tag)

    def handle_startendtag(self, tag: str, attrs) -> None:  # noqa: ARG002
        # <tag/>: self-closed, so it opens no hidden region; a body-only tag
        # still closes an open head.
        self._start(tag.lower())

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in _HEAD_CLOSING_END_TAGS and self._head_open:
            self._close_head()
            return
        if tag in self._SKIP_TAGS:
            self._close_skip(tag)

    def handle_data(self, data: str) -> None:
        stripped = data.strip()
        if not stripped:
            return
        if self._at_head_level():
            self._close_head()  # visible text directly in the head starts the body
        if not self._open_skips and not self._head_open:
            self._head_allowed = False
            self._chunks.append(stripped)

    def get_text(self) -> str:
        return "\n".join(self._chunks)


def _extract_text(raw: str, content_type: str) -> str:
    """Return readable plain text from a raw HTTP response body."""
    if "html" in content_type.lower():
        parser = _TextExtractor()
        parser.feed(raw)
        parser.close()  # flush text the parser was still buffering at the end
        return parser.get_text()
    return raw


def _status_reason(response: httpx.Response) -> str:
    """The reason to name beside a status code.

    A code with a standard phrase gets that phrase: the server's own reason phrase
    is untrusted text, so it is not quoted. Any other code gets the server's
    phrase, whitespace-collapsed and capped at ``_REASON_CHARS``; "" when none.
    """
    try:
        return HTTPStatus(response.status_code).phrase
    except ValueError:
        pass
    reason = " ".join((response.reason_phrase or "").split())
    if len(reason) > _REASON_CHARS:
        reason = reason[:_REASON_CHARS].rstrip() + "..."
    return reason


def _http_error_result(response: httpx.Response, text: str) -> ToolResult:
    """An error result for a 4xx/5xx response: the status, never the page as content."""
    status = response.status_code
    reason = _status_reason(response)
    named = f"HTTP {status} ({reason})" if reason else f"HTTP {status}"
    parts = [f"Fetch failed: the server answered {named} for this URL."]
    retry_after = response.headers.get("retry-after")
    if retry_after:
        parts.append(f"It asked to wait before retrying (Retry-After: {retry_after.strip()[:40]}).")
    snippet = " ".join(text.split())
    if snippet:
        if len(snippet) > _ERROR_SNIPPET_CHARS:
            snippet = snippet[:_ERROR_SNIPPET_CHARS].rstrip() + "..."
        parts.append(f"Start of the error page: {snippet}")
    return ToolResult(content=" ".join(parts), is_error=True)


def _build_client() -> httpx.Client:
    """Build an httpx.Client with follow_redirects disabled.

    Redirect following is managed by the manual loop inside ``execute()`` so
    that every hop is re-validated through the SSRF guard before a new socket
    is opened. Letting httpx follow redirects internally would bypass the
    guard for every target after the first, which is precisely the bypass
    this tool's threat model must close.
    """
    return httpx.Client(
        follow_redirects=False,
        timeout=httpx.Timeout(
            connect=_CONNECT_TIMEOUT, read=resolve_timeout("web_fetch_read"),
            write=_WRITE_TIMEOUT, pool=_POOL_TIMEOUT,
        ),
    )


def _resolve_next_url(current_url: str, location: str) -> str:
    """Return the absolute URL of a redirect target.

    Per RFC 7231 the ``Location`` header may be absolute or relative. Relative
    values are joined against the URL that issued the redirect.
    """
    return urllib.parse.urljoin(current_url, location)


def _hostname(url: str) -> str | None:
    """The folded hostname of ``url`` -- the SAME key the egress policy judges
    (``egress._host_of``: case, trailing dot, ``www.``, punycode, port)."""
    return _host_of(url)


# Warn-once latch for the "relay_dir set but accessor raised" branch below --
# per-hop calls would otherwise spam a warning per redirect (d1-CQ #1 fix).
_accessor_failure_warned = False


def _get_egress_policy() -> EgressPolicy | None:
    """Build the deny-by-default egress policy from the LIVE provider registry.

    Allowlist seed = every configured agent's base_url host (or the registry's
    default host for that provider when the agent stores none) + loopback; the
    grant file lives under the relay dir (mirrors edit_log's ``<relay>/edits``
    with an ``egress/`` subdir). Enumerated from the capability layer, never a
    hardcoded copy (spec §7).

    Returns ``None`` when the policy cannot be provisioned -- no booted relay dir
    or no initialised AgentManager (tests, early bootstrap). T1 egress is
    ADVISORY: absent the policy, web_fetch runs SSRF-only; enforcement is live in
    a booted server. This is the honest T1 label, not a fail-open on the grants
    themselves (a corrupt grant file shrinks to the seed inside EgressPolicy).
    """
    try:
        from server.agent_manager import get_agent_manager
        from server.routes.shared_state import state
    except Exception:
        logger.debug("egress: policy unprovisioned (import failure -- test/bootstrap)")
        return None

    relay_dir = getattr(state, "relay_dir", "") or ""
    if not relay_dir:
        logger.debug("egress: policy unprovisioned (relay_dir unset -- advisory-absent)")
        return None

    try:
        manager = get_agent_manager()
    except Exception:
        # AgentManager not yet initialised (needs relay_dir on first call) -- OR
        # a live accessor bug. With relay_dir SET this is the branch where a
        # booted server's gate can go dark invisibly (d1-CQ #1): warn, once per
        # process, so the forensic trail distinguishes advisory-absent-by-design
        # from a gate that failed while enforcement was expected.
        global _accessor_failure_warned
        if not _accessor_failure_warned:
            _accessor_failure_warned = True
            logger.warning(
                "egress: relay_dir is set but the AgentManager accessor raised -- "
                "egress gate is ABSENT (SSRF-only) until it initialises",
                exc_info=True,
            )
        return None

    hosts: set[str] = set()
    try:
        for agent in manager.list_agents(redact_keys=True, include_disabled=True):
            base_url = agent.get("base_url") or manager._get_default_base_url(
                agent.get("provider", "")
            )
            host = urllib.parse.urlsplit(base_url).hostname if base_url else None
            if host:
                hosts.add(host.lower())
    except Exception:
        # A roster read failure must not fail-open past the seed; loopback +
        # grants still apply, provider hosts simply narrow to what we enumerated.
        logger.warning("egress: provider-host enumeration failed; seed = loopback + grants only")

    grant_file = Path(relay_dir) / "egress" / "host-grants.json"
    return EgressPolicy(provider_hosts=frozenset(hosts), grant_file=grant_file)


def _egress_refusal(url: str, session_id: str | None = None) -> ToolResult | None:
    """Return a typed refusal when the egress policy classifies ``url`` as novel.

    Consulted AFTER the SSRF guard accepts ``url`` at each call site -- SSRF first
    (hard security), allowlist second (deny-by-default policy). ``None`` means no
    egress objection: the host is allowed, OR the policy is unprovisioned (T1
    advisory-absent).

    ``session_id`` (e1s-R3 [B], default None -- back-compat) is the AUTHORITATIVE
    enforcement key: the tool layer passes ``ctx.session_id`` so the session's
    grants are honored, and -- when the call runs inside the dispatcher's
    ``egress.call_scope`` -- so are THIS call's grants (the user's Accept, or the
    mode's approval in auto / bypass, webreach D1) and this reply's pointed sites.
    Omitting it falls back to seed + project grants only (direct callers).

    Message authoring (BCG, T1-e1s rider 5; webreach D4): composed in isolation
    from the requirements, NOT copied from any reference tool's strings. It
    (1) states the refusal + why-class, (2) names the SSRF-vs-allowlist
    distinction honestly (loopback is never "allowed automatically"), and (3)
    promises an approval prompt ONLY in a chat mode that shows one -- never a
    card that cannot appear.
    """
    policy = _get_egress_policy()
    if policy is None:
        return None
    # The running call's scope (tool_dispatcher) carries its grant key and this
    # reply's pointed sites; the verdict reads both from it (egress.current_call).
    _verdict = policy.verdict(url, session_id)
    if _verdict == "refused":
        # e2-s3: the POSTURE knob (off / pointed_only), which is a different answer
        # from "novel" and needs its own branch here -- this is the authoritative
        # single-shot enforcement, so a token it did not recognise would fall through
        # and fetch anyway. No mode lifts it, bypass included, so the text says no
        # prompt will appear in ANY chat mode (webreach D4).
        #
        # BCG (composed from intent, not copied): state the refusal and WHICH rule
        # refused it, state that it is project-wide rather than a per-host decision,
        # and name NO switch -- this string lands in the tool result, which is
        # model-readable history next turn (design sec. 2.3 user-only wiring; ADR-063
        # add.1's non-oracle rule).
        return ToolResult(content=_posture_refusal_text(_display_host(url)), is_error=True)
    if _verdict == "novel":
        return ToolResult(
            content=_novel_refusal_text(_display_host(url), session_id), is_error=True,
        )
    return None


def _fetch_error(message: str) -> tuple[ToolResult, None]:
    """A refusal inside the redirect walk: an error result and no verdict."""
    return ToolResult(content=message, is_error=True), None


def _redirect_ssrf_refusal(verdict: SsrfValidation) -> tuple[ToolResult, None]:
    """The error for a redirect target the SSRF guard refused."""
    rejection = verdict.rejection
    if rejection is None:
        return _fetch_error(
            "Fetch failed: redirect target validation returned inconsistent state."
        )
    return _fetch_error(
        f"Fetch failed: a redirect target was refused by the SSRF guard -- {rejection.message}"
    )


def _hop_egress_refusal(
    next_url: str, session_id: str | None, approved: set[str]
) -> ToolResult | None:
    """The egress decision for one redirect hop (run AFTER that hop's SSRF check).

    A hop to a host already approved during THIS fetch is not judged again: a
    once-grant is spent on its first check, so re-judging a same-host redirect
    (/docs -> /docs/, http -> https) would refuse the very link the user pasted.
    A hop to any other host is judged, mirroring the per-hop SSRF discipline so a
    bounded allowlist cannot be walked into a novel host via a redirect bounce;
    if approved, it joins ``approved``.
    """
    next_host = _hostname(next_url)
    if next_host is not None and next_host in approved:
        return None
    refusal = _egress_refusal(next_url, session_id)
    if refusal is None and next_host is not None:
        approved.add(next_host)
    return refusal


class WebFetchTool(BaseTool):
    """Retrieve readable text content from a web page via HTTP GET."""

    @property
    def name(self) -> str:
        return "web_fetch"

    def description(self) -> str:
        # BCG-composed from behavioral intent. Do NOT edit by referencing external
        # implementations -- recompose from the intent statement if a rewrite is needed.
        return (
            "Retrieve the readable text content of a web page at a given URL. "
            "HTML tags, scripts, and stylesheets are removed -- only visible text "
            "is returned. Supply an optional `prompt` to indicate which portion of "
            "the content is most relevant; the full extracted text is still returned "
            "and the prompt serves as a contextual annotation for the caller. Pages "
            "requiring JavaScript rendering, login authentication, or CAPTCHA "
            "validation are not supported."
        )

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "The web address to retrieve content from.",
                },
                "prompt": {
                    "type": "string",
                    "description": (
                        "Optional contextual hint indicating which part of the page "
                        "is most relevant to the current task."
                    ),
                },
            },
            "required": ["url"],
        }

    def non_path_class(self) -> str:
        return (
            "url is a network address governed by the EGRESS floor rather than the path "
            "floor; prompt is extraction instruction text"
        )

    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:  # noqa: ARG002
        url = params.get("url", "")
        if not isinstance(url, str) or not url.strip():
            return ValidationResult.fail("parameter 'url' must be a non-empty string")
        return ValidationResult.ok()

    def is_read_only(self, params: dict) -> bool:  # noqa: ARG002
        return True

    def is_concurrency_safe(self, params: dict) -> bool:  # noqa: ARG002
        return True

    def execute(self, params: dict, ctx: ToolContext) -> ToolResult:
        initial_url = params["url"].strip()
        # e1s-R3 [B]: the authoritative egress-enforcement key. With the call's
        # scope (egress.current_call) it lets the tool honor this call's grants.
        session_id = ctx.session_id

        verdict = validate_outbound_url(initial_url)
        if not verdict.ok():
            rejection = verdict.rejection
            if rejection is None:
                return ToolResult(
                    content="SSRF validation returned inconsistent state",
                    is_error=True,
                )
            return ToolResult(content=rejection.message, is_error=True)

        # Egress allowlist (confinement T1-d): SSRF first (above), allowlist
        # second. A novel host is refused here, before any network client opens.
        egress_refusal = _egress_refusal(initial_url, session_id)
        if egress_refusal is not None:
            return egress_refusal

        # The initial host has now been judged (and a once-grant for it spent) for
        # THIS fetch; a same-host redirect hop is not judged again (see
        # _follow_with_validation). The SSRF guard still runs on every hop.
        approved_hosts = {h for h in (_hostname(initial_url),) if h}

        try:
            with _build_client() as client:
                response, final_verdict = self._follow_with_validation(
                    client, initial_url, verdict, session_id, approved_hosts
                )
                if isinstance(response, ToolResult):
                    # An error surfaced inside the redirect loop (rejected
                    # target, redirect overflow, malformed Location).
                    return response
                content_type = response.headers.get("content-type", "")
                body = response.text
        except Exception as exc:
            return ToolResult(content=f"Fetch failed: {exc}", is_error=True)

        extracted = _extract_text(body, content_type)
        if response.status_code >= _ERROR_STATUS_FLOOR:
            return _http_error_result(response, extracted)
        if not extracted.strip():
            extracted = _NO_TEXT_NOTE
        # Whole: the dispatcher stores a long page first, then shows it (resultorder).
        return ToolResult(content=extracted)

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _follow_with_validation(
        self,
        client: httpx.Client,
        initial_url: str,
        initial_verdict: SsrfValidation,
        session_id: str | None = None,
        approved_hosts: set[str] | None = None,
    ):
        """Issue the GET, manually following redirects with per-hop SSRF validation.

        Returns ``(response, verdict)`` on success or ``(ToolResult, None)``
        when any redirect target fails validation or the redirect ceiling is
        exceeded. The caller is responsible for inspecting the first element
        and reacting accordingly.

        ``session_id`` (e1s-R3 [B]) is threaded into the per-hop egress check so a
        redirect target is evaluated against this session's grants -- but a redirect
        host is NOT a pointed host (the user pointed only at the initial URL and the
        gate minted no once-grant for hop targets), so an open-redirect to a novel
        host is refused at the hop and cannot ride the initial pointing.

        ``approved_hosts`` holds the hosts the egress policy already approved during
        THIS fetch (the caller seeds it with the initial host). A hop to one of them
        is not re-judged: a once-grant is spent on its first check, so re-judging a
        same-host redirect (/docs -> /docs/, http -> https) would refuse the very
        link the user pasted. A hop to any other host is judged and, if approved,
        joins the set. The per-hop SSRF check runs on every hop regardless.
        """
        approved = approved_hosts if approved_hosts is not None else set()
        current_url = initial_url
        current_verdict = initial_verdict

        for hop in range(_MAX_REDIRECTS + 1):
            ip_url, host_header = build_pinned_request(current_url, current_verdict)
            # R4-a: the pinned-IP URL deliberately strips the hostname from the
            # connection (anti-DNS-rebinding), but TLS then has no SNI and
            # validates the certificate against the bare IP -- every HTTPS
            # fetch fails (handshake_failure on SNI-required CDNs,
            # IP-mismatch verify errors elsewhere). sni_hostname restores the
            # real hostname for SNI + certificate validation while the socket
            # stays pinned to the verified IP. host_header is the bare parsed
            # hostname (never host:port). Inert on plain-http hops.
            response = client.get(
                ip_url,
                headers={"Host": host_header},
                extensions={"sni_hostname": host_header},
            )

            if response.status_code not in _REDIRECT_STATUSES:
                return response, current_verdict

            if hop >= _MAX_REDIRECTS:
                return _fetch_error(
                    f"Fetch failed: the server issued more than {_MAX_REDIRECTS} "
                    "redirects for this URL, which exceeds the per-request redirect "
                    "ceiling."
                )

            location = response.headers.get("Location") or response.headers.get("location")
            if not location:
                return _fetch_error(
                    "Fetch failed: the server returned a redirect status without a "
                    "Location header."
                )

            next_url = _resolve_next_url(current_url, location)
            next_verdict = validate_outbound_url(next_url)
            if not next_verdict.ok():
                return _redirect_ssrf_refusal(next_verdict)

            # Egress allowlist per hop (confinement T1-d): SSRF first (above),
            # allowlist second; hosts approved during this fetch pass.
            hop_egress_refusal = _hop_egress_refusal(next_url, session_id, approved)
            if hop_egress_refusal is not None:
                return hop_egress_refusal, None

            current_url = next_url
            current_verdict = next_verdict

        # Loop guard: should be unreachable because the ceiling branch above
        # already returns an explicit error when hop >= _MAX_REDIRECTS.
        return _fetch_error(
            "Fetch failed: redirect loop terminated without a final response."
        )
