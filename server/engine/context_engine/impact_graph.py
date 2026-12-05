from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from server.engine.context_engine.impact_extractors import FileImpactFacts, extract_python_facts
from server.engine.context_engine.retrieval_models import RecallQuery
from server.engine.context_engine.retrieval_support import dedupe_strings

_VERIFY_KEYWORDS = (
    "verify",
    "verification",
    "what else",
    "what should we verify",
    "impact",
    "break",
    "regression",
    "test",
)
_SUPPORTED_SUFFIXES = {".py"}
_MAX_SCAN_FILES = 48
_MAX_EDGE_COUNT = 6
_MIN_CONFIDENCE = 0.70


@dataclass(frozen=True)
class ImpactEdge:
    src_path: str
    src_symbol: str
    edge_type: str
    dst_path: str
    dst_symbol: str = ""
    confidence: float = 0.0
    line_hint: int = 0


@dataclass(frozen=True)
class ImpactReport:
    anchor_path: str
    anchor_symbol: str = ""
    impacted_files: Tuple[str, ...] = ()
    impacted_tests: Tuple[str, ...] = ()
    impacted_symbols: Tuple[str, ...] = ()
    top_edges: Tuple[ImpactEdge, ...] = ()


def build_impact_report(*, project_root: str, query: RecallQuery, max_scan_files: int = _MAX_SCAN_FILES) -> Optional[ImpactReport]:
    if not should_analyze_impact(query):
        return None
    root = Path(str(project_root or "")).resolve()
    scan_paths = _resolve_scan_paths(root=root, query=query, max_scan_files=max_scan_files)
    if not scan_paths:
        return None
    facts_by_path = _load_facts(root=root, relative_paths=scan_paths)
    anchor_path = _select_anchor_path(query=query, available_paths=facts_by_path.keys())
    if not anchor_path:
        return None
    anchor_facts = facts_by_path.get(anchor_path)
    if anchor_facts is None:
        return None
    anchor_symbol = _select_anchor_symbol(anchor_facts=anchor_facts, query=query)
    edges = _build_edges(anchor_facts=anchor_facts, anchor_symbol=anchor_symbol, facts_by_path=facts_by_path)
    edges = _dedupe_and_rank_edges(edges)
    if not edges:
        return None
    impacted_tests = dedupe_strings(edge.dst_path for edge in edges if _is_test_path(edge.dst_path))
    impacted_files = dedupe_strings(edge.dst_path for edge in edges if not _is_test_path(edge.dst_path))
    impacted_symbols = dedupe_strings(edge.dst_symbol for edge in edges if edge.dst_symbol and edge.dst_symbol != anchor_symbol)
    return ImpactReport(
        anchor_path=anchor_path,
        anchor_symbol=anchor_symbol,
        impacted_files=impacted_files,
        impacted_tests=impacted_tests,
        impacted_symbols=impacted_symbols,
        top_edges=edges[:_MAX_EDGE_COUNT],
    )


def should_analyze_impact(query: RecallQuery) -> bool:
    if query.intent in {"code_change", "debugging"}:
        return True
    normalized = str(query.normalized_text or "")
    return any(term in normalized for term in _VERIFY_KEYWORDS)


def impact_report_to_dict(report: Optional[ImpactReport]) -> Optional[dict]:
    if report is None:
        return None
    return {
        "anchor_path": report.anchor_path,
        "anchor_symbol": report.anchor_symbol,
        "impacted_files": list(report.impacted_files),
        "impacted_tests": list(report.impacted_tests),
        "impacted_symbols": list(report.impacted_symbols),
        "top_edges": [
            {
                "src_path": edge.src_path,
                "src_symbol": edge.src_symbol,
                "edge_type": edge.edge_type,
                "dst_path": edge.dst_path,
                "dst_symbol": edge.dst_symbol,
                "confidence": round(float(edge.confidence), 2),
                "line_hint": edge.line_hint,
            }
            for edge in report.top_edges
        ],
    }


def _resolve_scan_paths(*, root: Path, query: RecallQuery, max_scan_files: int) -> Tuple[str, ...]:
    base_candidates = list(query.explicit_paths) + [query.active_file] + list(query.working_set_paths)
    resolved = [path for path in (_project_relative_path(root, item) for item in base_candidates) if path]
    if not resolved:
        return ()
    anchor_stems = {_path_stem(path) for path in resolved if path}
    symbol_terms = tuple(str(term or "").strip() for term in query.symbol_terms if str(term or "").strip())
    related_tests = _discover_related_tests(root=root, anchor_stems=anchor_stems, symbol_terms=symbol_terms, limit=max_scan_files)
    ordered = list(dedupe_strings(list(resolved) + list(related_tests)))
    return tuple(ordered[:max_scan_files])


