"""makeup_write's soul and dreams half (persona c1): one section at a time, or the whole.

Actions: ``add_section``, ``edit_section``, ``delete_section`` (persona/sections.py does
the cutting, byte for byte) and ``replace`` (the whole document; ``edit_soul`` and
``edit_dreams`` are its names from before c1, still accepted, never offered).

F9 (persona b1 fix1), closed here: every write holds ``makeup/store.lock_for(<file>)`` --
the lock the Dreams append takes -- and a section change is applied to the file AS IT IS
under that lock, so an append made meanwhile survives. The question card stamps what it
showed (the file's path, and the section's text or the whole file's hash); the write
refuses when that changed since, never writing over it: a ``replace`` whose file changed,
a section someone edited, a profile now using another persona. Without a card (auto and
bypass ask nothing) there is no stamp and the write applies to the file as it stands.

read_hash (fix1, R3): the model is given a short hash of the whole document with it (the
prompt section, makeup/sections.py) and in each answer here; sent back, it is checked
before the card and again under the lock, in every mode, so a change made since the model
read the document -- an append, another seat's write -- is refused, never written over.

Guide: docs/Master-Project-Guide/rebuild/backend/prompt/makeup.md
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

from server.engine_rebuild.edit_log_store_record import record_store_edit
from server.engine_rebuild.makeup import store as _store
from server.engine_rebuild.makeup.guard import refusal_for
from server.engine_rebuild.makeup.sections import doc_owner
from server.engine_rebuild.persona import sections as _sec

SECTION_ACTIONS = ("add_section", "edit_section", "delete_section")
DOC_ACTIONS = SECTION_ACTIONS + ("replace",)
LEGACY_DOC_ACTIONS = {"edit_soul": "soul", "edit_dreams": "dreams"}   # replace, before c1
TEXT_PARAMS = ("document", "heading", "new_heading", "after", "read_hash")
_HASH_OK = re.compile(r"[0-9a-fA-F]{%d}" % _sec.READ_HASH_CHARS)
BAD_HASH = (f"read_hash is the {_sec.READ_HASH_CHARS}-character code given with your soul "
            "or dreams (or in my last answer about them); send it exactly as given, or "
            "leave it out.")
# The result card's own verbs (js/components/role-card-enhancer.js) for any change of a doc.
CARD_ACTION = {"soul": "edit_soul", "dreams": "edit_dreams"}
_STAMPS_MAX = 256
_STAMPS: "OrderedDict[tuple, dict]" = OrderedDict()
_STAMPS_GUARD = threading.Lock()


def doc_kind(action: str, params: dict) -> str | None:
    if action in LEGACY_DOC_ACTIONS:
        return LEGACY_DOC_ACTIONS[action]
    kind = params.get("document")
    return kind if kind in _store.DOC_KINDS else None


def _canonical(action: str) -> str:
    return "replace" if action in LEGACY_DOC_ACTIONS else action


# -- words -------------------------------------------------------------------

def _it(kind: str) -> str:
    return "them" if kind == "dreams" else "it"


def _label(kind: str, title: str) -> str:
    if title == "":
        return f"the opening of its {kind}"
    return f"the dream '{title}'" if kind == "dreams" else f"the part '{title}' of its soul"


def _excerpt(raw: str) -> str:
    flat = " ".join(raw.split())
    return flat if len(flat) <= 80 else flat[:77] + "..."


def section_words(err: _sec.SectionRefused, kind: str) -> str:
    """One refusal sentence (or two) for a section change that cannot be made."""
    asked = err.heading
    if err.reason == "missing":
        if not err.found:
            return (f"Its {kind} has no headings yet, so all of it is the section with the "
                    "heading \"\" (empty); name that one, or add a section.")
        there = ", ".join(f"'{h}'" for h in err.found)
        return f"There is no section '{asked}' in its {kind}; the headings there are: {there}."
    if err.reason == "twice":
        both = "; ".join(f"'{_excerpt(raw)}'" for raw in err.found)
        return (f"Two sections of its {kind} are headed '{asked}', so I can't tell which one "
                f"is meant: {both}. Rename one in the editor, or rewrite the whole {kind} "
                "with replace.")
    if err.reason == "exists":
        return (f"There is already a section '{asked}' in its {kind}; change that one with "
                "edit_section, or pick another heading.")
    if err.reason == "heading_bad":
        return f"A heading is one line of 1 to {_sec.MAX_HEADING_CHARS} characters."
    if err.reason == "body_heading":
        return ("The text of one section can't hold a '## ' heading line; add another section "
                "with add_section instead.")
    if err.reason == "open_fence":
        return ("The text opens a code fence (``` or ~~~) and never closes it, which would "
                "swallow the sections after it; close the fence.")
    return "The text before the first heading has no heading to rename."


def _stale_doc(kind: str, now: str) -> str:
    were = "They are" if kind == "dreams" else "It is"
    return (f"Your {kind} changed since I read {_it(kind)} -- I'll read {_it(kind)} again.\n\n"
            f"{were} now:\n\n{now}\n\n(read_hash {_sec.read_hash(now)} -- send it with the "
            "next change.)")


def _hash_refusal(kind: str, sent: Any, current: str) -> str | None:
    """The stale words when the model sent a read_hash of other text than *current*."""
    if sent is None or sent.lower() == _sec.read_hash(current):
        return None
    return _stale_doc(kind, current)


def _stale_section(kind: str, title: str, now: str) -> str:
    label = _label(kind, title)
    return (f"{label[0].upper()}{label[1:]} changed since I read it -- I'll read it again.\n\n"
            f"It is now:\n\n{now}")


def _moved(kind: str) -> str:
    return (f"Where its {kind} are kept changed since I read {_it(kind)} -- "
            f"I'll read {_it(kind)} again.")


# -- the stamp the card leaves for the write -----------------------------------

def _key(ctx: Any, action: str, kind: str, params: dict) -> tuple:
    body = json.dumps({k: params.get(k) for k in ("heading", "new_heading", "after", "text")},
                      sort_keys=True, ensure_ascii=True)
    # the owner too: two profiles in one team chat asking the same change are two stamps
    return (getattr(ctx, "session_id", "") or "", str(doc_owner(ctx) or ""), action, kind,
            hashlib.sha256(body.encode("utf-8")).hexdigest())


def _put_stamp(key: tuple, stamp: dict) -> None:
    with _STAMPS_GUARD:
        _STAMPS[key] = stamp
        _STAMPS.move_to_end(key)
        while len(_STAMPS) > _STAMPS_MAX:
            _STAMPS.popitem(last=False)


def _pop_stamp(key: tuple) -> dict | None:
    with _STAMPS_GUARD:
        return _STAMPS.pop(key, None)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


# -- reading and the locked change ---------------------------------------------

def _read_current(path: Path, kind: str, strict: bool = True) -> str:
    """The whole file ("" when missing), never cut at the read limit. *strict*: bytes
    that are not UTF-8 refuse (a section change writes the other sections back and must
    not turn them into replacement characters); a replace reads them replaced."""
    try:
        raw = Path(path).read_bytes()
    except FileNotFoundError:
        return ""
    except OSError:
        raise _store.MakeupRefused(_store.unreadable_doc_refusal(kind)) from None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        if not strict:
            return raw.decode("utf-8", errors="replace")
        raise _store.MakeupRefused(
            f"Its {kind} file holds bytes that are not text, so I left it as it is. "
            "It can be fixed in the editor.") from None


def _too_long(kind: str, size: int) -> str:
    return (f"The {kind} would be {size:,} characters; the limit is {_store.MAX_DOC_CHARS:,}. "
            "Shorten it and try again.")


def _change(relay: str, owner: str, kind: str, change, *, strict: bool):
    """(path, before, after): *change(path, before)* applied to the file as it is under
    its lock, written atomically, kept as the AI's last edit (the person's Undo)."""
    path, persona = _store._writable(relay, owner, kind)
    try:
        with _store.lock_for(path):
            if persona:   # checked again under the lock: a source deleted meanwhile
                _store._writable(relay, owner, kind)
            before = _read_current(path, kind, strict=strict)
            after = change(path, before)
            if len(after) > _store.MAX_DOC_CHARS and len(after) > len(before):
                raise _store.MakeupRefused(_too_long(kind, len(after)))
            _store._write_doc_file(path, after, persona)
            _store._keep_ai_edit(path, before, after)
        return path, before, after
    except OSError:
        raise _store.MakeupRefused(
            f"The {kind} could not be saved because the disk refused the write. "
            "Nothing was changed.") from None


def _apply(action: str, params: dict, text: str) -> tuple[str, str, str, str]:
    """(new text, the section as it was, the section as it will be, its title)."""
    heading = params.get("heading")
    body = params.get("text")
    if action == "add_section":
        new, chunk = _sec.add(text, heading, body or "", params.get("after"))
        return new, "", chunk, _sec.check_heading(heading)
    title = _sec.find(text, heading).heading
    if action == "edit_section":
        new, old, chunk = _sec.edit(text, heading, body, params.get("new_heading"))
        return new, old, chunk, title
    new, old = _sec.delete(text, heading)
    return new, old, "", title


# -- the three faces: validate, the card, execute ---------------------------------

def refusal(action: str, params: dict, ctx: Any, relay: str) -> str | None:
    kind = doc_kind(action, params)
    if kind is None:
        return "Say which document: set document to soul or dreams."
    owner = doc_owner(ctx)
    if _store.doc_folder_name(owner) is None:
        return _store.NO_PROFILE_REFUSAL
    target = _store._doc_target(relay, owner, kind)
    if target is not None and target[2]:
        return target[2]                         # a shared part whose source is gone (F2)
    action = _canonical(action)
    text = params.get("text")
    sent = params.get("read_hash")
    if sent is not None and not _HASH_OK.fullmatch(sent):
        return BAD_HASH
    if action == "replace":
        if text is None:
            return f"The text is required: send the whole new {kind} (an empty text clears it)."
        if len(text) > _store.MAX_DOC_CHARS:
            return (f"The new {kind} is {len(text):,} characters; the limit is "
                    f"{_store.MAX_DOC_CHARS:,}. Shorten it and try again.")
        refused = _guard(kind, (text,))
        if refused or sent is None:
            return refused
        try:     # stale already: never ask the person about a change that cannot land
            return _hash_refusal(kind, sent, _read_current(target[0], kind, strict=False)
                                 if target else "")
        except _store.MakeupRefused as exc:
            return str(exc)
    if params.get("heading") is None:
        return "Name the section by its heading (\"\" is the text before the first heading)."
    if action == "edit_section" and text is None and params.get("new_heading") is None:
        return "Send the section's new text, or its new_heading, or both."
    refused = _guard(kind, (params.get("heading") if action == "add_section" else None,
                            params.get("new_heading"), text))
    if refused:
        return refused
    try:
        current = _read_current(target[0], kind) if target else ""
        stale = _hash_refusal(kind, sent, current)
        if stale:
            return stale
        new = _apply(action, params, current)[0]
    except _store.MakeupRefused as exc:
        return str(exc)
    except _sec.SectionRefused as exc:
        return section_words(exc, kind)
    if len(new) > _store.MAX_DOC_CHARS and len(new) > len(current):
        return _too_long(kind, len(new))
    return None


def _guard(kind: str, values) -> str | None:
    for value in values:
        sentence = refusal_for(value) if isinstance(value, str) else None
        if sentence:
            label = "The new soul was" if kind == "soul" else "The new dreams were"
            return f"{label} not saved. {sentence} Write it without that part."
    return None


def card(action: str, params: dict, ctx: Any, relay: str) -> dict | None:
    """The section's old and new (the whole file only for replace), read now; the stamp
    the write checks is left under this call's key."""
    from server.engine_rebuild.persona.parts import persona_doc_shared_with
    kind, owner = doc_kind(action, params), doc_owner(ctx)
    path = _store._doc_path(relay, owner, kind)
    if kind is None or path is None:
        return None
    key = _key(ctx, action, kind, params)
    if _canonical(action) == "replace":
        try:
            before = _read_current(path, kind, strict=False)
            _put_stamp(key, {"path": str(path), "file": _hash(before)})
        except _store.MakeupRefused:   # never "(empty)" over a document that exists
            before = f"(The {kind} could not be read just now.)"
        out = {"kind": kind, "action": action, "name": "", "before": before,
               "after": params.get("text") or ""}
    else:
        try:
            _new, old, chunk, title = _apply(action, params, _read_current(path, kind))
        except (_store.MakeupRefused, _sec.SectionRefused):
            return None
        stamp = {"path": str(path)}
        if action != "add_section":
            stamp["section"] = old
        _put_stamp(key, stamp)
        out = {"kind": kind, "action": action, "name": title,
               "before": old or f"(A new section: nothing here yet. The rest of the {kind} "
                                 "stay as they are.)",
               "after": chunk or f"(This section is removed; the rest of the {kind} stay as "
                                 "they are.)"}
    shared = persona_doc_shared_with(relay, owner, kind)
    if shared:
        out["notice"] = f"Shared with {shared} -- the change shows for both."
        out["after"] = f"({out['notice']})\n\n{out['after']}"
    return out


