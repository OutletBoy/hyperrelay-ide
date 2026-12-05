"""
bash_parser.nodes -- AST node dataclasses for the bash parser.

Defines the typed node hierarchy that the tokenizer/parser produce and the
walker/classifier consume. Every node subclass of ``BashNode`` is an
immutable frozen dataclass so that parsed trees are hashable and safe to
share across threads.

These classes have no runtime logic; they are pure data containers. The
parsing logic that builds trees lives in ``parser.py``; the traversal logic
that reads trees lives in ``walker.py``.
"""

from __future__ import annotations

import dataclasses

# DangerousPattern was relocated to server.engine_rebuild.shell_danger (A0a)
# so the shell-neutral decision engine owns its own data type without a
# dependency back into bash_parser. Re-exported here so every existing
# ``from ...bash_parser.nodes import DangerousPattern`` (and the package-level
# ``from ...bash_parser import DangerousPattern``) keeps resolving unchanged.
# shell_danger imports nothing from bash_parser -- no import cycle.
from server.engine_rebuild.shell_danger import DangerousPattern  # noqa: F401


class BashNode:
    """Abstract marker class for all bash AST nodes."""


@dataclasses.dataclass(frozen=True)
class EmptyNode(BashNode):
    """Sentinel for empty or whitespace-only input."""


@dataclasses.dataclass(frozen=True)
class CommandNode(BashNode):
    command: str
    args: tuple[str, ...] = ()
    arg_lead_quoted: tuple[bool, ...] = ()
    """Per-argument quote provenance, PARALLEL to ``args``: was that argument's
    leading character quoted or escaped? Carried for tilde expansion, which bash
    performs only on a bare leading tilde and which the dequoted value can no
    longer answer (`"~"/x` and `~/x` share the value `~/x`).

    ADDITIVE with an empty default, so every existing construction site --
    including ``walker.parse_bash_command``'s three fallback nodes -- keeps
    working untouched (the same pattern ``BashAST.parse_failed`` and
    ``EffectSet.analysis_skipped`` already use here). Consumers that do not ask
    for it see the unchanged 2-element pair shape from ``collect_cmd_pairs``.

    When non-empty it is exactly as long as ``args``; ``collect_cmd_pairs`` pads
    defensively rather than trusting that, because a drift would apply one
    argument's provenance to another. Pinned by
    ``test_the_bit_tuple_always_matches_the_arg_tuple_in_length``."""


@dataclasses.dataclass(frozen=True)
class PipelineNode(BashNode):
    stages: tuple[BashNode, ...]


@dataclasses.dataclass(frozen=True)
class CompoundNode(BashNode):
    left: BashNode
    op: str  # ';' | '&&' | '||' | '&'
    right: BashNode


@dataclasses.dataclass(frozen=True)
class SubshellNode(BashNode):
    body: BashNode
    kind: str  # 'dollar_paren' | 'backtick' | 'proc_sub_in' | 'proc_sub_out' | 'group'


@dataclasses.dataclass(frozen=True)
class RedirectNode(BashNode):
    target: BashNode
    fd: int
    op: str
    dest: str
    dest_lead_quoted: bool = False
    """``dest``'s leading-character quote provenance -- the redirect-target
    counterpart of ``CommandNode.arg_lead_quoted``. A redirect destination
    reaches ``_canon`` through its own call site, so argument-only plumbing would
    leave ``echo hi > "~/out.txt"`` resolving to the home directory while bash
    writes to ``<cwd>/~/out.txt`` (measured 2026-08-01). Defaulted so existing
    construction sites are unchanged."""


@dataclasses.dataclass(frozen=True)
class HeredocNode(BashNode):
    delimiter: str
    body: str
    quoted: bool
    kind: str = "heredoc"
    """``"heredoc"`` (``<<`` / ``<<-``) or ``"herestring"`` (``<<<``, whose
    ``body`` is the word's value and whose ``delimiter`` is empty). Defaulted
    so every existing construction site is unchanged."""
    consumer: str = ""
    """The raw program word of the command this input is attached to (``""``
    when the command has none). Lets a consumer tell which program reads the
    body -- a here-document fed to a shell or interpreter is a script, not
    data. Pipeline stages downstream are found by walking the tree."""


@dataclasses.dataclass(frozen=True)
class AssignmentNode(BashNode):
    var_name: str
    value: str


@dataclasses.dataclass(frozen=True)
class BashAST:
    root: BashNode
    parse_failed: bool = False
    """True when this AST is the safe FALLBACK produced by ``parse_bash_command``
    after a tokenizer/parser/recursion failure (walker.py). On the normal success
    path it is False. The fallback root is an opaque ``CommandNode`` holding the
    raw input, so ``get_command_names`` / ``has_dangerous_pattern`` cannot reason
    about it -- this flag makes that undetectable state DETECTABLE so every
    floor-relevant consumer can honor the walker's documented contract ("treat the
    fallback as opaque and refuse auto-approval"). Defaulted False so every
    existing ``BashAST(root=...)`` construction site is unchanged (ADR-056 base
    bash floor instance)."""


# DangerousPattern is defined in server.engine_rebuild.shell_danger and
# re-exported at the top of this module for backward compatibility (A0a).
