"""
bash_parser.tokenizer -- Character-level bash tokenizer.

Converts a raw bash command string into a flat list of typed token tuples
that ``parser.py`` can consume. The tokenizer is character-level (rather
than shlex-based) because shlex has no concept of ``$(...)`` or ``<(...)``
syntactic boundaries; detecting those constructs with depth-tracking is
essential for the permission engine's audit.

Token type constants are defined in this module and consumed by
``parser.py`` directly via relative import; they are not re-exported
at package root.

THE VALUE CONTRACT (what a WORD token's value means)
----------------------------------------------------
A token value is the word's LITERAL VALUE -- what bash itself would hand the
command as one element of ``argv`` -- with quote DELIMITERS removed and adjacent
quoted/unquoted runs concatenated. ``C:/tmp/"a"b".txt"`` is one token whose value
is ``C:/tmp/ab.txt``; ``'it'\\''s.txt'`` is one token whose value is ``it's.txt``.
Every quote character remaining in a value is therefore DATA, never syntax.

This is the tokenizer's stated responsibility, not a new one: ``confinement/
effects.py``'s ``_collect_redirects`` already documents "quote-awareness is the
tokenizer's job". Before the dequote slice only HALF of it was honoured -- a
quoted ``>`` correctly never became a ``RedirectNode`` (structure), while the
value kept its delimiters, so ``Path('"C:/x/y.txt"')`` was not absolute, got
joined onto the working directory, and the analyser and the executor disagreed
about which location a command touches.

EXPANSION IS NOT DEQUOTING, AND IS NOT DONE HERE.
``$VAR``, ``$(...)``, backticks, globs and a leading ``~`` are passed through as
literal text. That is deliberate: dequoting is decidable from the token alone,
expansion is not (it needs the environment and the filesystem). The consequence
is owned downstream -- ``confinement/effects.py`` flags a path-bearing token that
still carries substitution syntax as an incomplete resolution, so it cards rather
than being resolved confidently-wrong.

DERIVED FROM BASH, NOT COPIED FROM THE POWERSHELL LEXER. The two disagree in
ways that matter: bash single quotes are WHOLLY literal with no ``''`` doubling
escape, so ``'a''b'`` is two adjacent literal runs concatenating to ``ab``,
whereas PowerShell's ``''`` is an escaped quote. Every rule below was checked by
executing GNU bash 5.2.37 on 2026-08-01 (ADR-022: our own code is never the
oracle); the measured input/output pair is quoted at each decision point.
"""

from __future__ import annotations

import re

from .heredoc import read_heredoc_body
from .quoting import decode_ansi_c, unescape_backtick

_ASSIGN_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

#: How many `$( )` / `<( )` bodies may enclose one another before the command
#: cards as unreadable. Above the parser's own depth limit (walker
#: ``parse_bash_command``, 32), so the parser's limit is the one that normally
#: speaks; this one only keeps the matcher's recursion off Python's stack limit.
MAX_SUBSTITUTION_NEST = 64

#: Character states, parallel to a word's value, one per VALUE character.
#: ``U`` unquoted · ``D`` inside a double-quoted span · ``L`` literal (single
#: quoted, backslash-escaped, or ANSI-C decoded). Only the tokenizer consumes
#: this; it never leaves the module. It exists because quote-STRIPPING alone
#: would silently change STRUCTURE: bash recognises ``a=b`` as an assignment
#: only when the name and the ``=`` are entirely unquoted, so ``"a"=b`` runs a
#: COMMAND named ``a=b`` (measured). Without the states, dequoting ``"a"=b`` to
#: ``a=b`` would convert a command into an assignment -- a structural change
#: this slice is explicitly forbidden to make.
_ST_UNQUOTED = "U"
_ST_DOUBLE = "D"
_ST_LITERAL = "L"


