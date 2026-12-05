from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Iterable, Tuple

from .frontmatter import build_identity_header, split_frontmatter
from .models import IdentityDocument, IdentityFileRef


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_identity_document(ref: IdentityFileRef) -> IdentityDocument:
    path = Path(ref.absolute_path).resolve()
    raw_text = path.read_text(encoding="utf-8")
    frontmatter, body_text = split_frontmatter(raw_text)
    header = build_identity_header(frontmatter)
    return IdentityDocument(
        ref=ref,
        header=header,
        body_text=body_text,
        raw_text=raw_text,
        source_hash=sha256_text(raw_text),
    )


def read_identity_documents(refs: Iterable[IdentityFileRef]) -> Tuple[IdentityDocument, ...]:
    return tuple(read_identity_document(ref) for ref in refs)
