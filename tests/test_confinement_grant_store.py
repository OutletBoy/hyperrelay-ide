import json
import tempfile
import threading
from pathlib import Path

import pytest

from server.engine_rebuild.confinement.grant_store import GrantStore


@pytest.fixture()
def gf():
    return Path(tempfile.mkdtemp()) / "confinement-grants.json"


def _canonical(p):  # tests use plain absolute strings; the store never resolves
    return str(Path(p))


def test_session_grant_and_containment(gf):
    s = GrantStore(project_file=gf)
    s.grant(_canonical("/w/proj"), "sess1", "session")
    assert s.is_granted(_canonical("/w/proj/sub/file.py"), "sess1") is True
    assert s.is_granted(_canonical("/w/other/file.py"), "sess1") is False
    assert s.is_granted(_canonical("/w/proj/x"), "sess2") is False  # session-scoped


def test_once_grant_is_single_shot(gf):
    s = GrantStore(project_file=gf)
    s.grant(_canonical("/w/one.txt"), "sess1", "once")
    assert s.is_granted(_canonical("/w/one.txt"), "sess1") is True
    assert s.is_granted(_canonical("/w/one.txt"), "sess1") is False  # consumed


def test_project_grant_persists_across_instances(gf):
    GrantStore(project_file=gf).grant(_canonical("/w/shared"), "sess1", "project")
    s2 = GrantStore(project_file=gf)
    assert s2.is_granted(_canonical("/w/shared/deep/x"), "ANY_SESSION") is True


def test_session_map_bounded_evicts_least_recently_used(gf):
    """Rider 6 + T1-e1-R1 F4: the in-memory session map is BOUNDED and evicts
    by LRU, not pure insertion-order FIFO -- touching a session (grant, or a
    successful is_granted hit) marks it recently-used so an ACTIVE session
    survives while a genuinely idle one is reclaimed first. (Flipped from the
    old pure-FIFO contract per F4: FIFO evicted the longest-lived/often-CURRENT
    session first, silently vanishing the headline remembered-grant mid-session.)
    """
    s = GrantStore(project_file=gf, max_sessions=3)
    for i in range(3):
        s.grant(_canonical(f"/w/p{i}"), f"sess{i}", "session")
    # Touch sess0 (still active) -- moves it to the back of the eviction order,
    # ahead of sess1/sess2 which are not touched again.
    assert s.is_granted(_canonical("/w/p0/x"), "sess0") is True
    # A new session pushes the map over cap; the LEAST recently used (sess1,
    # never touched since insertion) must be evicted -- NOT the touched sess0.
    s.grant(_canonical("/w/p3"), "sess3", "session")
    assert len(s._session) == 3
    assert s.is_granted(_canonical("/w/p1/x"), "sess1") is False   # evicted (LRU)
    assert s.is_granted(_canonical("/w/p0/x"), "sess0") is True    # survived (touched)
    assert s.is_granted(_canonical("/w/p3/x"), "sess3") is True    # newest kept


def test_old_but_active_session_survives_256_newer_sessions(gf):
    """T1-e1-R1 F4: an old session that stays ACTIVE (touched mid-stream) must
    survive a flood of 256+ newer sessions -- the headline remembered-grant
    bug this fix closes (FIFO evicted the longest-lived/often-current session
    first regardless of liveness)."""
    s = GrantStore(project_file=gf)  # default cap 256
    s.grant(_canonical("/w/old"), "old-sess", "session")
    for i in range(128):
        s.grant(_canonical(f"/w/p{i}"), f"sess{i}", "session")
    assert s.is_granted(_canonical("/w/old/x"), "old-sess") is True  # touch -- refresh recency
    for i in range(128, 260):
        s.grant(_canonical(f"/w/p{i}"), f"sess{i}", "session")
    # 261 distinct sessions pushed through a 256 cap -- some evicted, but
    # old-sess (touched mid-stream) must not be among them.
    assert s.is_granted(_canonical("/w/old/x"), "old-sess") is True
    assert len(s._session) == 256


def test_once_map_bounded_evicts_oldest(gf):
    s = GrantStore(project_file=gf, max_sessions=2)
    for i in range(4):
        s.grant(_canonical(f"/w/o{i}"), f"sess{i}", "once")
    assert len(s._once) == 2


def test_revoke(gf):
    s = GrantStore(project_file=gf)
    s.grant(_canonical("/w/p"), "sess1", "project")
    s.revoke(_canonical("/w/p"), "sess1", "project")
    assert s.is_granted(_canonical("/w/p/x"), "sess1") is False