def _lead_quoted(states: str) -> bool:
    """True when a word's FIRST VALUE CHARACTER arrived quoted or escaped.

    THE ONE BIT OF PROVENANCE THAT OUTLIVES THE VALUE CONTRACT, and the only one
    downstream needs. Tilde expansion is the sole grammar rule keyed on the
    leading character's quoting, and a dequoted value cannot answer it: `"~"/x`
    and `~/x` both have the value `~/x`. Everything else the states string knows
    is consumed here in the tokenizer (assignment classification) and does not
    leave the module.

    Derived from the state alphabet rather than restating it -- anything that is
    not UNQUOTED is quoted for this purpose, so a future state (say a new quoting
    form) is literal by default, which is the fail-safe direction: bash expands a
    tilde in strictly fewer cases than it leaves one alone. Measured 2026-08-01:
    `"~/x"`, `'~/x'`, `"~"/x` and `\\~/x` are all literal; `~/x` and `~/"x y"`
    both expand.

    An empty value (from `''`) has no leading character and no tilde to expand,
    so it reports False.
    """
    return bool(states) and states[0] != _ST_UNQUOTED

TOK_WORD = "WORD"
TOK_ASSIGN = "ASSIGN"
TOK_PIPE = "PIPE"
TOK_AND = "AND"
TOK_OR = "OR"
TOK_SEMI = "SEMI"
TOK_BG = "BG"
TOK_REDIR = "REDIR"
TOK_HEREDOC = "HEREDOC"
TOK_HERESTRING = "HERESTRING"
TOK_LPAREN = "LPAREN"
TOK_RPAREN = "RPAREN"

#: Kinds of a LIVE substitution span recorded on a word. ``substitutions``
#: re-exports the first two; one spelling, one home (``walker`` derives its
#: hiding kinds from these).
KIND_DOLLAR_PAREN = "dollar_paren"
KIND_BACKTICK = "backtick"
KIND_PROC_SUB_IN = "proc_sub_in"
KIND_PROC_SUB_OUT = "proc_sub_out"
_PROC_SUB_KIND = {"<": KIND_PROC_SUB_IN, ">": KIND_PROC_SUB_OUT}


class _ParseError(Exception):
    """Internal signal that the input cannot be safely parsed."""