def _load_facts(*, root: Path, relative_paths: Iterable[str]) -> Dict[str, FileImpactFacts]:
    facts_by_path: Dict[str, FileImpactFacts] = {}
    for relative_path in relative_paths:
        path = root / relative_path
        if path.suffix.lower() not in _SUPPORTED_SUFFIXES or not path.exists() or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        facts_by_path[relative_path] = extract_python_facts(relative_path, text[:200000])
    return facts_by_path


def _select_anchor_path(*, query: RecallQuery, available_paths: Iterable[str]) -> str:
    available = {path.lower(): path for path in available_paths}
    for candidate in list(query.explicit_paths) + [query.active_file] + list(query.working_set_paths):
        normalized = str(candidate or "").strip().replace("\\", "/").lower().strip("/")
        if normalized in available:
            return available[normalized]
    return next(iter(available.values()), "")


def _select_anchor_symbol(*, anchor_facts: FileImpactFacts, query: RecallQuery) -> str:
    defined = {symbol.lower(): symbol for symbol in anchor_facts.defined_symbols}
    for term in query.symbol_terms:
        key = str(term or "").strip().lower()
        if key in defined:
            return defined[key]
    if len(anchor_facts.defined_symbols) == 1:
        return anchor_facts.defined_symbols[0]
    return str(query.symbol_terms[0]) if query.symbol_terms else ""


def _build_edges(*, anchor_facts: FileImpactFacts, anchor_symbol: str, facts_by_path: Dict[str, FileImpactFacts]) -> Tuple[ImpactEdge, ...]:
    edges: List[ImpactEdge] = []
    for path, facts in facts_by_path.items():
        if path == anchor_facts.path:
            continue
        import_edge = _build_import_edge(anchor_facts=anchor_facts, anchor_symbol=anchor_symbol, facts=facts)
        if import_edge is not None:
            edges.append(import_edge)
        call_edge = _build_call_edge(anchor_facts=anchor_facts, anchor_symbol=anchor_symbol, facts=facts)
        if call_edge is not None:
            edges.append(call_edge)
        test_edge = _build_test_edge(anchor_facts=anchor_facts, anchor_symbol=anchor_symbol, facts=facts)
        if test_edge is not None:
            edges.append(test_edge)
        route_edge = _build_route_edge(anchor_symbol=anchor_symbol, facts=facts)
        if route_edge is not None:
            edges.append(ImpactEdge(anchor_facts.path, anchor_symbol, "route", facts.path, route_edge[0], route_edge[1], route_edge[2]))
        event_edge = _build_literal_edge(anchor_facts=anchor_facts, anchor_symbol=anchor_symbol, facts=facts, edge_type="event")
        if event_edge is not None:
            edges.append(event_edge)
        config_edge = _build_literal_edge(anchor_facts=anchor_facts, anchor_symbol=anchor_symbol, facts=facts, edge_type="config")
        if config_edge is not None:
            edges.append(config_edge)
    return tuple(edge for edge in edges if edge.confidence >= _MIN_CONFIDENCE)


def _build_import_edge(*, anchor_facts: FileImpactFacts, anchor_symbol: str, facts: FileImpactFacts) -> Optional[ImpactEdge]:
    if anchor_symbol:
        for imported in facts.imported_symbols:
            if imported.module == anchor_facts.module_name and imported.symbol == anchor_symbol:
                return ImpactEdge(anchor_facts.path, anchor_symbol, "imports", facts.path, imported.symbol, 0.97, imported.line)
    if anchor_facts.module_name in facts.imported_modules:
        return ImpactEdge(anchor_facts.path, anchor_symbol, "imports", facts.path, anchor_symbol, 0.92, 0)
    return None


def _build_call_edge(*, anchor_facts: FileImpactFacts, anchor_symbol: str, facts: FileImpactFacts) -> Optional[ImpactEdge]:
    candidate_symbols = {anchor_symbol} if anchor_symbol else set(anchor_facts.defined_symbols)
    if not candidate_symbols:
        return None
    imported_here = any(imported.module == anchor_facts.module_name and imported.symbol in candidate_symbols for imported in facts.imported_symbols)
    for call in facts.call_sites:
        if call.symbol not in candidate_symbols:
            continue
        confidence = 0.88 if imported_here else 0.74
        return ImpactEdge(anchor_facts.path, call.symbol, "calls", facts.path, call.context_symbol or call.symbol, confidence, call.line)
    return None


