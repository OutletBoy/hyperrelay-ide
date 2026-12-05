from __future__ import annotations

from typing import Iterable, Optional, Tuple

from server.engine.token_counter import estimate_tokens

from .documents import read_identity_documents
from .models import CompiledIdentityBlock, IdentityDocument
from .paths import build_identity_file_refs
from .registry import load_profile_registry

_SECTION_TITLES = {
    "rules": "RULES",
    "user": "USER",
    "project": "PROJECT",
    "soul": "SOUL",
    "identity": "IDENTITY",
    "memory": "MEMORY",
    "dreams": "DREAMS",
}


def render_identity_documents(documents: Iterable[IdentityDocument]) -> str:
    sections = []
    for document in documents:
        title = _SECTION_TITLES.get(document.ref.category, document.ref.category.upper())
        body = document.body_text.strip()
        sections.append(f"## {title}\n{body}" if body else f"## {title}")
    return "\n\n".join(sections).strip()


def compile_identity_documents(documents: Iterable[IdentityDocument]) -> CompiledIdentityBlock:
    document_tuple: Tuple[IdentityDocument, ...] = tuple(documents)
    rendered_text = render_identity_documents(document_tuple)
    source_hashes = {
        document.ref.absolute_path: document.source_hash
        for document in document_tuple
    }
    return CompiledIdentityBlock(
        rendered_text=rendered_text,
        token_estimate=estimate_tokens(rendered_text),
        source_hashes=source_hashes,
        included_files=tuple(document.ref for document in document_tuple),
    )


def compile_identity_payload(
    project_root: str,
    profile_id: str,
    user_home: Optional[str] = None,
    excluded_categories: Optional[Iterable[str]] = None,
) -> CompiledIdentityBlock:
    registry = load_profile_registry(user_home=user_home)
    refs = build_identity_file_refs(
        project_root=project_root,
        profile_id=profile_id,
        user_home=user_home,
        registry=registry,
        excluded_categories=excluded_categories,
    )
    documents = read_identity_documents(refs)
    return compile_identity_documents(documents)