class _Tokenizer:
    """Character-level bash tokenizer with quote-state awareness."""

    def __init__(self, text: str, start: int = 0, *, stop_at_close: bool = False,
                 nest: int = 0) -> None:
        self.text = text
        self.i = start
        self.n = len(text)
        self.tokens: list[tuple] = []
        # Stop mode (``match_paren``): read the body of a `$( )` / `<( )` /
        # `>( )` exactly as the main loop reads a script, and stop just past the
        # `)` that closes it at paren depth 0. ``nest`` counts how many such
        # bodies enclose this one, so nesting is bounded before Python's stack.
        self._stop_at_close = stop_at_close
        self._nest = nest
        self._paren_depth = 0
        # Here-documents whose operator has been read but whose body has not:
        # bash reads a body only after the NEXT unquoted newline, so the rest of
        # the opening line is ordinary command text (`cat <<EOF | sh`). Each
        # entry is (token index, delimiter); the body is filled in at the
        # newline, in order, which is also how several on one line work.
        self._pending_heredocs: list[tuple[int, str, bool]] = []

    def _sep(self, tok: tuple) -> None:
        """Emit a separator token. A third slot flags one written on a
        here-document's OPENING line (a body is still pending): what follows it
        runs, but it sits above a body that can push it out of view, so the
        parser marks those commands (``cat <<EOF | sh``, ``cat <<EOF; cmd``)."""
        self.tokens.append((*tok, bool(self._pending_heredocs)))

    def _peek(self, k: int = 0) -> str:
        j = self.i + k
        return self.text[j] if j < self.n else ""

    def run(self) -> list[tuple]:
        while self.i < self.n:
            c = self.text[self.i]
            if c in " \t":
                self.i += 1
                continue
            if c == "\r" and self._peek(1) == "\n":
                # CRLF is a line end here; where a CR decides whether a
                # here-document ends, the dual-reading rule in
                # ``_read_heredoc_body`` (THE CRLF DECISION) speaks.
                self.i += 1
                continue
            if c == "\n":
                self.tokens.append((TOK_SEMI, ";"))
                crlf = self.i > 0 and self.text[self.i - 1] == "\r"
                self.i += 1
                self._read_pending_heredoc_bodies(crlf)
                continue
            if c == "\\" and self._peek(1) == "\n":
                # A line continuation between words is removed before bash
                # reads words (measured: `echo hi; \<NL> echo RAN` runs
                # `echo RAN`), so it neither is nor starts a word (addendum 3).
                self.i += 2
                continue
            if c == "#":
                while self.i < self.n and self.text[self.i] != "\n":
                    self.i += 1
                continue
            if c in "|&;":
                self._read_control_operator(c)
                continue
            if c in "<>" and self._peek(1) == "(":
                # `<(cmd)` / `>(cmd)` starts a WORD that goes on past the span
                # (measured: `<(true)x` is `/dev/fd/63x`), exactly like a
                # word-initial `$(`, backtick or `$((`, which also fall through
                # to ``_emit_word`` -- `$(true)#` is ONE word, never a span
                # followed by a comment (addendum 3, C1).
                self._emit_word()
                continue
            if c == "<":
                self._read_input_operator()
                continue
            if c == ">" or (c.isdigit() and self._peek(1) == ">"):
                self._read_output_operator()
                continue
            if c == "(":
                self._paren_depth += 1
                self.tokens.append((TOK_LPAREN, "("))
                self.i += 1
                continue
            if c == ")":
                self.i += 1
                if self._stop_at_close and self._paren_depth == 0:
                    if self._pending_heredocs:
                        # `$(cat <<EOF)`: the body would have to come from past
                        # the substitution. Not guessed: the command cards.
                        raise _ParseError("here-document body missing inside substitution")
                    return self.tokens
                self._paren_depth -= 1
                self.tokens.append((TOK_RPAREN, ")"))
                continue
            self._emit_word()
        if self._stop_at_close:
            raise _ParseError("unbalanced parenthesis")
        if self._pending_heredocs:
            # A here-document with no body line at all. Fail closed: the caller
            # cards an unparseable command (never BLOCK, never auto-run).
            raise _ParseError("unterminated here-document")
        return self.tokens

    def _emit_word(self) -> None:
        """Read one word at ``self.i`` and append its WORD / ASSIGN token.

        Slot 3 of a WORD / ASSIGN token: every LIVE substitution span in the
        word, ``(kind, inner)``, recorded where it was read. The parser attaches
        exactly these; it never re-finds spans in the dequoted value, where a
        single-quoted `$(` or backtick looks like live syntax and can pair with,
        or wrap, a real span and hide it (permsafe-A addendum 2). A name and its
        `=` are wholly unquoted and span-free, so an assignment's spans are its
        value's.

        NO EMPTY WORD unless a quoted run was read (addendum 3, C3): `''` and
        `""` are real empty arguments, but a bare line continuation is not a
        word, and an empty WORD token used to take the program slot so the
        real program became an argument nobody classified."""
        start = self.i
        word, states, spans, quoted_run = self._read_word()
        if self.i == start:
            raise _ParseError(f"unreadable character {self.text[start]!r}")
        if not word and not quoted_run:
            return
        if self._looks_like_assignment(word, states):
            eq = word.index("=")
            self.tokens.append((TOK_ASSIGN, word[:eq], word[eq + 1:], spans))
            return
        # Slot 2 is the ONE bit of quote provenance that survives the value
        # contract: was the word's LEADING character quoted? bash expands a
        # tilde only when it is not, and the dequoted value cannot answer that
        # -- `"~"/x` and `~/x` have the SAME value. Appended rather than
        # substituted: the parser's word and redirect readers index `tok[1]`
        # positionally, so the first two slots keep their meaning.
        self.tokens.append((TOK_WORD, word, _lead_quoted(states), spans))

    def _read_control_operator(self, c: str) -> None:
        """Read ``|``, ``||``, ``&``, ``&&``, ``&>`` or ``;`` at ``self.i``."""
        nxt = self._peek(1)
        if c == "|":
            self._sep((TOK_OR, "||") if nxt == "|" else (TOK_PIPE, "|"))
            self.i += 2 if nxt == "|" else 1
        elif c == ";":
            self._sep((TOK_SEMI, ";"))
            self.i += 1
        elif nxt == "&":
            self._sep((TOK_AND, "&&"))
            self.i += 2
        elif nxt == ">":
            self.tokens.append((TOK_REDIR, -1, "&>"))
            self.i += 2
        else:
            self._sep((TOK_BG, "&"))
            self.i += 1

    def _read_output_operator(self) -> None:
        """Read ``>``, ``>>``, ``N>`` or ``N>>`` at ``self.i`` (``>(`` is a
        word, handled by the caller)."""
        j = self.i
        while j < self.n and self.text[j].isdigit():
            j += 1
        fd = int(self.text[self.i:j]) if j > self.i else 1
        if j + 1 < self.n and self.text[j + 1] == ">":
            self.tokens.append((TOK_REDIR, fd, ">>"))
            self.i = j + 2
        else:
            self.tokens.append((TOK_REDIR, fd, ">"))
            self.i = j + 1

    def _read_input_operator(self) -> None:
        """Read the operator at a ``<``: a here-string, a here-document or a
        plain input redirect (``<(`` is a word, handled by the caller)."""
        nxt = self._peek(1)
        if nxt == "<" and self._peek(2) == "<":
            # Here-string: its own token, so it never swallows the line.
            self.tokens.append((TOK_HERESTRING, "<<<"))
            self.i += 3
        elif nxt == "<":
            self.i += 2
            strip_tabs = self._peek() == "-"
            if strip_tabs:
                self.i += 1                # `<<-`: leading TABS stripped
            delim, quoted = self._read_heredoc_delim()
            # The body starts on the NEXT line; it is read when that line
            # break is reached, and filled into this token then.
            self._pending_heredocs.append((len(self.tokens), delim, strip_tabs))
            self.tokens.append((TOK_HEREDOC, delim, "", quoted))
        else:
            self.tokens.append((TOK_REDIR, 0, "<"))
            self.i += 1

    @staticmethod
    def _looks_like_assignment(word: str, states: str) -> bool:
        """True when *word* is a bash variable assignment.

        Bash recognises an assignment only when the NAME and the ``=`` are
        entirely UNQUOTED; quoting inside the VALUE is irrelevant. Measured in
        GNU bash 5.2.37 on 2026-08-01:

            a=b       -> assigns ($a == "b")
            a=b"c"    -> assigns ($a == "bc")     -- quoted VALUE is fine
            "a"=b     -> "bash: a=b: command not found"
            a"="b     -> "bash: a=b: command not found"
            'a'=b     -> "bash: a=b: command not found"
            a\\=b      -> "bash: a=b: command not found"

        The *states* string is what makes those last four still classify as
        commands after the delimiters are stripped out of the value.
        """
        eq = word.find("=")
        if eq <= 0:
            return False
        if any(s != _ST_UNQUOTED for s in states[:eq + 1]):
            return False
        # ASCII only, as bash (measured: `\u00fcn\u00ef=x ls` runs a program
        # named `\u00fcn\u00ef=x`); str.isalpha alone would accept any script.
        return _ASSIGN_NAME.fullmatch(word[:eq]) is not None

    def _read_word(self) -> tuple[str, str, tuple, bool]:
        """Read one word, returning ``(value, states, spans, quoted_run)``.

        ``value`` is the word's literal value per the module's value contract;
        ``states`` is the parallel per-character state string; ``spans`` is a
        tuple of ``(kind, inner)``, one per LIVE ``$( )``, backtick, ``<( )``
        or ``>( )`` span in the order read, including those inside a ``${ }``
        (single-quoted, ANSI-C and backslash-escaped text never yields one);
        ``quoted_run`` is True when a quoted run was read, even an empty one
        (`''` starts a word: `''`echo rm` x` runs the program `rm`, measured).
        Adjacent runs concatenate for free -- the loop accumulates into ONE
        buffer until a break character, so ``C:/tmp/"a"b".txt"`` is one word
        with the value ``C:/tmp/ab.txt`` (measured: argc=1).

        A substitution never ends a word, wherever it sits (addendum 3, C1):
        `$(echo a)#`, `` `echo b`# ``, `<(true)x` and `a<(true)` are each ONE
        word (measured). Each span's text is kept verbatim in the value.
        """
        out: list[str] = []
        states: list[str] = []
        spans: list[tuple[str, str]] = []
        quoted_run = False

        def emit(text: str, state: str) -> None:
            if text:
                out.append(text)
                states.append(state * len(text))

        while self.i < self.n:
            c = self.text[self.i]
            if c in " \t\n" or (c == "\r" and self._peek(1) == "\n"):
                break
            if c in "<>" and self._peek(1) == "(":
                start_ss = self.i
                spans.append((_PROC_SUB_KIND[c], self._read_balanced_paren(self.i + 1)))
                emit(self.text[start_ss:self.i], _ST_UNQUOTED)
                continue
            if c in "|&;<>()":
                break
            if c == "`":
                bt_start = self.i
                spans.append((KIND_BACKTICK, self._read_backtick()))
                emit(self.text[bt_start:self.i], _ST_UNQUOTED)
                continue
            if c == "$" and self._peek(1) == "{":
                self._read_param(emit, spans, _ST_UNQUOTED)
                continue
            if c in "'\"" or (c == "$" and self._peek(1) in ("'", '"')):
                quoted_run = True
            if c == "'":
                # Wholly literal, no escapes -- the scan was already bash-shaped;
                # only the value construction lagged. `'a''b'` -> `ab` is two
                # adjacent runs concatenating, NOT PowerShell's `''` escape.
                end = self.text.find("'", self.i + 1)
                if end == -1:
                    raise _ParseError("unterminated single quote")
                emit(self.text[self.i + 1:end], _ST_LITERAL)
                self.i = end + 1
                continue
            if c == '"':
                self.i += 1
                self._read_double_quoted(emit, spans)
                continue
            if c == "$" and self._peek(1) == "'":
                # ANSI-C quoting: `$'a\tb'` -> a<TAB>b (measured). Left undecoded
                # this is a live analyser-evasion surface, not a cosmetic gap:
                # `$'\x2e\x65\x6e\x76'` is exactly `.env` to bash (measured).
                self.i += 2
                emit(self._read_ansi_c(), _ST_LITERAL)
                continue
            if c == "$" and self._peek(1) == '"':
                # Locale-translation quoting. With no message catalogue it is
                # exactly a double-quoted string: `$"abc"` -> `abc` (measured).
                self.i += 2
                self._read_double_quoted(emit, spans)
                continue
            if c == "\\" and self.i + 1 < self.n:
                nxt = self.text[self.i + 1]
                self.i += 2
                if nxt != "\n":
                    # Outside quotes a backslash makes the NEXT character literal,
                    # whatever it is (measured: `\;` -> `;`, `\ x` -> ` x`).
                    # Backslash-newline is a line continuation and disappears.
                    emit(nxt, _ST_LITERAL)
                continue
            if c == "$" and self.i + 1 < self.n and self.text[self.i + 1] == "(":
                start_ss = self.i
                spans.append((KIND_DOLLAR_PAREN,
                              self._read_balanced_paren(self.i + 1, arith=True)))
                emit(self.text[start_ss:self.i], _ST_UNQUOTED)
                continue
            emit(c, _ST_UNQUOTED)
            self.i += 1
        return "".join(out), "".join(states), tuple(spans), quoted_run

    def _read_param(self, emit, spans: list, state: str) -> None:
        """Consume the ``${ ... }`` at ``self.i`` as ONE unit (``read_param``),
        emit its text verbatim and record the live spans inside it."""
        start = self.i
        end, inner = read_param(self.text, start, nest=self._nest + 1,
                                in_double_quotes=(state == _ST_DOUBLE))
        spans.extend(inner)
        self.i = end
        emit(self.text[start:end], state)

    #: Inside a double-quoted span bash keeps the backslash SPECIAL only before
    #: these characters; before anything else BOTH characters stay literal.
    #: Measured: `"a\\b"` -> `a\b`, `"a\qb"` -> `a\qb`, `"a\"b"` -> `a"b`.
    _DQ_ESCAPABLE = '$`"\\'

    def _read_double_quoted(self, emit, spans: list) -> None:
        """Consume a double-quoted span. ``self.i`` points JUST PAST the opening
        quote on entry and just past the closing quote on return.

        Command substitutions and backticks are emitted VERBATIM, delimiters and
        all: they are unexpanded text, and the honesty flag in
        ``confinement/effects.py`` is what stops a path still carrying them from
        being resolved confidently-wrong. Each one is also recorded in *spans*
        (``_read_word``): it is live syntax bash runs.
        """
        while self.i < self.n and self.text[self.i] != '"':
            ch = self.text[self.i]
            if ch == "\\" and self.i + 1 < self.n:
                nxt = self.text[self.i + 1]
                self.i += 2
                if nxt == "\n":
                    continue                       # line continuation: removed
                if nxt in self._DQ_ESCAPABLE:
                    emit(nxt, _ST_LITERAL)
                else:
                    emit("\\" + nxt, _ST_DOUBLE)   # both characters are literal
                continue
            if ch == "$" and self.i + 1 < self.n and self.text[self.i + 1] == "(":
                start_ss = self.i
                spans.append((KIND_DOLLAR_PAREN,
                              self._read_balanced_paren(self.i + 1, arith=True)))
                emit(self.text[start_ss:self.i], _ST_DOUBLE)
                continue
            if ch == "`":
                bt_start = self.i
                spans.append((KIND_BACKTICK, self._read_backtick(in_double_quotes=True)))
                emit(self.text[bt_start:self.i], _ST_DOUBLE)
                continue
            if ch == "$" and self._peek(1) == "{":
                # `"${x:-"'"}"`: the inner `"'"` is a nested quote, not the end
                # of this span (measured) -- read the `${ }` as one unit.
                self._read_param(emit, spans, _ST_DOUBLE)
                continue
            emit(ch, _ST_DOUBLE)
            self.i += 1
        if self.i >= self.n:
            raise _ParseError("unterminated double quote")
        self.i += 1

    def _read_ansi_c(self) -> str:
        """Decode a ``$'...'`` span (``quoting.decode_ansi_c``). ``self.i``
        points JUST PAST the opening quote on entry and just past the closing
        quote on return. Unterminated input raises, matching the plain
        single-quote branch: the command cards (the fail-honest path)."""
        decoded, self.i = decode_ansi_c(self.text, self.i)
        if decoded is None:
            raise _ParseError("unterminated ANSI-C quote")
        return decoded

    def _read_balanced_paren(self, open_idx: int, *, arith: bool = False) -> str:
        """Given open_idx pointing at '(', read through the matching ')' the way
        bash does (``match_paren``). Advances self.i to just past it and
        returns the text between. ``arith`` is set for a ``$(`` opener."""
        end = match_paren(self.text, open_idx, nest=self._nest + 1, arith=arith)
        self.i = end
        return self.text[open_idx + 1:end - 1]

    def _read_backtick(self, *, in_double_quotes: bool = False) -> str:
        """Read the backtick span at ``self.i``: return the script it runs
        (``unescape_backtick``), advance just past the closing backtick."""
        if self.i >= self.n or self.text[self.i] != "`":
            raise _ParseError("expected '`'")
        end = _skip_backtick(self.text, self.i)
        if end < 0:
            raise _ParseError("unbalanced backtick")
        inner = self.text[self.i + 1:end - 1]
        self.i = end
        return unescape_backtick(inner, in_double_quotes=in_double_quotes)

    def _read_heredoc_delim(self) -> tuple[str, bool]:
        """Read a here-document delimiter WORD. Bash dequotes it and, when ANY
        part was quoted or escaped, reads the body literally -- measured:
        `<<'EOF'`, `<<"EOF"`, `<<\\EOF` and `<<E"OF"` all leave `$(...)` in the
        body unexpanded. Reusing ``_read_word`` gives exactly that: the value
        is the delimiter, and any non-unquoted state means quoted. A missing
        delimiter is a parse error (the command cards)."""
        while self.i < self.n and self.text[self.i] in " \t":
            self.i += 1
        word, states, _spans, _quoted_run = self._read_word()
        if not word:
            raise _ParseError("missing here-document delimiter")
        return word, any(st != _ST_UNQUOTED for st in states)

    def _read_pending_heredoc_bodies(self, crlf: bool) -> None:
        """Fill every pending here-document's body, in order, from the text
        after the newline that ended their opening line (``crlf`` when that
        line ended ``\\r\\n``)."""
        pending, self._pending_heredocs = self._pending_heredocs, []
        for idx, delim, strip_tabs in pending:
            _, _d, _b, quoted = self.tokens[idx]
            body = self._read_heredoc_body(delim, strip_tabs, crlf)
            self.tokens[idx] = (TOK_HEREDOC, delim, body, quoted)

    def _read_heredoc_body(self, delim: str, strip_tabs: bool, crlf: bool) -> str:
        """Read a body from ``self.i`` through its delimiter line, as bash does
        (``heredoc.read_heredoc_body``: exact end line; THE CRLF DECISION). A
        body it refuses -- ambiguous end line, never terminated -- raises."""
        body, self.i, why = read_heredoc_body(self.text, self.i, delim,
                                              strip_tabs=strip_tabs, crlf=crlf)
        if body is None:
            raise _ParseError(why)
        return body


