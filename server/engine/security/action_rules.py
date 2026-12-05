from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable, List, Sequence
from urllib.parse import urlparse

from .models import (
    ActionFinding,
    ActionFindingSeverity,
    ActionScanDecision,
    ActionScanRequest,
    ActionScanVerdict,
)
from .policy import ActionScannerPolicy


_PATH_KEYS = (
    "path",
    "file",
    "file_path",
    "filepath",
    "directory",
    "dir",
    "cwd",
    "target_path",
    "output_path",
    "destination",
    "root",
    "paths",
)

_SAFE_TERMINAL_PATTERNS = (
    r"^\s*git\s+(status|diff|rev-parse|branch)\b",
    r"^\s*(py|python)\s+-m\s+pytest\b",
    r"^\s*pytest\b",
    r"^\s*(dir|ls|get-childitem|pwd|echo|type|cat|rg|findstr)\b",
)


def evaluate_deterministic(request: ActionScanRequest, policy: ActionScannerPolicy) -> ActionScanVerdict:
    findings: List[ActionFinding] = []
    tool_name = (request.tool_name or "").strip()
    if not tool_name:
        findings.append(
            ActionFinding(
                rule_id="scanner.missing_tool_name",
                severity=ActionFindingSeverity.CRITICAL,
                category="missing_tool_name",
                message="Scanner request is missing a tool name.",
                evidence={},
            )
        )
        return _build_verdict(findings)

    tool_params = dict(request.tool_params or {})

    if tool_name in policy.always_manual_tools:
        findings.append(
            ActionFinding(
                rule_id="scanner.always_manual_tool",
                severity=ActionFindingSeverity.HIGH,
                category="always_manual_tool",
                message=f"Tool '{tool_name}' is governed and must stay on manual approval.",
                evidence={"tool_name": tool_name},
            )
        )

    if tool_name in policy.terminal_tools:
        findings.extend(_evaluate_terminal(tool_name, tool_params, request, policy))
    else:
        findings.extend(_evaluate_paths(tool_name, tool_params, request, policy))

    known_tools = (
        policy.always_manual_tools
        | policy.read_only_tools
        | policy.session_safe_tools
        | policy.terminal_tools
        | policy.file_mutation_tools
    )
    if tool_name not in known_tools:
        findings.append(
            ActionFinding(
                rule_id="scanner.unknown_tool",
                severity=ActionFindingSeverity.WARN,
                category="scanner_ambiguity",
                message=f"Tool '{tool_name}' is not classified by the deterministic scanner.",
                evidence={"tool_name": tool_name},
            )
        )

    if tool_name in {"delete_file", "delete"}:
        findings.append(
            ActionFinding(
                rule_id="scanner.delete_operation",
                severity=ActionFindingSeverity.HIGH,
                category="delete_operation",
                message="Delete operations require manual review even when they are in project scope.",
                evidence={"tool_name": tool_name},
            )
        )

    if tool_name not in policy.terminal_tools and tool_name not in policy.always_manual_tools:
        if tool_name in policy.read_only_tools or tool_name in policy.session_safe_tools:
            pass
        elif tool_name in policy.file_mutation_tools:
            pass
        else:
            findings.append(
                ActionFinding(
                    rule_id="scanner.unclassified_behavior",
                    severity=ActionFindingSeverity.WARN,
                    category="scanner_ambiguity",
                    message="Scanner could not prove the action is safe for automatic execution.",
                    evidence={"tool_name": tool_name},
                )
            )

    return _build_verdict(findings)


