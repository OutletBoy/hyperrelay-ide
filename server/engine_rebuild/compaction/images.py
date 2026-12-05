"""Images counted by each provider's own rule (compaction spec C14).

Used by ``budget.count_history`` and ``budget.measure_fixed``; the Context
view (C-7) itemizes with the same numbers. Pure: reads only the image's own
header bytes, never the network.
"""
from __future__ import annotations

import base64
import binascii
import math
import struct
from typing import Any, Mapping

# ---------------------------------------------------------------------------
# The rules
# ---------------------------------------------------------------------------
# Rules as stated on the vendor pages fetched 2026-09-25 by this slice:
#   anthropic  https://platform.claude.com/docs/en/build-with-claude/vision --
#              ceil(w/28) * ceil(h/28) visual tokens; at most 1,568 (standard
#              tier) or 4,784 (high-resolution tier). The tier is not a
#              capability axis, so the higher cap bounds both.
#   google     https://ai.google.dev/gemini-api/docs/tokens -- 258 if both
#              sides <= 384 px, else 258 per 768x768 tile.
#   openai     https://developers.openai.com/api/docs/guides/images-vision --
#              patch models: ceil(w/32) * ceil(h/32) patches (rejected above
#              30,000) x the model multiplier (1.2 on every current model);
#              tile models: base + tile tokens per 512 px square after fitting
#              2048 px and scaling the short side to 768 (85 + 170 on gpt-4o /
#              gpt-4.1). The larger of the two is used because the model's
#              scheme is not a capability axis. Known under-counts: gpt-4o-mini
#              (2,833 + 5,667) and deprecated models with multipliers up to
#              2.46; the provider's reported figure (C39) replaces the estimate
#              after the first response.
#   conservative  every provider with no published rule (xAI, DeepSeek,
#              local, unknown): the largest of the three rules above.

IMAGE_RULE_FAMILIES = ("anthropic", "google", "openai", "conservative")
ANTHROPIC_PATCH_PX = 28
ANTHROPIC_MAX_VISUAL_TOKENS = 4_784
GOOGLE_SMALL_PX = 384
GOOGLE_TILE_PX = 768
GOOGLE_TILE_TOKENS = 258
OPENAI_PATCH_PX = 32
OPENAI_MAX_PATCHES = 30_000
OPENAI_PATCH_MULTIPLIER = 1.2
OPENAI_TILE_FIT_PX = 2_048
OPENAI_TILE_SHORT_PX = 768
OPENAI_TILE_PX = 512
OPENAI_TILE_BASE, OPENAI_TILE_TOKENS = 85, 170
# An image whose size cannot be read: Anthropic's documented per-image ceiling,
# which also exceeds the old flat 2,000 estimate.
UNKNOWN_IMAGE_TOKENS = ANTHROPIC_MAX_VISUAL_TOKENS
# Enough base64 to reach a JPEG frame header behind a large EXIF block.
_HEADER_B64_CHARS = 262_144


def image_rule_family(provider: str, model_id: str = "") -> str:
    p = (provider or "").lower()
    if p in ("anthropic", "bedrock"):
        return "anthropic"
    if p == "vertex":
        return "anthropic" if (model_id or "").startswith("publishers/anthropic/") else "google"
    if p in ("google", "openai"):
        return p
    return "conservative"


def _anthropic_image(w: int, h: int) -> int:
    return min(math.ceil(w / ANTHROPIC_PATCH_PX) * math.ceil(h / ANTHROPIC_PATCH_PX),
               ANTHROPIC_MAX_VISUAL_TOKENS)


def _google_image(w: int, h: int) -> int:
    if w <= GOOGLE_SMALL_PX and h <= GOOGLE_SMALL_PX:
        return GOOGLE_TILE_TOKENS
    return math.ceil(w / GOOGLE_TILE_PX) * math.ceil(h / GOOGLE_TILE_PX) * GOOGLE_TILE_TOKENS


