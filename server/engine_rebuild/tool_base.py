"""
tool_base.py — Structural contracts for the HyperRelay tool system.

Defines the four core constructs that every concrete tool must satisfy:
    ValidationResult  — outcome of parameter validation
    ToolResult        — outcome of tool execution
    ToolContext       — immutable execution environment passed to each tool
    BaseTool          — abstract base class all tools must extend

This module is pure stdlib — no third-party dependencies, no business logic.
"""

from __future__ import annotations

import abc
import dataclasses
import logging
from collections.abc import Awaitable
from typing import Any

from server.engine_rebuild.result_show import cut_middle
from server.engine_rebuild.session_read_tracker import (
    _SessionReadProxy,
    get_default_tracker,
)

__all__ = ["ValidationResult", "ToolResult", "ToolContext", "BaseTool", "card_preflight"]

_log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# ValidationResult
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class ValidationResult:
    """Outcome of parameter validation performed before tool execution.

    Use the class methods rather than constructing directly so callers
    never need to remember which field combination is valid for each case.
    """

    result: bool
    message: str = ""
    error_code: int = 0

    @classmethod
    def ok(cls) -> "ValidationResult":
        """Return a passing validation result with no error payload."""
        return cls(result=True)

    @classmethod
    def fail(cls, message: str, error_code: int = 400) -> "ValidationResult":
        """Return a failing validation result with a descriptive message.

        Args:
            message:    Human-readable explanation of why validation failed.
            error_code: Numeric status code conveying failure category.
                        Defaults to 400 (bad input).
        """
        return cls(result=False, message=message, error_code=error_code)


# ---------------------------------------------------------------------------
# ToolResult
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class ToolResult:
    """Outcome produced by a tool's execute() call.

    Keeps execution results immutable so callers can safely pass instances
    across boundaries without defensive copying.
    """

    content: str
    is_error: bool = False
    truncated: bool = False


# ---------------------------------------------------------------------------
# ToolContext
# ---------------------------------------------------------------------------