def read_param(text: str, j: int, *, nest: int = 1,
               in_double_quotes: bool = False) -> tuple[int, list]:
    """Read the ``${ ... }`` opening at ``text[j]`` as ONE unit, as bash does.

    Returns ``(index just past its closing }, live spans inside it)``.
    Measured, GNU bash 5.2.37 (addendum 3): a ``)`` inside ``${ }`` does not
    close an enclosing ``$( )``, a quote inside it is a NESTED quote that does
    not end an enclosing ``"..."``, and a bare ``{`` is NOT counted
    (``${x:-{a}b}`` prints ``{ab}``). A live ``$( )``, backtick or nested
    ``${ }`` inside runs, so it is recorded like any other span.

    FAIL CLOSED where bash's reading is not reproduced exactly: a quote, a
    bare ``(`` / ``)`` or a bare ``{`` inside, an unterminated unit, or
    nesting past ``MAX_SUBSTITUTION_NEST`` raises ``_ParseError`` -- the
    command cards (never_auto), it is never read as something smaller."""
    if nest > MAX_SUBSTITUTION_NEST:
        raise _ParseError("parameter expansion nesting too deep")
    n = len(text)
    spans: list[tuple[str, str]] = []
    k = j + 2
    while k < n:
        c = text[k]
        if c == "}":
            return k + 1, spans
        if c == "\\":
            if k + 1 >= n:
                break
            k += 2
            continue
        if c == "$" and k + 1 < n and text[k + 1] == "(":
            end = match_paren(text, k + 1, nest=nest + 1, arith=True)
            spans.append((KIND_DOLLAR_PAREN, text[k + 2:end - 1]))
            k = end
            continue
        if c == "$" and k + 1 < n and text[k + 1] == "{":
            k, inner = read_param(text, k, nest=nest + 1,
                                  in_double_quotes=in_double_quotes)
            spans.extend(inner)
            continue
        if c == "`":
            end = _skip_backtick(text, k)
            if end < 0:
                break
            spans.append((KIND_BACKTICK, unescape_backtick(
                text[k + 1:end - 1], in_double_quotes=in_double_quotes)))
            k = end
            continue
        if c in "'\"(){":
            raise _ParseError(f"{c!r} inside ${{...}} is not read bash-exactly")
        k += 1
    raise _ParseError("unterminated ${...}")


