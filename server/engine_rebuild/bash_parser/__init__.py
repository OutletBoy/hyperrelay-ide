"""
bash_parser -- Structural bash command AST parser.

Used by the permission engine to reason about command intent before
auto-approving a bash invocation. Unlike regex matching, this parser
descends into subshells, process substitutions, and double-quoted
interpolations so that injection attempts buried inside quoted strings
cannot slip past safety gates.

Public entry points:
    parse_bash_command(text) -> BashAST
    get_command_names(ast) -> list[str]
    has_dangerous_pattern(ast, patterns) -> bool

The tokenizer is character-level with explicit quote-state tracking
rather than shlex-based, because shlex has no concept of $(...) or
<(...) boundaries and would corrupt the tree we need to audit.

This package is the decomposed form of what was formerly a single
``bash_parser.py`` file. All previously public import paths
(``from server.engine_rebuild.bash_parser import parse_bash_command``,
etc.) continue to resolve identically through this re-export shim.
"""

from __future__ import annotations

from .nodes import (
    AssignmentNode,
    BashAST,
    BashNode,
    CommandNode,
    CompoundNode,
    DangerousPattern,
    EmptyNode,
    HeredocNode,
    PipelineNode,
    RedirectNode,
    SubshellNode,
)
from .walker import (
    collect_cmd_pairs,
    get_command_names,
    has_dangerous_pattern,
    parse_bash_command,
)

# Private helpers re-surfaced for backward compatibility with existing
# verification scripts that imported them from the flat module. These
# are intentionally absent from ``__all__`` -- they are not part of the
# public API and may be restructured without notice. ``_collect_cmd_pairs``
# is retained as a back-compat alias of the now-public ``collect_cmd_pairs``
# (promoted G-R1b -- launcher decomposition consumes it directly).
from .parser import _parse_inner  # noqa: F401  (back-compat import surface)
from .tokenizer import _ParseError, _Tokenizer  # noqa: F401
# The paren matcher is ``tokenizer.match_paren`` (one implementation, used by
# the tokenizer and ``substitutions.read_balanced``). ``_scan_arg_for_embedded``
# and ``_read_balanced_flat`` were retired in permsafe-A: the parser attaches
# every substitution's full tree, so nothing re-scans an argument string.
from .walker import (  # noqa: F401
    _collect_cmd_pairs,
    _normalize_cmd_name,
    _walk,
)

__all__ = [
    "BashNode",
    "CommandNode",
    "PipelineNode",
    "CompoundNode",
    "SubshellNode",
    "RedirectNode",
    "HeredocNode",
    "AssignmentNode",
    "EmptyNode",
    "BashAST",
    "DangerousPattern",
    "parse_bash_command",
    "get_command_names",
    "has_dangerous_pattern",
    "collect_cmd_pairs",
]
