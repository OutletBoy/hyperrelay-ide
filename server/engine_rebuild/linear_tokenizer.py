"""
Rebuild Engine -- Linear Tokenizer Adapter
==========================================
Makes token counting LINEAR in text size for every input shape.

WHY THIS EXISTS (measured 2026-09-15, wheelcost)
------------------------------------------------
tiktoken pre-tokenizes with a regex and then runs byte-pair merging **per
piece**.  The merge is quadratic in the length of the piece it is handed.  Two
of the cl100k_base alternatives are unbounded -- "\\p{L}+" and
"[^\\s\\p{L}\\p{N}]++" -- so an unbroken run of letters, or of punctuation,
arrives at the merger as ONE piece of length n and costs O(n^2)::

    shape                     32,000     64,000    128,000   ratio/doubling
    "x" * n                   0.4789 s   1.7830 s  9.5084 s  3.72, 5.33
    letters-only run          0.3207 s   1.1742 s  --        3.66
    punctuation run "=" * n   0.4302 s   1.8260 s  --        4.25
    prose (words + spaces)    0.0033 s   0.0063 s  0.0127 s  1.91, 2.02
    base64 blob (no space)    0.0055 s   0.0099 s  0.0194 s  1.80, 1.96
    minified JSON             0.0088 s   0.0187 s  0.0373 s  2.13, 1.99

Digits stay linear because "\\p{N}{1,3}" caps a digit piece at three, which is
also why any letter/digit mixture (hex, base64) is safe.  The trigger is a long
unbroken run of ONE character class: a pasted "=====" rule, an ASCII-art
divider, a letters-only blob.  That reached the token meter through
POST /api/context/stats and took 202 s on a 256,000-character message.

WHAT IT DOES
------------
LinearEncoding wraps a real tiktoken encoding and overrides encode() only:

  * text whose longest unbroken run is at or under MAX_PIECE_CHARS -> handed to
    the real encoder untouched.  Prose, and anything else carrying whitespace,
    keeps today's exact already-linear path and this module cannot move its
    numbers at all;
  * an oversized run -> encoded in bounded windows, each window re-aligned onto
    a token boundary that the encoder itself produced with REALIGN_TAIL_CHARS
    characters of following context, so the merge never sees a piece longer
    than MAX_PIECE_CHARS.  Cost becomes O(n * MAX_PIECE_CHARS) -- linear in n.

>>> THE ONE MEASURED CAVEAT, STATED RATHER THAN CLAIMED AWAY.  Byte-pair
merging is GLOBAL over a piece: a merge far to the right can change a merge to
its left, so a window seam is not exact by construction.  Measured over 200
seeded 6,000-character runs (verification/wheelcost/window-tuning.txt): every
realistic shape -- prose, minified JSON, base64, hex, digits, unicode text, and
homogeneous or periodic runs -- is BYTE-IDENTICAL, while an unbroken run of
RANDOM characters differed in 14 of 200 cases by at most 2 tokens in ~4,000
(0.055%).  No window size removes it: 1536/512 still left 4 of 200 differing at
3x the cost.  The bound is pinned by a test so it cannot quietly widen. <<<

Both polarities are asserted in tests/test_wheelcost_linear_tokenizer.py.

THE SEAM
--------
server/engine/ is the frozen Stable tree (sec-16) and is NOT edited.
server/engine/token_counter.py:92 resolves encodings through its own
module-level registry _encoding_cache and only fills a key that is missing.
install_linear_tokenizer() pre-seeds that registry with adapters, which is the
registry's own contract rather than an override of any function.  It is
idempotent and uninstall_linear_tokenizer() reverses it.  The seam is guarded
by a test that reddens if _get_tiktoken_encoding stops reading the registry.
"""

from __future__ import annotations