@dataclasses.dataclass(frozen=True)
class ToolContext:
    """Immutable execution environment threaded into every tool invocation.

    Frozen so tool implementations cannot accidentally mutate shared state.
    The staging_area field is typed Any for now and will be narrowed to
    StagingArea in Sprint 3C once that type is defined.

    recently_read_paths tracks which absolute file paths the model has read
    during this session.  FileWriteTool and FileEditTool gate on membership
    before staging any mutation -- a missing entry blocks the write so the
    model cannot overwrite unread state.  The field is a plain mutable set
    because frozen only prevents reassignment of the field reference; callers
    share the same set object across all ToolContexts built for one session.
    """

    session_id: str
    agent_id: str
    working_dir: str
    staging_area: Any = None
    enabled_features: frozenset = dataclasses.field(default_factory=frozenset)
    recently_read_paths: set = dataclasses.field(default_factory=set)
    # Per-request provider credential resolved by the route layer from the
    # user's roster config. Optional because not every dispatch carries a
    # credential need (file_*, bash, etc. are credential-free); provider-
    # touching tools (web_search via gemini_grounding, future native search
    # handlers) consult this before falling back to os.environ.
    api_key: str | None = None
    # Actual API model identifier (e.g. "gemini-3-flash-preview") resolved
    # from the agent roster by the route layer. Distinct from agent_id which
    # is the HyperRelay-internal agent slug. Provider-specific handlers use
    # this for endpoint URL construction; agent_id is retained for routing
    # and attribution only.
    model: str | None = None
    # Delegated web search (Slice A): when the active model is web-INCAPABLE
    # and the user has configured a global delegate, the route layer resolves
    # the delegate roster agent's API model + credential and threads them here.
    # WebSearchTool.execute consults these ONLY when no native provider handler
    # exists for the active model (the incapable branch); a capable model's
    # native handler is found first and these are ignored. Trailing defaults
    # keep every existing ToolContext(...) construction working unchanged.
    web_search_delegate_model: str | None = None
    web_search_delegate_api_key: str | None = None
    # External result store handle (spec 2026-07-04 sec-4). The route layer
    # threads the SAME ToolResultStorage instance the dispatcher offloads
    # into, so read-side tools (result_fetch) can load a stored body back by
    # (session_id, tool_use_id). None when the session has no store configured;
    # trailing default keeps every existing ToolContext(...) construction
    # working unchanged.
    result_storage: Any = None
    # argonglobal: the Google Cloud project paired with api_key, and whether
    # the turn runs the Vertex bridge whatever the model spelling (a bare
    # Gemini id on a Vertex agent). The delegate pair is the DELEGATE's own,
    # replaced together with its key (web_search.py). Read by Google Search
    # grounding only.
    vertex_project: str = ""
    vertex_route: bool = False
    web_search_delegate_vertex_project: str = ""
    web_search_delegate_vertex_route: bool = False
    # stopall-d: the turn's Stop, as the tool that runs reads it -- an object
    # whose ``cancelled`` turns True when the person presses Stop (the
    # dispatcher sets it per call, tool_execute.CallStop). A tool running a
    # command or a wait ends it then (tools/stoppable.py). None outside a turn.
    cancel: Any = None
    # cardrevert (C1): tool call id set per call by the dispatcher so staged
    # operations and FileEditRecord entries name the call that produced them.
    tool_use_id: str = ""
    # liveout B2: the turn's live-output channel (tool_progress.ProgressHub),
    # set by the stream route once a turn. A command tool writes what it reads
    # into it (tool_progress.sink) and the runner sends it to the page while the
    # call runs. None in every test rig and every other caller: nothing changes.
    progress: Any = None
    # aimakeup part c: whose soul and dreams makeup_write keeps -- the resolved roster
    # record id the stream route also builds the prompt with
    # (compilation_config.makeup_agent_id); "" falls back to agent_id (sections.doc_owner).
    makeup_agent_id: str = ""

    def __post_init__(self) -> None:
        # Replace the per-instance set with a session-scoped proxy so that
        # paths recorded on turn N are visible on turn N+1 for the same
        # session_id.  object.__setattr__ is required because the dataclass is
        # frozen -- it prevents direct field reassignment while still allowing
        # this single authorised substitution at construction time.
        object.__setattr__(
            self,
            "recently_read_paths",
            _SessionReadProxy(get_default_tracker(), self.session_id),
        )
        if self.staging_area is not None and hasattr(self.staging_area, "set_tool_use_id"):
            try:
                self.staging_area.set_tool_use_id(self.tool_use_id)
            except Exception:
                pass


# ---------------------------------------------------------------------------
# BaseTool
# ---------------------------------------------------------------------------

