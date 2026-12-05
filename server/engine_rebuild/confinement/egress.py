"""Deny-by-default egress host policy (spec §7; T1-d).

Allowlist sources: (1) the LIVE provider registry's base_url hosts (constructor-
injected -- the caller enumerates them from the capability layer, never a
hardcoded copy; spec §7); (2) loopback (HyperRelay's own server); (3) project
host-grants persisted in ONE human-readable JSON file (lifecycle: grows one
entry per user-approved host; user-editable/prunable; corrupt file => shrink to
seed, never fail-open).

Grant tiers (T1-e1 T1, rider 2 -- symmetric with GrantStore's once/session/
project reach tiers):
  * ``once``    -- single-shot, in-memory, consumed by the next ``verdict`` hit
                   for the exact host in that session. Kept for direct callers;
                   the Accept on a card now mints a CALL grant (below) instead.
  * ``session`` -- in-memory, lives for the process, keyed by session_id.
  * ``project`` -- persisted to the ONE host-grants JSON file, atomically
                   (tmp + os.replace), sharing GrantStore's JSON convention
                   (sorted keys, 2-space indent, trailing newline).

The once/session tiers are PROCESS-GLOBAL class state: ``_get_egress_policy``
builds a fresh ``EgressPolicy`` per call (the roster reload), so per-instance
memory would be lost between calls. Class-level state (guarded by one class
lock) means an in-memory grant recorded on one instance is visible to the next,
exactly as project grants outlive any instance via the file.

The persisted project-file read-modify-write is ALSO serialized by a
CLASS-level lock (``_file_lock``), not a per-instance one (T1-e1-R1 F1 fix):
every project-grant caller (``host_grant_policy()``, ``_get_egress_policy()``)
mints a FRESH ``EgressPolicy`` per call, so an instance-level lock would be
uncontended by construction under the real multithreaded server
(``ThreadingHTTPServer``) -- a grant-on-accept racing a panel revoke could lose
the revoke's write and silently RESURRECT a revoked host. ``_file_lock`` is
held across the full read -> mutate -> atomic-write critical section in
``verdict`` (project-tier check), ``grant_host``, ``revoke_host``, and
``live_hosts`` so no two instances can interleave a project-file transaction.

Pure verdicts: "allowed" | "novel" | "refused". CARDING a novel host is the GATE's
job (T1-c compose-order step 4) -- this module renders policy only. Composes with
the SSRF guard (private-IP denial + DNS-rebind pinning) -- two independent
gates, SSRF first. Concurrency: lock-guarded grant reads/writes (spec §13-6).

CALL GRANTS (webreach, 2026-11-14). A grant that answers ONE tool call -- the
user's Accept on a card ("yes once"), or the chat mode itself in auto and bypass
(the dispatcher seam, ``egress.seam_grant``, called by tool_dispatcher) -- is keyed by
(session, tool call id), never by host, so two parallel fetches of one site each
hold their own and neither can spend the other's. It lives exactly as long as
its call: ``call_scope`` (opened by the dispatcher around every tool call, and
read by the tool layer through ``current_call``) drops it on exit, whatever the
outcome. A mode grant (``any_novel_host``) lets the call reach a site that is
merely not on the allowlist, redirect hops included; it NEVER turns a
"refused" (a posture) into "allowed", and the SSRF guard is a separate floor.

POINTED SITES. A link the user pasted in their own message (with or without a
scheme, ``pointed_hosts``) marks its site "pointed" for the whole reply; it
mints no grant. Only the ``pointed_only`` posture reads it.
"""
from __future__ import annotations

import contextlib
import contextvars
import functools
import json
import logging
import os
import re
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import FrozenSet, Iterator, Optional
from urllib.parse import urlsplit

from server.engine_rebuild.confinement.security_settings import (
    EGRESS_NORMAL,
    EGRESS_OFF,
    EGRESS_POINTED_ONLY,
    live_settings as _live_settings,
)

logger = logging.getLogger(__name__)

_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})