import hashlib
import re
from collections import OrderedDict
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# Tuning.  Both constants were chosen by measurement, not taste -- see
# verification/wheelcost/window-tuning.txt.  Cost per character of an oversized
# run is k * MAX_PIECE_CHARS^2 / (MAX_PIECE_CHARS - REALIGN_TAIL_CHARS), so a
# SMALLER window is faster and a LARGER realign tail is safer.  The pair below
# lands the wheel's growth inside the ADR-126 ratio bar with margin while giving
# every seam a settled tail of real token context.
# ---------------------------------------------------------------------------
MAX_PIECE_CHARS = 384
REALIGN_TAIL_CHARS = 128

# Only texts at least this long are memoised.  The wheel asks the tokenizer for
# the SAME message body several times in one call (six, measured at 64k and
# 256k), so an identical-input memo removes repeat work without changing any
# number.  Small texts are not worth a digest.
MEMO_MIN_CHARS = 4096
MEMO_MAX_ENTRIES = 4

_OVERSIZED_RUN = re.compile(r"\S{%d,}" % (MAX_PIECE_CHARS + 1))

# Whitespace that a following word ABSORBS in the cl100k pre-tokenizer
# ("[^\r\n\p{L}\p{N}]?+\p{L}+" takes one leading non-alphanumeric character).
# CR and LF are excluded from that class, so they must never be pulled across a
# segment boundary.
_ABSORBABLE_WS = {" ", "\t", "\v", "\f"}


class LinearEncoding:
    """A tiktoken encoding whose encode() is linear for every input shape."""

    def __init__(self, base: Any, name: str = "") -> None:
        self._base = base
        self.name = name or getattr(base, "name", "")
        self._memo: "OrderedDict[bytes, tuple]" = OrderedDict()

    def __getattr__(self, item: str) -> Any:
        # Everything except encode() is the real encoding's own behaviour.
        return getattr(self._base, item)

    # -- public surface ----------------------------------------------------

    def encode(self, text: str, **kwargs: Any) -> List[int]:
        if not text:
            return self._base.encode(text, **kwargs)

        memo_key = self._memo_key(text, kwargs)
        if memo_key is not None:
            hit = self._memo.get(memo_key)
            if hit is not None:
                self._memo.move_to_end(memo_key)
                return list(hit)

        tokens = self._encode_uncached(text, **kwargs)

        if memo_key is not None:
            self._memo[memo_key] = tuple(tokens)
            self._memo.move_to_end(memo_key)
            while len(self._memo) > MEMO_MAX_ENTRIES:
                self._memo.popitem(last=False)

        return tokens

    # -- internals ---------------------------------------------------------

    def _memo_key(self, text: str, kwargs: Dict[str, Any]) -> Optional[bytes]:
        if kwargs or len(text) < MEMO_MIN_CHARS:
            return None
        return hashlib.blake2b(text.encode("utf-8", "surrogatepass"),
                               digest_size=16).digest()

    def _encode_uncached(self, text: str, **kwargs: Any) -> List[int]:
        if len(text) <= MAX_PIECE_CHARS:
            return self._base.encode(text, **kwargs)
        if _OVERSIZED_RUN.search(text) is None:
            # No unbroken run long enough to hurt: the real encoder is already
            # linear here, and handing it over untouched is what makes this
            # adapter incapable of shifting the numbers people read off the
            # meter for ordinary, whitespace-bearing content.
            return self._base.encode(text, **kwargs)
        return self._encode_split(text, **kwargs)

    def _encode_split(self, text: str, **kwargs: Any) -> List[int]:
        out: List[int] = []
        pos = 0
        for match in _OVERSIZED_RUN.finditer(text):
            start, end = match.span()
            # A maximal non-whitespace run is preceded by whitespace (or by
            # nothing).  A single absorbable whitespace character belongs to the
            # run's first piece in the real encoder, so carry it across.
            if start > pos and text[start - 1] in _ABSORBABLE_WS:
                start -= 1
            if start > pos:
                out.extend(self._base.encode(text[pos:start], **kwargs))
            out.extend(self._encode_run(text[start:end], **kwargs))
            pos = end
        if pos < len(text):
            out.extend(self._base.encode(text[pos:], **kwargs))
        return out

    def _encode_run(self, run: str, **kwargs: Any) -> List[int]:
        """Encode one oversized unbroken run in bounded, re-aligned windows."""
        out: List[int] = []
        pos = 0
        total = len(run)
        while pos < total:
            window = run[pos:pos + MAX_PIECE_CHARS]
            if pos + len(window) >= total:
                out.extend(self._base.encode(window, **kwargs))
                break

            tokens = self._base.encode(window, **kwargs)
            kept = self._drop_unsettled_tail(tokens)
            kept_text = self._decode_prefix(kept)
            if not kept_text:
                # Degenerate: one token covers the whole window.  Fall back to
                # the real encoder for the remainder rather than invent a split.
                out.extend(self._base.encode(run[pos:], **kwargs))
                return out
            out.extend(kept)
            pos += len(kept_text)
        return out

    def _drop_unsettled_tail(self, tokens: List[int]) -> List[int]:
        """Drop trailing tokens covering at least REALIGN_TAIL_CHARS bytes.

        What is left ends on a boundary the encoder chose while it could still
        see REALIGN_TAIL_CHARS characters of what follows, so the next window
        restarts where the merge had already settled.
        """
        dropped = 0
        cut = len(tokens)
        while cut > 0 and dropped < REALIGN_TAIL_CHARS:
            dropped += len(self._base.decode_single_token_bytes(tokens[cut - 1]))
            cut -= 1
        return tokens[:cut]

    def _decode_prefix(self, tokens: List[int]) -> str:
        """Decode a token prefix to text, shrinking until it is valid UTF-8.

        A token can carry a partial multi-byte character, so the prefix is
        trimmed byte by byte until it decodes cleanly.
        """
        if not tokens:
            return ""
        raw = b"".join(self._base.decode_single_token_bytes(t) for t in tokens)
        while raw:
            try:
                return raw.decode("utf-8")
            except UnicodeDecodeError:
                raw = raw[:-1]
        return ""


