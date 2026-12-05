"""phonelink -- what step 5 of the Tailscale guide says about the phone address.

Plan ``docs/PLANS/done/ide-phone/2026-09-22-phonelink-the-phone-address-says-bookmark-me.md``.
The person bookmarks the address once. This module answers three questions the
guide puts beside it, for a caller at this PC only (``PhoneMode.state``):

* **When was it made?** (D2, D3) -- ``address_made_at``: the moment the address
  under this key was first built, or the moment the computer's name changed.
  None for a key made before this was tracked, and the page says exactly that.
* **Is the bookmark stale?** (D4) -- ``address_changed``: the address is built
  from the computer's current Tailscale name (or address); if that is not the
  one the address was first built from, the bookmark on the phone points at a
  name that no longer answers. It clears by itself the moment a phone comes in
  BY THE NEW NAME -- the ``Host`` it asked for is the proof the new bookmark
  exists (``note_host``). A name changed back clears it too.
* **Is the phone open on the IDE now?** (D6) -- ``open_now``: the last admitted
  request from another device (``server/phonearrival.py``) is under
  ``OPEN_WINDOW_SEC`` old. ``signed_in_until`` is that time plus the cookie's
  30 days, because every admitted request renews the cookie.

WHAT IS STORED, AND WHERE
-------------------------
On disk, in the key's own record (``server/phonekey.py``, ``phone-key.meta``):
epoch-ms times and KEYED HASHES of names (``fingerprint``) -- never a name,
never the key. In memory, on the gate: this PC's current Tailscale name
(``remember_own_name``, set by ``PhoneMode.urls`` exactly like the PC's own
addresses) and the last current name a phone came in by. Both are this PC's
name, never anything about the phone.

**Nothing here raises.** It runs on the status read and inside the gate.
"""

from __future__ import annotations

import hashlib
import hmac
import urllib.parse

from server.phonepresence import SESSION_MAX_AGE_SEC

#: The phone counts as "open" while its last request is younger than this. An
#: open page asks every two seconds, so a gap this long means it is closed or
#: hidden (a hidden phone page stops asking).
OPEN_WINDOW_SEC = 45

#: What a caller that is not at this PC is told: nothing.
NOT_LINKED = {"open_now": False, "key_made_at": None, "address_made_at": None,
              "address_changed": False, "signed_in_until": None}

#: The label a name's fingerprint is hashed from. Never a secret.
NAME_LABEL = "hyperrelay-phone-address-v1|"


def normalise(name):
    """A host name as compared here: lower case, no port, no brackets, no trailing dot."""
    text = str(name or "").strip().lower()
    return text.strip("[]").rstrip(".")


def fingerprint(token, name):
    """A keyed hash of ``name``. It tells two names apart; it never gives one back."""
    key = str(token).encode("utf-8")
    return hmac.new(key, (NAME_LABEL + normalise(name)).encode("utf-8"),
                    hashlib.sha256).hexdigest()[:32]


def host_of(url):
    """The host an address is built on, normalised; "" when there is none."""
    try:
        return normalise(urllib.parse.urlsplit(str(url or "")).hostname or "")
    except ValueError:
        return ""


def remember_own_name(gate, name):
    """The server built the phone address on ``name``: it is this PC's current name."""
    if gate is not None:
        gate.own_name = normalise(name)


def note_host(handler, gate):
    """An admitted request from another device: did it ask for the CURRENT name?

    Never raises. Keeps nothing but this PC's own name, and only when they match.
    """
    try:
        current = getattr(gate, "own_name", "")
        asked = (handler.headers.get("Host") or "") if current else ""
        host = asked.rsplit(":", 1)[0] if asked.count(":") == 1 else asked
        if current and normalise(host) == current:
            gate.came_by_name = current
    except Exception:                            # noqa: BLE001 - see docstring
        return


def _as_ms(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def address_facts(store, token, name, came_by, now_ms):
    """``key_made_at``, ``address_made_at`` and ``address_changed`` for the
    address built on ``name`` under ``token``; ``came_by`` is the current name a
    phone last came in by ("" if none). Updates the key's record when the
    answer moved. Never raises."""
    try:
        return _facts(store, token, name, came_by, now_ms)
    except Exception:                            # noqa: BLE001 - see docstring
        return {"key_made_at": None, "address_made_at": None, "address_changed": False}


def _facts(store, token, name, came_by, now_ms):
    meta = store.read_meta(token)
    minted = _as_ms(meta.get("minted_at"))
    out = {"key_made_at": minted, "address_made_at": None, "address_changed": False}
    if not token or not normalise(name):
        return out
    live = fingerprint(token, name)
    built = meta.get("address_for")
    record = dict(meta)
    if not built:
        record.update(address_for=live, address_made_at=now_ms if minted else None)
    elif built != live and came_by and fingerprint(token, came_by) == live:
        since = meta.get("renamed_at") if meta.get("renamed_for") == live else now_ms
        record.update(address_for=live, address_made_at=_as_ms(since))
    elif built != live and meta.get("renamed_for") != live:
        record.update(renamed_for=live, renamed_at=now_ms)
    if record.get("address_for") == live:
        record.pop("renamed_for", None)
        record.pop("renamed_at", None)
    if record != meta:
        store.write_meta(token, record)
    changed = record.get("address_for") != live
    out["address_changed"] = changed
    out["address_made_at"] = _as_ms(record.get("renamed_at" if changed else "address_made_at"))
    return out


def link_state(seen, facts, now_ms):
    """What step 5 renders, from the arrival times and the address facts."""
    last = _as_ms((seen or {}).get("last_seen_at"))
    signed_in = _as_ms((seen or {}).get("signed_in_at"))
    state = dict(NOT_LINKED)
    state.update({k: facts.get(k, state[k]) for k in
                  ("key_made_at", "address_made_at", "address_changed")})
    if last is not None:
        state["open_now"] = 0 <= now_ms - last < OPEN_WINDOW_SEC * 1000
        if signed_in is not None:
            state["signed_in_until"] = last + SESSION_MAX_AGE_SEC * 1000
    return state


def link_for(store, gate, seen, anywhere_url, now_ms):
    """``phone_link`` for a caller at this PC, for the address ``anywhere_url``."""
    token = getattr(gate, "token", None)
    facts = address_facts(store, token, host_of(anywhere_url),
                          getattr(gate, "came_by_name", ""), now_ms)
    return link_state(seen, facts, now_ms)
