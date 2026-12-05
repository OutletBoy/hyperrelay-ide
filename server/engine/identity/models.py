from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Optional, Tuple


@dataclass(frozen=True)
class IdentityFileRef:
    tier: str
    category: str
    profile_id: Optional[str]
    absolute_path: str
    always_inject: bool = True


@dataclass(frozen=True)
class IdentityDocumentHeader:
    version: int
    last_updated: str
    schema: str
    profile_id: Optional[str] = None
    model: Optional[str] = None
    contributors: Tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class IdentityDocument:
    ref: IdentityFileRef
    header: IdentityDocumentHeader
    body_text: str
    raw_text: str
    source_hash: str


@dataclass(frozen=True)
class CompiledIdentityBlock:
    rendered_text: str
    token_estimate: int
    source_hashes: Mapping[str, str]
    included_files: Tuple[IdentityFileRef, ...]


@dataclass(frozen=True)
class ProfileRegistryEntry:
    id: str
    name: str
    description: str = ""
    scope: str = "global"
    source: str = "native"
    paths: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ProfileRegistry:
    version: int
    profiles: Tuple[ProfileRegistryEntry, ...]

    def get_profile(self, profile_id: str) -> Optional[ProfileRegistryEntry]:
        for profile in self.profiles:
            if profile.id == profile_id:
                return profile
        return None