def _openai_image(w: int, h: int) -> int:
    patches = min(math.ceil(w / OPENAI_PATCH_PX) * math.ceil(h / OPENAI_PATCH_PX),
                  OPENAI_MAX_PATCHES)
    patch_tokens = math.ceil(round(patches * OPENAI_PATCH_MULTIPLIER, 6))
    tw, th = float(w), float(h)
    if max(tw, th) > OPENAI_TILE_FIT_PX:
        s = OPENAI_TILE_FIT_PX / max(tw, th)
        tw, th = tw * s, th * s
    if min(tw, th) > OPENAI_TILE_SHORT_PX:
        s = OPENAI_TILE_SHORT_PX / min(tw, th)
        tw, th = tw * s, th * s
    tiles = math.ceil(math.floor(tw) / OPENAI_TILE_PX) * math.ceil(math.floor(th) / OPENAI_TILE_PX)
    return max(patch_tokens, OPENAI_TILE_BASE + OPENAI_TILE_TOKENS * max(tiles, 1))


_RULES = {"anthropic": _anthropic_image, "google": _google_image, "openai": _openai_image}


def image_tokens(width: int, height: int, family: str) -> int:
    if width <= 0 or height <= 0:
        return UNKNOWN_IMAGE_TOKENS
    if family == "conservative":
        return max(rule(width, height) for rule in _RULES.values())
    return _RULES.get(family, _RULES["anthropic"])(width, height)


def image_dimensions(data: bytes) -> tuple[int, int] | None:
    """(width, height) from a PNG, GIF, JPEG or WebP header; None otherwise."""
    try:
        if data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
            return struct.unpack(">II", data[16:24])
        if data[:6] in (b"GIF87a", b"GIF89a"):
            return struct.unpack("<HH", data[6:10])
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return _webp_dimensions(data)
        if data[:2] == b"\xff\xd8":
            return _jpeg_dimensions(data)
    except (struct.error, IndexError):
        return None
    return None


def _webp_dimensions(data: bytes) -> tuple[int, int] | None:
    chunk = data[12:16]
    if chunk == b"VP8X":
        w = int.from_bytes(data[24:27], "little") + 1
        h = int.from_bytes(data[27:30], "little") + 1
        return w, h
    if chunk == b"VP8 " and data[23:26] == b"\x9d\x01\x2a":
        w, h = struct.unpack("<HH", data[26:30])
        return w & 0x3FFF, h & 0x3FFF
    if chunk == b"VP8L" and data[20:21] == b"\x2f":
        bits = int.from_bytes(data[21:25], "little")
        return (bits & 0x3FFF) + 1, ((bits >> 14) & 0x3FFF) + 1
    return None


_JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


def _jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    i = 2
    n = len(data)
    while i + 4 <= n:
        if data[i] != 0xFF:
            return None
        marker = data[i + 1]
        if marker == 0xFF:                      # fill byte
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in _JPEG_SOF:
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return w, h
        i += 2 + seg_len
    return None


def _image_bytes(part: Mapping[str, Any]) -> bytes | None:
    b64 = None
    source = part.get("source")
    if isinstance(source, Mapping) and isinstance(source.get("data"), str):
        b64 = source["data"]
    else:
        url = part.get("image_url")
        if isinstance(url, Mapping):
            url = url.get("url")
        if isinstance(url, str) and url.startswith("data:") and "," in url:
            b64 = url.split(",", 1)[1]
    if not b64:
        return None
    head = b64[:_HEADER_B64_CHARS].strip()
    head = head[: len(head) - len(head) % 4]
    try:
        return base64.b64decode(head, validate=False)
    except (binascii.Error, ValueError):
        return None


def image_part_tokens(part: Mapping[str, Any], family: str) -> int:
    raw = _image_bytes(part)
    dims = image_dimensions(raw) if raw else None
    if dims is None:
        return UNKNOWN_IMAGE_TOKENS
    return image_tokens(dims[0], dims[1], family)