class BaseTool(abc.ABC):
    """Abstract base class that every concrete HyperRelay tool must extend.

    Subclasses must implement the four abstract members:
        name            — unique identifier string (property)
        description()   — human-readable summary for the LLM
        input_schema()  — JSON Schema dict describing accepted parameters
        validate()      — pre-execution parameter check
        execute()       — the actual tool operation

    Non-abstract default methods reflect sensible conservative values:
    disabled overrides are always opt-in at the subclass level.
    """

    # Maximum characters allowed in a single tool result before truncation.
    # Subclasses that self-bound their output (e.g. streaming read tools)
    # may override this to math.inf.
    max_result_chars: int = 50_000

    # When True (default), large successful results may be written to the
    # session's external result store and replaced with an offload
    # placeholder. Tools whose result IS the deliverable (e.g. web_search,
    # where the grounded answer must reach the model inline) override this
    # to False so the dispatcher always delivers their content directly.
    allow_offload: bool = True

    # -- Abstract contract ---------------------------------------------------

    @property
    @abc.abstractmethod
    def name(self) -> str:
        """Unique, machine-readable identifier for this tool."""

    @abc.abstractmethod
    def description(self) -> str:
        """Return a concise summary of what this tool does.

        The assembler injects this into the system prompt so the language
        model understands when to invoke the tool.
        """

    @abc.abstractmethod
    def input_schema(self) -> dict:
        """Return a JSON Schema dict that describes accepted input parameters."""

    @abc.abstractmethod
    def validate(self, params: dict, ctx: ToolContext) -> ValidationResult:
        """Validate *params* before execution.

        Returning ValidationResult.fail() prevents execute() from being
        called. The dispatcher surfaces the failure message to the model.
        """

    @abc.abstractmethod
    def execute(
        self, params: dict, ctx: ToolContext
    ) -> "ToolResult | Awaitable[ToolResult]":
        """Run the tool and return its result.

        May be implemented as a synchronous method returning ``ToolResult``
        or as ``async def`` returning an awaitable ``ToolResult``. The
        dispatcher awaits the return value when ``inspect.isawaitable`` is
        true; otherwise it treats the value as the final result.

        Called only after validate() returns a passing ValidationResult.
        Implementations must not mutate *ctx*.
        """

    # -- Non-abstract defaults -----------------------------------------------

    def is_enabled(self) -> bool:
        """Return True when this tool is available for the current session."""
        return True

    def is_read_only(self, params: dict) -> bool:
        """Return True when the tool makes no persistent changes."""
        return False

    def stages_writes(self, params: dict) -> bool:
        """Return True when the tool stages its changes onto ctx.staging_area
        rather than reading or touching the workspace directly (editchain-b F1).

        Default False: every other tool -- including an add-on, subagent or MCP
        tool -- counts as one that may observe the disk, so staged file changes
        are flushed before it runs.
        """
        return False

    def is_concurrency_safe(self, params: dict) -> bool:
        """Return True when the tool can run safely alongside other tools."""
        return False

    def path_params(self) -> tuple[str, ...]:
        """Return every input parameter of this tool that names a FILESYSTEM PATH.

        THE FLOOR CANNOT GUARD A PATH IT NEVER RECEIVES. ``permission_engine``'s
        ``_validate_path`` -- the system-root, secret-path, protected-safety-file and
        out-of-workspace floor -- only ever runs on a string ``_extract_path`` managed
        to find in the params dict. Before this hook existed, ``_extract_path`` looked
        for a fixed tuple of key names held in that module, so a tool naming its path
        parameter anything outside that tuple skipped the whole floor while still
        LOOKING guarded: the call fell through to a plain approval card, and in an
        auto mode that card was promoted to run without asking. ``notebook_edit``
        (``notebook_path``) was the live instance.

        So the tool is the authority on which of ITS parameters is a path, and this is
        where it says so. Every name returned here must be a real key of this tool's
        own ``input_schema()`` properties -- a declaration that has drifted from the
        schema is worse than no declaration at all, because the extractor then hunts a
        key the params never carry while the tool reads as classified. A test derives
        the roster and pins both halves; see
        tests/sprint_epic_e2/test_tool_path_declaration_coverage.py.

        Default ``()`` means "this tool hands the floor no path parameter". It is a
        non-abstract default on purpose: making it abstract would break every existing
        tool at import, and the module-level key vocabulary is consulted alongside
        this declaration precisely so that nothing which has not yet declared loses
        the floor it already had.
        """
        return ()

    def non_path_params(self) -> tuple[str, ...]:
        """Waive, BY NAME, each input parameter whose name looks like a filesystem
        path but is not one -- ``field_path``, ``target_branch``, ``source``.

        The roster test lints every schema parameter whose name carries a path-shaped
        token and demands that it be either declared in ``path_params()`` or waived
        here. Two hooks rather than one because the two answers mean opposite things
        and only one of them widens the floor.

        WHY THIS IS A SET AND NOT A SENTENCE. The first version of the lint accepted
        "the parameter is mentioned somewhere in ``non_path_class()``", and a mutation
        run found the hole immediately: ``notebook_edit``'s class string legitimately
        mentions ``notebook_path`` while describing the cell selectors that address
        content inside that notebook, so deleting its declaration left the lint green
        -- prose written about something else had become a waiver. A free-text waiver
        cannot distinguish "I examined this and it is not a path" from "I named it in
        passing", so the waiver is explicit and a parameter may never be both declared
        and waived.

        ``non_path_class()`` carries the human-readable reason; this carries the
        machine-checkable claim.
        """
        return ()

    def non_path_class(self) -> str:
        """Name the class this tool's NON-path parameters belong to.

        The companion to ``path_params()``, and the reason an unclassified tool is
        visible at all. A default of ``()`` for the declaration cannot distinguish
        "considered, and it takes no filesystem path" from "nobody has looked at this
        tool yet" -- and on this surface the second case is fail-OPEN. Answering here
        is what makes the difference a fact on disk rather than a guess.

        Two obligations, both mechanically checked:

        * Say what the parameters ARE, not merely that they are not paths. "command
          text run by the shell, never a path the floor resolves" is an answer a
          reviewer can disagree with; "no paths" is not.
        * Account for every parameter ``non_path_params()`` waives. That hook makes
          the claim machine-checkable; this one is where a reviewer finds out whether
          the claim is true.

        Default ``""`` means "undeclared" and reddens the roster coverage test by name.
        """
        return ""

    def self_improvement_purpose(self) -> str:
        """One line telling the model what this tool lets it keep for later chats.

        A tool that saves something durable about the user or the project (a fact, a
        preference, a persona) answers here, and the prompt's ``self_improvement``
        section lists it -- only when the session really offers it
        (``server/engine_rebuild/section_builders.py``). Default ``""``: not listed.
        """
        return ""

    def is_destructive(self, params: dict) -> bool:
        """Return True when the tool performs an irreversible operation."""
        return False

    # aimakeup part c (C3): True when the tool's own refusals (validate) must reach the
    # model BEFORE the person is asked -- the runner validates first and shows no card for
    # a call that would be refused after a Yes. Opt-in: every other tool's card is as before.
    checks_before_card: bool = False

    def approval_context(self, params: dict, ctx: ToolContext) -> dict | None:
        """What the question card shows beside the raw input, or None for the card's
        plain input view (the default). Read at the moment of asking, never cached;
        ``card_preflight`` turns an exception here into None."""
        return None

    @property
    def requires_approval(self) -> bool:
        """Return True when this tool must receive explicit user approval before
        every invocation, regardless of session mode.

        Unlike the other capability flags, this gate cannot be overridden by
        yolo_mode. The Execution Approval layer enforces it unconditionally.
        Subclasses that process sensitive external credentials, modify shared
        state outside the session root, or perform irreversible network
        operations should override this to return True.
        """
        return False

    def user_facing_name(self) -> str:
        """Return a display name shown in the IDE tool activity panel."""
        return self.name

    # -- Private helpers -----------------------------------------------------

    def _enforce_result_limit(self, result: ToolResult) -> ToolResult:
        """Bound *result* content to max_result_chars if needed.

        Returns the original result unchanged when content is within bounds.
        Over the limit: a new ToolResult keeping the head and the tail around
        one marker line that counts what was cut (result_show.cut_middle,
        resultorder O2), within max_result_chars, and truncated=True. A tool
        that returns its result to the dispatcher uncut gets it stored whole
        first (result_show.show_result); this is for a tool's own bounding.
        """
        if len(result.content) > self.max_result_chars:
            return dataclasses.replace(
                result,
                content=cut_middle(result.content, self.max_result_chars),
                truncated=True,
            )
        return result