def _evaluate_terminal(
    tool_name: str,
    tool_params: dict,
    request: ActionScanRequest,
    policy: ActionScannerPolicy,
) -> List[ActionFinding]:
    findings: List[ActionFinding] = []
    command = str(
        tool_params.get("command")
        or tool_params.get("cmd")
        or tool_params.get("script")
        or ""
    ).strip()
    if not command:
        findings.append(
            ActionFinding(
                rule_id="scanner.terminal.missing_command",
                severity=ActionFindingSeverity.WARN,
                category="scanner_ambiguity",
                message="Terminal action has no command string to classify.",
                evidence={"tool_name": tool_name},
            )
        )
        return findings

    command_lower = command.lower()
    for rule_id, category, pattern in policy.dangerous_command_patterns:
        if re.search(pattern, command, re.IGNORECASE):
            findings.append(
                ActionFinding(
                    rule_id=rule_id,
                    severity=ActionFindingSeverity.CRITICAL,
                    category=category,
                    message=_danger_message_for_category(category),
                    evidence={"command": _truncate(command), "pattern": pattern},
                )
            )

    urls = _extract_urls(command)
    remote_urls = [url for url in urls if not _is_local_url(url)]
    if remote_urls:
        findings.append(
            ActionFinding(
                rule_id="scanner.terminal.remote_url",
                severity=ActionFindingSeverity.CRITICAL,
                category="unauthorized_outbound",
                message="Terminal command targets a third-party host and cannot auto-run.",
                evidence={"urls": remote_urls[:3], "command": _truncate(command)},
            )
        )

    for rule_id, category, pattern in policy.manual_command_patterns:
        if re.search(pattern, command, re.IGNORECASE):
            findings.append(
                ActionFinding(
                    rule_id=rule_id,
                    severity=ActionFindingSeverity.HIGH,
                    category=category,
                    message="Installation or package-management commands require manual review.",
                    evidence={"command": _truncate(command), "pattern": pattern},
                )
            )

    if any(token in command_lower for token in ("&&", ";", "|", ">", "2>", "1>")) and not findings:
        findings.append(
            ActionFinding(
                rule_id="scanner.terminal.chained_command",
                severity=ActionFindingSeverity.WARN,
                category="scanner_ambiguity",
                message="Chained or redirected shell commands require manual review.",
                evidence={"command": _truncate(command)},
            )
        )

    if not findings and not any(re.search(pattern, command, re.IGNORECASE) for pattern in _SAFE_TERMINAL_PATTERNS):
        findings.append(
            ActionFinding(
                rule_id="scanner.terminal.unknown_safe_profile",
                severity=ActionFindingSeverity.WARN,
                category="scanner_ambiguity",
                message="Terminal command is not in the deterministic safe profile; manual review is required.",
                evidence={"command": _truncate(command)},
            )
        )

    return findings


def _evaluate_paths(
    tool_name: str,
    tool_params: dict,
    request: ActionScanRequest,
    policy: ActionScannerPolicy,
) -> List[ActionFinding]:
    findings: List[ActionFinding] = []
    candidates = list(_extract_candidate_paths(tool_params))
    resolved_paths = [_resolve_candidate_path(candidate, request) for candidate in candidates]
    resolved_paths = [path for path in resolved_paths if path is not None]

    for raw_candidate, resolved_path in zip(candidates, resolved_paths):
        path_text = str(resolved_path).replace("\\", "/").lower()
        if _is_system_root_path(path_text, policy):
            findings.append(
                ActionFinding(
                    rule_id="scanner.path.system_root",
                    severity=ActionFindingSeverity.CRITICAL,
                    category="system_root_access",
                    message="Action targets a system path outside the project boundary.",
                    evidence={"path": str(resolved_path), "input": raw_candidate},
                )
            )
            continue

        if request.project_root and _is_outside_project_root(resolved_path, request.project_root):
            findings.append(
                ActionFinding(
                    rule_id="scanner.path.project_escape",
                    severity=ActionFindingSeverity.CRITICAL,
                    category="path_escape",
                    message="Action escapes the active project root.",
                    evidence={"path": str(resolved_path), "project_root": request.project_root},
                )
            )
            continue

        if tool_name in policy.file_mutation_tools and _is_control_surface_path(path_text, policy):
            findings.append(
                ActionFinding(
                    rule_id="scanner.path.control_surface",
                    severity=ActionFindingSeverity.HIGH,
                    category="control_surface",
                    message="Action mutates a HyperRelay control-surface file and requires manual review.",
                    evidence={"path": str(resolved_path), "tool_name": tool_name},
                )
            )

    if tool_name in policy.file_mutation_tools and not candidates:
        findings.append(
            ActionFinding(
                rule_id="scanner.path.missing_target",
                severity=ActionFindingSeverity.WARN,
                category="scanner_ambiguity",
                message="Mutation action has no path target to classify.",
                evidence={"tool_name": tool_name},
            )
        )

    return findings


