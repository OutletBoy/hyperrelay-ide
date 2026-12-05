"""
bash_parser.walker -- Public entry points and tree-walking classifiers.

Exposes the three public functions that permission_engine and other
consumers call: ``parse_bash_command``, ``get_command_names``, and
``has_dangerous_pattern``. Also hosts the internal tree-walking helpers
(``_walk``, ``_collect_cmd_pairs``, ``_normalize_cmd_name``) that back those
entry points. The bash flag
semantics formerly in ``_flag_matches`` now live in
``server.engine_rebuild.shell_danger.bash_flag_matcher`` (extracted in
A0a; the dead local copy was removed in A0b).

``parse_bash_command`` is the never-raise shim around ``_parse_inner``
from ``parser.py``; all failure modes are absorbed into a safe fallback
``BashAST`` holding the raw input as a single opaque ``CommandNode``.
"""

from __future__ import annotations

import logging
import os

from .nodes import (
    BashAST,
    BashNode,
    CommandNode,
    CompoundNode,
    DangerousPattern,
    EmptyNode,
    PipelineNode,
    RedirectNode,
    SubshellNode,
)
from .parser import KIND_ALIAS, KIND_EVAL, KIND_HEREDOC_TAIL, _parse_inner
from .tokenizer import (
    KIND_BACKTICK,
    KIND_DOLLAR_PAREN,
    KIND_PROC_SUB_IN,
    KIND_PROC_SUB_OUT,
    _ParseError,
)
from .wrappers import unwrap
from server.engine_rebuild.shell_danger import bash_flag_matcher, matches_danger

logger = logging.getLogger(__name__)

#: How deep one brace list may nest (``{a,{b,{c,d}}}``) before the command is
#: unreadable. Bash itself has no limit; ours keeps the expansion off Python's
#: stack limit, and past it the command cards (never a partial read).
MAX_BRACE_NEST = 64


def parse_bash_command(command: str, *, max_depth: int = 32) -> BashAST:
    """Parse *command* into a BashAST. Never raises.

    On tokenizer/parser failure or depth overflow, returns a safe
    fallback BashAST whose root is a CommandNode containing the raw
    input as its command field, with ``parse_failed=True``. The caller
    should treat such a fallback as opaque and refuse auto-approval; the
    ``parse_failed`` flag makes that fallback DETECTABLE so the contract
    can be honored (an empty/whitespace input is NOT a failure -- it
    returns an EmptyNode with the default ``parse_failed=False``).

    THE PAIR WALK IS PART OF THE PARSE (addendum 3, C10). Every consumer walks
    the tree with ``collect_cmd_pairs``; a walk that cannot finish (a brace
    list nested past ``MAX_BRACE_NEST``) must not hand back a partial list, so
    it is run once here and its failure is this command's parse failure --
    every consumer already checks ``parse_failed`` before it walks.
    """
    if not command or not command.strip():
        return BashAST(root=EmptyNode())
    try:
        ast = _parse_inner(command, 0, max_depth)
        collect_cmd_pairs(ast.root)
        return ast
    except _ParseError as exc:
        logger.debug("bash_parser fallback (parse error) for %r: %s", command[:80], exc)
        return BashAST(root=CommandNode(command=command, args=()), parse_failed=True)
    except RecursionError:
        logger.debug("bash_parser fallback (recursion) for %r", command[:80])
        return BashAST(root=CommandNode(command=command, args=()), parse_failed=True)
    except Exception as exc:  # defensive: never propagate
        logger.debug("bash_parser fallback (unexpected) for %r: %s", command[:80], exc)
        return BashAST(root=CommandNode(command=command, args=()), parse_failed=True)


def _normalize_cmd_name(cmd: str) -> str:
    if not cmd:
        return cmd
    base = os.path.basename(cmd.replace("\\", "/"))
    if base.lower().endswith(".exe"):
        base = base[:-4]
    return base


#: SubshellNode kinds whose body is a command SUBSTITUTION -- work whose output
#: feeds another command rather than a plain `( ... )` group. Anything found
#: under one is "hidden" for ``walk_context``. Arithmetic is a transparent
#: container: its body holds only the substitutions nested inside it.
SUBSTITUTION_KINDS = frozenset({KIND_DOLLAR_PAREN, KIND_BACKTICK,
                                KIND_PROC_SUB_IN, KIND_PROC_SUB_OUT})