def write(action: str, params: dict, ctx: Any, relay: str) -> tuple[dict, str]:
    kind, owner = doc_kind(action, params), doc_owner(ctx)
    stamp = _pop_stamp(_key(ctx, action, kind, params))
    action = _canonical(action)
    shown: dict = {}

    def change(path: Path, before: str) -> str:
        if stamp is not None and stamp["path"] != str(path):
            raise _store.MakeupRefused(_moved(kind))
        stale = _hash_refusal(kind, params.get("read_hash"), before)   # under the lock
        if stale:
            raise _store.MakeupRefused(stale)
        if action == "replace":
            if stamp is not None and stamp.get("file") not in (None, _hash(before)):
                raise _store.MakeupRefused(_stale_doc(kind, before))
            return params.get("text") or ""
        appended = ""
        try:
            if stamp is not None and "section" in stamp:
                appended = _appended(before, params.get("heading"), stamp["section"], kind)
            base = before[:len(before) - len(appended)]
            new, _old, _chunk, title = _apply(action, params, base)
        except _sec.SectionRefused as exc:
            raise _store.MakeupRefused(section_words(exc, kind)) from None
        shown["title"] = title
        if appended and new and not new.endswith(("\n", "\r")):
            new += "\r\n" if "\r\n" in before else "\n"
        return new + appended

    path, before, after = _change(relay, owner, kind, change, strict=action != "replace")
    record_store_edit(ctx, str(path), before, post_content=after)
    title = shown.get("title", "")
    event = {"action": CARD_ACTION[kind], "change": action, "kind": kind, "id": owner,
             "name": title}
    if action == "edit_section" and params.get("new_heading") is not None:
        event["new_name"] = _sec.check_heading(params["new_heading"])   # "Renamed ... to"
    if action == "replace" and not after:
        event["empty"] = True                                          # "Emptied its ..."
    event["read_hash"] = _sec.read_hash(after)     # the tool's answer, never the card's
    return event, _summary(action, kind, title, params, after)


def _appended(text: str, heading: str, shown: str, kind: str) -> str:
    """What was added at the end of the file since the card showed the section *shown*:
    "" when the section is as shown; the added tail when the section is the last one and
    only grew at its end (a Dreams append lands there), which the write keeps after the
    change. Anything else changed the section the card showed: refused, never written over."""
    now = _sec.find(text, heading)
    if now.raw == shown:
        return ""
    if now.end == len(text) and now.raw.startswith(shown) and shown:
        return now.raw[len(shown):]
    raise _store.MakeupRefused(_stale_section(kind, now.heading, now.raw))


def _summary(action: str, kind: str, title: str, params: dict, after: str) -> str:
    if action == "replace":
        return f"{'Emptied' if not after else 'Updated'} its {kind}."
    label = _label(kind, title)
    if action == "add_section":
        return (f"Added the dream '{title}'." if kind == "dreams"
                else f"Added the part '{title}' to its soul.")
    if action == "delete_section":
        return f"Removed {label}. Revert the turn to undo it."
    renamed = params.get("new_heading")
    if renamed is not None:
        return f"Renamed {label} to '{_sec.check_heading(renamed)}'."
    return f"Changed {label}."
