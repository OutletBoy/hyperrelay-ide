"""
Stream Request Parser -- the pictures a turn carries
====================================================
keypool-c1d item 1 (sec-9): moved out of ``stream_request_parser`` byte for
byte. ``@name.png`` references in the last user turn become inline image
parts (``_resolve_at_image_refs``); the page's composed parts
(``_inject_content_parts``) or its image attachments
(``_inject_image_attachments``) become the last user turn's content. The
parser re-imports every name, so ``stream_request_parser._inject_...`` still
resolves.
"""

import re
from pathlib import Path

# ===================================================================
# @-referenced image file resolution
# ===================================================================

import base64 as _b64

_IMAGE_EXTS = frozenset({".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"})
_AT_FILE_RE = re.compile(r"@([\w\s\-().]+\.(?:png|jpg|jpeg|gif|webp|bmp))", re.IGNORECASE)
_MIME_MAP = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
    ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
}


def _resolve_at_image_refs(
    messages: tuple[dict, ...],
    project_root: str,
) -> tuple[dict, ...]:
    """Scan the last user message for @filename.png references and inline them."""
    if not project_root:
        return messages
    msgs = list(messages)
    for i in range(len(msgs) - 1, -1, -1):
        if msgs[i].get("role") != "user":
            continue
        content = msgs[i].get("content")
        if isinstance(content, str):
            parts = [{"type": "text", "text": content}]
        elif isinstance(content, list):
            parts = list(content)
        else:
            continue
        new_parts: list[dict] = []
        changed = False
        for part in parts:
            if part.get("type") != "text":
                new_parts.append(part)
                continue
            text = part.get("text", "")
            matches = list(_AT_FILE_RE.finditer(text))
            if not matches:
                new_parts.append(part)
                continue
            last_end = 0
            for m in matches:
                filename = m.group(1).strip()
                filepath = Path(project_root) / filename
                if not filepath.is_file():
                    continue
                ext = filepath.suffix.lower()
                if ext not in _IMAGE_EXTS:
                    continue
                before = text[last_end:m.start()].strip()
                if before:
                    new_parts.append({"type": "text", "text": before})
                try:
                    raw = filepath.read_bytes()
                    b64 = _b64.b64encode(raw).decode("ascii")
                    mime = _MIME_MAP.get(ext, "image/png")
                    new_parts.append({
                        "type": "image",
                        "source": {"type": "base64", "media_type": mime, "data": b64},
                    })
                    print(f"[ImageInject] Resolved @{filename}: {len(raw)} bytes, {mime}")
                    changed = True
                except Exception as exc:
                    print(f"[ImageInject] Failed to read @{filename}: {exc}")
                    new_parts.append({"type": "text", "text": m.group(0)})
                last_end = m.end()
            trailing = text[last_end:].strip()
            if trailing:
                new_parts.append({"type": "text", "text": trailing})
        if changed:
            msg = dict(msgs[i])
            msg["content"] = new_parts
            msgs[i] = msg
            print(f"[ImageInject] Resolved @image refs in msg[{i}], now {len(new_parts)} parts")
        break
    return tuple(msgs)


# ===================================================================
# Image attachment injection
# ===================================================================

def _inject_content_parts(
    messages: tuple[dict, ...],
    content_parts: list[dict],
) -> tuple[dict, ...]:
    """Replace the last user message's content with inline-ordered content parts.

    Preserves the exact interleaving of text and images as the user composed them.
    """
    if not content_parts:
        return messages
    parts: list[dict] = []
    for cp in content_parts:
        if cp.get("type") == "image":
            data_url = cp.get("data", "")
            if "," in data_url and data_url.startswith("data:"):
                header, b64 = data_url.split(",", 1)
                mime = header.split(":")[1].split(";")[0] if ":" in header else "image/png"
            else:
                b64 = data_url
                mime = cp.get("mime", "image/png")
            parts.append({
                "type": "image",
                "source": {"type": "base64", "media_type": mime, "data": b64},
            })
        elif cp.get("type") == "text":
            text = cp.get("text", "").strip()
            if text:
                parts.append({"type": "text", "text": text})
    if not parts:
        return messages
    msgs = list(messages)
    for i in range(len(msgs) - 1, -1, -1):
        if msgs[i].get("role") == "user":
            msg = dict(msgs[i])
            msg["content"] = parts
            msgs[i] = msg
            print(f"[ImageInject] Inline: replaced msg[{i}] content with {len(parts)} parts")
            break
    return tuple(msgs)


def _inject_image_attachments(
    messages: tuple[dict, ...],
    image_attachments: list[dict],
) -> tuple[dict, ...]:
    """Inject image_attachments into the last user message as Anthropic-shape content parts.

    Images precede the text block in the content-parts array.
    """
    if not image_attachments:
        return messages
    print(f"[ImageInject] Injecting {len(image_attachments)} image(s) into last user message")
    msgs = list(messages)
    for i in range(len(msgs) - 1, -1, -1):
        if msgs[i].get("role") == "user":
            msg = dict(msgs[i])
            content = msg.get("content", "")
            parts: list[dict] = []
            for idx, img in enumerate(image_attachments):
                data_url = img.get("data", "")
                if "," in data_url and data_url.startswith("data:"):
                    header, b64 = data_url.split(",", 1)
                    mime = header.split(":")[1].split(";")[0] if ":" in header else "image/png"
                else:
                    b64 = data_url
                    mime = img.get("mime", "image/png")
                print(f"[ImageInject] Image {idx}: mime={mime}, b64_len={len(b64)}")
                parts.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": mime, "data": b64},
                })
            if isinstance(content, str):
                if content:
                    parts.append({"type": "text", "text": content})
            elif isinstance(content, list):
                parts.extend(content)
            msg["content"] = parts
            msgs[i] = msg
            print(f"[ImageInject] Injected into msg[{i}], {len(parts)} content parts total")
            break
    return tuple(msgs)


__all__ = ["_resolve_at_image_refs", "_inject_content_parts", "_inject_image_attachments"]
