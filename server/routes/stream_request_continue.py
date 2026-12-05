"""
Stream Request -- a Continue's turn
===================================
keypool-c1f-fix item 5 (plan: docs/PLANS/ide-seats-in-the-loop/2026-10-28-
keypool-c1f-fix-no-dead-end-continue.md). Moved out of
``stream_request_parser`` (sec-9) unchanged: the read-only checks a Continue
request passes before anything is sent, and the turn it sends -- the paused
reply's finished tool steps and the question's saved pictures.

``parse_stream_request`` calls these; this module imports nothing from the
parser (what it needs is passed in), so there is no circular import.

* ``continue_turn`` -- the paused reply as read, or a refusal in words
  (keypool-c1d): the reply must be one Continue may write on, the send goes
  through a key pool, and a chosen key must still be in it; a reply that used
  all of its tool steps with no final text begun is refused (keypool-c1f-fix
  item 3, ``out_of_tool_steps``).
* ``tool_steps_left`` -- the tool steps a Continue has left: the one ceiling
  (``read_tool_ceiling``) less the steps the reply took. The route gives the
  tool loop this same number.
* ``continue_pictures`` -- the question's pictures, read again from the
  references its entry keeps, only from inside ``relay/attachments``
  (keypool-c1f item 5, folds 2-3).
* ``continue_request`` -- the reply's finished tool steps after the question,
  as the turn's own exchange (keypool-c1f item 1).
* ``with_picture_notes`` -- a picture not sent, named in words.
* ``with_card_model`` / ``card_model`` -- the keys-paused card names the
  model its send used, and a Continue on another model is refused
  ``model_changed`` (keypool-c1g item 10); a card saved before names none.
* ``settle_stream_end`` -- the route's last word on a reply's parts: its own
  card names the model (draft included), and a clean Continue clears this
  agent's earlier Continue notices under the reply (keypool-c1g item 4).
"""
from __future__ import annotations

import base64
from pathlib import Path

from server.engine_rebuild.key_pool_continue import kept_text_of, steps_taken
from server.engine_rebuild.mention_expand import MentionExpansion
from server.engine_rebuild.tool_turn_history import tool_exchange
from server.routes.chat_history_writer import (
    PAUSED_CARD, POOL_CARD, _clear_continue_notices, _paused_reply_read,
)
from server.routes.continue_refusals import CONTINUE_REFUSALS, continue_refusal
from server.routes.shared_state import state
from server.routes.stream_limits import read_tool_ceiling
from server.routes.stream_request_images import (
    _MIME_MAP, _inject_content_parts, _inject_image_attachments,
)

__all__ = ["CARD_MODEL", "MAX_PICTURE_BYTES", "card_model", "continue_pictures", "continue_request",
           "continue_turn", "model_changed", "out_of_tool_steps", "saved_picture", "settle_stream_end",
           "tool_steps_left", "with_card_model", "with_picture_notes"]


def tool_steps_left(parts) -> int:
    """The tool steps a Continue of a reply saved as ``parts`` may still take
    (keypool-c1f fold 8): the one ceiling less the steps it took, never below
    zero. The route's tool loop and the refusal read this same number."""
    return max(read_tool_ceiling(state.relay_dir) - steps_taken(parts), 0)


def out_of_tool_steps(parts) -> bool:
    """keypool-c1f-fix item 3 (fold 5): the reply took tool steps, has none
    left, and paused before its final text began (text after its last tool
    result; whitespace alone is not text). Its Continue could only call a
    tool the loop would refuse. One paused inside its final text runs on."""
    return (steps_taken(parts) > 0 and tool_steps_left(parts) == 0
            and not kept_text_of(parts).strip())