def test_live_grants_lists_all_scopes(gf):
    s = GrantStore(project_file=gf)
    s.grant(_canonical("/w/a"), "sess1", "session")
    s.grant(_canonical("/w/b"), "sess1", "project")
    entries = s.live_grants("sess1")
    assert {e["scope"] for e in entries} == {"session", "project"}
    assert all("path" in e for e in entries)


def test_corrupt_project_file_fails_safe_to_seedless(gf):
    gf.parent.mkdir(parents=True, exist_ok=True)
    gf.write_text("{broken", encoding="utf-8")
    s = GrantStore(project_file=gf)
    assert s.is_granted(_canonical("/w/anything"), "sess1") is False  # shrink, never fail-open


def test_invalid_scope_raises(gf):
    s = GrantStore(project_file=gf)
    with pytest.raises(ValueError):
        s.grant(_canonical("/w/x"), "sess1", "forever")


def test_concurrent_grant_and_check_no_torn_reads(gf):
    # spec 13-6: a grant landing mid-flight yields a consistent bool, never an exception.
    s = GrantStore(project_file=gf)
    errors = []
    def writer():
        for i in range(200):
            s.grant(_canonical(f"/w/dir{i}"), "sess1", "session")
    def reader():
        try:
            for i in range(200):
                r = s.is_granted(_canonical(f"/w/dir{i}/f"), "sess1")
                assert r in (True, False)
        except Exception as e:
            errors.append(e)
    ts = [threading.Thread(target=writer)] + [threading.Thread(target=reader) for _ in range(4)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert errors == []


def test_session_origin_precedence_button_never_downgraded(tmp_path):
    # T1-e1 smoke re-run finding: seed_pointed_grants re-seeds on every turn, so a
    # path granted via a scope BUTTON must not have its provenance silently
    # rewritten to user_pointed by a later text mention. The reverse (a deliberate
    # button click re-marking a previously-pointed path) IS allowed.
    from server.engine_rebuild.confinement.grant_store import GrantStore

    s = GrantStore(project_file=tmp_path / "path-grants.json")
    p = str(tmp_path / "outside" / "a.txt")

    # button first, text mention later -> origin stays scope_button
    s.grant(p, "sid1", "session")                          # default origin
    s.grant(p, "sid1", "session", origin="user_pointed")   # later turn text
    assert s._session["sid1"][p] == "scope_button"

    # pointed first, button later -> upgraded to scope_button (stronger act)
    s.grant(p, "sid2", "session", origin="user_pointed")
    assert s._session["sid2"][p] == "user_pointed"
    s.grant(p, "sid2", "session")
    assert s._session["sid2"][p] == "scope_button"


# --- copy pass 2026-07-25: granted_origin, the PURE provenance lookup --------
#
# The approval card's granted-location reason now names WHY the location is
# granted ("you named this" vs "you allowed earlier"). That label needs the
# grant's ORIGIN, and it must be readable WITHOUT spending the grant -- drawing
# a label is a read. `_match_locked` is the shared, mutation-free matcher both
# `is_granted` and `granted_origin` run on, so the two can never disagree about
# WHICH grant matched while disagreeing about whether to consume it.


def test_granted_origin_reports_the_stored_provenance(gf):
    s = GrantStore(project_file=gf)
    s.grant(_canonical("/w/named"), "sess1", "session", origin="user_pointed")
    s.grant(_canonical("/w/clicked"), "sess1", "session")
    assert s.granted_origin(_canonical("/w/named"), "sess1") == "user_pointed"
    assert s.granted_origin(_canonical("/w/clicked"), "sess1") == "scope_button"
    assert s.granted_origin(_canonical("/w/ungranted"), "sess1") is None


def test_granted_origin_resolves_a_SUBPATH_match(gf):
    """The label must survive containment matching. A grant on a DIRECTORY
    authorizes every file under it (`is_under`), and the card for that file has
    to name the directory grant's origin -- a lookup that only matched exact
    paths would fall back to the wrong label on the common case."""
    s = GrantStore(project_file=gf)
    s.grant(_canonical("/w/proj"), "sess1", "session", origin="user_pointed")
    assert s.is_granted(_canonical("/w/proj/deep/file.py"), "sess1") is True
    assert s.granted_origin(_canonical("/w/proj/deep/file.py"), "sess1") == "user_pointed"


def test_granted_origin_does_not_consume_a_once_grant(gf):
    """THE SIDE-EFFECT REGRESSION. A naive `granted_origin` that delegates to
    `is_granted` for matching passes every other assertion in this file and
    fails here on the SECOND call: reading a label would have spent the user's
    single-shot grant, and the write it was granted for would then be refused.
    A read must never be a consumption."""
    s = GrantStore(project_file=gf)
    s.grant(_canonical("/w/one.txt"), "sess1", "once")
    assert s.granted_origin(_canonical("/w/one.txt"), "sess1") == "scope_button"
    assert s.granted_origin(_canonical("/w/one.txt"), "sess1") == "scope_button"
    assert s.is_granted(_canonical("/w/one.txt"), "sess1") is True   # still unspent
    assert s.is_granted(_canonical("/w/one.txt"), "sess1") is False  # NOW consumed


def test_granted_origin_does_not_LRU_touch_the_session_map(gf):
    """`_touch_locked` moves a session to the END of insertion order and
    `_evict_over_cap_locked` evicts from the FRONT, so a TOUCHING origin lookup
    would extend a permission's lifetime -- and protect its grants from
    eviction -- merely because a card drew a label. Asserted on the map's ORDER
    rather than on an eviction outcome, because order is the mechanism and the
    eviction is only its visible consequence over the cap."""
    s = GrantStore(project_file=gf)
    s.grant(_canonical("/w/a"), "sessA", "session")
    s.grant(_canonical("/w/b"), "sessB", "session")
    assert list(s._session) == ["sessA", "sessB"]
    s.granted_origin(_canonical("/w/a"), "sessA")
    assert list(s._session) == ["sessA", "sessB"], "a label lookup re-ordered the LRU"
    # ... while a real is_granted hit still DOES touch (the F4 contract is intact).
    s.is_granted(_canonical("/w/a/x"), "sessA")
    assert list(s._session) == ["sessB", "sessA"]


def test_is_granted_prefers_ONCE_over_a_matching_session_grant(gf):
    """Behaviour-preservation edge for the `_match_locked` extraction. Today's
    order checks `once` (grant_store.py once-branch) BEFORE `session`, so a path
    matching BOTH hits the once-grant and CONSUMES it. A restructured matcher
    that returned the session hit first would leave the once-grant unspent, and
    that leftover could authorize a LATER matching action -- a silent behaviour
    change nothing else in this suite asserts by name."""
    s = GrantStore(project_file=gf)
    s.grant(_canonical("/w/both"), "sess1", "once")
    s.grant(_canonical("/w/both"), "sess1", "session")
    assert s.is_granted(_canonical("/w/both/x"), "sess1") is True
    assert s._once["sess1"] == set(), "the once-grant was not consumed -- once must win"


def test_match_locked_is_pure(gf):
    """The extracted matcher itself: one matching loop, zero bookkeeping. Both
    public callers depend on this -- `is_granted` adds the mutations back at its
    own level, `granted_origin` adds none."""
    s = GrantStore(project_file=gf)
    s.grant(_canonical("/w/one.txt"), "sess1", "once")
    s.grant(_canonical("/w/p"), "sess2", "session", origin="user_pointed")
    before_once = {k: set(v) for k, v in s._once.items()}
    before_order = list(s._session)

    assert s._match_locked(_canonical("/w/one.txt"), "sess1")[0] == "once"
    assert s._match_locked(_canonical("/w/p/x"), "sess2") == (
        "session", _canonical("/w/p"), "user_pointed"
    )
    assert s._match_locked(_canonical("/w/nothing"), "sess1") is None

    assert {k: set(v) for k, v in s._once.items()} == before_once
    assert list(s._session) == before_order


def test_user_pointed_origin_is_rejected_on_non_session_scopes(gf):
    """GUARD (Helper finding 2026-07-25): the permission engine's None-fallback
    labels a consumed once-grant "you allowed earlier" BECAUSE a once-grant can
    only ever be button-originated. Until this guard, that invariant was held by
    call-site discipline alone -- grant() silently DROPPED origin on the once and
    project branches, so a future caller minting grant(scope="once",
    origin="user_pointed") would produce a consent surface asserting a
    scope-button consent the user never gave, with no error anywhere. Rejecting
    the combination makes the invariant structural, the same move _match_locked
    made for purity."""
    s = GrantStore(project_file=gf)
    with pytest.raises(ValueError, match="user_pointed"):
        s.grant(_canonical("/w/a"), "sess1", "once", origin="user_pointed")
    with pytest.raises(ValueError, match="user_pointed"):
        s.grant(_canonical("/w/a"), "sess1", "project", origin="user_pointed")
    # the one legitimate carrier is unaffected
    s.grant(_canonical("/w/a"), "sess1", "session", origin="user_pointed")
    assert s.granted_origin(_canonical("/w/a"), "sess1") == "user_pointed"