def _build_test_edge(*, anchor_facts: FileImpactFacts, anchor_symbol: str, facts: FileImpactFacts) -> Optional[ImpactEdge]:
    if not facts.is_test_file:
        return None
    filename = Path(facts.path).name.lower()
    anchor_stem = _path_stem(anchor_facts.path)
    filename_match = anchor_stem and anchor_stem in filename
    import_match = anchor_facts.module_name in facts.imported_modules or any(
        imported.module == anchor_facts.module_name and (not anchor_symbol or imported.symbol == anchor_symbol)
        for imported in facts.imported_symbols
    )
    call_match = bool(anchor_symbol) and any(call.symbol == anchor_symbol for call in facts.call_sites)
    if not (filename_match or import_match or call_match):
        return None
    confidence = 0.95 if (import_match or call_match) else 0.79
    return ImpactEdge(anchor_facts.path, anchor_symbol, "tests", facts.path, anchor_symbol, confidence, 0)


def _build_route_edge(*, anchor_symbol: str, facts: FileImpactFacts) -> Optional[Tuple[str, float, int]]:
    if not facts.is_route_file:
        return None
    for call in facts.call_sites:
        if anchor_symbol and call.symbol == anchor_symbol:
            return call.context_symbol or call.symbol, 0.86, call.line
    for handler in facts.route_handlers:
        if anchor_symbol and handler == anchor_symbol:
            return handler, 0.82, 0
    return None


def _build_literal_edge(*, anchor_facts: FileImpactFacts, anchor_symbol: str, facts: FileImpactFacts, edge_type: str) -> Optional[ImpactEdge]:
    if not anchor_symbol:
        return None
    literals = facts.event_literals if edge_type == "event" else facts.config_keys
    if anchor_symbol not in literals:
        return None
    return ImpactEdge(anchor_facts.path, anchor_symbol, edge_type, facts.path, anchor_symbol, 0.71, 0)


def _dedupe_and_rank_edges(edges: Sequence[ImpactEdge]) -> Tuple[ImpactEdge, ...]:
    best_by_key: Dict[Tuple[str, str, str], ImpactEdge] = {}
    for edge in edges:
        key = (edge.edge_type, edge.dst_path, edge.dst_symbol or "")
        existing = best_by_key.get(key)
        if existing is None or edge.confidence > existing.confidence:
            best_by_key[key] = edge
    ordered = sorted(
        best_by_key.values(),
        key=lambda edge: (edge.confidence, 1 if edge.edge_type == "tests" else 0, edge.dst_path, edge.dst_symbol),
        reverse=True,
    )
    return tuple(ordered)


def _discover_related_tests(*, root: Path, anchor_stems: Iterable[str], symbol_terms: Sequence[str], limit: int) -> Tuple[str, ...]:
    tests_dir = root / "tests"
    if not tests_dir.exists() or not tests_dir.is_dir():
        return ()
    stems = {value.lower() for value in anchor_stems if value}
    symbols = {str(value or "").strip().lower() for value in symbol_terms if str(value or "").strip()}
    matches: List[str] = []
    for path in tests_dir.rglob("test_*.py"):
        relative = _project_relative_path(root, path)
        if not relative:
            continue
        filename = path.name.lower()
        if any(stem and stem in filename for stem in stems) or any(symbol and symbol in filename for symbol in symbols):
            matches.append(relative)
        if len(matches) >= limit:
            break
    return dedupe_strings(matches)


def _project_relative_path(root: Path, candidate: object) -> str:
    text = str(candidate or "").strip()
    if not text:
        return ""
    raw = Path(text)
    try:
        if raw.is_absolute():
            relative = raw.resolve().relative_to(root.resolve())
            target = root / relative
        else:
            relative = Path(text.replace("\\", "/"))
            target = root / relative
    except Exception:
        return ""
    if not target.exists() or not target.is_file():
        return ""
    return relative.as_posix().strip("/")


def _path_stem(path: str) -> str:
    value = str(path or "").strip().replace("\\", "/")
    if not value:
        return ""
    return Path(value).stem.lower()


def _is_test_path(path: str) -> bool:
    lowered = str(path or "").strip().replace("\\", "/").lower()
    return lowered.startswith("tests/") or Path(lowered).name.startswith("test_")


__all__ = [
    "ImpactEdge",
    "ImpactReport",
    "build_impact_report",
    "impact_report_to_dict",
    "should_analyze_impact",
]