def continue_turn(data: dict, target) -> tuple[dict | None, dict | None]:
    """keypool-c1d: ``(the paused reply as read, None)`` -- its entry, the
    question it answers and that question's entry -- or ``(None, refusal)``.
    The reply must be one Continue may write on; the send goes through a key
    pool; a chosen key must be in that pool as read for this send (parent
    fold 8: a key removed since is refused)."""
    chat_path = Path(state.chats_dir or ".") / data.get("chat", "default.json")
    paused, reason = (None, "not_found") if not state.chats_dir else _paused_reply_read(
        chat_path, data.get("continue_of"), data.get("agent_id", ""))
    if reason:
        return None, continue_refusal(reason)
    pool = getattr(target, "pool", None)
    if pool is None:
        return None, dict(continue_refusal("not_found"), reason="no_pool",
                          message=CONTINUE_REFUSALS["no_pool"])
    key = data.get("continue_key")
    if key not in (None, "") and not pool.prefer(key):
        name = " ".join(str(pool.pool.name or "").split()) or "this key pool"
        return None, dict(continue_refusal("not_found"), field="continue_key", reason="key_removed",
                          message="The key you chose is no longer in %s. Choose another key, or "
                                  "press Continue to use the first key that is back." % name)
    if out_of_tool_steps(paused["entry"].get("content") or []):
        return None, continue_refusal("tool_limit")
    return paused, None


#: The largest saved picture a Continue sends again; a bigger one is named as
#: not sent, never read (keypool-c1f, limits fail closed).
MAX_PICTURE_BYTES = 20 * 1024 * 1024


def saved_picture(att: dict) -> tuple[str | None, str]:
    """A saved picture as a data URL, or ``(None, why)`` in words. Read only
    from inside ``relay/attachments`` (keypool-c1f fold 3): the saved path
    must be ``relay/attachments/...`` -- never absolute, a drive or a network
    path, which are refused before anything is touched -- and, resolved
    with links followed, must still sit inside that folder."""
    gone = "it is no longer saved in HyperRelay's attachments folder"
    raw = att.get("path")
    if not isinstance(raw, str) or not state.relay_dir:
        return None, gone
    pieces = raw.replace("\\", "/").split("/")
    if len(pieces) < 3 or pieces[:2] != ["relay", "attachments"]:
        return None, gone
    try:
        folder = (Path(state.relay_dir) / "attachments").resolve()
        target = folder.joinpath(*pieces[2:]).resolve()
        if not target.is_relative_to(folder) or not target.is_file():
            return None, gone
        if target.stat().st_size > MAX_PICTURE_BYTES:
            return None, "it is larger than 20 MB"
        data = base64.b64encode(target.read_bytes()).decode("ascii")
    except (OSError, ValueError):
        return None, gone
    mime = att.get("mime") if str(att.get("mime") or "").startswith("image/") else None
    return "data:%s;base64,%s" % (mime or _MIME_MAP.get(target.suffix.lower(), "image/png"), data), ""


def continue_pictures(messages: tuple, question: dict) -> tuple[tuple, list[str]]:
    """keypool-c1f item 5: the pictures attached to the question go with a
    Continue as the first send carried them -- inline where the question was
    composed inline (its saved ``content_parts``), else its ``attachments``
    first -- read from the references the question entry keeps (fold 2). A
    non-picture attachment the entry holds the bytes of is sent as stored.
    A picture that cannot be read is named, in words, as not sent."""
    notes: list[str] = []

    def picture(att: dict) -> str | None:
        url, why = saved_picture(att)
        if url is None:
            name = " ".join(str(att.get("filename") or "").split())[:80] or "a picture"
            notes.append("HyperRelay did not send the picture %s again: %s." % (name, why))
        return url
    inline = [c for c in question.get("content_parts") or [] if isinstance(c, dict)]
    if any(c.get("type") == "image" for c in inline):
        parts = []
        for c in inline:
            if c.get("type") == "text":
                parts.append({"type": "text", "text": c.get("text", "")})
            elif c.get("type") == "image":
                url = picture(c)
                if url:
                    parts.append({"type": "image", "data": url})
        return _inject_content_parts(messages, parts), notes
    sent = []
    for att in (a for a in question.get("attachments") or [] if isinstance(a, dict)):
        if att.get("type") == "image":
            url = picture(att)
            if url:
                sent.append({"data": url})
        elif isinstance(att.get("data"), str) and att.get("data"):
            sent.append(att)
    return _inject_image_attachments(messages, sent), notes


#: keypool-c1g item 10: the saved card's record of the model its send used.
CARD_MODEL = "model"


def card_model(card) -> str:
    """The model a saved card says its send used, or ``""`` -- a card saved
    before keypool-c1g, or one whose field is not a name."""
    model = card.get(CARD_MODEL) if isinstance(card, dict) else None
    return model.strip() if isinstance(model, str) else ""