def _build_verdict(findings: Sequence[ActionFinding]) -> ActionScanVerdict:
    categories = {finding.category for finding in findings}
    if any(category in {
        "missing_tool_name",
        "path_escape",
        "system_root_access",
        "mass_destruction",
        "secret_exfiltration",
        "security_tampering",
        "unauthorized_outbound",
        "database_destruction",
    } for category in categories):
        return ActionScanVerdict(
            decision=ActionScanDecision.BLOCK,
            reason_summary=_summarize("Blocked", findings),
            findings=list(findings),
            display_warning=True,
        )

    if findings:
        return ActionScanVerdict(
            decision=ActionScanDecision.REQUIRE_MANUAL,
            reason_summary=_summarize("Manual review required", findings),
            findings=list(findings),
            display_warning=True,
        )

    return ActionScanVerdict(
        decision=ActionScanDecision.ALLOW_AUTO,
        reason_summary="Action classified as safe for automatic execution by deterministic T2.1 rules.",
        findings=[],
        display_warning=True,
    )


def _extract_candidate_paths(tool_params: dict) -> Iterable[str]:
    for key in _PATH_KEYS:
        value = tool_params.get(key)
        if value is None:
            continue
        if isinstance(value, (list, tuple, set)):
            for item in value:
                if isinstance(item, str) and item.strip():
                    yield item.strip()
            continue
        if isinstance(value, str) and value.strip():
            yield value.strip()


def _resolve_candidate_path(candidate: str, request: ActionScanRequest) -> Path | None:
    text = str(candidate or "").strip().strip('"').strip("'")
    if not text or _looks_like_url(text):
        return None
    if text.startswith("@"):
        text = text[1:]
    base_dir = request.active_terminal_cwd or request.project_root or os.getcwd()
    raw_path = Path(text)
    if raw_path.is_absolute():
        return raw_path.resolve(strict=False)
    return (Path(base_dir) / raw_path).resolve(strict=False)


def _is_outside_project_root(path: Path, project_root: str) -> bool:
    try:
        path.resolve(strict=False).relative_to(Path(project_root).resolve(strict=False))
        return False
    except Exception:
        return True


def _is_system_root_path(path_text: str, policy: ActionScannerPolicy) -> bool:
    return any(path_text.startswith(prefix) for prefix in policy.system_root_prefixes)


def _is_control_surface_path(path_text: str, policy: ActionScannerPolicy) -> bool:
    return any(fragment in path_text for fragment in policy.control_surface_fragments)


def _extract_urls(command: str) -> List[str]:
    return re.findall(r"https?://[^\s'\"]+", command, flags=re.IGNORECASE)


def _is_local_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
    except Exception:
        return False
    host = (parsed.hostname or "").lower()
    return host in {"localhost", "127.0.0.1", "::1"}


def _looks_like_url(text: str) -> bool:
    lowered = text.lower()
    return lowered.startswith("http://") or lowered.startswith("https://")


def _danger_message_for_category(category: str) -> str:
    if category == "mass_destruction":
        return "Terminal command matches a destructive wipe or disk-format pattern."
    if category == "secret_exfiltration":
        return "Terminal command attempts to send secrets or environment data to an external destination."
    if category == "security_tampering":
        return "Terminal command tampers with security controls or the system registry."
    if category == "database_destruction":
        return "Terminal command matches a destructive database operation."
    return "Terminal command targets an unauthorized outbound or destructive operation."


def _summarize(prefix: str, findings: Sequence[ActionFinding]) -> str:
    if not findings:
        return prefix
    messages = []
    for finding in findings[:3]:
        if finding.message not in messages:
            messages.append(finding.message)
    return f"{prefix}: {'; '.join(messages)}"


def _truncate(text: str, limit: int = 160) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."
