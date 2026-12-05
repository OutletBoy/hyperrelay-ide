"""
bash_parser.parser -- Recursive-descent parser over the tokenizer output.

Consumes the flat token list produced by ``tokenizer._Tokenizer`` and builds
a tree of node types defined in ``nodes``. Subshell bodies are parsed
recursively via ``_parse_inner`` which constructs its own tokenizer and
parser instance, tracking a depth counter so pathological nesting is
rejected before Python's call stack overflows.

``_parse_inner`` is the shared recursive kernel; both the public
``parse_bash_command`` entry point (in ``walker.py``) and the parser's
own subshell handling call into it.

THE TREE CARRIES EVERYTHING BASH RUNS (permsafe-A). A command substitution
runs wherever its word sits, so every substitution found inside a word -- the
program word, an argument, an assignment value, a redirect target, a
here-string, an unquoted here-document body -- is parsed into its FULL tree
(commands and redirects) and attached after the command that carries it, as a
``SubshellNode`` of the substitution's kind. Every consumer that walks the tree
(the danger check, the write-redirect check, the effects funnel) then sees it
with no scan of its own; before this, the walker re-scanned ARGUMENTS only and
kept only their command pairs, so assignment values, redirect targets, program
words, here-document bodies and every redirect inside a quoted substitution
were invisible.

A word's spans are the ones the TOKENIZER recorded where it read them (slot 3
of a WORD / ASSIGN token), never re-found in the dequoted value: there a
single-quoted `$(` or backtick is indistinguishable from live syntax and can
pair with, or wrap, a real span and hide it (permsafe-A addendum 2). Only raw
text bash itself scans -- an unquoted here-document body, an arithmetic
expression -- goes through ``substitutions.find_substitutions``.
"""

from __future__ import annotations

import re

from .nodes import (
    AssignmentNode,
    BashAST,
    BashNode,
    CommandNode,
    CompoundNode,
    EmptyNode,
    HeredocNode,
    PipelineNode,
    RedirectNode,
    SubshellNode,
)
from .substitutions import (
    KIND_ARITHMETIC,
    KIND_DOLLAR_PAREN,
    find_substitutions,
    is_arithmetic,
)
from .tokenizer import (
    KIND_PROC_SUB_IN,
    KIND_PROC_SUB_OUT,
    TOK_AND,
    TOK_ASSIGN,
    TOK_BG,
    TOK_HEREDOC,
    TOK_HERESTRING,
    TOK_LPAREN,
    TOK_OR,
    TOK_PIPE,
    TOK_REDIR,
    TOK_RPAREN,
    TOK_SEMI,
    TOK_WORD,
    _ParseError,
    _Tokenizer,
)

_PROC_SUB_KINDS = (KIND_PROC_SUB_IN, KIND_PROC_SUB_OUT)


def _chain(nodes: list[BashNode]) -> BashNode:
    if not nodes:
        return EmptyNode()
    core = nodes[0]
    for n in nodes[1:]:
        core = CompoundNode(left=core, op=";", right=n)
    return core


def _subst_node(kind: str, inner: str, depth: int, max_depth: int) -> SubshellNode:
    """Parse one substitution span into a ``SubshellNode`` one level deeper.

    Arithmetic runs no program of its own; only the substitutions nested inside
    it do, so its body is just those (bash's own rule, measured -- see
    ``substitutions``). Depth is checked here as well as in ``_parse_inner`` so
    an arithmetic-only chain cannot nest without bound."""
    if depth + 1 > max_depth:
        raise _ParseError("depth exceeded")
    if kind == KIND_DOLLAR_PAREN and is_arithmetic(inner):
        kind = KIND_ARITHMETIC
    if kind == KIND_ARITHMETIC:
        # The expression is raw text in which quotes are data (measured; see
        # ``substitutions``), so it is scanned, not read from token spans.
        parts = [_subst_node(k, i, depth + 1, max_depth)
                 for k, i in find_substitutions(inner[1:-1])]
        return SubshellNode(body=_chain(parts), kind=KIND_ARITHMETIC)
    return SubshellNode(body=_parse_inner(inner, depth + 1, max_depth).root, kind=kind)


#: Kind of the ``SubshellNode`` wrapping a command written after a here-document
#: operator on its opening line. Transparent to every walk; ``walker`` counts it
#: as out of plain view, like a substitution.
KIND_HEREDOC_TAIL = "heredoc_tail"

#: Kinds of the ``SubshellNode`` holding text a command runs as code
#: (permsafe-B): an ``eval`` or ``trap`` string, an ``alias`` body. Parsed like
#: a substitution so every walk sees it; ``walker`` counts it as out of plain
#: view. Text that cannot be read makes the whole command a parse failure.
KIND_EVAL = "eval"
KIND_ALIAS = "alias"