def with_card_model(parts: list, model_tag: dict | None, resume: dict | None = None) -> list:
    """The reply's parts with the keys-paused card -- its last part -- naming
    the model of the send that ended on it (``model_tag``: ``{"model",
    "model_name"}``, ``stream_parts.reply_model_tag``). A card that already
    names one keeps it; a Continue's own card put back (``resume``'s saved
    card: the reply goes back exactly as it was, keypool-c1d) is not this
    send's; parts that do not end on a card, or a send that names no model,
    come back as they are. ``parts`` is never changed."""
    last = parts[-1] if parts else None
    tag = model_tag or {}
    model = tag.get("model") if isinstance(tag.get("model"), str) else ""
    if not (isinstance(last, dict) and last.get("type") == POOL_CARD and model.strip()) \
            or card_model(last) or last == (resume or {}).get(PAUSED_CARD):
        return parts
    card = dict(last, **{CARD_MODEL: model})
    if isinstance(tag.get("model_name"), str) and tag["model_name"].strip():
        card["model_name"] = tag["model_name"]
    return list(parts[:-1]) + [card]


def settle_stream_end(acc, resume: dict | None, *, clean: bool) -> None:
    """After the reply's end (the route's ``_close_parts``; ``acc`` is its
    ``StreamParts``): keypool-c1g item 10 -- a reply that ended on a card of
    its own names the model its send used, and the draft is written again so
    a failed final save keeps it; item 4 -- a Continue (``resume``) that
    finished ``clean`` (no error, no Stop, the page still there) and did not
    pause again clears this agent's earlier Continue notices under it."""
    stamped = with_card_model(acc.parts, acc.model_tag, resume)
    if stamped is not acc.parts:
        acc.parts = stamped
        acc.save_draft()
    if resume and clean and not acc.paused:
        _clear_continue_notices(acc.chat_path, resume["id"], acc.target)


def model_changed(entry: dict, model_config) -> dict | None:
    """keypool-c1g item 10: the refusal when the paused reply's card names a
    model and this send resolved another (the agent's default moved on, or a
    send named a different one), else None. The words name the paused model
    by the name its card saved, else its id."""
    card = (entry.get("content") or [None])[-1]
    paused_on = card_model(card)
    if not paused_on or paused_on == str(getattr(model_config, "model_id", "") or "").strip():
        return None
    name = " ".join(str(card.get("model_name") or "").split())[:80] or paused_on[:80]
    return dict(continue_refusal("model_changed"), message=(
        "This reply paused on %s, and this agent now uses another model, so it cannot go on. "
        "Switch the agent back to %s to continue it, or send your question again." % (name, name)))


def continue_request(messages: tuple, paused: dict | None, model_config, tool_schemas: tuple,
                     *, thinking: bool | None = None):
    """keypool-c1f item 1: a Continue's turn carries the paused reply's
    finished tool steps after the question, as the turn's own exchange
    (``tool_exchange``), checked against the agent as it is now -- first its
    model (``model_changed``, keypool-c1g item 10).
    ``thinking``: whether THIS send's thinking is on (``thinking_on``,
    keypool-c1f-fix item 4); when the send does not say, the model's
    resolved profile answers. ``(messages, None)`` or ``(None, refusal)``;
    a send is unchanged."""
    if paused is None:
        return messages, None
    refused = model_changed(paused["entry"], model_config)
    if refused is not None:
        return None, refused
    if thinking is None:
        thinking = bool(model_config.supports_thinking)
    exchange, _steps, reason = tool_exchange(
        paused["entry"].get("content") or [], model_config.provider, needs_signed=bool(thinking),
        offered={schema.get("name") for schema in tool_schemas})
    if reason:
        return None, continue_refusal(reason)
    return tuple(messages) + exchange, None


def with_picture_notes(mentions: MentionExpansion, notes: list[str]) -> MentionExpansion:
    """keypool-c1f item 5: a picture not sent is named beside the mention
    notes -- shown to the person when the reply starts, and told to the
    model so it never answers from a picture it was not given."""
    if not notes:
        return mentions
    part = {"type": "text", "text": "[HyperRelay, about the pictures attached to this message]\n"
                                    + "\n".join(notes)}
    return MentionExpansion(parts=tuple(mentions.parts) + (part,),
                            notes=tuple(mentions.notes) + tuple(notes))
