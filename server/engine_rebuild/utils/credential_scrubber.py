"""credential_scrubber.py -- THE recogniser for saved secrets, and the mask.

``is_credential_key`` says whether a setting NAME holds a saved secret (split
into words, so ``apiKey``, ``API_KEY_2`` and ``api-keys`` are one name).
``is_secret_setting`` adds the value, for the one family a name cannot settle:
a name ending in ``tokens`` is a count when it holds a number or digits
(``max_tokens``) and a list of secrets otherwise (``github_tokens``). The config write guard,
the mask the model reads (``CredentialScrubber``), the Settings screen and the
child-process environment scrub all ask these, at call time
(tests/test_configguard.py holds them to it). The mask returns a fresh deep
copy with secret values replaced; its input is never mutated.
"""
from __future__ import annotations

import copy
import re
from typing import Any, Iterable

__all__ = [
    "CREDENTIAL_SUFFIXES",
    "DEFAULT_REDACTED_PLACEHOLDER",
    "CredentialScrubber",
    "is_count_value",
    "is_credential_key",
    "is_secret_setting",
    "names_a_count",
    "setting_name_words",
]


# Suffix tuple (not a frozenset) because suffix matching calls str.endswith, which
# expects a tuple of suffixes. Order within the tuple has no semantic effect; we
# keep the most specific suffixes first to make diffs easier to read.
CREDENTIAL_SUFFIXES: tuple[str, ...] = (
    "_api_key",
    "_token",
    "_secret",
    "_password",
    "_credentials",
    "_key",
)


# BCG-composed sentinel value emitted in place of credential leaves. Composed
# from the behavioural intent: "replace the value with a placeholder string
# that communicates to any downstream caller that the value has been withheld
# from view because it contains sensitive credential material." Recompose from
# that intent statement alone if a rewrite is needed. Do NOT reference any
# other implementation's sentinel string when adjusting this marker.
DEFAULT_REDACTED_PLACEHOLDER: str = "<withheld: sensitive credential>"


# The words that make a setting name a saved secret when the name ENDS with one,
# in any spelling (snake, camel, hyphen, plural). Joined forms are listed because
# "apikey" has no word boundary to split on.
_SECRET_WORDS = frozenset({
    "key", "token", "secret", "password", "passwd", "passphrase", "credential",
    "apikey", "privatekey", "secretkey", "accesskey", "accesstoken", "authtoken",
    "refreshtoken", "bottoken",
})
# "tokens" is a COUNT in almost every AI setting (max_tokens, budget_tokens,
# max_flush_tokens). Where only the NAME is known (an environment variable's
# name, a path part), a plural "tokens" after another word is a secret when that
# word names a kind of credential, and a bare "tokens" always is. Where the value
# is known, ``is_secret_setting`` lets the value decide instead.
_CREDENTIAL_TOKEN_KINDS = frozenset({
    "api", "access", "auth", "bearer", "bot", "refresh", "session", "oauth", "id",
    "personal", "service", "app", "client", "secret",
})
_NAME_SEPARATORS = re.compile(r"[^0-9A-Za-z]+")
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_TRAILING_DIGITS = re.compile(r"[0-9]+$")
# A last word that only labels a copy: a number (``api_key_2``) or a version
# (``api_key_v2``, ``tokenV3``). Dropped before the last-word test.
_COPY_LABEL = re.compile(r"(?:v)?[0-9]+")
# Words that start with "key" but name no key: after ``private`` they are not a
# private key (``private_keyboard_layout``). Every other key* word is (keyring,
# keystore, keypair, keyfile ... and any spelling not listed), so an unknown
# word fails toward hiding. tests/test_configguard.py HARMLESS_NAMES pins each.
_NOT_A_KEY_WORDS = ("keyboard", "keypad", "keyword", "keystroke", "keynote", "keyframe")


def setting_name_words(name: Any) -> tuple[str, ...]:
    """A setting or variable name as lowercase words: ``apiKey``, ``api-key``,
    ``API_KEY`` and ``api_key`` all become ``("api", "key")``. A trailing number
    or version is dropped, since it labels a copy (``api_key_2``, ``apiKey2``,
    ``api_key_v2``, ``token1`` are ``("api", "key")`` and ``("token",)``).
    Empty for a non-string. The normaliser every name recogniser shares."""
    if not isinstance(name, str):
        return ()
    words: list[str] = []
    for chunk in _NAME_SEPARATORS.split(name):
        words.extend(part.lower() for part in _CAMEL_BOUNDARY.split(chunk) if part)
    while words and _COPY_LABEL.fullmatch(words[-1]):
        words.pop()
    if words:
        words[-1] = _TRAILING_DIGITS.sub("", words[-1])
    return tuple(words)


def _is_key_word(word: str) -> bool:
    """``key``, ``keyring``, ``keystore`` ...; not ``keyboard`` and its kind."""
    return word.startswith("key") and not word.startswith(_NOT_A_KEY_WORDS)


def _names_a_secret(words: tuple[str, ...]) -> bool:
    if not words:
        return False
    for first, second in zip(words, words[1:]):
        if first == "private" and _is_key_word(second):
            return True   # private_key_pem, sshPrivateKeyPath, private_keyring
    if any(word.startswith("private") and _is_key_word(word[7:]) for word in words):
        return True       # privatekey_path, privatekeyring
    last = words[-1]
    if last in _SECRET_WORDS:
        return True
    if not (last.endswith("s") and last[:-1] in _SECRET_WORDS):
        return False
    if last == "tokens" and len(words) > 1:
        return words[-2] in _CREDENTIAL_TOKEN_KINDS
    return True


