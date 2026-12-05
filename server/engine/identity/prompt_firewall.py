from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Tuple

from server.engine.security import (
    PROMPT_INJECTION_POLICY_VERSION,
    PromptFragment,
    PromptFragmentSourceKind,
    PromptFragmentTrustLevel,
    PromptInjectionFirewall,
)
from server.engine.security.prompt_sanitizer import build_fail_soft_fragment
from server.engine.security.runtime_flags import load_security_runtime_flags

from .compiler import render_identity_documents
from .documents import read_identity_document
from .dreams_runtime import (
    DreamsRuntimeState,
    SharedDreamsRequestMode,
    build_v2_dreams_prompt_block,
)
from .frontmatter import split_frontmatter
from .models import IdentityFileRef
from .prompt_runtime import (
    IdentityPromptBlockResult,
    build_runtime_identity_block,
    merge_v2_identity_block,
)
from .registry import load_profile_registry


@dataclass(frozen=True)
class ProtectedIdentityAssemblyResult:
    identity_block: str
    identity_runtime: IdentityPromptBlockResult
    dreams_report: Dict[str, Any]
    prompt_firewall_report: Dict[str, Any]


def assemble_v2_identity_block(
    *,
    base_identity_block: str,
    project_root: str,
    relay_dir: str,
    agent_config: Mapping[str, Any],
    dreams_state: DreamsRuntimeState,
    user_home: Optional[str] = None,
    dreams_request_mode: str = SharedDreamsRequestMode.IDENTITY_BLOCK.value,
) -> ProtectedIdentityAssemblyResult:
    identity_runtime = build_runtime_identity_block(
        project_root=project_root,
        relay_dir=relay_dir,
        agent_config=agent_config,
        user_home=user_home,
        excluded_categories=("dreams",),
    )
    identity_block = base_identity_block
    prompt_firewall_report: Dict[str, Any] = {
        "enabled": load_security_runtime_flags(relay_dir).prompt_firewall_enabled,
        "policy_version": PROMPT_INJECTION_POLICY_VERSION,
        "identity": {},
        "dreams": {},
    }

    if identity_runtime.mode == "compiled":
        protected_identity_block, identity_report = _protect_identity_sections(
            identity_runtime,
            relay_dir=relay_dir,
            user_home=user_home,
        )
        identity_block = merge_v2_identity_block(identity_block, protected_identity_block)
        prompt_firewall_report["identity"] = identity_report
    else:
        prompt_firewall_report["identity"] = {
            "enabled": prompt_firewall_report["enabled"],
            "fragment_count": 0,
            "protected_fragment_count": 0,
            "fragments": [],
            "applied": False,
            "reason": "compiled_identity_unavailable",
        }

    dreams_prompt_block, dreams_report = build_v2_dreams_prompt_block(
        dreams_state,
        request_mode=dreams_request_mode,
    )
    if dreams_prompt_block:
        if identity_runtime.mode != "compiled":
            raise RuntimeError(
                "Shared Dreams cannot use the legacy identity path. "
                "Disable Dreams or restore the compiled V2 identity path."
            )
        protected_dreams_block, dreams_firewall_report = _protect_dreams_block(
            dreams_prompt_block,
            dreams_state=dreams_state,
            relay_dir=relay_dir,
        )
        identity_block = merge_v2_identity_block(identity_block, protected_dreams_block)
        dreams_report = dict(dreams_report)
        dreams_report["prompt_firewall"] = dreams_firewall_report
        prompt_firewall_report["dreams"] = dreams_firewall_report
    else:
        prompt_firewall_report["dreams"] = {
            "enabled": prompt_firewall_report["enabled"],
            "requested": False,
            "protected": False,
            "verdict": "allow",
        }

    return ProtectedIdentityAssemblyResult(
        identity_block=identity_block,
        identity_runtime=identity_runtime,
        dreams_report=dreams_report,
        prompt_firewall_report=prompt_firewall_report,
    )