# ---------------------------------------------------------------------------
# Installation into the Stable tree's own encoding registry
# ---------------------------------------------------------------------------

def install_linear_tokenizer() -> int:
    """Seed token_counter._encoding_cache with linear adapters.

    Idempotent.  Returns the number of encodings now adapted.  Never raises:
    when tiktoken is absent the Stable engine falls back to its heuristic
    estimator, which is already linear, and there is nothing to adapt.
    """
    try:
        from server.engine_rebuild import wheel_tokens as token_counter
    except Exception:
        return 0

    try:
        import tiktoken
    except Exception:
        return 0

    names = set(token_counter._ENCODINGS)

    installed = 0
    for name in sorted(names):
        current = token_counter._encoding_cache.get(name)
        if isinstance(current, LinearEncoding):
            installed += 1
            continue
        try:
            base = current if current is not None else tiktoken.get_encoding(name)
            token_counter._encoding_cache[name] = LinearEncoding(base, name=name)
            installed += 1
        except Exception:
            continue
    return installed


def uninstall_linear_tokenizer() -> int:
    """Unwrap every adapter, restoring the real encodings.  Idempotent."""
    try:
        from server.engine_rebuild import wheel_tokens as token_counter
    except Exception:
        return 0

    removed = 0
    for name, enc in list(token_counter._encoding_cache.items()):
        if isinstance(enc, LinearEncoding):
            token_counter._encoding_cache[name] = enc._base
            removed += 1
    return removed


def linear_tokenizer_is_installed() -> bool:
    """True when every cached encoding is an adapter (and there is one)."""
    try:
        from server.engine_rebuild import wheel_tokens as token_counter
    except Exception:
        return False
    cache = token_counter._encoding_cache
    if not cache:
        return False
    return all(isinstance(v, LinearEncoding) for v in cache.values())
