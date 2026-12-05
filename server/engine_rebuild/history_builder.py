# Moved intact from server/engine/context_engine/history_builder.py
# (engineimports part c, Revision 2026-11-22 14:54 R1 / msg-008721).
# Import changes: history_models, turn_ledger, llm_utils, wheel_tokens -> server.engine_rebuild.*;
# line emoji literals escaped as \u274c/\u2705 for pure-ASCII source with identical runtime strings.
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from server.engine_rebuild.history_models import HistoryBuildRequest, HistoryBuildResult, TurnRecord
from server.engine_rebuild.turn_ledger import build_turn_ledger
from server.engine_rebuild.llm_utils import sanitize_message_content
from server.engine_rebuild.wheel_tokens import estimate_tokens

DEFAULT_OUTPUT_RESERVE_TOKENS = 8192
_DEFAULT_MIN_HISTORY_BUDGET = 1200
_MAX_HISTORY_BUDGET = 45000
_IMPORTANCE_WEIGHTS = {
    "low": 0,
    "medium": 90,
    "high": 180,
    "critical": 320,
}


def _normalize_path(path: Optional[str]) -> str:
    if not isinstance(path, str):
        return ""
    return path.replace("\\", "/").strip().lower()


def _path_matches(candidate: str, target: str) -> bool:
    norm_candidate = _normalize_path(candidate)
    norm_target = _normalize_path(target)
    if not norm_candidate or not norm_target:
        return False
    return (
        norm_candidate == norm_target
        or norm_candidate.endswith(f"/{norm_target}")
        or norm_target.endswith(f"/{norm_candidate}")
    )


def extract_working_set_paths(code_tracker_state: Optional[Dict[str, Any]], limit: int = 12) -> Tuple[str, ...]:
    if not isinstance(code_tracker_state, dict):
        return ()

    paths: List[str] = []
    for mapping_key, order_key in (("edited_files", "edit_order"), ("viewed_files", "view_order")):
        mapping = code_tracker_state.get(mapping_key)
        if not isinstance(mapping, dict):
            continue
        order = code_tracker_state.get(order_key)
        if not isinstance(order, list) or not order:
            order = list(mapping.keys())
        for key in reversed(order):
            info = mapping.get(key)
            path = info.get("path") if isinstance(info, dict) else key
            if isinstance(path, str):
                normalized = path.strip()
                if normalized and normalized not in paths:
                    paths.append(normalized)
                    if len(paths) >= limit:
                        return tuple(paths)
    return tuple(paths)


def _estimate_message_tokens(message: Dict[str, Any]) -> int:
    content = message.get("message", "") or message.get("content", "") or ""
    if isinstance(content, str):
        return estimate_tokens(content)
    if isinstance(content, list):
        total = 0
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                total += estimate_tokens(part["text"])
        return total
    return 0


def _estimate_messages_tokens(messages: Sequence[Dict[str, Any]]) -> int:
    total = 0
    for message in messages:
        if isinstance(message, dict):
            total += _estimate_message_tokens(message)
    return total


def _user_text(message: Optional[Dict[str, Any]]) -> str:
    if not isinstance(message, dict):
        return ""
    if isinstance(message.get("message"), str) and message.get("message", "").strip():
        return message["message"].strip()
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: List[str] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                text = part.get("text", "").strip()
                if text:
                    parts.append(text)
        return "\n\n".join(parts).strip()
    return ""


def _assistant_string(content: Any) -> str:
    if isinstance(content, str):
        return sanitize_message_content(content).strip()
    if isinstance(content, list):
        parts: List[str] = []
        for part in content:
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                text = part.get("text", "").strip()
                if text:
                    parts.append(text)
        return "\n\n".join(parts).strip()
    return ""


