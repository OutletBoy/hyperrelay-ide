from __future__ import annotations

from pathlib import Path
from typing import Dict, Iterable, Optional, Tuple

from .compiler import compile_identity_documents
from .documents import read_identity_documents
from .models import CompiledIdentityBlock
from .paths import build_identity_file_refs, resolve_user_home
from .registry import load_profile_registry

_CacheKey = Tuple[str, str, str, Tuple[str, ...]]


class IdentityCompilationCache:
    def __init__(self) -> None:
        self._entries: Dict[_CacheKey, CompiledIdentityBlock] = {}
        self._hits = 0
        self._misses = 0

    def _make_key(
        self,
        project_root: str,
        profile_id: str,
        user_home: Optional[str] = None,
        excluded_categories: Optional[Iterable[str]] = None,
    ) -> _CacheKey:
        excluded = tuple(sorted(str(category) for category in (excluded_categories or ())))
        return (
            str(Path(project_root).resolve()),
            str(profile_id),
            str(resolve_user_home(user_home)),
            excluded,
        )

    def clear(self) -> None:
        self._entries.clear()
        self._hits = 0
        self._misses = 0

    def stats(self) -> Dict[str, int]:
        return {
            "hits": self._hits,
            "misses": self._misses,
            "entries": len(self._entries),
        }

    def get_or_compile(
        self,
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
        current_hashes = {
            document.ref.absolute_path: document.source_hash
            for document in documents
        }
        key = self._make_key(project_root, profile_id, user_home, excluded_categories)
        cached = self._entries.get(key)
        if cached is not None and cached.source_hashes == current_hashes:
            self._hits += 1
            return cached

        compiled = compile_identity_documents(documents)
        self._entries[key] = compiled
        self._misses += 1
        return compiled