#: Everything ``walk_context`` reports as out of plain view: the substitutions,
#: plus a command written after a here-document operator on its opening line
#: (``parser.KIND_HEREDOC_TAIL``) -- a body can push it out of view -- plus
#: text a command runs as code (``eval``/``trap`` strings, ``alias`` bodies:
#: ``parser.KIND_EVAL`` / ``KIND_ALIAS``, permsafe-B).
HIDING_KINDS = SUBSTITUTION_KINDS | frozenset({KIND_HEREDOC_TAIL, KIND_EVAL, KIND_ALIAS})


def _children(node: BashNode) -> tuple:
    if isinstance(node, CompoundNode):
        return (node.left, node.right)
    if isinstance(node, PipelineNode):
        return tuple(node.stages)
    if isinstance(node, SubshellNode):
        return (node.body,)
    if isinstance(node, RedirectNode):
        return (node.target,)
    return ()


def _walk(node: BashNode):
    """Depth-first, pre-order traversal yielding every node below *node*
    (inclusive).

    ITERATIVE, with an explicit stack. The parser attaches substitutions as a
    left-nested ``CompoundNode`` chain, so a long command (thousands of
    `$(...)`) is a deep tree; a recursive generator raised RecursionError there,
    which ``collect_cmd_pairs`` absorbed into PARTIAL results -- a fail-open on
    the danger floor for whatever came after the cut."""
    stack = [node]
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(_children(n)))


def walk_context(node: BashNode):
    """Yield ``(node, in_substitution, downstream)`` for every node, pre-order.

    ``in_substitution`` -- the node sits inside a command substitution or
    process substitution, or after a here-document operator on its opening
    line (see ``HIDING_KINDS``), at any depth.
    ``downstream`` -- the pipeline stages that read this node's output, nearest
    first, inherited through every enclosing pipeline (`(cat <<EOF) | sh`)."""
    stack = [(node, False, ())]
    while stack:
        n, hidden, down = stack.pop()
        yield n, hidden, down
        if isinstance(n, PipelineNode):
            stages = tuple(n.stages)
            for i in reversed(range(len(stages))):
                stack.append((stages[i], hidden, stages[i + 1:] + down))
            continue
        child_hidden = hidden or (isinstance(n, SubshellNode) and n.kind in HIDING_KINDS)
        for c in reversed(_children(n)):
            stack.append((c, child_hidden, down))


def _expand_brace_list(cmd: str, _depth: int = 0) -> list[str]:
    """Expand a leading brace-list token into its comma-separated members.

    Bash treats ``{a,b,c}`` as syntactic sugar for the words ``a b c``. The
    tokenizer stage of this package keeps brace lists as a single ``WORD``
    token because curly braces are not break characters; without expansion
    the dangerous-pattern walker would see ``{rm,-rf,/}`` as an opaque
    command name and miss the ``rm -rf /`` call hidden inside it.

    Returns a list of expanded member strings on success, or an empty
    list when *cmd* is not a brace-expansion candidate. The caller treats
    ``[]`` as "leave the original token untouched".

    Disqualifications (return ``[]``):

    * *cmd* does not begin with ``{`` (a leading non-brace character means
      the token is, at most, a partial-prefix non-expansion such as
      ``cmd{a,b}``).
    * *cmd* does not end with ``}`` (mixed-token forms such as ``{a,b}c``
      do not qualify; bash would expand them to ``ac bc`` but the
      resulting tokens are no longer whole-token expansions and require
      tokenizer-level support that is out of scope for this helper).
    * The braces are not balanced as a single outer pair.
    * The brace list contains no top-level comma -- bash does not expand
      single-element braces (``{rm}`` is a literal token that does not
      become ``rm`` at runtime).

    Nested expansions (``{{rm,echo},foo}``) are recursed: each top-level
    member is itself fed back through this helper, and any expanded
    sub-results are flattened into the returned list. Nesting past
    ``MAX_BRACE_NEST`` raises ``_ParseError`` (the command cards): returning
    ``[]`` there would leave a program named ``{rm,...`` that a bypass mode
    auto-runs, and a RecursionError used to cut the pair walk short.
    """
    if _depth > MAX_BRACE_NEST:
        raise _ParseError("brace expansion nested too deep")
    if not cmd or len(cmd) < 4:
        return []
    if cmd[0] != "{" or cmd[-1] != "}":
        return []

    # Verify the outer braces are a single balanced pair around the entire
    # token. A leading "{" that closes mid-string and reopens (e.g.
    # "{a}{b}") would slip past the end-char check above; this scan
    # rejects such cases by demanding depth==0 only at the final char.
    depth = 0
    for idx, ch in enumerate(cmd):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0 and idx != len(cmd) - 1:
                return []
            if depth < 0:
                return []
    if depth != 0:
        return []

    inner = cmd[1:-1]

    # Split by top-level commas only (respect nested braces).
    members: list[str] = []
    buf: list[str] = []
    inner_depth = 0
    for ch in inner:
        if ch == "{":
            inner_depth += 1
            buf.append(ch)
        elif ch == "}":
            inner_depth -= 1
            buf.append(ch)
        elif ch == "," and inner_depth == 0:
            members.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
    members.append("".join(buf))

    # Bash semantics: no top-level comma means no expansion.
    if len(members) <= 1:
        return []

    # Recursively expand any member that is itself a brace list, and
    # discard empty members (e.g. produced by `{,rm}` or `{rm,}`).
    expanded: list[str] = []
    for member in members:
        if not member:
            continue
        sub = _expand_brace_list(member, _depth + 1)
        if sub:
            expanded.extend(sub)
        else:
            expanded.append(member)
    return expanded