def _tool_summary(part: Dict[str, Any]) -> str:
    summary = part.get("summary")
    if isinstance(summary, str) and summary.strip():
        return summary.strip()[:240]
    content = part.get("content")
    if isinstance(content, str) and content.strip():
        prefix = "\u274c" if bool(part.get("is_error")) else "\u2705"
        compact = " ".join(content.split())
        if compact:
            return f"{prefix} {compact[:180]}"
    return ""


def _assistant_view(turn: TurnRecord) -> Tuple[str, Tuple[str, ...], Optional[Dict[str, Any]]]:
    text_fragments: List[str] = []
    tool_summaries: List[str] = []
    last_assistant: Optional[Dict[str, Any]] = None

    for message in turn.assistant_messages:
        if not isinstance(message, dict):
            continue
        last_assistant = message
        assistant_text = _assistant_string(message.get("content") or message.get("message"))
        if assistant_text:
            text_fragments.append(assistant_text)
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "tool_result":
                continue
            summary = _tool_summary(part)
            if summary and summary not in tool_summaries:
                tool_summaries.append(summary)

    return "\n\n".join(fragment for fragment in text_fragments if fragment).strip(), tuple(tool_summaries), last_assistant


def _copy_recent_user_fields(source: Dict[str, Any], rendered: Dict[str, Any]) -> Dict[str, Any]:
    for key in ("attachments", "id", "timestamp", "turn_id"):
        if key in source:
            rendered[key] = source.get(key)
    if source.get("sender"):
        rendered["sender"] = source.get("sender")
    else:
        rendered["sender"] = "User"
    return rendered