# ---------------------------------------------------------------------------
# The question card's preflight (aimakeup part c, C3)
# ---------------------------------------------------------------------------

def card_preflight(tool: Any, params: dict, ctx: ToolContext) -> tuple[str | None, dict | None]:
    """``(refusal, context)`` for a call the permission engine wants to ask about.

    *refusal* is the tool's own validate() sentence when the tool ``checks_before_card``
    and the call would be refused: the runner returns it as the call's result and shows
    no card. Otherwise *context* is ``tool.approval_context(params, ctx)`` (None when it is
    not a dict). Never raises -- a failing hook logs and the card shows its plain input,
    because the card must never fail to show.
    """
    if tool is None:
        return None, None
    name = getattr(tool, "name", "?")
    if getattr(tool, "checks_before_card", False) is True:
        try:
            verdict = tool.validate(params, ctx)
            if not verdict.result:
                return verdict.message or "The call was refused before it ran.", None
        except Exception:
            _log.warning("validate before the card failed for %s; asking as usual",
                         name, exc_info=True)
    try:
        context = tool.approval_context(params, ctx)
    except Exception:
        _log.warning("approval_context (the card view) failed for %s; the card shows its "
                     "plain input", name, exc_info=True)
        return None, None
    return None, context if isinstance(context, dict) else None
