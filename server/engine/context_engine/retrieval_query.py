from __future__ import annotations

import re
from typing import Any, List, Mapping, Optional, Sequence, Tuple

from server.engine.context_engine.retrieval_models import RecallQuery
from server.engine.context_engine.retrieval_support import content_terms, dedupe_strings

_FILE_RE = re.compile(r"(?<![\w/\\])(?:@)?([A-Za-z0-9_./\\-]+\.[A-Za-z0-9_]+)")
_SYMBOL_RE = re.compile(r"(?:`([^`]+)`|\b([A-Za-z_][A-Za-z0-9_]{2,})\b)")
_TEST_RE = re.compile(r"\b(?:test_[A-Za-z0-9_]+|[A-Za-z0-9_./:-]+::test_[A-Za-z0-9_]+)\b")
_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does", "earlier", "for", "from",
    "how", "i", "in", "is", "it", "of", "on", "or", "still", "that", "the", "this", "to", "was", "we",
    "what", "when", "where", "why", "with",
}
HISTORY_KEYWORDS = ("earlier", "before", "previous", "prior", "what did we change", "last time", "history")
_DEBUG_KEYWORDS = (
    "error", "failing", "failed", "failure", "traceback", "assert", "exception", "pytest", "test_", "regression",
    "bug", "mismatch", "why did",
)
_ARCHITECTURE_KEYWORDS = ("design", "decision", "approach", "architecture", "plan", "rationale", "structure")
_CODE_CHANGE_KEYWORDS = ("fix", "update", "edit", "modify", "change", "patch", "rewrite", "replace", "implement", "refactor")


def build_recall_query(
    *,
    prompt: str,
    active_file: str = "",
    explicit_file_targets: Sequence[str] = (),
    last_tool_result: Optional[Mapping[str, Any]] = None,
    code_interaction_history: str = "",
    working_set_paths: Sequence[str] = (),
) -> RecallQuery:
    raw_text = str(prompt or "").strip()
    normalized_text = " ".join(raw_text.lower().split())
    explicit_paths = dedupe_strings(
        list(explicit_file_targets)
        + list(_extract_paths_from_prompt(raw_text))
        + list(_extract_paths_from_code_interaction_history(code_interaction_history))
        + ([active_file] if active_file else [])
    )
    working_paths = dedupe_strings(list(working_set_paths) + list(_extract_paths_from_code_interaction_history(code_interaction_history)))
    symbol_terms = dedupe_strings(_extract_symbol_terms(raw_text))
    latest_failures = dedupe_strings(_extract_failure_terms(last_tool_result))
    bug_terms = dedupe_strings(list(_extract_bug_terms(raw_text)) + list(latest_failures))
    intent = _detect_intent(normalized_text, explicit_paths, bug_terms)
    return RecallQuery(
        raw_text=raw_text,
        normalized_text=normalized_text,
        explicit_paths=explicit_paths,
        symbol_terms=symbol_terms,
        bug_terms=bug_terms,
        intent=intent,
        active_file=str(active_file or "").strip(),
        working_set_paths=working_paths,
        latest_failures=latest_failures,
    )


def extract_visible_turn_ids(history: Sequence[Mapping[str, Any]]) -> Tuple[int, ...]:
    seen = set()
    ordered: List[int] = []
    for item in history or ():
        if not isinstance(item, Mapping):
            continue
        turn_id = item.get("turn_id")
        if isinstance(turn_id, int) and turn_id not in seen:
            seen.add(turn_id)
            ordered.append(turn_id)
    return tuple(ordered)


def build_search_text(query: RecallQuery) -> str:
    tokens = []
    tokens.extend(query.explicit_paths)
    tokens.extend(query.symbol_terms)
    tokens.extend(query.bug_terms)
    tokens.extend(content_terms(query.normalized_text))
    return " ".join(dedupe_strings(tokens))


def should_query_cross_session(query: RecallQuery, current_hits) -> bool:
    if query.intent == "history_lookup":
        return True
    if any(keyword in query.normalized_text for keyword in HISTORY_KEYWORDS):
        return True
    if not current_hits:
        return True
    return max(hit.score for hit in current_hits) < 180.0


def _extract_paths_from_prompt(text: str) -> Tuple[str, ...]:
    return dedupe_strings(_FILE_RE.findall(str(text or "")))


def _extract_paths_from_code_interaction_history(text: str) -> Tuple[str, ...]:
    matches = re.findall(r"<(?:target_file|absolute_path)>([^<]+)</(?:target_file|absolute_path)>", str(text or ""))
    return dedupe_strings(matches)


def _extract_symbol_terms(text: str) -> Tuple[str, ...]:
    results: List[str] = []
    for match in _SYMBOL_RE.findall(str(text or "")):
        value = (match[0] or match[1] or "").strip()
        if not value:
            continue
        if "." in value or "/" in value or "\\" in value:
            continue
        if value.lower() in _STOPWORDS:
            continue
        if re.search(r"[A-Z]", value) or "_" in value or value.startswith("test_"):
            results.append(value)
    results.extend(_TEST_RE.findall(str(text or "")))
    return dedupe_strings(results)


def _extract_failure_terms(last_tool_result: Optional[Mapping[str, Any]]) -> Tuple[str, ...]:
    if not isinstance(last_tool_result, Mapping):
        return ()
    if bool(last_tool_result.get("success", True)):
        return ()
    fragments = [
        str(last_tool_result.get("tool") or "").strip(),
        str(last_tool_result.get("output") or "").strip(),
        str(last_tool_result.get("error") or "").strip(),
    ]
    values: List[str] = []
    for fragment in fragments:
        values.extend(_TEST_RE.findall(fragment))
        values.extend(token for token in content_terms(fragment.lower()) if token not in _STOPWORDS)
    return dedupe_strings(values)


def _extract_bug_terms(text: str) -> Tuple[str, ...]:
    values: List[str] = []
    normalized = str(text or "").lower()
    for keyword in _DEBUG_KEYWORDS:
        if keyword in normalized:
            values.append(keyword.replace(" ", "_"))
    values.extend(_TEST_RE.findall(str(text or "")))
    return dedupe_strings(values)


def _detect_intent(normalized_text: str, explicit_paths: Sequence[str], bug_terms: Sequence[str]) -> str:
    if any(keyword in normalized_text for keyword in HISTORY_KEYWORDS):
        return "history_lookup"
    if bug_terms or any(keyword in normalized_text for keyword in _DEBUG_KEYWORDS):
        return "debugging"
    if any(keyword in normalized_text for keyword in _ARCHITECTURE_KEYWORDS):
        return "architecture"
    if explicit_paths or any(keyword in normalized_text for keyword in _CODE_CHANGE_KEYWORDS):
        return "code_change"
    return "general"