def _copy_recent_assistant_fields(source: Optional[Dict[str, Any]], rendered: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(source, dict):
        return rendered
    for key in ("id", "timestamp", "agent_id", "model", "turn_id"):
        if key in source:
            rendered[key] = source.get(key)
    sender = source.get("sender") or source.get("author")
    if sender:
        rendered["sender"] = sender
    return rendered


def _render_tier1_turn(turn: TurnRecord) -> List[Dict[str, Any]]:
    messages: List[Dict[str, Any]] = []
    user_text = _user_text(turn.user_message)
    assistant_text, tool_summaries, last_assistant = _assistant_view(turn)

    if user_text and isinstance(turn.user_message, dict):
        messages.append(_copy_recent_user_fields(turn.user_message, {"role": "user", "content": user_text}))

    assistant_sections: List[str] = []
    if assistant_text:
        assistant_sections.append(assistant_text)
    if tool_summaries:
        assistant_sections.append("[Tool Recall]\n" + "\n".join(f"- {summary}" for summary in tool_summaries[:6]))
    assistant_content = "\n\n".join(section for section in assistant_sections if section).strip()
    if assistant_content:
        messages.append(_copy_recent_assistant_fields(last_assistant, {"role": "assistant", "content": assistant_content}))

    return messages


def _render_tier2_turn(turn: TurnRecord) -> List[Dict[str, Any]]:
    messages: List[Dict[str, Any]] = []
    user_text = _user_text(turn.user_message)[:220].strip()
    assistant_text, tool_summaries, last_assistant = _assistant_view(turn)
    assistant_preview = assistant_text[:320].strip()

    if user_text:
        messages.append({
            "role": "user",
            "content": f"[Compact Turn {turn.turn_id}] {user_text}",
            "turn_id": turn.turn_id,
        })

    assistant_sections: List[str] = []
    if assistant_preview:
        assistant_sections.append(assistant_preview)
    if tool_summaries:
        assistant_sections.append("[Tool Recall]\n" + "\n".join(f"- {summary}" for summary in tool_summaries[:2]))
    assistant_content = "\n\n".join(section for section in assistant_sections if section).strip()
    if assistant_content:
        messages.append(_copy_recent_assistant_fields(last_assistant, {
            "role": "assistant",
            "content": assistant_content,
            "turn_id": turn.turn_id,
        }))

    return messages


def _render_tier3_turn(turn: TurnRecord) -> List[Dict[str, Any]]:
    user_text = _user_text(turn.user_message)[:120].strip() or "(no user text)"
    assistant_text, tool_summaries, last_assistant = _assistant_view(turn)
    assistant_preview = assistant_text[:160].strip() or "(no assistant text)"
    pieces = [
        f"[Turn {turn.turn_id} Summary] User: {user_text}.",
        f"Assistant: {assistant_preview}.",
    ]
    if tool_summaries:
        pieces.append(f"Tool recall: {'; '.join(tool_summaries[:2])}.")
    if turn.touched_paths:
        pieces.append(f"Paths: {', '.join(turn.touched_paths[:2])}.")
    if turn.has_failure:
        pieces.append("This turn included a failure signal.")
    content = " ".join(piece for piece in pieces if piece).strip()[:560]
    return [
        _copy_recent_assistant_fields(last_assistant, {
            "role": "assistant",
            "content": content,
            "turn_id": turn.turn_id,
        })
    ]


def _history_budget(request: HistoryBuildRequest) -> int:
    available = max(
        0,
        int(request.model_limit or 0)
        - max(0, int(request.system_prompt_tokens or 0))
        - max(0, int(request.output_reserve_tokens or 0)),
    )
    if available <= 0:
        return _DEFAULT_MIN_HISTORY_BUDGET
    return max(_DEFAULT_MIN_HISTORY_BUDGET, min(_MAX_HISTORY_BUDGET, int(available * 0.45)))


def _tier_budgets(history_budget: int) -> Tuple[int, int]:
    tier1_budget = max(800, int(history_budget * 0.55))
    tier2_budget = max(400, int(history_budget * 0.25))
    return tier1_budget, tier2_budget


def _visible_turns(turns: Sequence[TurnRecord], checkpoint_message_count: Optional[int]) -> List[TurnRecord]:
    if checkpoint_message_count is None or checkpoint_message_count < 0:
        return list(turns)
    visible: List[TurnRecord] = []
    for turn in turns:
        if any(index >= checkpoint_message_count for index in turn.message_indexes):
            visible.append(turn)
    return visible


def _turn_priority_score(
    turn: TurnRecord,
    position: int,
    total_turns: int,
    active_file: str,
    working_set_paths: Tuple[str, ...],
) -> int:
    score = position * 10
    score += _IMPORTANCE_WEIGHTS.get(turn.importance, 0)
    if total_turns and position >= total_turns - 2:
        score += 180
    if turn.has_failure:
        score += 260
    if turn.has_staged_changes:
        score += 140
    if active_file and any(_path_matches(path, active_file) for path in turn.touched_paths):
        score += 220
    if working_set_paths and any(
        _path_matches(path, target)
        for path in turn.touched_paths
        for target in working_set_paths
    ):
        score += 140
    return score


def _select_tiers(visible_turns: Sequence[TurnRecord], request: HistoryBuildRequest) -> Tuple[Tuple[int, ...], Tuple[int, ...], Tuple[int, ...]]:
    if not visible_turns:
        return (), (), ()

    history_budget = _history_budget(request)
    tier1_budget, tier2_budget = _tier_budgets(history_budget)
    turn_by_id = {turn.turn_id: turn for turn in visible_turns}

    tier1_ids: List[int] = []
    tier1_tokens = 0
    minimum_tier1 = min(2, len(visible_turns))

    priority_ids: List[int] = [visible_turns[-1].turn_id]
    for turn in reversed(visible_turns):
        if turn.has_failure:
            priority_ids.append(turn.turn_id)
            break
    if request.active_file:
        for turn in reversed(visible_turns):
            if any(_path_matches(path, request.active_file) for path in turn.touched_paths):
                priority_ids.append(turn.turn_id)
                break
    for turn in reversed(visible_turns):
        if request.working_set_paths and any(
            _path_matches(path, target)
            for path in turn.touched_paths
            for target in request.working_set_paths
        ):
            priority_ids.append(turn.turn_id)
    for turn in reversed(visible_turns):
        priority_ids.append(turn.turn_id)

    for turn_id in priority_ids:
        if turn_id in tier1_ids:
            continue
        rendered = _render_tier1_turn(turn_by_id[turn_id])
        rendered_tokens = _estimate_messages_tokens(rendered)
        if len(tier1_ids) < minimum_tier1 or tier1_tokens + rendered_tokens <= tier1_budget:
            tier1_ids.append(turn_id)
            tier1_tokens += rendered_tokens

    remaining_turns = [turn for turn in visible_turns if turn.turn_id not in tier1_ids]
    ranked_remaining = sorted(
        remaining_turns,
        key=lambda turn: _turn_priority_score(
            turn,
            position=visible_turns.index(turn),
            total_turns=len(visible_turns),
            active_file=request.active_file,
            working_set_paths=request.working_set_paths,
        ),
        reverse=True,
    )

    tier2_ids: List[int] = []
    tier2_tokens = 0
    minimum_tier2 = 1 if remaining_turns else 0
    for turn in ranked_remaining:
        rendered = _render_tier2_turn(turn)
        rendered_tokens = _estimate_messages_tokens(rendered)
        if len(tier2_ids) < minimum_tier2 or tier2_tokens + rendered_tokens <= tier2_budget:
            tier2_ids.append(turn.turn_id)
            tier2_tokens += rendered_tokens

    tier3_ids = [turn.turn_id for turn in visible_turns if turn.turn_id not in tier1_ids and turn.turn_id not in tier2_ids]
    return tuple(sorted(tier1_ids)), tuple(sorted(tier2_ids)), tuple(sorted(tier3_ids))


def build_history(request: HistoryBuildRequest) -> HistoryBuildResult:
    turns = build_turn_ledger(request.raw_messages)
    visible_turns = _visible_turns(turns, request.checkpoint_message_count)
    raw_history_tokens = _estimate_messages_tokens(request.raw_messages)
    tier1_turn_ids, tier2_turn_ids, tier3_turn_ids = _select_tiers(visible_turns, request)

    messages: List[Dict[str, Any]] = []
    manifest_tokens = int(request.manifest_tokens or 0)
    if request.manifest_text:
        messages.append({"role": "system", "content": request.manifest_text})
        if manifest_tokens <= 0:
            manifest_tokens = estimate_tokens(request.manifest_text)

    tier1_tokens = 0
    tier2_tokens = 0
    tier3_tokens = 0
    visible_turn_ids = tuple(turn.turn_id for turn in visible_turns)

    for turn in visible_turns:
        if turn.turn_id in tier1_turn_ids:
            rendered = _render_tier1_turn(turn)
            tier1_tokens += _estimate_messages_tokens(rendered)
        elif turn.turn_id in tier2_turn_ids:
            rendered = _render_tier2_turn(turn)
            tier2_tokens += _estimate_messages_tokens(rendered)
        else:
            rendered = _render_tier3_turn(turn)
            tier3_tokens += _estimate_messages_tokens(rendered)
        messages.extend(rendered)

    history_tokens = manifest_tokens + tier1_tokens + tier2_tokens + tier3_tokens
    report = {
        "history_tokens": history_tokens,
        "tier0_manifest_tokens": manifest_tokens,
        "tier1_tokens": tier1_tokens,
        "tier2_tokens": tier2_tokens,
        "tier3_tokens": tier3_tokens,
        "visible_turn_ids": list(visible_turn_ids),
        "visible_turn_count": len(visible_turn_ids),
        "history_budget": _history_budget(request),
    }
    return HistoryBuildResult(
        messages=messages,
        history_tokens=history_tokens,
        visible_turn_ids=visible_turn_ids,
        tier1_turn_ids=tier1_turn_ids,
        tier2_turn_ids=tier2_turn_ids,
        tier3_turn_ids=tier3_turn_ids,
        report=report,
        raw_history_tokens=raw_history_tokens,
    )