def _on_heredoc_line(tok) -> bool:
    return len(tok) > 2 and bool(tok[2])


class _Parser:
    def __init__(self, tokens: list[tuple], depth: int, max_depth: int) -> None:
        self.tokens = tokens
        self.pos = 0
        self.depth = depth
        self.max_depth = max_depth

    def _peek(self):
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _advance(self):
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def _at_end(self) -> bool:
        return self.pos >= len(self.tokens)

    _OP_MAP = {TOK_AND: "&&", TOK_OR: "||", TOK_SEMI: ";", TOK_BG: "&"}
    _SEPARATORS = (TOK_AND, TOK_OR, TOK_SEMI, TOK_BG)

    def parse_script(self) -> BashNode:
        while not self._at_end() and self._peek()[0] == TOK_SEMI:
            self._advance()
        if self._at_end():
            return EmptyNode()
        left = self.parse_pipeline()
        if self._at_end() or self._peek()[0] not in self._SEPARATORS:
            return left
        return self._fold_right(left)

    def parse_all(self) -> BashNode:
        """``parse_script`` that must use EVERY token. ``parse_script`` stops at
        a token no command can take (a stray ``)``); the tokens after it were
        silently dropped, so ``echo $(true # it's<NL>); rm -rf ~ #')`` -- a
        substitution a quote-blind matcher over-read -- lost the ``rm``. A
        leftover token is a parse error: the command cards (never_auto)."""
        root = self.parse_script()
        if not self._at_end():
            raise _ParseError(f"unexpected {self._peek()[0]} token")
        return root

    def _fold_right(self, first: BashNode) -> BashNode:
        if self._at_end() or self._peek()[0] not in self._SEPARATORS:
            return first
        op_tok = self._advance()
        op = self._OP_MAP[op_tok[0]]
        tail = _on_heredoc_line(op_tok)
        while not self._at_end() and self._peek()[0] == TOK_SEMI:
            self._advance()
            tail = False        # a line break came first: not the opening line
        if self._at_end():
            return CompoundNode(left=first, op=op, right=EmptyNode())
        right = self.parse_pipeline()
        if tail:
            right = SubshellNode(body=right, kind=KIND_HEREDOC_TAIL)
        right = self._fold_right(right)
        return CompoundNode(left=first, op=op, right=right)

    def parse_pipeline(self) -> BashNode:
        first = self.parse_command()
        stages = [first]
        while not self._at_end() and self._peek()[0] == TOK_PIPE:
            pipe = self._advance()
            stage = self.parse_command()
            if _on_heredoc_line(pipe):
                stage = SubshellNode(body=stage, kind=KIND_HEREDOC_TAIL)
            stages.append(stage)
        if len(stages) == 1:
            return stages[0]
        return PipelineNode(stages=tuple(stages))

    def _subst(self, kind: str, inner: str) -> SubshellNode:
        return _subst_node(kind, inner, self.depth, self.max_depth)

    def _spans(self, tok) -> list[SubshellNode]:
        """The parsed tree of every LIVE span the tokenizer recorded on a WORD
        or ASSIGN token (slot 3). Never re-found in the dequoted value."""
        return [self._subst(kind, inner) for kind, inner in tok[3]]

    def parse_command(self) -> BashNode:
        parts = _CommandParts()
        while not self._at_end() and self._peek()[0] == TOK_ASSIGN:
            tok = self._advance()
            parts.assignments.append(AssignmentNode(var_name=tok[1], value=tok[2]))
            parts.embedded.extend(self._spans(tok))

        while not self._at_end():
            ttype = self._peek()[0]
            if ttype in self._SEPARATORS or ttype == TOK_PIPE or ttype == TOK_RPAREN:
                break
            take = self._TAKERS.get(ttype)
            if take is None:
                break
            take(self, parts, self._advance())
        parts.embedded.extend(self._code_texts(parts))
        return parts.assemble()

    def _code_texts(self, parts: "_CommandParts") -> list[SubshellNode]:
        """The parsed tree of every string this command runs as code: ``eval``
        and ``trap`` actions, ``alias`` bodies -- also behind a wrapper
        (``builtin eval``, ``command eval``). ``bash -c`` strings are the
        launcher floor's (permission_engine)."""
        if parts.command_name is None:
            return []
        from .walker import _expand_brace_list      # lazy: walker imports this module
        from .wrappers import base_name, unwrap
        word, args = parts.command_name, tuple(parts.args)
        expanded = _expand_brace_list(word)
        if expanded:
            word, args = expanded[0], tuple(expanded[1:]) + args
        u = unwrap(word, args)
        runs = [(word, args)] if u.keep_self else []
        runs += [(r.program, tuple(args[i] for i in r.arg_idx)) for r in u.runs]
        out: list[SubshellNode] = []
        for program, run_args in runs:
            for kind, text in _code_strings(base_name(program), run_args):
                if self.depth + 1 > self.max_depth:
                    raise _ParseError("depth exceeded")
                out.append(SubshellNode(
                    body=_parse_inner(text, self.depth + 1, self.max_depth).root, kind=kind))
        return out

    # -- one method per token kind a command can carry ----------------------

    def _take_word(self, parts: "_CommandParts", tok) -> None:
        # A word that holds a substitution is still ONE word (addendum 3): at
        # the program slot its text (`$(echo rm)`, `` `x`y ``, `<(cmd)`) names
        # a program computed at run time, which the classifier cards.
        parts.embedded.extend(self._spans(tok))
        if parts.command_name is None:
            parts.command_name = tok[1]
            return
        parts.add_arg(tok[1], tok[2])

    def _take_assign(self, parts: "_CommandParts", tok) -> None:
        parts.embedded.extend(self._spans(tok))
        # An assignment used as an argument begins with a NAME character by
        # construction (`_looks_like_assignment` requires the name and the `=`
        # be wholly unquoted), so there is no leading tilde to suppress. The
        # False is appended anyway to hold the parallel alignment.
        parts.add_arg(f"{tok[1]}={tok[2]}", False)

    def _take_redirect(self, parts: "_CommandParts", tok) -> None:
        _, fd, op = tok
        dest = ""
        dest_lead_quoted = False
        nxt = self._peek()
        if nxt is not None and nxt[0] == TOK_WORD:
            dest_tok = self._advance()
            dest = dest_tok[1]
            dest_lead_quoted = dest_tok[2]
            parts.embedded.extend(self._spans(dest_tok))
            # A computed target (`> $(cmd)`) keeps its text, so the effects
            # funnel's substitution honesty check flags it as unknowable. A
            # target that IS a process substitution (`< <(cmd)`) is a pipe,
            # not a file: dest stays empty.
            if dest_tok[3] and dest_tok[3][0][0] in _PROC_SUB_KINDS and dest[:2] in ("<(", ">("):
                dest = ""
        parts.redirects.append((fd, op, dest, dest_lead_quoted))

    def _take_heredoc(self, parts: "_CommandParts", tok) -> None:
        _, delim, body, quoted = tok
        parts.heredocs.append((delim, body, quoted, "heredoc"))
        if not quoted:
            # An unquoted body is expanded by bash: its substitutions run.
            parts.embedded.extend(self._subst(kind, inner)
                                  for kind, inner in find_substitutions(body))

    def _take_herestring(self, parts: "_CommandParts", tok) -> None:
        nxt = self._peek()
        if nxt is not None and nxt[0] == TOK_WORD:
            word_tok = self._advance()
            parts.heredocs.append(("", word_tok[1], False, "herestring"))
            parts.embedded.extend(self._spans(word_tok))
        else:
            raise _ParseError("here-string without a word")

    def _take_group(self, parts: "_CommandParts", _tok) -> None:
        if self._take_function_parens(parts):
            return
        inner_tokens: list[tuple] = []
        local_depth = 1
        while not self._at_end() and local_depth > 0:
            t = self._advance()
            if t[0] == TOK_LPAREN:
                local_depth += 1
            elif t[0] == TOK_RPAREN:
                local_depth -= 1
                if local_depth == 0:
                    break
            inner_tokens.append(t)
        if local_depth > 0:
            raise _ParseError("unclosed group")
        if self.depth + 1 > self.max_depth:
            raise _ParseError("depth exceeded")
        inner_root = _Parser(inner_tokens, self.depth + 1, self.max_depth).parse_all()
        parts.subshells_inline.append(SubshellNode(body=inner_root, kind="group"))

    def _take_function_parens(self, parts: "_CommandParts") -> bool:
        """``NAME ()`` defines a function: the name is not a program and the
        body that follows (``{ ...; }`` or ``( ... )``) is read as the command,
        so every command in it is judged (permsafe-B). A ``()`` anywhere else is
        left to the group reader."""
        nxt = self._peek()
        if (nxt is None or nxt[0] != TOK_RPAREN or parts.command_name is None
                or parts.args or parts.redirects or parts.heredocs):
            return False
        self._advance()
        parts.command_name = None
        return True

    _TAKERS = {
        TOK_WORD: _take_word,
        TOK_ASSIGN: _take_assign,
        TOK_REDIR: _take_redirect,
        TOK_HEREDOC: _take_heredoc,
        TOK_HERESTRING: _take_herestring,
        TOK_LPAREN: _take_group,
    }