def _lead_quoted_for(n: CommandNode) -> tuple[bool, ...]:
    """*n*'s per-argument provenance, padded to ``len(n.args)``.

    Defensive rather than trusting: a node built before this field existed (or by
    a future construction site that forgets it) carries an empty tuple, and
    silently zipping that against a longer ``args`` would apply one argument's
    provenance to another. Padding with False is the fail-safe direction -- False
    means "expand as before", i.e. today's behaviour.

    THE PADDING IS FAIL-SAFE BUT MUST NOT BE SILENT (CQ finding, 2026-08-01). No
    live path reaches it: every construction site appends to ``args`` and
    ``arg_lead_quoted`` in the same block, and a dedicated test pins the length
    agreement. It exists for a FUTURE construction site that forgets the field --
    and that is exactly the case that must not rot unnoticed, because a provenance
    array silently padded to fit yields a confidently wrong tilde decision rather
    than a visible failure. We log instead of raising: this runs on the danger
    floor's parse path, where an exception is a worse outcome than an
    over-expansion, so the recovery stays and only the silence goes."""
    got = n.arg_lead_quoted
    if len(got) == len(n.args):
        return got
    logger.warning(
        "bash_parser: arg_lead_quoted/args length mismatch for command %r "
        "(%d provenance flags for %d args) -- padding with False. A construction "
        "site is not populating arg_lead_quoted; tilde decisions for the padded "
        "arguments fall back to expand-as-before.",
        n.command[:80], len(got), len(n.args),
    )
    return tuple(got[:len(n.args)]) + (False,) * max(0, len(n.args) - len(got))


def collect_cmd_pairs(node: BashNode, *, with_lead_quoted: bool = False):
    """Collect ``(normalized_command_name, args)`` pairs from every CommandNode in
    the tree, recursing into subshells and $(...)/backtick command substitutions
    wherever they sit (the parser puts every one of them in the tree).
    The public entry point promoted from ``_collect_cmd_pairs`` (G-R1b CQ advisory);
    the underscore name is retained below as a back-compat alias.

    ``with_lead_quoted`` is OPT-IN and changes the RETURN SHAPE: each pair gains a
    third element, the per-argument leading-character quote provenance, aligned
    with the args tuple. It is opt-in because the 2-tuple shape is a shared
    contract -- ``permission_engine.py:1077``, the PowerShell walk's shared effect
    funnel, and a test asserting tuple equality all consume it -- and only the
    confinement bash branch needs the provenance (for tilde expansion).

    NEVER A PARTIAL LIST (addendum 3, C10). An error inside the walk
    propagates; it used to be logged and the pairs found SO FAR returned, so a
    command after the failure point (`echo; {x,{x,...}}; rm -rf ~`) vanished
    from the danger check. ``parse_bash_command`` runs this walk once and turns
    a failure into ``parse_failed`` -- the never_auto card. A nameless command
    that carries arguments raises too: skipping it would lose them.
    """
    pairs: list[tuple] = []

    def _emit(name: str, args: tuple[str, ...], quoted: tuple[bool, ...]) -> None:
        pairs.append((name, args, quoted) if with_lead_quoted else (name, args))

    try:
        _collect_into(node, _emit)
    except Exception as walk_exc:
        # Still observable (SB-3.49), but re-raised: no partial result.
        logger.warning("collect_cmd_pairs: AST traversal raised -- no partial "
                       "result, re-raising: %s", walk_exc)
        raise
    return pairs