def _skip_backtick(text: str, j: int) -> int:
    """Index just past the backtick span opening at ``text[j]``, or -1."""
    j += 1
    while j < len(text):
        if text[j] == "\\" and j + 1 < len(text):
            j += 2
            continue
        if text[j] == "`":
            return j + 1
        j += 1
    return -1


def arith_end(text: str, j: int, nest: int) -> int:
    """Where a ``$((`` span whose expression starts at ``text[j]`` ends (just
    past its ``))``), or -1 when it is not arithmetic.

    Bash tries arithmetic first and falls back to a command substitution (see
    ``substitutions``). Inside an expression ``#`` and ``<<`` are operators,
    not a comment or a here-document, so this is a plain paren count with quotes
    skipped; a nested ``$( )`` is read by ``match_paren`` as bash reads it."""
    n = len(text)
    depth = 0
    while j < n:
        c = text[j]
        if c == "\\" and j + 1 < n:
            j += 2
            continue
        if c in "'\"":
            k = j + 1
            while k < n and text[k] != c:
                k += 2 if (c == '"' and text[k] == "\\") else 1
            if k >= n:
                return -1
            j = k + 1
            continue
        if c == "$" and j + 1 < n and text[j + 1] == "(":
            j = match_paren(text, j + 1, nest=nest + 1, arith=True)
            continue
        if c == "$" and j + 1 < n and text[j + 1] == "{":
            j, _spans = read_param(text, j, nest=nest + 1)   # a `)` inside is not ours
            continue
        if c == "`":
            j = _skip_backtick(text, j)
            if j < 0:
                return -1
            continue
        if c == "(":
            depth += 1
        elif c == ")":
            if depth:
                depth -= 1
            else:
                return j + 2 if j + 1 < n and text[j + 1] == ")" else -1
        j += 1
    return -1


