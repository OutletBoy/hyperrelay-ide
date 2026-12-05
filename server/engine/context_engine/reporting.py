from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Sequence

from server.engine.context_engine.assembler import AssembledRetrievedContext, assemble_retrieved_context_block
from server.engine.context_engine.impact_graph import impact_report_to_dict
from server.engine.context_engine.mission_queries import mission_snapshot_to_dict
from server.engine.context_engine.proof_ledger import verification_state_to_dict
from server.engine.context_engine.retrieval import (
    RecallQuery,
    RecallSelection,
    build_recall_query,
    extract_visible_turn_ids,
    retrieve_relevant_context,
)


def build_retrieval_report_payload(
    selection: RecallSelection,
    assembled: AssembledRetrievedContext,
) -> Dict[str, Any]:
    return {
        "query": _query_to_dict(selection.query),
        "token_budget": selection.token_budget,
        "tokens_used": assembled.tokens_used,
        "truncated": assembled.truncated,
        "current_chat_hits": selection.current_chat_hit_count,
        "cross_session_hits": selection.cross_session_hit_count,
        "positive_hits": [_hit_to_dict(hit) for hit in selection.positive_hits],
        "outcome_hits": [_hit_to_dict(hit) for hit in selection.outcome_hits],
        "freshness_warnings": [_freshness_to_dict(item) for item in selection.freshness_warnings],
        "rejected_hits": [_rejected_to_dict(item) for item in selection.rejected_hits],
        "active_mission": mission_snapshot_to_dict(selection.mission_snapshot),
        "impact_analysis": impact_report_to_dict(selection.impact_report),
        "verification_state": verification_state_to_dict(selection.verification_state),
        "retrieved_context_block": assembled.block,
    }


def build_retrieval_preview_payload(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    prompt: str,
    model_name: str,
    active_file: str = "",
    explicit_file_targets: Sequence[str] = (),
    code_interaction_history: str = "",
    last_tool_result: Optional[Mapping[str, Any]] = None,
    chat_history: Sequence[Mapping[str, Any]] = (),
    history_tokens: int = 0,
    working_set_paths: Sequence[str] = (),
    chats_dir: Optional[str] = None,
    project_id: Optional[str] = None,
    session_id: Optional[str] = None,
    last_system_prompt_tokens: int = 0,
    include_code_health_sections: bool = True,
) -> Dict[str, Any]:
    query = build_recall_query(
        prompt=prompt,
        active_file=active_file,
        explicit_file_targets=explicit_file_targets,
        last_tool_result=last_tool_result,
        code_interaction_history=code_interaction_history,
        working_set_paths=working_set_paths,
    )
    selection = retrieve_relevant_context(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=chat_file,
        model_name=model_name,
        query=query,
        visible_turn_ids=extract_visible_turn_ids(chat_history),
        history_tokens=history_tokens,
        chats_dir=chats_dir,
        project_id=project_id,
        session_id=session_id,
        last_system_prompt_tokens=last_system_prompt_tokens,
    )
    assembled = assemble_retrieved_context_block(
        selection=selection,
        model_name=model_name,
        include_code_health_sections=include_code_health_sections,
    )
    return build_retrieval_report_payload(selection, assembled)


def estimate_retrieved_context_tokens(
    *,
    project_root: str,
    relay_dir: str,
    chat_file: str,
    prompt: str,
    model_name: str,
    active_file: str = "",
    explicit_file_targets: Sequence[str] = (),
    code_interaction_history: str = "",
    last_tool_result: Optional[Mapping[str, Any]] = None,
    chat_history: Sequence[Mapping[str, Any]] = (),
    history_tokens: int = 0,
    working_set_paths: Sequence[str] = (),
    chats_dir: Optional[str] = None,
    project_id: Optional[str] = None,
    session_id: Optional[str] = None,
    last_system_prompt_tokens: int = 0,
    include_code_health_sections: bool = True,
) -> Dict[str, Any]:
    preview = build_retrieval_preview_payload(
        project_root=project_root,
        relay_dir=relay_dir,
        chat_file=chat_file,
        prompt=prompt,
        model_name=model_name,
        active_file=active_file,
        explicit_file_targets=explicit_file_targets,
        code_interaction_history=code_interaction_history,
        last_tool_result=last_tool_result,
        chat_history=chat_history,
        history_tokens=history_tokens,
        working_set_paths=working_set_paths,
        chats_dir=chats_dir,
        project_id=project_id,
        session_id=session_id,
        last_system_prompt_tokens=last_system_prompt_tokens,
        include_code_health_sections=include_code_health_sections,
    )
    return {
        "tokens": int(preview.get("tokens_used") or 0),
        "hit_count": len(preview.get("positive_hits") or []) + len(preview.get("outcome_hits") or []),
        "token_budget": int(preview.get("token_budget") or 0),
        "truncated": bool(preview.get("truncated")),
    }


def _query_to_dict(query: RecallQuery) -> Dict[str, Any]:
    return {
        "raw_text": query.raw_text,
        "intent": query.intent,
        "explicit_paths": list(query.explicit_paths),
        "symbol_terms": list(query.symbol_terms),
        "bug_terms": list(query.bug_terms),
        "active_file": query.active_file,
        "working_set_paths": list(query.working_set_paths),
        "latest_failures": list(query.latest_failures),
    }


def _hit_to_dict(hit) -> Dict[str, Any]:
    entry = hit.entry
    return {
        "entry_id": hit.entry_id,
        "message_id": hit.message_id,
        "turn_id": hit.turn_id,
        "chat_file": hit.chat_file,
        "kind": hit.kind,
        "source": hit.source,
        "confidence": hit.confidence,
        "score": round(float(hit.score), 2),
        "provenance_label": hit.provenance_label,
        "why": hit.why,
        "primary_path": entry.primary_path,
        "paths": list(entry.paths),
        "summary": entry.summary,
        "importance": entry.importance,
        "freshness": entry.freshness,
        "is_error": entry.is_error,
        "signal_tags": list(entry.signal_tags),
    }


def _rejected_to_dict(item) -> Dict[str, Any]:
    return {
        "entry_id": item.entry_id,
        "message_id": item.message_id,
        "chat_file": item.chat_file,
        "reason": item.reason,
        "source": item.source,
        "score": round(float(item.score), 2),
    }


def _freshness_to_dict(item) -> Dict[str, Any]:
    return {
        "path": item.path,
        "status": item.status,
        "reason": item.reason,
        "current_hash": item.current_hash,
        "current_mtime_ns": item.current_mtime_ns,
        "current_size": item.current_size,
        "last_observed_turn_id": item.last_observed_turn_id,
    }