# T1-e1s rider 4 (egress edition of reach.pointed_paths): extract the hostnames of
# the sites the USER named in their OWN turn text. Trailing punctuation and markup
# are stripped so `see https://docs.example/x.` yields the clean host.
# GENUINELY user-turn-scoped -- the sole caller passes
# SessionPermConfig.user_turn_text (= data['message'], the current human turn only;
# never chat history, tool results, or Team-Protocol peer text).
_SCHEME_RE = re.compile(r"https?://", re.IGNORECASE)
# Token boundaries: whitespace, quotes, angle/round/square/curly brackets, the
# backtick, comma, semicolon, pipe, backslash. A URL path can hold some of these,
# but only the HOST is read, and the host always ends before any of them.
_TOKEN_SPLIT_RE = re.compile(r"[\s\"'<>()\[\]{}`,;|\\]+")
# A schemeless site: dotted labels, a letters-only last label, an optional port,
# an optional path. No "@" (an email address is not a site), no leading dot.
_BARE_SITE_RE = re.compile(
    r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,24})\.?(?::\d{1,5})?(?:[/?#].*)?$",
    re.IGNORECASE,
)
_EDGE_PUNCT = ".,;:!?*_~"

# D3: the last labels a schemeless word must end in to count as a site. A SHORT
# list typed here, on purpose: nothing in the engine ships a public-suffix list
# (`rg -n "tld|public_suffix|TLD" server/engine_rebuild` found none), and the
# whole list would make every `notes.md` (Moldova), `run.sh` (St Helena) and
# `main.py` (Paraguay) a site; `in` and `ai` are left out too (`requirements.in`,
# `logo.ai` -- a `https://` link on them is still pointed). Anything not listed is NOT pointed, which fails
# closed: the card (manual modes) or the mode (auto, bypass) decides, and only the
# "only sites I point to" posture ever reads this. A link typed with `https://`
# is pointed whatever its ending. `test_site_tlds_exclude_file_extensions` is the
# parity test that keeps file endings out of this set.
SITE_TLDS = frozenset({
    "com", "org", "net", "edu", "gov", "mil", "int", "info", "biz", "io",
    "dev", "app", "co", "me", "xyz", "tech", "cloud", "site", "online", "blog",
    "news", "wiki", "page", "tv", "fm", "gg", "ly", "us", "uk", "ca", "au", "nz",
    "ie", "de", "fr", "es", "it", "nl", "be", "ch", "at", "se", "no", "dk", "fi",
    "is", "jp", "cn", "kr", "tw", "hk", "sg", "br", "mx", "ar", "za", "eu",
    "ru", "ua", "cz", "gr", "il", "tr", "id", "vn", "ph", "my", "th", "ac",
})

# A pasted message is read once; past this many distinct sites the rest are not
# pointed (fail closed: the card or the mode decides, never "allowed").
_MAX_POINTED_HOSTS = 200


def _token_host(token: str) -> str | None:
    """The folded host one message token points at, or None."""
    m = _SCHEME_RE.search(token)
    if m is not None:
        return _host_of(token[m.start():].rstrip(_EDGE_PUNCT))
    bare = token.strip(_EDGE_PUNCT)
    if "@" in bare or "://" in bare:
        return None
    sm = _BARE_SITE_RE.match(bare)
    if sm is None or sm.group(1).lower() not in SITE_TLDS:
        return None
    return _host_of("http://" + bare)


def pointed_hosts(user_text: str) -> frozenset[str]:
    """Folded hostnames of the sites the user names in *user_text* -- a link with
    a scheme (any host), or a schemeless `example.com/x` / `www.example.com` whose
    ending is in ``SITE_TLDS`` (D3). The set marks those sites "pointed" for the
    whole reply; it mints no grant (webreach D2). Never raises: a token that does
    not parse is skipped and the rest are read; past ``_MAX_POINTED_HOSTS`` the
    rest are not pointed. Empty text -> empty set."""
    if not user_text or not isinstance(user_text, str):
        return frozenset()
    out: set[str] = set()
    for token in _TOKEN_SPLIT_RE.split(user_text):
        if not token or "." not in token:
            continue
        try:
            host = _token_host(token)
        except Exception:
            host = None
        if host:
            out.add(host)
            if len(out) >= _MAX_POINTED_HOSTS:
                break
    return frozenset(out)


_VALID_HOST_SCOPES = frozenset({"once", "session", "project"})

# Bound the in-memory session/once host maps (T1-e1-R1 F3, rider-6-symmetric
# with grant_store._MAX_SESSIONS): each grows one KEY per session_id for the
# life of the process with no natural eviction otherwise. LRU-touch (F4) keeps
# an ACTIVE session's key at the back of insertion order so eviction reclaims
# the least-recently-used entry, not merely the oldest-inserted one.
_MAX_HOST_SESSIONS = 256


def fold_host(host) -> str | None:
    """THE one spelling of a host every egress decision compares (checklist item
    2): lower case, no trailing dot, an IDN host in its punycode form, and one
    leading ``www.`` dropped (``www.example.com`` and ``example.com`` are one
    site). None for an empty or unencodable host -- never a guess."""
    if not isinstance(host, str):
        return None
    h = host.strip().lower().rstrip(".")
    if not h:
        return None
    if not h.isascii():
        try:
            h = h.encode("idna").decode("ascii")
        except Exception:
            return None
    if h.startswith("www.") and "." in h[4:]:
        h = h[4:]
    return h


def host_of(url: str) -> str | None:
    """The folded host of *url* (port and userinfo dropped by ``urlsplit``)."""
    try:
        return fold_host(urlsplit(url).hostname)
    except Exception:
        return None


@dataclass(frozen=True)
class CallScope:
    """The tool call in progress on this task: its session, its grant key and the
    sites the user pointed at in this reply (read by the tool layer)."""
    session_id: str
    key: str
    pointed: frozenset


_CURRENT_CALL: contextvars.ContextVar = contextvars.ContextVar(
    "egress_current_call", default=None
)



_host_of = host_of   # the old private name, kept for this module's own callers

def current_call() -> Optional[CallScope]:
    """The call scope of the tool call running here, or None outside one. A
    context variable, so a tool run in a worker thread (``asyncio.to_thread``
    copies the context) sees its own call and never a sibling's."""
    return _CURRENT_CALL.get()


@contextlib.contextmanager
def call_scope(session_id: str, call_id: Optional[str],
               pointed: frozenset = frozenset()) -> Iterator[CallScope]:
    """Open the scope of ONE tool call. A call with no id gets a fresh unique key
    (never the host). On exit, every call grant this call held is dropped -- a
    grant dies with its call, however the call ended."""
    key = call_id if isinstance(call_id, str) and call_id else f"anon-{uuid.uuid4().hex}"
    try:
        hosts = frozenset(h for h in (fold_host(p) for p in (pointed or ())) if h)
    except Exception:
        hosts = frozenset()   # an unreadable pointed set points at nothing (fail closed)
    scope = CallScope(session_id=session_id or "", key=key, pointed=hosts)
    token = _CURRENT_CALL.set(scope)
    try:
        yield scope
    finally:
        _CURRENT_CALL.reset(token)
        EgressPolicy.drop_call(scope.session_id, key)


# Bound on live call grants (each normally lives milliseconds; the bound only
# matters if a scope never closed). Oldest dropped first.
_MAX_CALL_GRANTS = 1024


class EgressPolicy:
    # Process-global in-memory host grants (once/session), shared across the
    # per-call policy instances _get_egress_policy() constructs. project scope
    # is the persisted file; these two tiers are memory-only, cleared on restart.
    _mem_lock = threading.Lock()
    _session_hosts: dict[str, set[str]] = {}
    _once_hosts: dict[str, set[str]] = {}
    # (session_id, call key) -> [hosts granted to this call, any_novel_host]
    _call_grants: dict[tuple[str, str], list] = {}

    # CLASS-level lock serializing the persisted project-file read-modify-write
    # across ALL instances (T1-e1-R1 F1 fix). host_grant_policy() /
    # _get_egress_policy() mint a fresh EgressPolicy per call, so a
    # per-instance lock is uncontended by construction -- this is the lock
    # that actually prevents a grant-on-accept from racing a panel revoke.
    _file_lock = threading.Lock()

    def __init__(self, *, provider_hosts: FrozenSet[str], grant_file: Path) -> None:
        self._seed = {f for f in (fold_host(h) for h in provider_hosts) if f} | _LOOPBACK
        self._grant_file = Path(grant_file)

    # -- project-file persistence (persisted host grants) ---------------------

    def _granted(self) -> set[str]:
        try:
            data = json.loads(self._grant_file.read_text(encoding="utf-8"))
            hosts = data.get("hosts", [])
            return {f for f in (fold_host(h) for h in hosts) if f}
        except FileNotFoundError:
            return set()
        except Exception:
            logger.warning("egress grant file unreadable -- shrinking to seed (fail-safe)")
            return set()

    def _write_project(self, hosts: set[str]) -> None:
        """Atomic write (rider 2): tmp + os.replace, sharing GrantStore's JSON
        convention so a crash mid-write can never leave a truncated live file."""
        self._grant_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._grant_file.with_name(self._grant_file.name + ".tmp")
        from server.engine_rebuild.confinement.protected_integrity import write_json_trusted  # lazy: no load-time cycle
        write_json_trusted(self._grant_file, {"hosts": sorted(hosts)},  # pathfloors item 13
                           atomic=True, newline=True, tmp=tmp,
                           indent=2, ensure_ascii=False, sort_keys=True)

    # -- verdict --------------------------------------------------------------

    def verdict(
        self, url: str, session_id: Optional[str] = None, consume: bool = True,
        *, pointed=None, call_key: Optional[str] = None,
    ) -> str:
        """"allowed" | "novel" | "refused". ``session_id`` (optional) unlocks the in-memory
        once/session tiers for that session; without it only the seed + project
        grants are consulted (the historical signature -- unchanged callers).

        ``consume`` (e1s-R3 [B], default True -- back-compat with every existing
        ``verdict(url)`` / ``verdict(url, session_id)`` caller) controls whether a
        ``once``-tier hit is SPENT. The gate PEEKS at permission time with
        ``consume=False`` so a once-grant survives to the authoritative tool-layer
        enforcement; the tool layer calls with the default ``consume=True`` (the
        single-shot consume on the real fetch). Only the once-tier is affected --
        seed/project/session tiers are read-only regardless of ``consume``.

        E2-S3 POSTURE (design §2.5 / §5 R-6). ``"refused"`` is a THIRD token, not a
        rename of ``"novel"``: novel means "not on the allowlist, so ask", and the
        gate turns it into a card that bypass auto-proceeds. A posture refusal is
        not askable -- there is no card and no grant button -- so it needs its own
        word, and every consumer must handle it explicitly. (The consumer that
        matters is ``web_fetch._egress_refusal``, the authoritative single-shot
        enforcement: it tested ``== "novel"``, so a token it does not know would
        have sailed through it and fetched anyway.)

          * ``off``          -- every destination refused, INCLUDING the provider
                                seed and loopback. The seed exists so a MODEL TOOL
                                may reach a provider host; the chat-completion
                                transport never consults this policy at all, so the
                                user's own LLM is unaffected (pinned by test).
          * ``pointed_only`` -- a site the user did not point at in this reply is
                                refused, whatever tier would allow it (the tiers are
                                SUSPENDED, not revoked: nothing is deleted, so
                                restoring ``normal`` restores them). A pointed site
                                is judged by the ``normal`` rules below, so in the
                                manual modes it still asks (webreach D2: a pasted
                                link no longer skips the card).
          * ``normal``       -- the tiers below.

        ``pointed`` is this reply's pointed sites; ``call_key`` names the tool call
        whose call grants apply. Both default to the running ``call_scope`` (the
        tool layer), when its session matches; with neither, nothing is pointed
        and no call grant applies (fail closed).

        A refusal never CONSUMES a once-grant: spending a grant on a request that
        was refused anyway would silently cost the user a grant they never used.
        """
        posture = _live_settings().egress_posture
        scope = current_call()
        if scope is not None and scope.session_id != (session_id or ""):
            scope = None
        if pointed is None:
            pointed = scope.pointed if scope is not None else frozenset()
        if call_key is None and scope is not None:
            call_key = scope.key
        host = _host_of(url)
        if host is None:
            # Unparseable is never silently allowed -- and under a stricter posture
            # it is refused outright rather than left askable.
            return "novel" if posture == EGRESS_NORMAL else "refused"
        if posture == EGRESS_OFF:
            return "refused"
        if posture == EGRESS_POINTED_ONLY and host not in {fold_host(p) for p in pointed}:
            return "refused"
        with EgressPolicy._file_lock:
            if host in self._seed or host in self._granted():
                return "allowed"
        with EgressPolicy._mem_lock:
            if call_key is not None:
                grant = EgressPolicy._call_grants.get((session_id or "", call_key))
                if grant is not None and (host in grant[0] or grant[1]):
                    return "allowed"
            if session_id is None:
                return "novel"
            if host in EgressPolicy._session_hosts.get(session_id, ()):
                EgressPolicy._touch_mem_locked(EgressPolicy._session_hosts, session_id)
                return "allowed"
            once = EgressPolicy._once_hosts.get(session_id)
            if once and host in once:
                if consume:
                    once.discard(host)  # single-shot: consume on hit (peek does not)
                EgressPolicy._touch_mem_locked(EgressPolicy._once_hosts, session_id)
                return "allowed"
        # Here the posture is normal, or pointed_only with a pointed site: askable.
        return "novel"

    # -- call grants (one tool call; webreach D1 + D2) -------------------------

    @classmethod
    def grant_call(cls, session_id: Optional[str], call_key: str, *,
                   host: Optional[str] = None, any_novel_host: bool = False) -> None:
        """Grant ONE tool call: ``host`` (the user's Accept on that call's card)
        and/or ``any_novel_host`` (the chat mode approved the call with no card:
        auto, bypass). Keyed by (session, call), never by host; dropped when the
        call's ``call_scope`` closes. Neither lifts a posture refusal."""
        if not call_key:
            raise ValueError("a call grant needs the call's key")
        folded = fold_host(host) if host else None
        with cls._mem_lock:
            grant = cls._call_grants.setdefault((session_id or "", call_key), [set(), False])
            if folded:
                grant[0].add(folded)
            grant[1] = grant[1] or bool(any_novel_host)
            while len(cls._call_grants) > _MAX_CALL_GRANTS:
                del cls._call_grants[next(iter(cls._call_grants))]

    @classmethod
    def drop_call(cls, session_id: Optional[str], call_key: str) -> None:
        """Drop every grant one call held (its scope closed)."""
        with cls._mem_lock:
            cls._call_grants.pop((session_id or "", call_key), None)

    @classmethod
    def live_call_grants(cls, session_id: Optional[str] = None) -> int:
        """How many call grants are live (for one session, or all)."""
        with cls._mem_lock:
            if session_id is None:
                return len(cls._call_grants)
            return sum(1 for k in cls._call_grants if k[0] == session_id)

    # -- grants (once/session in-memory; project persisted) -------------------

    def grant_host(
        self, host: str, *, session_id: Optional[str] = None, scope: str = "project"
    ) -> None:
        if scope not in _VALID_HOST_SCOPES:
            raise ValueError(
                f"invalid host-grant scope: {scope!r} (must be one of {sorted(_VALID_HOST_SCOPES)})"
            )
        host = fold_host(host) or host.lower()
        if scope == "project":
            with EgressPolicy._file_lock:
                hosts = self._granted()
                hosts.add(host)
                self._write_project(hosts)
        else:  # once | session -- process-global in-memory tier
            with EgressPolicy._mem_lock:
                tier = (
                    EgressPolicy._session_hosts if scope == "session"
                    else EgressPolicy._once_hosts
                )
                key = session_id or ""
                tier.setdefault(key, set()).add(host)
                EgressPolicy._touch_mem_locked(tier, key)      # F4: grant = active
                EgressPolicy._evict_mem_over_cap_locked()      # F3: enforce the bound

    def revoke_host(
        self, host: str, *, session_id: Optional[str] = None, scope: str = "project"
    ) -> None:
        if scope not in _VALID_HOST_SCOPES:
            raise ValueError(
                f"invalid host-grant scope: {scope!r} (must be one of {sorted(_VALID_HOST_SCOPES)})"
            )
        host = fold_host(host) or host.lower()
        if scope == "project":
            with EgressPolicy._file_lock:
                hosts = self._granted()
                if host in hosts:
                    hosts.discard(host)
                    self._write_project(hosts)
        else:
            with EgressPolicy._mem_lock:
                tier = (
                    EgressPolicy._session_hosts if scope == "session"
                    else EgressPolicy._once_hosts
                )
                tier.get(session_id or "", set()).discard(host)

    def live_hosts(self, session_id: Optional[str] = None) -> list[dict]:
        """USER-granted hosts as ONE surface (rider 1): project grants (file) +
        this session's in-memory once/session grants. The seed (provider hosts +
        loopback) is NOT a grant and is never listed -- it cannot be revoked."""
        out: list[dict] = []
        with EgressPolicy._file_lock:
            for h in sorted(self._granted()):
                out.append({"host": h, "scope": "project"})
        if session_id is not None:
            with EgressPolicy._mem_lock:
                for h in sorted(EgressPolicy._session_hosts.get(session_id, ())):
                    out.append({"host": h, "scope": "session"})
                for h in sorted(EgressPolicy._once_hosts.get(session_id, ())):
                    out.append({"host": h, "scope": "once"})
        return out

    @staticmethod
    def _touch_mem_locked(m: dict, key: str) -> None:
        """Move ``key`` to the end of ``m``'s insertion order (LRU-touch, F4).
        Caller holds ``_mem_lock``. No-op if the key is absent."""
        if key in m:
            m[key] = m.pop(key)

    @classmethod
    def _evict_mem_over_cap_locked(cls) -> None:
        """Drop the least-recently-used session key once either in-memory host
        map exceeds the cap (F3 bound; F4 makes it LRU, not pure FIFO-by-
        insertion). Caller holds ``_mem_lock``."""
        for m in (cls._session_hosts, cls._once_hosts):
            while len(m) > _MAX_HOST_SESSIONS:
                del m[next(iter(m))]

    @classmethod
    def _reset_mem_for_tests(cls) -> None:
        """Drop the process-global in-memory host tiers. Test-only hook."""
        with cls._mem_lock:
            cls._session_hosts = {}
            cls._once_hosts = {}
            cls._call_grants = {}


def host_grant_policy() -> EgressPolicy:
    """An EgressPolicy bound to the LIVE relay host-grant file, for grant
    application / listing / revocation (the accept-branch + the grants route).

    The provider seed is omitted on purpose -- grant ops never consult it, and
    ``live_hosts`` must not surface seed hosts as revocable grants. The in-memory
    once/session tiers are process-global class state, so any instance shares
    them. project persistence needs the correct file: resolved under the relay
    dir (``<relay>/egress/host-grants.json``), symmetric with the path-grants
    file under ``<relay>/confinement/``. Falls back to a ``relay/``-relative path
    pre-bind (tests / early bootstrap), never actually written before the server
    binds the relay dir.
    """
    try:
        from server.routes.shared_state import state
        relay = getattr(state, "relay_dir", "") or ""
    except Exception:
        relay = ""
    base = Path(relay) if relay else Path("relay")
    return EgressPolicy(
        provider_hosts=frozenset(), grant_file=base / "egress" / "host-grants.json"
    )


# -- the dispatcher seam (webreach D1 + D2; used by tool_dispatcher, agent_runner) --


def egress_inputs(tool_name: str, params: dict):
    """(egress policy, fetch url) for a web tool -- every tool whose tier is
    one of ``mode_policy.WEB_REACH_TIERS``, never a list of names, so a web tool added
    later meets the same gate step and the same seam (webreach edge 7). (None, None) otherwise."""
    from server.engine_rebuild.mode_policy import WEB_REACH_TIERS, tool_tier

    if tool_tier(tool_name) not in WEB_REACH_TIERS:
        return None, None
    try:
        from server.engine_rebuild.tools.web_fetch import _get_egress_policy
        policy = _get_egress_policy()
    except Exception:
        policy = None
    url = params.get("url")
    return policy, (url.strip() if isinstance(url, str) and url.strip() else None)


def seam_grant(session_id: str, gated, decision) -> None:
    """webreach D1 -- ONE decision for every web tool. When the gate raised an
    egress card and the live mode (after the reviewer) approved the call with no
    card -- auto, bypass -- grant THIS call, so the tool layer's own check agrees
    with the decision instead of refusing it a second time. Keyed by the call
    (``call_scope``), never the host; dies with the call. A posture refusal, the
    SSRF guard and every BLOCK are untouched: this runs only on a decision that is
    already SAFE_AUTO, and a call grant never lifts a "refused"."""
    from server.engine_rebuild.permission_engine import PermissionTier

    if not (gated.tier is PermissionTier.ASK_USER and gated.card_kind == "egress"
            and decision.tier is PermissionTier.SAFE_AUTO):
        return
    try:
        scope = current_call()
        if scope is not None:
            EgressPolicy.grant_call(session_id, scope.key,
                                    host=gated.resolved_path, any_novel_host=True)
    except Exception:
        logger.warning("egress seam grant failed; the tool layer will refuse", exc_info=True)


def in_call_scope(fn):
    """Run each dispatch inside its own ``call_scope`` (webreach D2): the scope
    carries the call's grant key and this reply's pointed sites to the tool layer,
    and drops the call's grants when the call ends, however it ends (a return, a
    raise, a cancel)."""
    @functools.wraps(fn)
    async def _scoped(tool_use, ctx, registry, permission_engine, *args, **kwargs):
        with call_scope(ctx.session_id, tool_use.tool_use_id,
                        getattr(permission_engine, "pointed_hosts", frozenset())):
            return await fn(tool_use, ctx, registry, permission_engine, *args, **kwargs)
    return _scoped


def drop_call_quietly(session_id: str, call_key: str) -> None:
    """Drop a call's grants, best-effort: a failure leaves at most one grant the
    bounded table ages out, and must not corrupt a result the user approved."""
    try:
        EgressPolicy.drop_call(session_id, call_key)
    except Exception:
        logger.warning("call-grant drop failed", exc_info=True)


# -- refusal texts, true in every chat mode (webreach D4; used by web tools) --


def display_host(url: str) -> str:
    """The host a refusal names: as the request spelled it, or the raw url."""
    try:
        return urlsplit(url).hostname or url
    except ValueError:
        return url


def posture_refusal_text(host: str) -> str:
    """The posture refusal, naming the rule that refused it. No switch is named
    (the e2-s3 non-oracle rule): the text lands in model-readable history."""
    if _live_settings().egress_posture == EGRESS_POINTED_ONLY:
        rule = (f"this project only lets the AI's web tools reach sites the user names "
                f"in their own message, and '{host}' is not one the user named in this "
                "message")
    else:
        rule = (f"outbound requests by the AI's web tools are turned off for this "
                f"project, so '{host}' cannot be fetched")
    return (
        f"Fetch refused: {rule}. This is a project-wide policy, not a judgement about "
        "this address, and no approval prompt will appear for it in any chat mode. "
        "Proceed another way or report to the user that the fetch could not be made."
    )


def novel_refusal_text(host: str, session_id: str | None) -> str:
    """The not-on-the-allowlist refusal, true in the mode this call runs in: only
    the modes that ask before a web fetch promise a prompt."""
    from server.engine_rebuild import mode_state
    from server.engine_rebuild.mode_policy import Tier, approval_posture

    mode = mode_state.get_mode(session_id or "")
    head = (
        f"Fetch refused: the site '{host}' is not on this project's site allowlist and "
        "this request carried no approval for it. Loopback and private or internal "
        "addresses are refused separately by the SSRF guard and cannot be fetched by "
        "this tool at all, allowlist or not. "
    )
    if approval_posture(mode, Tier.NET_FETCH) == "card":  # web fetch's own tier (fix1 F3)
        return head + (
            "If the site was reached through a redirect, fetch it directly: in this "
            "chat mode a fetch of a new site asks the user first, and the user can "
            "approve it once or for this site from now on."
        )
    return head + (
        f"In this chat mode ('{mode}') a fetch of a new site runs without asking, so no "
        "approval prompt will appear. Fetch the site directly; if it is refused again, "
        "report to the user that it could not be reached."
    )