class _CommandParts:
    """What one simple command collects while it is read, and how it becomes a
    node. ``embedded`` holds the substitution trees found INSIDE words
    (assignment values, the program word, arguments, redirect targets,
    here-strings, here-document bodies)."""

    def __init__(self) -> None:
        self.assignments: list[AssignmentNode] = []
        self.embedded: list[SubshellNode] = []
        self.command_name: str | None = None
        self.args: list[str] = []
        # Parallel to `args`, appended only through `add_arg` so the two can
        # never drift; see CommandNode.arg_lead_quoted.
        self.arg_lead_quoted: list[bool] = []
        self.redirects: list[tuple[int, str, str, bool]] = []
        self.heredocs: list[tuple[str, str, bool, str]] = []
        self.subshells_inline: list[SubshellNode] = []

    def add_arg(self, value: str, lead_quoted: bool) -> None:
        self.args.append(value)
        self.arg_lead_quoted.append(lead_quoted)

    def assemble(self) -> BashNode:
        if (self.command_name is None and not self.subshells_inline
                and not self.assignments and not self.redirects
                and not self.heredocs and not self.embedded):
            return EmptyNode()
        if self.command_name == "":
            # `"" rm -rf ~`: bash looks for a program with an empty name and
            # runs nothing, but no walk may skip a nameless command and lose
            # its arguments -- unreadable, so the command cards (addendum 3).
            raise _ParseError("empty program word")

        if self.command_name is not None:
            core: BashNode = CommandNode(command=self.command_name, args=tuple(self.args),
                                         arg_lead_quoted=tuple(self.arg_lead_quoted))
        elif self.subshells_inline:
            core = self.subshells_inline.pop(0)
        else:
            core = EmptyNode()

        # Attached AFTER the command, so the first pair a walk yields is still
        # the command itself (effects reads it as the spawn argv).
        for ss in self.subshells_inline + self.embedded:
            core = CompoundNode(left=core, op=";", right=ss)
        for fd, op, dest, dest_lead_quoted in self.redirects:
            core = RedirectNode(target=core, fd=fd, op=op, dest=dest,
                                dest_lead_quoted=dest_lead_quoted)
        for delim, body, quoted, hkind in self.heredocs:
            core = CompoundNode(
                left=core,
                op=";",
                right=HeredocNode(delimiter=delim, body=body, quoted=quoted,
                                  kind=hkind, consumer=self.command_name or ""),
            )
        for a in reversed(self.assignments):
            core = CompoundNode(left=a, op=";", right=core)
        return core