def command_runs(node: BashNode):
    """Yield ``(program_word, args, lead_quoted, Unwrapped)`` for every
    CommandNode under *node*, after brace-list expansion -- the ONE place the
    walk and the classifier learn what a command word really runs
    (``wrappers.unwrap``). Raises ``_ParseError`` for a command it cannot read."""
    for n in _walk(node):
        if not isinstance(n, CommandNode):
            continue
        if not n.command:
            if n.args:
                raise _ParseError("a command with arguments but no program word")
            continue
        expanded = _expand_brace_list(n.command)
        if expanded:
            # A3 positional semantics: the first expanded member is the
            # command name; remaining members become args. This matches bash
            # runtime behavior where ``{rm,-rf,/}`` executes as ``rm -rf /``.
            # The original brace literal is intentionally NOT appended -- it is
            # not a real command name and would only confuse the danger walker.
            # Brace members are synthesised by splitting the COMMAND token, so
            # they carry no per-argument provenance of their own -- False keeps
            # them on today's expansion behaviour.
            word, members = expanded[0], tuple(expanded[1:])
            args = members + n.args
            quoted = (False,) * len(members) + _lead_quoted_for(n)
        else:
            word, args, quoted = n.command, n.args, _lead_quoted_for(n)
        yield word, args, quoted, unwrap(word, args)


def _collect_into(node: BashNode, _emit) -> None:
    """The pair walk behind ``collect_cmd_pairs``; *_emit* receives each pair.

    A command word is emitted as itself (unless it is a reserved word such as
    ``then`` or ``{``, which is not a program), followed by EVERY program it
    runs through wrappers and reserved words (permsafe-B): ``env rm -rf ~``
    yields ``env`` and then ``rm -rf ~``, so the danger check, the read-only
    check, the launcher floor and the effects funnel each judge ``rm`` as if it
    were written alone. The command word stays first: effects reads it as the
    spawn argv."""
    for word, args, quoted, unwrapped in command_runs(node):
        if unwrapped.keep_self:
            _emit(_normalize_cmd_name(word), args, quoted)
        for run in unwrapped.runs:
            _emit(_normalize_cmd_name(run.program),
                  tuple(args[i] for i in run.arg_idx),
                  tuple(quoted[i] for i in run.arg_idx))
    # Substitutions inside words (arguments, assignment values, redirect
    # targets, the program word, here-strings and unquoted here-document
    # bodies) are already SubshellNodes in the tree -- the walk above reached
    # their commands. No separate argument scan (permsafe-A).


# Back-compat alias: the private name predated the G-R1b public promotion. Existing
# importers (verification scripts, older call sites) keep resolving through it.
_collect_cmd_pairs = collect_cmd_pairs


def get_command_names(ast: BashAST) -> list[str]:
    """Return the basename of every CommandNode in *ast*, recursing into
    every subshell (including those embedded inside double-quoted args).
    """
    pairs = collect_cmd_pairs(ast.root)
    return [name for name, _args in pairs]


def has_dangerous_pattern(ast: BashAST, patterns: list[DangerousPattern]) -> bool:
    """Thin bash adapter: produce pairs from the AST, match via the shared
    engine with bash flag semantics. Behavior identical to the pre-extraction
    loop (pinned by test_bash_regression_* in test_shell_danger_engine.py).

    Walks the full tree including every SubshellNode body and every subshell
    embedded inside double-quoted command arguments (via _collect_cmd_pairs).
    The match decision and bash short-flag bundle semantics now live in
    server.engine_rebuild.shell_danger (matches_danger + bash_flag_matcher),
    extracted in A0a so the same loop can serve PowerShell in A0b.
    """
    return matches_danger(collect_cmd_pairs(ast.root), patterns, bash_flag_matcher)