def is_credential_key(
    key: str,
    suffixes: Iterable[str] = CREDENTIAL_SUFFIXES,
) -> bool:
    """Return ``True`` when ``key`` names a saved secret. THE ONE RECOGNISER
    for a name: the config write guard, the read-side mask the model sees, the
    Settings screen's redaction and its one-row save, and the child-process
    environment scrub all ask this function, directly or through
    ``is_secret_setting`` (tests/test_configguard.py holds them to it).

    The name is split into words first (``setting_name_words``), so camelCase,
    hyphens, letter case, plurals and a trailing copy number are one name:
    ``apiKey``, ``api-key``, ``api_keys``, ``keys``, ``accessToken``,
    ``api_key_2``. A name is a secret when its LAST word is a secret word (key,
    token, secret, password, passwd, passphrase, credential, or a joined form
    such as apikey), singular or plural, or when it holds ``private`` followed
    by a key word (``private_key_pem``, ``private_keyring``; not
    ``private_keyboard``) or a word starting ``privatekey``
    (``privatekey_path``). Name-only rule for
    counts: a plural ``tokens`` after another word is a secret only when that
    word names a credential kind (``access_tokens`` yes, ``max_tokens`` no);
    with the value in hand, ``is_secret_setting`` decides instead.
    ``keyboard``, ``token_budget`` and ``AWS_ACCESS_KEY_ID`` (last word ``id``)
    are not secrets. ``suffixes`` may add raw endswith suffixes on top; the
    default set is already covered by the word rule.
    """
    if not isinstance(key, str):
        return False
    if _names_a_secret(setting_name_words(key)):
        return True

    lowered = key.lower()
    for suffix in suffixes:
        if lowered.endswith(suffix):
            return True
        # Allow the bare word (suffix without its leading underscore) to count
        # as a match so config keys named exactly "token" or "secret" are not
        # skipped by the suffix-only rule. This is the same leniency the prior
        # exact-match frozenset provided for top-level scalar credentials.
        bare = suffix.lstrip("_")
        if lowered == bare:
            return True
    return False


def names_a_count(key: Any) -> bool:
    """True when the name's last word is ``tokens`` (``max_tokens``,
    ``githubTokens``, ``tokens``, ``api_tokens_2``): a count, or a list of
    saved tokens. Only the value can tell which (``is_secret_setting``)."""
    words = setting_name_words(key)
    return bool(words) and words[-1] == "tokens"


def is_count_value(value: Any) -> bool:
    """What a count holds: a number, nothing, or text of ASCII digits only
    (surrounding spaces and empty text allowed -- the rule an environment
    variable, which is always text, is judged by). Any other text, a list or an
    object is not -- under a ``tokens`` name it is taken as saved secrets."""
    if value is None or isinstance(value, (int, float)):
        return True
    if isinstance(value, str):
        text = value.strip()
        return text == "" or (text.isascii() and text.isdigit())
    return False


def is_secret_setting(
    key: Any,
    value: Any,
    suffixes: Iterable[str] = CREDENTIAL_SUFFIXES,
) -> bool:
    """``True`` when this entry of a config holds a saved secret: THE ONE
    RECOGNISER wherever the value is in hand. A name ending in ``tokens`` is
    decided by its value (``is_count_value``: a number, nothing or digits is a
    count; other text, a list or an object is secrets); every other name by
    ``is_credential_key``."""
    if names_a_count(key):
        return not is_count_value(value)
    return is_credential_key(key, suffixes)


class CredentialScrubber:
    """Return scrubbed deep copies of nested config payloads.

    Instances are immutable; construct once per suffix configuration and reuse
    across calls. The scrubber never walks back into the original input, so
    concurrent callers can share one instance without risking interleaved
    mutation of shared state.
    """

    def __init__(
        self,
        suffixes: Iterable[str] = CREDENTIAL_SUFFIXES,
        placeholder: str = DEFAULT_REDACTED_PLACEHOLDER,
    ) -> None:
        self._suffixes: tuple[str, ...] = tuple(suffixes)
        self._placeholder: str = placeholder

    @property
    def suffixes(self) -> tuple[str, ...]:
        """The extra raw endswith suffixes this scrubber adds on top of the
        word rule (``is_credential_key``); the default set adds nothing the
        word rule does not already catch."""
        return self._suffixes

    @property
    def placeholder(self) -> str:
        """Return the redaction placeholder emitted in place of credential values."""
        return self._placeholder

    def is_credential_key(self, key: str) -> bool:
        """``is_credential_key`` for a name alone, with this scrubber's suffixes."""
        return is_credential_key(key, self._suffixes)

    def is_secret_entry(self, key: Any, value: Any) -> bool:
        """``is_secret_setting`` for a name and its value, with this scrubber's
        suffixes: what the mask replaces."""
        return is_secret_setting(key, value, self._suffixes)

    def scrub(self, payload: Any) -> Any:
        """Return a deep copy of ``payload`` with credential leaves replaced.

        The original ``payload`` is never mutated. Nested dicts and lists are
        traversed recursively; scalar credential values are substituted with
        the configured placeholder. Non-dict, non-list inputs pass through
        unchanged because they cannot carry a keyed credential.
        """
        cloned = copy.deepcopy(payload)
        self._scrub_in_place(cloned)
        return cloned

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _scrub_in_place(self, node: Any) -> None:
        """Recursive in-place scrub of a (freshly cloned) structure."""
        if isinstance(node, dict):
            for key in list(node.keys()):
                if isinstance(key, str) and self.is_secret_entry(key, node[key]):
                    node[key] = self._placeholder
                else:
                    self._scrub_in_place(node[key])
        elif isinstance(node, list):
            for item in node:
                self._scrub_in_place(item)