def _protect_identity_sections(
    identity_runtime: IdentityPromptBlockResult,
    *,
    relay_dir: str,
    user_home: Optional[str] = None,
) -> Tuple[str, Dict[str, Any]]:
    included_files = tuple(identity_runtime.included_files or ())
    if not included_files:
        return identity_runtime.prompt_block, {
            "enabled": load_security_runtime_flags(relay_dir).prompt_firewall_enabled,
            "fragment_count": 0,
            "protected_fragment_count": 0,
            "fragments": [],
            "applied": False,
            "reason": "compiled_identity_missing_file_list",
        }

    registry = load_profile_registry(user_home=user_home)
    profile = registry.get_profile(identity_runtime.profile_id)
    profile_source = str(getattr(profile, "source", "native") or "native")
    flags = load_security_runtime_flags(relay_dir)
    firewall = PromptInjectionFirewall()
    fragments = []
    rendered_sections = []
    for path_text in included_files:
        path = Path(path_text).resolve()
        ref = IdentityFileRef(
            tier="runtime",
            category=path.stem.lower(),
            profile_id=identity_runtime.profile_id or None,
            absolute_path=str(path),
        )
        document = read_identity_document(ref)
        section_text = render_identity_documents((document,))
        default_source = profile_source if ref.category in {"soul", "identity", "memory"} else "native"
        trust_level, provenance = _resolve_prompt_trust(
            default_source=default_source,
            metadata=document.header.metadata,
        )
        rendered_text, fragment_report = _protect_fragment_if_needed(
            source_kind=PromptFragmentSourceKind.IDENTITY_CONTENT,
            content=section_text,
            trust_level=trust_level,
            origin_path=str(path),
            origin_id=f"identity:{identity_runtime.profile_id}:{ref.category}",
            relay_dir=relay_dir,
            firewall=firewall,
            metadata={
                "profile_id": identity_runtime.profile_id,
                "profile_source": profile_source,
                "document_category": ref.category,
                "document_source": provenance["source"],
                "reviewed": provenance["reviewed"],
            },
        )
        fragments.append(fragment_report)
        rendered_sections.append(rendered_text)
    protected_identity_block = "<PROJECT_IDENTITY>\n" + "\n\n".join(section for section in rendered_sections if section.strip()) + "\n</PROJECT_IDENTITY>\n"
    return protected_identity_block, {
        "enabled": flags.prompt_firewall_enabled,
        "fragment_count": len(fragments),
        "protected_fragment_count": sum(1 for item in fragments if item.get("protected")),
        "fragments": fragments,
        "applied": bool(fragments),
    }


def _protect_dreams_block(
    dreams_prompt_block: str,
    *,
    dreams_state: DreamsRuntimeState,
    relay_dir: str,
) -> Tuple[str, Dict[str, Any]]:
    document = dreams_state.document
    flags = load_security_runtime_flags(relay_dir)
    if document is None:
        return dreams_prompt_block, {
            "enabled": flags.prompt_firewall_enabled,
            "requested": False,
            "protected": False,
            "verdict": "allow",
        }

    frontmatter, _ = split_frontmatter(document.markdown_text)
    trust_level, provenance = _resolve_prompt_trust(
        default_source=str(frontmatter.get("source") or "native"),
        metadata=frontmatter,
    )
    if trust_level == PromptFragmentTrustLevel.TRUSTED:
        return dreams_prompt_block, {
            "enabled": flags.prompt_firewall_enabled,
            "requested": True,
            "protected": False,
            "trust_level": trust_level.value,
            "verdict": "allow",
            "source": provenance["source"],
            "reviewed": provenance["reviewed"],
        }

    firewall = PromptInjectionFirewall()
    rendered_text, fragment_report = _protect_fragment_if_needed(
        source_kind=PromptFragmentSourceKind.IDENTITY_CONTENT,
        content=document.compiled.rendered_text,
        trust_level=trust_level,
        origin_path=document.storage_path,
        origin_id="dreams:shared",
        relay_dir=relay_dir,
        firewall=firewall,
        metadata={
            "source": provenance["source"],
            "reviewed": provenance["reviewed"],
            "source_hash": document.content_hash,
        },
    )
    protected_block = f"<SHARED_DREAMS>\n{rendered_text}\n</SHARED_DREAMS>\n"
    fragment_report["requested"] = True
    return protected_block, fragment_report


