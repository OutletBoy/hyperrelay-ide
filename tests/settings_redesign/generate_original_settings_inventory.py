#!/usr/bin/env python3
"""Generate the frozen original-settings inventory from 95b16327^1.

The JSON is the oracle for pf3-parity. Generate it ONCE from that commit.
Never regenerate it from the post-merge settings shell or registry.

Usage (from repo root):
    py tests/settings_redesign/generate_original_settings_inventory.py
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ORACLE_REV = "95b16327^1"
OUT_PATH = Path(__file__).with_name("original-settings-inventory.json")

ID_ATTR = re.compile(r"""\bid\s*=\s*["']([A-Za-z][A-Za-z0-9_-]*)["']""")
GET_BY_ID = re.compile(r"""getElementById\(\s*["']([A-Za-z][A-Za-z0-9_-]*)["']\s*\)""")
QUERY_ID = re.compile(r"""querySelector\(\s*["']#([A-Za-z][A-Za-z0-9_-]*)["']""")
DATA_KEY = re.compile(r"""data-key=["']([A-Za-z][A-Za-z0-9_-]*)["']""")
CREATE_ID = re.compile(r"""\bid:\s*["']([A-Za-z][A-Za-z0-9_-]*)["']""")

# Host ids, status readouts, and chrome that are not durable settings.
SKIP_CONTROL_IDS = {
    "settings-content", "settings-tab-content", "agent-list-view",
    "api-key-management-list", "tool-ceiling-slider-wrap", "tool-ceiling-display",
    "tool-timeouts-mount", "cleanup-stats", "sidecar-stats",
    "tg-token-display", "tg-status-dot", "tg-status-label", "tg-totp-label",
    "tg-qr-container", "tg-qr-img", "tg-devices-list",
    "soul-status", "soul-audit-panel", "soul-audit-entries",
    "skill-store-content", "skill-store-results", "skill-store-pagination",
    "quarantine-content", "quarantine-list", "skills-list", "skill-form-area",
    "skills-tab-my-skills", "skills-tab-skill-store", "skills-tab-quarantine",
    "install-options-list", "p20-audit-log", "scan-settings-panel",
    "cust-rules-charcount", "customizations-section-content",
}

# Durable original controls. Everything else extracted is a panel-owned id.
# storage.path is the ORIGINAL key (/api/config field, localStorage key,
# customizations section field, telegram field, or /api/rag/config field).
SCALARS = {
    "audio-toggle": {
        "registryId": "appearance.audio-notifications",
        "section": "appearance",
        "storage": {"store": "local", "path": "audioNotificationsEnabled"},
    },
    "tools-terminal-enabled": {
        "registryId": "behaviour.terminal-tool",
        "section": "behaviour",
        "storage": {"store": "config", "path": "tools.terminal_enabled"},
    },
    "prompt-version-select": {
        "registryId": "advanced.prompt-version",
        "section": "advanced",
        "storage": {"store": "config", "path": "feature_flags.prompt_version"},
    },
    "web-search-delegate-select": {
        "registryId": "model-providers.web-search-delegate",
        "section": "model-providers",
        "storage": {"store": "config", "path": "web_search.delegate_agent_id"},
    },
    "tool-ceiling-enabled": {
        "registryId": "behaviour.tool-ceiling-enabled",
        "section": "behaviour",
        "storage": {"store": "config", "path": "feature_flags.agentic_max_ticks_enabled"},
    },
    "tool-ceiling-value": {
        "registryId": "behaviour.tool-ceiling",
        "section": "behaviour",
        "storage": {"store": "config", "path": "feature_flags.agentic_max_ticks"},
    },
    "ff-agentic-max-ticks-enabled": {
        "registryId": "behaviour.tool-ceiling-enabled",
        "section": "behaviour",
        "storage": {"store": "config", "path": "feature_flags.agentic_max_ticks_enabled"},
    },
    "ff-agentic-max-ticks-override": {
        "registryId": "behaviour.tool-ceiling-override",
        "section": "behaviour",
        "storage": {"store": "config", "path": "feature_flags.agentic_max_ticks_user_override"},
    },
    "ff-agentic-max-ticks-value": {
        "registryId": "behaviour.tool-ceiling",
        "section": "behaviour",
        "storage": {"store": "config", "path": "feature_flags.agentic_max_ticks"},
    },
    "summarizer-enabled": {
        "registryId": "chat-history.summarizer-enabled",
        "section": "chat-history",
        "storage": {"store": "config", "path": "summarizer.enabled"},
    },
    "heartbeat-enabled-toggle": {
        "registryId": "loop.heartbeat-enabled",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.enabled"},
    },
    "heartbeat-task-dispatch-toggle": {
        "registryId": "loop.heartbeat-dispatch",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.task_dispatch_enabled"},
    },
    "heartbeat-interval-minutes": {
        "registryId": "loop.heartbeat-interval",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.interval_minutes"},
    },
    "heartbeat-planner-context-mode-light": {
        "registryId": "loop.planner-context-mode",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.planner.context_mode"},
    },
    "heartbeat-planner-context-mode-full": {
        "registryId": "loop.planner-context-mode",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.planner.context_mode"},
    },
    "heartbeat-planner-active-hours-enabled": {
        "registryId": "loop.planner-active-hours",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.planner.active_hours.enabled"},
    },
    "heartbeat-planner-active-hours-start": {
        "registryId": "loop.planner-start",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.planner.active_hours.start_local_time"},
    },
    "heartbeat-planner-active-hours-end": {
        "registryId": "loop.planner-end",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.planner.active_hours.end_local_time"},
    },
    "heartbeat-planner-active-hours-timezone": {
        "registryId": "loop.planner-timezone",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.planner.active_hours.timezone"},
    },
    "heartbeat-planner-model-override-mode": {
        "registryId": "loop.planner-override-mode",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.planner.model_override.mode"},
    },
    "heartbeat-planner-model-override-agent-id": {
        "registryId": "loop.planner-donor",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.planner.model_override.override_agent_id"},
    },
    "heartbeat-planner-proactivity-enabled": {
        "registryId": "loop.planner-proactivity",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.planner.proactivity.enabled"},
    },
    "cust-rules-enabled": {
        "registryId": "behaviour.rules-enabled",
        "section": "behaviour",
        "storage": {"store": "customizations", "path": "rules.enabled"},
    },
    "cust-workflows-enabled": {
        "registryId": "behaviour.workflows-enabled",
        "section": "behaviour",
        "storage": {"store": "customizations", "path": "workflows.enabled"},
    },
    "rag-enabled-toggle": {
        "registryId": "advanced.rag-enabled",
        "section": "advanced",
        "storage": {"store": "rag", "path": "enabled"},
    },
    "rag-api-key-input": {
        "registryId": "advanced.rag-api-key",
        "section": "advanced",
        "storage": {"store": "rag", "path": "openai_api_key"},
    },
    "scan-llm-enabled": {
        "registryId": "behaviour.skill-scan",
        "section": "behaviour",
        "storage": {"store": "config", "path": "security.skill_scanning.stage3_llm_review_enabled"},
    },
    "scan-provider-select": {
        "registryId": "behaviour.skill-scan-provider",
        "section": "behaviour",
        "storage": {"store": "config", "path": "security.skill_scanning.scan_provider_id"},
    },
    "tg-bot-token": {
        "registryId": "advanced.telegram-bot-token",
        "section": "advanced",
        "storage": {"store": "telegram", "path": "bot_token"},
    },
    "tg-enabled": {
        "registryId": "advanced.telegram-enabled",
        "section": "advanced",
        "storage": {"store": "telegram", "path": "enabled"},
    },
    "tg-chunk-interval": {
        "registryId": "advanced.telegram-chunk-interval",
        "section": "advanced",
        "storage": {"store": "telegram", "path": "chunk_interval_ms"},
    },
    "tg-chunk-max": {
        "registryId": "advanced.telegram-chunk-max",
        "section": "advanced",
        "storage": {"store": "telegram", "path": "chunk_max_chars"},
    },
    "tg:show_thoughts": {
        "registryId": "advanced.telegram-show-thoughts",
        "section": "advanced",
        "storage": {"store": "telegram", "path": "show_thoughts"},
    },
    "tg:show_tool_calls": {
        "registryId": "advanced.telegram-show-tool-calls",
        "section": "advanced",
        "storage": {"store": "telegram", "path": "show_tool_calls"},
    },
    "tg:notification_sound": {
        "registryId": "advanced.telegram-notification-sound",
        "section": "advanced",
        "storage": {"store": "telegram", "path": "notification_sound"},
    },
    "tg:auto_approve_in_auto_mode": {
        "registryId": "advanced.telegram-auto-approve",
        "section": "advanced",
        "storage": {"store": "telegram", "path": "auto_approve_in_auto_mode"},
    },
}

for _n in range(1, 8):
    SCALARS["heartbeat-planner-active-hours-weekday-%d" % _n] = {
        "registryId": "loop.planner-weekdays",
        "section": "loop",
        "storage": {"store": "config", "path": "heartbeat.planner.active_hours.allowed_weekdays"},
    }

MODULE_HOME = {
    "js/components/settings-tabs/a3-overseer-settings.js":
        ("behaviour", "behaviour.security"),
    "js/components/settings-tabs/agent-add-flow-local.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/agent-add-flow-pick-lists.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/agent-add-flow-shell.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/agent-add-flow.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/agent-capabilities-ui.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/agent-claude-code.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/agent-crud.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/agent-edit.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/agent-key-sharing.js":
        ("model-providers", "model-providers.api-keys"),
    "js/components/settings-tabs/agent-safety-editor.js":
        ("behaviour", "behaviour.safety"),
    "js/components/settings-tabs/cost-dashboard.js":
        ("advanced", "advanced.cost"),
    "js/components/settings-tabs/customizations-tab.js":
        ("behaviour", "behaviour.rules"),
    "js/components/settings-tabs/customizations/customizations-registry.js":
        ("behaviour", "behaviour.rules"),
    "js/components/settings-tabs/customizations/customizations-shared.js":
        ("behaviour", "behaviour.rules"),
    "js/components/settings-tabs/customizations/customizations-shell.js":
        ("behaviour", "behaviour.rules"),
    "js/components/settings-tabs/customizations/customizations-ui-kit.js":
        ("behaviour", "behaviour.rules"),
    "js/components/settings-tabs/customizations/sections/heartbeat-pins-section.js":
        ("loop", "loop.heartbeat-pins"),
    "js/components/settings-tabs/customizations/sections/heartbeat-pins-store.js":
        ("loop", "loop.heartbeat-pins"),
    "js/components/settings-tabs/customizations/sections/heartbeat-runtime-config.js":
        ("loop", "loop.heartbeat-runtime"),
    "js/components/settings-tabs/customizations/sections/heartbeat-runtime-planner-controls.js":
        ("loop", "loop.heartbeat-runtime"),
    "js/components/settings-tabs/customizations/sections/heartbeat-runtime-section.js":
        ("loop", "loop.heartbeat-runtime"),
    "js/components/settings-tabs/customizations/sections/identity-dreams-section.js":
        ("advanced", "advanced.dreams"),
    "js/components/settings-tabs/customizations/sections/identity-profiles-dom.js":
        ("advanced", "advanced.profile-library"),
    "js/components/settings-tabs/customizations/sections/identity-profiles-section.js":
        ("advanced", "advanced.profile-library"),
    "js/components/settings-tabs/customizations/sections/identity-profiles-store.js":
        ("advanced", "advanced.profile-library"),
    "js/components/settings-tabs/customizations/sections/identity-project-section.js":
        ("advanced", "advanced.project-identity"),
    "js/components/settings-tabs/customizations/sections/instructions-section.js":
        ("behaviour", "behaviour.rules"),
    "js/components/settings-tabs/customizations/sections/knowledge-section.js":
        ("advanced", "advanced.rag"),
    "js/components/settings-tabs/customizations/sections/safety-runtime-section.js":
        ("behaviour", "behaviour.safety"),
    "js/components/settings-tabs/dreams-editor.js":
        ("advanced", "advanced.dreams"),
    "js/components/settings-tabs/identity-profile-selector.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/memories-learning-editor.js":
        ("chat-history", "chat-history.memories"),
    "js/components/settings-tabs/presets-tab.js":
        ("advanced", "advanced.preset-pinpals"),
    "js/components/settings-tabs/roles-editor.js":
        ("behaviour", "behaviour.roles"),
    "js/components/settings-tabs/security-alert.js":
        ("behaviour", "behaviour.security"),
    "js/components/settings-tabs/security-tab.js":
        ("behaviour", "behaviour.security"),
    "js/components/settings-tabs/security-warning-modal.js":
        ("behaviour", "behaviour.security"),
    "js/components/settings-tabs/settings-ui.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/skills-crud.js":
        ("advanced", "advanced.skills"),
    "js/components/settings-tabs/skills-editor.js":
        ("advanced", "advanced.skills"),
    "js/components/settings-tabs/skills-quarantine.js":
        ("advanced", "advanced.skills"),
    "js/components/settings-tabs/skills-store.js":
        ("advanced", "advanced.skills"),
    "js/components/settings-tabs/soul-editor.js":
        ("advanced", "advanced.soul"),
    "js/components/settings-tabs/summarizer-editor.js":
        ("chat-history", "chat-history.summarizer"),
    "js/components/settings-tabs/telegram-bridge-sync.js":
        ("advanced", "advanced.telegram"),
    "js/components/settings-tabs/telegram-settings-manager.js":
        ("advanced", "advanced.telegram"),
    "js/components/settings-tabs/temperature-control.js":
        ("model-providers", "model-providers.roster"),
    "js/components/settings-tabs/tool-timeout-settings.js":
        ("advanced", "advanced.timeouts"),
    "js/components/settings-tabs/web-search-delegate-settings.js":
        ("model-providers", "model-providers.roster"),
}

CONTROL_PANEL_HOME = {
    "btn-exec-cleanup": ("chat-history", "chat-history.storage-cleanup"),
    "btn-exec-sidecar-cleanup": ("chat-history", "chat-history.storage-cleanup"),
    "preset-select": ("advanced", "advanced.preset-pinpals"),
    "cust-rules-text": ("behaviour", "behaviour.rules"),
    "cust-skills-enabled": ("advanced", "advanced.skills"),
}


def git_show(rev: str, path: str) -> str:
    result = subprocess.run(
        ["git", "show", "%s:%s" % (rev, path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError("git show %s:%s failed: %s" % (rev, path, result.stderr))
    return result.stdout


def git_ls(rev: str, prefix: str) -> list[str]:
    result = subprocess.run(
        ["git", "ls-tree", "-r", "--name-only", rev, "--", prefix],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def git_rev_parse(rev: str) -> str:
    result = subprocess.run(
        ["git", "rev-parse", rev],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return result.stdout.strip()


def extract_ids(text: str, path: str) -> set[str]:
    found = set()
    found.update(ID_ATTR.findall(text))
    found.update(GET_BY_ID.findall(text))
    found.update(QUERY_ID.findall(text))
    found.update(CREATE_ID.findall(text))
    if path.endswith("telegram-settings-manager.js"):
        for key in DATA_KEY.findall(text):
            if key in (
                "show_thoughts", "show_tool_calls",
                "notification_sound", "auto_approve_in_auto_mode",
                "chunk_interval_ms", "chunk_max_chars",
            ):
                found.add("tg:" + key)
    if "cust-${sectionId}-enabled" in text or "cust-' + sectionId + '-enabled" in text:
        found.add("cust-workflows-enabled")
    return found


def classify_control(control_id: str, source: str) -> dict:
    if control_id in SCALARS:
        spec = SCALARS[control_id]
        return {
            "id": control_id,
            "kind": "scalar",
            "source": source,
            "section": spec["section"],
            "registryId": spec["registryId"],
            "storage": spec["storage"],
        }
    if control_id in CONTROL_PANEL_HOME:
        section, mounts_as = CONTROL_PANEL_HOME[control_id]
        return {
            "id": control_id,
            "kind": "panel",
            "source": source,
            "section": section,
            "mountsAs": mounts_as,
        }
    section, mounts_as = MODULE_HOME.get(source, ("advanced", "advanced.cost"))
    return {
        "id": control_id,
        "kind": "panel",
        "source": source,
        "section": section,
        "mountsAs": mounts_as,
    }


def main() -> int:
    oracle = git_rev_parse(ORACLE_REV)
    paths = [
        p for p in git_ls(ORACLE_REV, "js/components/settings-tabs")
        if p.endswith(".js")
    ]
    rows = []
    seen_controls = set()
    for path in paths:
        text = git_show(ORACLE_REV, path)
        section, mounts_as = MODULE_HOME.get(path, ("advanced", "advanced.cost"))
        rows.append({
            "id": "module:" + path,
            "kind": "panel",
            "source": path,
            "section": section,
            "mountsAs": mounts_as,
        })
        for control_id in sorted(extract_ids(text, path)):
            if control_id in SKIP_CONTROL_IDS:
                continue
            key = control_id + "@" + path
            if key in seen_controls:
                continue
            seen_controls.add(key)
            rows.append(classify_control(control_id, path))

    # Concatenated / template ids the regex cannot freeze from source text.
    extras = [
        ("cust-workflows-enabled",
         "js/components/settings-tabs/customizations/sections/instructions-section.js"),
        ("tg:show_thoughts",
         "js/components/settings-tabs/telegram-settings-manager.js"),
        ("tg:show_tool_calls",
         "js/components/settings-tabs/telegram-settings-manager.js"),
        ("tg:notification_sound",
         "js/components/settings-tabs/telegram-settings-manager.js"),
        ("tg:auto_approve_in_auto_mode",
         "js/components/settings-tabs/telegram-settings-manager.js"),
    ]
    for n in range(1, 8):
        extras.append((
            "heartbeat-planner-active-hours-weekday-%d" % n,
            "js/components/settings-tabs/customizations/sections/heartbeat-runtime-planner-controls.js",
        ))
    for extra_id, extra_source in extras:
        if not any(r["id"] == extra_id for r in rows):
            rows.append(classify_control(extra_id, extra_source))

    payload = {
        "oracleRev": ORACLE_REV,
        "oracleCommit": oracle,
        "note": (
            "Frozen original settings surface. Generated once from "
            + ORACLE_REV
            + ". Do not regenerate from the redesigned shell."
        ),
        "rows": rows,
    }
    OUT_PATH.write_text(json.dumps(payload, indent=2) + "\n", encoding="ascii")
    scalars = [r for r in rows if r["kind"] == "scalar"]
    panels = [r for r in rows if r["kind"] == "panel"]
    retired = [r for r in rows if r["kind"] == "retired"]
    print("wrote %s" % OUT_PATH)
    print("commit %s" % oracle)
    print("modules %d" % len(paths))
    print("rows %d (scalar %d, panel %d, retired %d)" % (
        len(rows), len(scalars), len(panels), len(retired)))
    if retired:
        print("ERROR: generator must not mark retired rows", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