def match_paren(text: str, open_idx: int, *, nest: int = 1, arith: bool = False) -> int:
    """Index just past the ``)`` that closes the ``(`` at ``text[open_idx]``.

    READ AS BASH READS IT (permsafe-A addendum B1). The body of ``$( )``,
    ``<( )`` and ``>( )`` is a script, so it is read by the tokenizer itself in
    stop mode: a ``#`` at a word start opens a comment and a here-document body
    is skipped, so a quote or ``)`` in either neither pairs with a later quote
    nor closes the span. The former character matcher ignored both, and a quote
    inside a comment swallowed a following ``); rm -rf ~``. ``arith`` (a
    ``$(`` opener) first tries ``$((...))`` arithmetic, as bash does.

    Raises ``_ParseError`` when there is no closing ``)`` or nesting passes
    ``MAX_SUBSTITUTION_NEST`` -- the command cards."""
    if open_idx >= len(text) or text[open_idx] != "(":
        raise _ParseError("expected '('")
    if nest > MAX_SUBSTITUTION_NEST:
        raise _ParseError("substitution nesting too deep")
    if arith and open_idx + 1 < len(text) and text[open_idx + 1] == "(":
        end = arith_end(text, open_idx + 2, nest)
        if end >= 0:
            return end
    sub = _Tokenizer(text, open_idx + 1, stop_at_close=True, nest=nest)
    sub.run()
    return sub.i
