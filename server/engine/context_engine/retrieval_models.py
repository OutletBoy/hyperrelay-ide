from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Mapping, Optional, Tuple

from server.engine.context_engine.index_models import ContextIndexEntry
from server.engine.context_engine.mutation_tombstones import MutationTombstone

if TYPE_CHECKING:
    from server.engine.context_engine.impact_graph import ImpactReport
    from server.engine.context_engine.mission_tracker import MissionSnapshot
    from server.engine.context_engine.proof_ledger import VerificationState


@dataclass(frozen=True)
class RecallQuery:
    raw_text: str
    normalized_text: str
    explicit_paths: Tuple[str, ...]
    symbol_terms: Tuple[str, ...]
    bug_terms: Tuple[str, ...]
    intent: str
    active_file: str
    working_set_paths: Tuple[str, ...]
    latest_failures: Tuple[str, ...]


@dataclass(frozen=True)
class RecallRejectedHit:
    entry_id: str
    message_id: str
    chat_file: str
    reason: str
    source: str
    score: float = 0.0


@dataclass(frozen=True)
class RecallSelectionHit:
    entry: ContextIndexEntry
    score: float
    confidence: str
    source: str
    provenance_label: str
    why: str

    @property
    def entry_id(self) -> str:
        return self.entry.entry_id

    @property
    def message_id(self) -> str:
        return self.entry.message_id

    @property
    def turn_id(self) -> Optional[int]:
        return self.entry.turn_id

    @property
    def chat_file(self) -> str:
        return self.entry.chat_file

    @property
    def kind(self) -> str:
        return self.entry.kind


@dataclass(frozen=True)
class RecallSelection:
    query: RecallQuery
    positive_hits: Tuple[RecallSelectionHit, ...]
    outcome_hits: Tuple[RecallSelectionHit, ...]
    freshness_warnings: Tuple["FreshnessState", ...]
    rejected_hits: Tuple[RecallRejectedHit, ...]
    token_budget: int
    visible_turn_ids: Tuple[int, ...]
    current_chat_hit_count: int
    cross_session_hit_count: int
    mission_snapshot: Optional["MissionSnapshot"] = None
    impact_report: Optional["ImpactReport"] = None
    verification_state: Optional["VerificationState"] = None


@dataclass(frozen=True)
class TruthState:
    tombstones: Tuple[MutationTombstone, ...]
    tombstone_entries: Mapping[str, ContextIndexEntry]
    latest_entries_by_path: Mapping[str, ContextIndexEntry]


@dataclass(frozen=True)
class MatchSignals:
    direct_path_match: bool
    active_file_match: bool
    working_set_match: bool
    symbol_match: bool
    bug_match: bool
    intent_match: bool
