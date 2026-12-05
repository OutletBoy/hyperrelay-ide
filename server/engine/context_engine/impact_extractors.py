from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Tuple

_DEF_RE = re.compile(r"^\s*def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_CLASS_RE = re.compile(r"^\s*class\s+([A-Za-z_][A-Za-z0-9_]*)\b")
_CONST_RE = re.compile(r"^([A-Z][A-Z0-9_]{2,})\s*=")
_IMPORT_FROM_RE = re.compile(r"^\s*from\s+([A-Za-z0-9_\.]+|\.+[A-Za-z0-9_\.]*)\s+import\s+(.+)$")
_IMPORT_RE = re.compile(r"^\s*import\s+(.+)$")
_CALL_RE = re.compile(r"\b([A-Za-z_][A-Za-z0-9_]*)\s*\(")
_ROUTE_RE = re.compile(r"@(?:[A-Za-z_][A-Za-z0-9_]*)(?:\.[A-Za-z_][A-Za-z0-9_]*)*\.route\s*\(")
_EVENT_RE = re.compile(r"\b(?:emit|dispatch|send_event|subscribe|listen|on)\s*\(\s*['\"]([^'\"]+)['\"]")
_CONFIG_RE = re.compile(r"\b(?:config|feature_flags)\s*(?:\.get\(\s*|\[\s*)['\"]([^'\"]+)['\"]")
_GETATTR_RE = re.compile(r"\bgetattr\([^,]+,\s*['\"]([^'\"]+)['\"]")
_CALL_KEYWORDS = {
    "if",
    "for",
    "while",
    "with",
    "return",
    "yield",
    "assert",
    "print",
    "super",
}


@dataclass(frozen=True)
class ImportedSymbol:
    symbol: str
    module: str
    line: int


@dataclass(frozen=True)
class CallSite:
    symbol: str
    line: int
    context_symbol: str = ""


@dataclass(frozen=True)
class FileImpactFacts:
    path: str
    module_name: str
    defined_symbols: Tuple[str, ...]
    imported_modules: Tuple[str, ...]
    imported_symbols: Tuple[ImportedSymbol, ...]
    call_sites: Tuple[CallSite, ...]
    route_handlers: Tuple[str, ...]
    event_literals: Tuple[str, ...]
    config_keys: Tuple[str, ...]
    is_test_file: bool
    is_route_file: bool


def module_name_from_path(path: str) -> str:
    normalized = str(path or "").strip().replace("\\", "/").strip("/")
    if normalized.endswith("/__init__.py"):
        normalized = normalized[: -len("/__init__.py")]
    elif normalized.endswith(".py"):
        normalized = normalized[:-3]
    return normalized.replace("/", ".")


def extract_python_facts(relative_path: str, text: str) -> FileImpactFacts:
    normalized_path = str(relative_path or "").strip().replace("\\", "/")
    lowered_path = normalized_path.lower()
    module_name = module_name_from_path(normalized_path)
    defined_symbols: List[str] = []
    imported_modules: List[str] = []
    imported_symbols: List[ImportedSymbol] = []
    call_sites: List[CallSite] = []
    route_handlers: List[str] = []
    event_literals: List[str] = []
    config_keys: List[str] = []
    seen_defined = set()
    seen_modules = set()
    seen_imports = set()
    seen_calls = set()
    seen_routes = set()
    seen_events = set()
    seen_config = set()
    context_stack: List[Tuple[int, str]] = []
    pending_route = False

    for line_no, raw_line in enumerate(str(text or "").splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" "))
        while context_stack and indent <= context_stack[-1][0] and not stripped.startswith("@"):
            context_stack.pop()
        if _ROUTE_RE.search(stripped):
            pending_route = True
        class_match = _CLASS_RE.match(raw_line)
        if class_match:
            name = class_match.group(1)
            if name not in seen_defined:
                seen_defined.add(name)
                defined_symbols.append(name)
            context_stack.append((indent, name))
            if pending_route and name not in seen_routes:
                seen_routes.add(name)
                route_handlers.append(name)
            pending_route = False
            continue
        def_match = _DEF_RE.match(raw_line)
        if def_match:
            name = def_match.group(1)
            if name not in seen_defined:
                seen_defined.add(name)
                defined_symbols.append(name)
            context_stack.append((indent, name))
            if pending_route and name not in seen_routes:
                seen_routes.add(name)
                route_handlers.append(name)
            pending_route = False
            continue
        if indent == 0:
            const_match = _CONST_RE.match(raw_line)
            if const_match:
                name = const_match.group(1)
                if name not in seen_defined:
                    seen_defined.add(name)
                    defined_symbols.append(name)
        import_from_match = _IMPORT_FROM_RE.match(raw_line)
        if import_from_match:
            module_name_hint = _resolve_relative_module(import_from_match.group(1), module_name)
            if module_name_hint and module_name_hint not in seen_modules:
                seen_modules.add(module_name_hint)
                imported_modules.append(module_name_hint)
            for symbol in _split_import_targets(import_from_match.group(2)):
                key = (symbol, module_name_hint, line_no)
                if symbol and module_name_hint and key not in seen_imports:
                    seen_imports.add(key)
                    imported_symbols.append(ImportedSymbol(symbol=symbol, module=module_name_hint, line=line_no))
            continue
        import_match = _IMPORT_RE.match(raw_line)
        if import_match:
            for module_name_hint in _split_import_targets(import_match.group(1)):
                if module_name_hint and module_name_hint not in seen_modules:
                    seen_modules.add(module_name_hint)
                    imported_modules.append(module_name_hint)
            continue
        for event_name in _EVENT_RE.findall(stripped):
            cleaned = str(event_name or "").strip()
            if cleaned and cleaned not in seen_events:
                seen_events.add(cleaned)
                event_literals.append(cleaned)
        for config_key in list(_CONFIG_RE.findall(stripped)) + list(_GETATTR_RE.findall(stripped)):
            cleaned = str(config_key or "").strip()
            if cleaned and cleaned not in seen_config:
                seen_config.add(cleaned)
                config_keys.append(cleaned)
        for symbol in _CALL_RE.findall(stripped):
            if symbol in _CALL_KEYWORDS:
                continue
            context_symbol = context_stack[-1][1] if context_stack else ""
            key = (symbol, line_no, context_symbol)
            if key in seen_calls:
                continue
            seen_calls.add(key)
            call_sites.append(CallSite(symbol=symbol, line=line_no, context_symbol=context_symbol))

    return FileImpactFacts(
        path=normalized_path,
        module_name=module_name,
        defined_symbols=tuple(defined_symbols),
        imported_modules=tuple(imported_modules),
        imported_symbols=tuple(imported_symbols),
        call_sites=tuple(call_sites),
        route_handlers=tuple(route_handlers),
        event_literals=tuple(event_literals),
        config_keys=tuple(config_keys),
        is_test_file="/tests/" in f"/{lowered_path}" or lowered_path.split("/")[-1].startswith("test_"),
        is_route_file="/server/routes/" in f"/{lowered_path}",
    )


def _resolve_relative_module(module_name: str, base_module: str) -> str:
    text = str(module_name or "").strip()
    if not text.startswith("."):
        return text
    dots = len(text) - len(text.lstrip("."))
    suffix = text[dots:]
    package_parts = [part for part in str(base_module or "").split(".") if part]
    if package_parts:
        package_parts = package_parts[:-1]
    if dots > 1:
        package_parts = package_parts[: max(0, len(package_parts) - (dots - 1))]
    if suffix:
        package_parts.extend(part for part in suffix.split(".") if part)
    return ".".join(package_parts)


def _split_import_targets(value: str) -> Tuple[str, ...]:
    cleaned = str(value or "").replace("(", " ").replace(")", " ")
    targets: List[str] = []
    seen = set()
    for raw_part in cleaned.split(","):
        part = raw_part.strip()
        if not part:
            continue
        part = part.split(" as ", 1)[0].strip()
        if part == "*":
            continue
        if part and part not in seen:
            seen.add(part)
            targets.append(part)
    return tuple(targets)


__all__ = [
    "CallSite",
    "FileImpactFacts",
    "ImportedSymbol",
    "extract_python_facts",
    "module_name_from_path",
]