def _code_strings(program: str, args: tuple[str, ...]):
    """``(kind, text)`` for each string *program* (a base name) runs as code."""
    if program == "eval" and args:
        yield KIND_EVAL, " ".join(args)
    elif program == "trap":
        rest = list(args)
        while rest and rest[0] in ("-p", "-l", "-P", "--"):
            rest.pop(0)
        if len(rest) >= 2 and rest[0] != "-":
            yield KIND_EVAL, rest[0]
    elif program == "alias":
        for a in args:
            name, eq, body = a.partition("=")
            if eq and name and not name.startswith("-"):
                yield KIND_ALIAS, body
    elif _VERSION_TAIL.sub("", program) in _SHELLS_WITH_C:
        text = _shell_c_text(args)
        if text is not None:
            yield KIND_EVAL, text


#: POSIX shells whose ``-c`` text is bash-grammar code (permsafe-B item 6).
#: The launcher floor re-classifies ``bash``/``sh`` payloads too; reading the
#: text here means every shell's is judged the same way, and a command inside
#: that is not a plain lookup makes the card bypass-proof.
_SHELLS_WITH_C = frozenset({"bash", "sh", "zsh", "dash", "ksh", "ash", "mksh", "yash", "posh"})
_VERSION_TAIL = re.compile(r"[0-9][0-9.]*$")
#: Shell options that take the next word as their value.
_SHELL_VALUE_OPTS = frozenset({"-o", "+o", "-O", "+O", "--rcfile", "--init-file"})


def _shell_c_text(args: tuple[str, ...]):
    """The text a shell's ``-c`` option runs, or None (no ``-c``, or no text
    after it -- the launcher floor judges those)."""
    saw_c = False
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--" or a == "-":
            i += 1
            break
        if a in _SHELL_VALUE_OPTS:
            i += 2
            continue
        if a.startswith("--"):
            i += 1
            continue
        if len(a) > 1 and a[0] in "-+":
            if a[0] == "-" and "c" in a[1:]:
                saw_c = True
            i += 1
            continue
        break
    if saw_c and i < len(args):
        return args[i]
    return None


def _parse_inner(text: str, depth: int, max_depth: int) -> BashAST:
    if depth > max_depth:
        raise _ParseError("depth exceeded")
    tokens = _Tokenizer(text).run()
    root = _Parser(tokens, depth, max_depth).parse_all()
    return BashAST(root=root)