def _protect_fragment_if_needed(
    *,
    source_kind: PromptFragmentSourceKind,
    content: str,
    trust_level: PromptFragmentTrustLevel,
    origin_path: str,
    origin_id: str,
    relay_dir: str,
    firewall: PromptInjectionFirewall,
    metadata: Mapping[str, Any],
) -> Tuple[str, Dict[str, Any]]:
    flags = load_security_runtime_flags(relay_dir)
    if trust_level == PromptFragmentTrustLevel.TRUSTED:
        return content, {
            "enabled": flags.prompt_firewall_enabled,
            "protected": False,
            "trust_level": trust_level.value,
            "verdict": "allow",
            "blocked": False,
            "downgraded": False,
            "origin_path": origin_path,
            "origin_id": origin_id,
            "source": str(metadata.get("source") or metadata.get("profile_source") or "native"),
            "reviewed": metadata.get("reviewed"),
            "findings": [],
        }

    fragment = PromptFragment(
        source_kind=source_kind,
        content=content,
        trust_level=trust_level,
        origin_path=origin_path,
        origin_id=origin_id,
        metadata=dict(metadata or {}),
    )
    if flags.prompt_firewall_enabled:
        sanitized = firewall.evaluate_fragment(fragment)
        fail_closed = False
    else:
        sanitized = build_fail_soft_fragment(
            fragment,
            RuntimeError("Prompt firewall is disabled for imported or unreviewed prompt-bearing content."),
        )
        fail_closed = True
    return sanitized.sanitized_content, {
        "enabled": flags.prompt_firewall_enabled,
        "protected": True,
        "trust_level": str(getattr(sanitized.trust_level, "value", sanitized.trust_level)),
        "verdict": str(getattr(sanitized.verdict, "value", sanitized.verdict)),
        "blocked": sanitized.blocked,
        "downgraded": sanitized.downgraded,
        "fail_closed": fail_closed,
        "origin_path": origin_path,
        "origin_id": origin_id,
        "source": str(metadata.get("source") or metadata.get("profile_source") or "native"),
        "reviewed": metadata.get("reviewed"),
        "annotations": list(sanitized.annotations or []),
        "findings": [item.to_dict() for item in sanitized.findings],
    }


def _resolve_prompt_trust(
    *,
    default_source: str,
    metadata: Mapping[str, Any],
) -> Tuple[PromptFragmentTrustLevel, Dict[str, Any]]:
    source = str(metadata.get("source") or metadata.get("provenance") or default_source or "native").strip().lower() or "native"
    imported = _coerce_optional_bool(metadata.get("imported"))
    reviewed = _coerce_optional_bool(metadata.get("reviewed"))
    imported_like = imported is True or source in {"imported", "downloaded", "remote", "external", "unreviewed"}
    if reviewed is False:
        return PromptFragmentTrustLevel.UNTRUSTED, {"source": source, "reviewed": reviewed}
    if imported_like and reviewed is True:
        return PromptFragmentTrustLevel.SEMI_TRUSTED, {"source": source, "reviewed": reviewed}
    if imported_like:
        return PromptFragmentTrustLevel.UNTRUSTED, {"source": source, "reviewed": reviewed}
    return PromptFragmentTrustLevel.TRUSTED, {"source": source, "reviewed": reviewed}


def _coerce_optional_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    text = str(value).strip().lower()
    if text in {"true", "1", "yes", "on"}:
        return True
    if text in {"false", "0", "no", "off"}:
        return False
    return None
