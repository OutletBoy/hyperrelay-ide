"""Server-side tool engine for safe, read-only tools.

Phase 32: Shared Server Tool Engine

This module centralizes handling of XML-based <tool> tags for
read-only operations such as:
- read_file  -> project file reads (with optional line ranges)
- read_dir   -> directory listings within the project
- search     -> web search via the Tavily-backed WebSearchEngine

It is intentionally provider-agnostic and deals only with plain
text input/output so it can be reused by multiple HTTP endpoints
(e.g. /api/external_ai and /api/relay/trigger).

CRITICAL CONSTRAINT:
- This engine must NEVER leave executable <tool> tags in the
  returned text. All tags are consumed and replaced with static
  Markdown so the frontend Auto-Pilot cannot re-execute them.
"""

from pathlib import Path
import re
from typing import List, Tuple, Optional

from server.web_engine import get_search_engine


class ServerToolEngine:
    """Execute safe, read-only tools referenced via <tool> XML tags.

    The primary entrypoint is :meth:`process_tool_pass`, which scans a
    single AI response for the first <tool> tag, executes it if allowed,
    and returns:

    - tool_found: bool           -> whether a supported tool was executed
    - result_context: str        -> rich content to feed back to the AI
    - processed_text: str        -> user-facing text with the tag removed
                                    and replaced by static Markdown
    """

    # Match a single tool tag, capturing tool code and argument text.
    _TOOL_PATTERN = re.compile(
        r"<tool\s+code=\"(?P<code>[^\"]+)\"[^>]*>(?P<arg>.*?)</tool>",
        re.IGNORECASE | re.DOTALL,
    )

    def __init__(self, project_root: str) -> None:
        self.project_root = Path(project_root).resolve()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
    def process_tool_pass(
        self,
        text: str,
        allowed_tools: Optional[List[str]] = None,
    ) -> Tuple[bool, str, str]:
        """Process a single pass of server-side tools in ``text``.

        Only the FIRST matching <tool> tag is handled per call. Callers
        that need multiple tools must perform multiple passes/round-trips
        (e.g. bounded loop in /api/relay/trigger).

        Args:
            text: Raw AI response text which may contain <tool> tags.
            allowed_tools: Whitelist of tool codes allowed in this
                context. Defaults to ['read_file', 'read_dir', 'search'].

        Returns:
            (tool_found, result_context, processed_text)
        """
        if not text:
            return False, "", text

        if allowed_tools is None:
            allowed_tools = ["read_file", "read_dir", "search"]

        match = self._TOOL_PATTERN.search(text)
        if not match:
            # No tool tag at all – nothing to do.
            return False, "", text

        code = match.group("code").strip().lower()
        arg = match.group("arg").strip()
        start, end = match.span()

        if code not in allowed_tools:
            # Replace unknown or disallowed tools with a static note so
            # they cannot be executed anywhere else.
            display_text = (
                f"> *System: Tool '{code}' is not available in this context.*"
            )
            processed_text = text[:start] + display_text + text[end:]
            return False, "", processed_text

        # Execute the allowed tool. Any errors are caught and surfaced
        # as SYSTEM messages so the model can react appropriately.
        try:
            if code == "read_file":
                result_context, display_text = self._handle_read_file(arg)
            elif code == "read_dir":
                result_context, display_text = self._handle_read_dir(arg)
            elif code == "search":
                result_context, display_text = self._handle_search(arg)
            else:
                # Should not happen due to allowed_tools check, but keep
                # a safe fallback.
                result_context = (
                    f"[System: Tool '{code}' is not implemented on the server.]"
                )
                display_text = (
                    f"> *System: Tool '{code}' is not implemented on the server.*"
                )
        except Exception as e:  # noqa: BLE001 - surface all tool errors
            # Tool failed but was syntactically valid; treat as executed
            # so the caller can show the error to the model.
            err_msg = str(e)
            result_context = (
                f"[System: Tool '{code}' failed. Error: {err_msg}]"
            )
            display_text = (
                f"> *System: Tool '{code}' failed. Error: {err_msg}*"
            )

        processed_text = text[:start] + display_text + text[end:]

        # At this point we have successfully *handled* the tool tag,
        # even if it ultimately produced an error message.
        return True, result_context, processed_text

    # ------------------------------------------------------------------
    # Individual tool handlers
    # ------------------------------------------------------------------
    def _handle_read_file(self, arg: str) -> Tuple[str, str]:
        """Handle <tool code="read_file">path[:start-end]</tool>.

        Supports optional 1-based line ranges via the suffix syntax
        ``path:10-50``. Only files within ``project_root`` are allowed.
        """
        raw = arg.strip()
        filepath_str = raw
        line_start = None
        line_end = None

        # Optional line range syntax: "file.txt:10-50" (but avoid
        # treating Windows "C:\" drive prefixes as ranges).
        if ":" in raw:
            before, after = raw.split(":", 1)
            if re.fullmatch(r"\d+-\d+", after.strip()):
                filepath_str = before
                start_s, end_s = after.split("-", 1)
                try:
                    line_start = int(start_s)
                    line_end = int(end_s)
                    if line_start <= 0 or line_end < line_start:
                        line_start = None
                        line_end = None
                except ValueError:
                    line_start = None
                    line_end = None

        path = Path(filepath_str)
        if not path.is_absolute():
            path = self.project_root / path

        if not self._is_safe_path(path) or not path.exists() or not path.is_file():
            msg = (
                f"[System: Error reading file '{filepath_str}': "
                "file not found or access denied.]"
            )
            display = (
                f"> *System: Failed to read file '{filepath_str}' "
                "(not found or access denied).*"
            )
            return msg, display

        try:
            if line_start is not None and line_end is not None:
                with path.open("r", encoding="utf-8-sig", errors="replace") as f:
                    all_lines = f.readlines()
                start_idx = max(0, line_start - 1)
                end_idx = min(len(all_lines), line_end)
                selected_lines = all_lines[start_idx:end_idx]
                content = "".join(selected_lines)
                range_info = f" (lines {line_start}-{line_end})"
            else:
                with path.open("r", encoding="utf-8-sig", errors="replace") as f:
                    content = f.read()
                range_info = ""
        except Exception as e:  # noqa: BLE001 - surface all errors
            err = str(e)
            msg = f"[System: Error reading file '{filepath_str}': {err}]"
            display = (
                f"> *System: Failed to read file '{filepath_str}': {err}*"
            )
            return msg, display

        # Large safety limit to avoid blowing up the context window.
        max_chars = 800_000
        if len(content) > max_chars:
            content = (
                content[:max_chars]
                + f"\n\n[...truncated at {max_chars} chars. "
                  "Use line ranges like 'file.txt:1-100' to read specific sections...]"
            )

        result_context = (
            f"[System: Content of '{filepath_str}'{range_info}]\n" f"```\n{content}\n```"
        )
        display = (
            f"> *System: Read file '{filepath_str}'{range_info} and "
            "attached its contents to SYSTEM TOOL OUTPUT.*"
        )
        return result_context, display

    def _handle_read_dir(self, arg: str) -> Tuple[str, str]:
        """Handle <tool code="read_dir">path</tool>.

        Returns a simple directory listing rooted at ``path`` (or the
        project root if empty).
        """
        raw = arg.strip() or "."
        path = Path(raw)
        if not path.is_absolute():
            path = self.project_root / path

        if not self._is_safe_path(path) or not path.exists() or not path.is_dir():
            msg = (
                f"[System: Error listing directory '{raw}': "
                "directory not found or access denied.]"
            )
            display = (
                f"> *System: Failed to list directory '{raw}' "
                "(not found or access denied).*"
            )
            return msg, display

        try:
            entries = list(path.iterdir())
        except Exception as e:  # noqa: BLE001
            err = str(e)
            msg = f"[System: Error listing directory '{raw}': {err}]"
            display = (
                f"> *System: Failed to list directory '{raw}': {err}*"
            )
            return msg, display

        # Sort: directories first, then files, both alphabetically.
        entries.sort(key=lambda p: (p.is_file(), p.name.lower()))

        lines: List[str] = []
        for entry in entries:
            rel_name = entry.name
            if entry.is_dir():
                lines.append(f"[DIR] {rel_name}/")
            else:
                lines.append(f"[FILE] {rel_name}")

        listing = "\n".join(lines) if lines else "(empty directory)"
        result_context = (
            f"[System: Directory listing for '{raw}']\n" f"{listing}"
        )
        display = (
            f"> *System: Listed contents of directory '{raw}' and "
            "attached them to SYSTEM TOOL OUTPUT.*"
        )
        return result_context, display

    def _handle_search(self, arg: str) -> Tuple[str, str]:
        """Handle <tool code="search">query</tool> via Tavily wrapper."""
        query = arg.strip()
        if not query:
            msg = "[System: Web search failed. Empty query provided.]"
            display = "> *System: Web search failed (empty query).*"
            return msg, display

        try:
            search_engine = get_search_engine()
            result = search_engine.perform_search(query)
        except Exception as e:  # noqa: BLE001
            err = str(e)
            result = f"[System: Web search failed. Error: {err}]"

        # We treat the entire result string as the context block.
        result_context = result
        preview = query if len(query) <= 80 else query[:77] + "..."
        display = (
            f"> *System: Performed web search for '{preview}' and "
            "attached the results to SYSTEM TOOL OUTPUT.*"
        )
        return result_context, display

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------
    def _is_safe_path(self, target: Path) -> bool:
        """Return True if ``target``, links resolved, is inside ``project_root``."""
        from server.pathguard import is_within
        return is_within(self.project_root, target)
