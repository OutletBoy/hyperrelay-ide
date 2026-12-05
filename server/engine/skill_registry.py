"""
Phase 45 M12: Skill Registry Integration (ClawHub)

Provides:
- ClawHub HTTP adapter: browse, search, preview, download skills from registry
- Quarantine manager: downloaded skills go to .quarantine/ until scanned + promoted
- Origin tracking: SHA-256 hash, source URL, author, download date

All functions are pure — no class state, no singletons.
"""

import hashlib
import json
import os
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from server.engine.storage_paths import pinpals_dir


# ════════════════════════════════════════════════════════════════
# CONSTANTS
# ════════════════════════════════════════════════════════════════

SKILLS_DIR = "skills"
QUARANTINE_DIR = ".quarantine"
ORIGIN_FILENAME = ".origin.json"
# GitHub-backed community skill registry
GITHUB_API_BASE = "https://api.github.com"
GITHUB_RAW_BASE = "https://raw.githubusercontent.com"
SKILLS_REPO_OWNER = "openclaw"
SKILLS_REPO_NAME = "skills"
SKILLS_REPO_BRANCH = "main"
SKILLS_REPO_PREFIX = "skills"  # subdirectory inside the repo
MAX_QUARANTINE_ITEMS = 50
DEFAULT_PAGE_SIZE = 20
DIR_CACHE_TTL_SECONDS = 300  # 5 min cache for directory listing
METADATA_CACHE_TTL_SECONDS = 600  # 10 min cache for individual skill metadata


# ════════════════════════════════════════════════════════════════
# DATA CLASSES
# ════════════════════════════════════════════════════════════════

@dataclass
class RegistrySkillSummary:
    """Summary of a skill from the registry listing."""
    id: str
    name: str
    description: str = ""
    author: str = ""
    version: str = "1.0"
    stars: int = 0
    downloads: int = 0
    tags: List[str] = field(default_factory=list)
    category: str = "general"
    created_at: str = ""
    updated_at: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "author": self.author,
            "version": self.version,
            "stars": self.stars,
            "downloads": self.downloads,
            "tags": self.tags,
            "category": self.category,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "RegistrySkillSummary":
        return cls(
            id=d.get("id", ""),
            name=d.get("name", ""),
            description=d.get("description", ""),
            author=d.get("author", ""),
            version=d.get("version", "1.0"),
            stars=d.get("stars", 0),
            downloads=d.get("downloads", 0),
            tags=d.get("tags", []),
            category=d.get("category", "general"),
            created_at=d.get("created_at", ""),
            updated_at=d.get("updated_at", ""),
        )


@dataclass
class RegistrySkillPreview:
    """Full preview of a skill from the registry (before download)."""
    id: str
    name: str
    description: str = ""
    author: str = ""
    version: str = "1.0"
    skill_md_content: str = ""
    file_manifest: List[str] = field(default_factory=list)
    required_tools: List[str] = field(default_factory=list)
    permissions: Dict[str, str] = field(default_factory=dict)
    tags: List[str] = field(default_factory=list)
    stars: int = 0
    downloads: int = 0
    risk_level: str = "unknown"  # low | medium | high | critical | unknown

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "author": self.author,
            "version": self.version,
            "skill_md_content": self.skill_md_content,
            "file_manifest": self.file_manifest,
            "required_tools": self.required_tools,
            "permissions": self.permissions,
            "tags": self.tags,
            "stars": self.stars,
            "downloads": self.downloads,
            "risk_level": self.risk_level,
        }


@dataclass
class OriginInfo:
    """Tracks the origin of a downloaded skill for security audit."""
    source_url: str
    registry: str = "clawhub"
    download_date: str = ""
    sha256_hash: str = ""
    skill_id: str = ""
    author: str = ""
    version: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_url": self.source_url,
            "registry": self.registry,
            "download_date": self.download_date,
            "sha256_hash": self.sha256_hash,
            "skill_id": self.skill_id,
            "author": self.author,
            "version": self.version,
        }

    @classmethod
    def from_dict(cls, d: Dict[str, Any]) -> "OriginInfo":
        return cls(
            source_url=d.get("source_url", ""),
            registry=d.get("registry", "clawhub"),
            download_date=d.get("download_date", ""),
            sha256_hash=d.get("sha256_hash", ""),
            skill_id=d.get("skill_id", ""),
            author=d.get("author", ""),
            version=d.get("version", ""),
        )


@dataclass
class QuarantineEntry:
    """A skill in quarantine awaiting scan + promotion."""
    skill_id: str
    name: str
    description: str = ""
    author: str = ""
    version: str = ""
    origin: Optional[OriginInfo] = None
    skill_dir: str = ""
    download_date: str = ""
    scan_verdict: Optional[str] = None  # None = not scanned, clean/warnings/blocked
    llm_review: Optional[Dict[str, Any]] = None  # {verdict, reason, summary} from LLM Stage 3

    def to_dict(self) -> Dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "name": self.name,
            "description": self.description,
            "author": self.author,
            "version": self.version,
            "origin": self.origin.to_dict() if self.origin else None,
            "skill_dir": self.skill_dir,
            "download_date": self.download_date,
            "scan_verdict": self.scan_verdict,
            "llm_review": self.llm_review,
        }


# ════════════════════════════════════════════════════════════════
# PATH HELPERS
# ════════════════════════════════════════════════════════════════

def _skills_dir(project_root: str) -> Path:
    return pinpals_dir(project_root) / SKILLS_DIR


def _quarantine_dir(project_root: str) -> Path:
    return _skills_dir(project_root) / QUARANTINE_DIR


def _fs_safe_id(skill_id: str) -> str:
    """Convert a skill slug to a filesystem-safe directory name.

    e.g. "0x7466/bw-cli" → "0x7466--bw-cli"
    IDs without '/' are returned unchanged.
    """
    return skill_id.strip().replace("/", "--")


# ════════════════════════════════════════════════════════════════
# GITHUB-BACKED COMMUNITY SKILL REGISTRY ADAPTER
# ════════════════════════════════════════════════════════════════

# Module-level cache for the skills directory listing
_dir_cache: Optional[List[Dict[str, Any]]] = None
_dir_cache_ts: float = 0.0

# Module-level cache for individual skill metadata (frontmatter)
# Maps slug -> {"name": ..., "description": ..., "author": ..., "tags": [...], "version": ..., "fetched_at": float}
_metadata_cache: Dict[str, Dict[str, Any]] = {}


def _github_api_request(endpoint: str, params: Optional[Dict[str, str]] = None) -> Any:
    """
    Make an HTTP GET request to the GitHub API.

    Uses urllib to avoid adding external dependencies.
    Returns parsed JSON response or raises RegistryError.
    """
    import urllib.request
    import urllib.parse
    import urllib.error

    url = f"{GITHUB_API_BASE}/{endpoint.lstrip('/')}"
    if params:
        url += "?" + urllib.parse.urlencode(params)

    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "HyperRelay/1.0 (Skill Registry Client)",
            "Accept": "application/vnd.github.v3+json",
        })
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 403:
            raise RegistryError("GitHub API rate limit reached. Try again later or add a GitHub token.") from e
        if e.code == 404:
            raise RegistryError(f"Not found on GitHub: {endpoint}") from e
        raise RegistryError(f"GitHub API HTTP error: {e.code} {e.reason}") from e
    except urllib.error.URLError as e:
        raise RegistryError(f"GitHub connection error: {e.reason}") from e
    except json.JSONDecodeError as e:
        raise RegistryError(f"GitHub API returned invalid JSON: {e}") from e
    except Exception as e:
        raise RegistryError(f"GitHub API request failed: {e}") from e


def _github_raw_content(path: str) -> str:
    """
    Fetch raw file content from GitHub (raw.githubusercontent.com).

    Returns the file content as a string.
    """
    import urllib.request
    import urllib.error

    url = f"{GITHUB_RAW_BASE}/{SKILLS_REPO_OWNER}/{SKILLS_REPO_NAME}/{SKILLS_REPO_BRANCH}/{path}"

    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "HyperRelay/1.0 (Skill Registry Client)",
        })
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise RegistryError(f"File not found: {path}") from e
        raise RegistryError(f"GitHub raw fetch HTTP error: {e.code}") from e
    except urllib.error.URLError as e:
        raise RegistryError(f"GitHub connection error: {e.reason}") from e
    except Exception as e:
        raise RegistryError(f"GitHub raw fetch failed: {e}") from e


def _get_skills_directory_listing(force_refresh: bool = False) -> List[Dict[str, Any]]:
    """
    Get the cached listing of ALL skill directories from the community skills repo.

    Uses the GitHub Git Trees API (recursive) which has NO item-count limit,
    unlike the Contents API which caps at 1000 entries.

    Endpoint: GET /repos/{owner}/{repo}/git/trees/{branch}?recursive=1
    Filters the tree for direct child directories under the skills/ prefix.
    Results are cached for DIR_CACHE_TTL_SECONDS.
    """
    global _dir_cache, _dir_cache_ts

    now = time.time()
    if not force_refresh and _dir_cache is not None and (now - _dir_cache_ts) < DIR_CACHE_TTL_SECONDS:
        return _dir_cache

    endpoint = f"repos/{SKILLS_REPO_OWNER}/{SKILLS_REPO_NAME}/git/trees/{SKILLS_REPO_BRANCH}"
    data = _github_api_request(endpoint, params={"recursive": "1"})

    if not isinstance(data, dict) or "tree" not in data:
        raise RegistryError("Unexpected GitHub Trees API response (expected object with 'tree' array)")

    tree = data["tree"]
    prefix = f"{SKILLS_REPO_PREFIX}/"

    # Extract depth-2 skill directories under the skills/ prefix.
    # Repo structure: skills/{username}/{skill-name}/SKILL.md
    # We want entries with exactly TWO path segments after the prefix,
    # e.g. "skills/0x7466/bw-cli" → slug "0x7466/bw-cli", author "0x7466"
    dirs: List[Dict[str, Any]] = []
    seen_names: set = set()
    for item in tree:
        item_path = item.get("path", "")
        item_type = item.get("type", "")

        if item_type != "tree" or not item_path.startswith(prefix):
            continue

        relative = item_path[len(prefix):]
        if not relative:
            continue
        # Skip hidden directories (e.g. .github)
        if relative.startswith("."):
            continue

        parts = relative.split("/")
        # We want exactly 2 segments: {username}/{skill-name}
        if len(parts) != 2:
            continue
        username, skill_name = parts
        # Skip hidden sub-items
        if username.startswith(".") or skill_name.startswith("."):
            continue
        # Deduplicate (defensive)
        slug = f"{username}/{skill_name}"
        if slug in seen_names:
            continue
        seen_names.add(slug)

        dirs.append({
            "name": slug,
            "type": "dir",
            "path": item_path,
            "author": username,
            "skill_name": skill_name,
        })

    dirs.sort(key=lambda d: d.get("name", "").lower())

    _dir_cache = dirs
    _dir_cache_ts = now
    print(f"\U0001f4e6 [Skill Registry] Loaded {len(dirs)} skills from community skills archive (Trees API)")
    return dirs


class RegistryError(Exception):
    """Raised when a registry operation fails."""
    pass


def _fetch_skill_frontmatter(slug: str) -> Dict[str, Any]:
    """
    Fetch and parse the YAML frontmatter from a skill's SKILL.md.

    Returns a dict with keys: name, description, author, version, tags.
    Uses the metadata cache (METADATA_CACHE_TTL_SECONDS).
    Falls back to slug-derived defaults on any error.
    """
    global _metadata_cache

    now = time.time()
    cached = _metadata_cache.get(slug)
    if cached and (now - cached.get("fetched_at", 0)) < METADATA_CACHE_TTL_SECONDS:
        return cached

    # Derive sensible defaults from the slug (e.g. "0x7466/bw-cli")
    slug_parts = slug.split("/", 1)
    default_author = slug_parts[0] if len(slug_parts) > 1 else ""
    default_name = slug_parts[1] if len(slug_parts) > 1 else slug

    defaults: Dict[str, Any] = {
        "name": default_name,
        "description": "",
        "author": default_author,
        "version": "latest",
        "tags": ["community", "openclaw"],
        "fetched_at": now,
    }

    try:
        raw_path = f"{SKILLS_REPO_PREFIX}/{slug}/SKILL.md"
        content = _github_raw_content(raw_path)

        from server.engine.skill_loader import parse_skill_md
        meta, body = parse_skill_md(content)

        result: Dict[str, Any] = {
            "name": str(meta.get("name", default_name)) or default_name,
            "description": str(meta.get("description", "")) or "",
            "author": str(meta.get("author", default_author)) or default_author,
            "version": str(meta.get("version", "latest")) or "latest",
            "tags": meta.get("tags", ["community", "openclaw"]),
            "fetched_at": now,
        }
        # Ensure tags is a list
        if not isinstance(result["tags"], list):
            result["tags"] = [str(result["tags"])]

        # If no description from frontmatter, extract first non-empty line from body
        if not result["description"] and body:
            for line in body.strip().splitlines():
                stripped = line.strip()
                # Skip headings, empty lines, and markdown artifacts
                if stripped and not stripped.startswith("#") and not stripped.startswith("---"):
                    result["description"] = stripped[:200]
                    break

        _metadata_cache[slug] = result
        return result

    except Exception:
        # Cache the defaults too so we don't retry failed fetches immediately
        _metadata_cache[slug] = defaults
        return defaults


def _enrich_summaries(summaries: List["RegistrySkillSummary"]) -> None:
    """
    Enrich a list of RegistrySkillSummary objects with real metadata
    fetched from each skill's SKILL.md frontmatter.

    Uses concurrent fetching (ThreadPoolExecutor, max 5 workers) for speed.
    Modifies summaries in-place. Gracefully falls back on errors.
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    if not summaries:
        return

    # Collect slugs that need fetching (not already in fresh cache)
    now = time.time()
    slugs_to_fetch = []
    for s in summaries:
        cached = _metadata_cache.get(s.id)
        if not cached or (now - cached.get("fetched_at", 0)) >= METADATA_CACHE_TTL_SECONDS:
            slugs_to_fetch.append(s.id)

    # Fetch missing metadata concurrently
    if slugs_to_fetch:
        with ThreadPoolExecutor(max_workers=min(5, len(slugs_to_fetch))) as executor:
            futures = {executor.submit(_fetch_skill_frontmatter, slug): slug for slug in slugs_to_fetch}
            for future in as_completed(futures):
                try:
                    future.result()  # Result is cached in _metadata_cache by the function
                except Exception:
                    pass  # Graceful: defaults already cached on error

    # Apply cached metadata to summaries
    for s in summaries:
        meta = _metadata_cache.get(s.id)
        if meta:
            s.name = meta.get("name", s.id) or s.id
            s.description = meta.get("description", s.description) or s.description
            s.author = meta.get("author", s.author) or s.author
            s.version = meta.get("version", s.version) or s.version
            tags = meta.get("tags")
            if isinstance(tags, list) and tags:
                s.tags = tags


def browse_registry(
    page: int = 1,
    category: str = "all",
    page_size: int = DEFAULT_PAGE_SIZE,
) -> Tuple[List[RegistrySkillSummary], int]:
    """
    Browse the skill registry (backed by community skills GitHub archive).

    Returns (list_of_skills, total_count).
    """
    try:
        listing = _get_skills_directory_listing()
    except RegistryError:
        raise
    except Exception as e:
        raise RegistryError(f"Browse failed: {e}") from e

    total = len(listing)
    start = (page - 1) * page_size
    end = start + page_size
    page_items = listing[start:end]

    skills = []
    for item in page_items:
        slug = item.get("name", "")  # e.g. "0x7466/bw-cli"
        author = item.get("author", "")  # e.g. "0x7466"
        skill_name = item.get("skill_name", slug)  # e.g. "bw-cli"
        skills.append(RegistrySkillSummary(
            id=slug,
            name=skill_name,
            description="",
            author=author,
            version="latest",
            tags=["community", "openclaw"],
            category="community",
        ))

    # Enrich with real metadata from SKILL.md frontmatter
    _enrich_summaries(skills)

    return (skills, total)


def search_registry(
    query: str,
    page: int = 1,
    page_size: int = DEFAULT_PAGE_SIZE,
) -> Tuple[List[RegistrySkillSummary], int]:
    """
    Search the skill registry by name/slug.

    If the query is empty or whitespace-only, falls back to browse_registry()
    so the Skill Store always shows results (no blank state).

    Returns (list_of_skills, total_count).
    """
    if not query or not query.strip():
        return browse_registry(page=page, page_size=page_size)

    q = query.strip().lower()

    try:
        listing = _get_skills_directory_listing()
    except RegistryError:
        raise
    except Exception as e:
        raise RegistryError(f"Search failed: {e}") from e

    # Filter by substring match on full slug (matches username and/or skill name)
    matches = [item for item in listing if q in item.get("name", "").lower()]
    total = len(matches)

    start = (page - 1) * page_size
    end = start + page_size
    page_items = matches[start:end]

    skills = []
    for item in page_items:
        slug = item.get("name", "")  # e.g. "0x7466/bw-cli"
        author = item.get("author", "")  # e.g. "0x7466"
        skill_name = item.get("skill_name", slug)  # e.g. "bw-cli"
        skills.append(RegistrySkillSummary(
            id=slug,
            name=skill_name,
            description="",
            author=author,
            version="latest",
            tags=["community", "openclaw"],
            category="community",
        ))

    # Enrich with real metadata from SKILL.md frontmatter
    _enrich_summaries(skills)

    return (skills, total)


def preview_registry_skill(skill_id: str) -> RegistrySkillPreview:
    """
    Get full preview of a registry skill by fetching its SKILL.md from GitHub.
    """
    if not skill_id or not skill_id.strip():
        raise RegistryError("Skill ID cannot be empty")

    slug = skill_id.strip()
    raw_path = f"{SKILLS_REPO_PREFIX}/{slug}/SKILL.md"

    # Derive sensible defaults from slug (e.g. "0x7466/bw-cli")
    slug_parts = slug.split("/", 1)
    default_author = slug_parts[0] if len(slug_parts) > 1 else slug
    default_name = slug_parts[1] if len(slug_parts) > 1 else slug

    try:
        content = _github_raw_content(raw_path)
    except RegistryError:
        raise
    except Exception as e:
        raise RegistryError(f"Preview failed: {e}") from e

    # Parse frontmatter for metadata
    name = default_name
    description = ""
    author = default_author
    version = "latest"
    required_tools: List[str] = []
    permissions: Dict[str, str] = {}
    tags: List[str] = ["community", "openclaw"]

    try:
        from server.engine.skill_loader import parse_skill_md
        meta, _ = parse_skill_md(content)
        name = str(meta.get("name", slug))
        description = str(meta.get("description", ""))
        version = str(meta.get("version", "latest"))
        if meta.get("required_tools"):
            rt = meta["required_tools"]
            required_tools = rt if isinstance(rt, list) else [str(rt)]
        if meta.get("permissions") and isinstance(meta["permissions"], dict):
            permissions = {str(k): str(v) for k, v in meta["permissions"].items()}
        if meta.get("tags"):
            t = meta["tags"]
            tags = t if isinstance(t, list) else [str(t)]
    except Exception:
        pass  # Graceful: return raw content even if parsing fails

    # Try to get file listing from GitHub Contents API
    file_manifest: List[str] = ["SKILL.md"]
    try:
        endpoint = f"repos/{SKILLS_REPO_OWNER}/{SKILLS_REPO_NAME}/contents/{SKILLS_REPO_PREFIX}/{slug}"
        dir_data = _github_api_request(endpoint)
        if isinstance(dir_data, list):
            file_manifest = [f.get("name", "") for f in dir_data if f.get("type") == "file"]
    except Exception:
        pass  # Graceful: just show SKILL.md

    return RegistrySkillPreview(
        id=slug,
        name=name,
        description=description,
        author=author,
        version=version,
        skill_md_content=content,
        file_manifest=file_manifest,
        required_tools=required_tools,
        permissions=permissions,
        tags=tags,
        risk_level="unknown",
    )


def download_registry_skill(
    project_root: str,
    skill_id: str,
) -> QuarantineEntry:
    """
    Download a skill from the registry to quarantine.

    The skill is placed in .pinpals/skills/.quarantine/<skill_id>/
    with an .origin.json tracking file. It CANNOT be activated
    until scanned and promoted.

    Returns a QuarantineEntry describing the quarantined skill.
    """
    if not skill_id or not skill_id.strip():
        raise RegistryError("Skill ID cannot be empty")

    # Sanitize slug for filesystem — replace '/' with '--' for local directory name
    # e.g. "0x7466/bw-cli" → "0x7466--bw-cli" on disk
    fs_safe_id = _fs_safe_id(skill_id)

    # Check quarantine capacity
    existing = list_quarantine(project_root)
    if len(existing) >= MAX_QUARANTINE_ITEMS:
        raise RegistryError(f"Quarantine is full ({MAX_QUARANTINE_ITEMS} items). Remove some before downloading more.")

    # Check if already in quarantine
    q_dir = _quarantine_dir(project_root) / fs_safe_id
    if q_dir.is_dir():
        raise RegistryError(f"Skill '{skill_id}' is already in quarantine")

    # Check if already installed
    active_dir = _skills_dir(project_root) / fs_safe_id
    if active_dir.is_dir():
        raise RegistryError(f"Skill '{skill_id}' is already installed as an active skill")

    # Fetch the skill content from registry
    try:
        preview = preview_registry_skill(skill_id)
    except RegistryError:
        raise

    if not preview.skill_md_content:
        raise RegistryError(f"Registry returned empty content for skill '{skill_id}'")

    # Create quarantine directory
    q_dir.mkdir(parents=True, exist_ok=True)

    # Write SKILL.md
    skill_md_path = q_dir / "SKILL.md"
    skill_md_path.write_text(preview.skill_md_content, encoding="utf-8")

    # Compute content hash
    content_hash = hashlib.sha256(preview.skill_md_content.encode("utf-8")).hexdigest()

    # Write .origin.json
    now = datetime.now(timezone.utc).isoformat()
    origin = OriginInfo(
        source_url=f"https://github.com/{SKILLS_REPO_OWNER}/{SKILLS_REPO_NAME}/tree/{SKILLS_REPO_BRANCH}/{SKILLS_REPO_PREFIX}/{skill_id}",
        registry="openclaw_github",
        download_date=now,
        sha256_hash=content_hash,
        skill_id=skill_id,
        author=preview.author,
        version=preview.version,
    )
    origin_path = q_dir / ORIGIN_FILENAME
    origin_path.write_text(json.dumps(origin.to_dict(), indent=2), encoding="utf-8")

    print(f"📥 [Skill Registry] Downloaded '{skill_id}' to quarantine ({len(preview.skill_md_content)} bytes, SHA-256: {content_hash[:12]}...)")

    return QuarantineEntry(
        skill_id=skill_id,
        name=preview.name,
        description=preview.description,
        author=preview.author,
        version=preview.version,
        origin=origin,
        skill_dir=str(q_dir),
        download_date=now,
    )


# ════════════════════════════════════════════════════════════════
# QUARANTINE MANAGER
# ════════════════════════════════════════════════════════════════

def list_quarantine(project_root: str) -> List[QuarantineEntry]:
    """List all skills currently in quarantine."""
    q_root = _quarantine_dir(project_root)
    if not q_root.is_dir():
        return []

    entries: List[QuarantineEntry] = []
    for entry_dir in sorted(q_root.iterdir()):
        if not entry_dir.is_dir() or entry_dir.name.startswith("."):
            continue

        # Default skill_id from directory name (filesystem-safe, e.g. "0x7466--bw-cli")
        skill_id = entry_dir.name
        origin = None
        name = skill_id
        description = ""
        author = ""
        version = ""
        download_date = ""

        # Read origin info — prefer the original skill_id stored in .origin.json
        origin_path = entry_dir / ORIGIN_FILENAME
        if origin_path.is_file():
            try:
                origin_data = json.loads(origin_path.read_text(encoding="utf-8"))
                origin = OriginInfo.from_dict(origin_data)
                # Use the canonical skill_id from origin (e.g. "0x7466/bw-cli")
                if origin.skill_id:
                    skill_id = origin.skill_id
                    name = skill_id
                author = origin.author
                version = origin.version
                download_date = origin.download_date
            except Exception:
                pass

        # Read SKILL.md for name/description
        skill_md_path = entry_dir / "SKILL.md"
        if skill_md_path.is_file():
            try:
                from server.engine.skill_loader import parse_skill_md
                meta, _ = parse_skill_md(skill_md_path.read_text(encoding="utf-8"))
                name = str(meta.get("name", skill_id))
                description = str(meta.get("description", ""))
            except Exception:
                pass

        # Check for cached scan verdict + LLM review
        scan_verdict = None
        llm_review = None
        from server.engine.skill_scanner import get_cached_verdict, compute_content_hash
        if skill_md_path.is_file():
            try:
                content = skill_md_path.read_text(encoding="utf-8")
                ch = compute_content_hash(content)
                cached = get_cached_verdict(project_root, skill_id, ch)
                if not cached:
                    # Also try with fs-safe ID (cache may be keyed differently)
                    cached = get_cached_verdict(project_root, entry_dir.name, ch)
                if cached:
                    scan_verdict = cached.verdict
                    if cached.llm_review:
                        llm_review = cached.llm_review.to_dict() if hasattr(cached.llm_review, 'to_dict') else cached.llm_review
            except Exception:
                pass

        entries.append(QuarantineEntry(
            skill_id=skill_id,
            name=name,
            description=description,
            author=author,
            version=version,
            origin=origin,
            skill_dir=str(entry_dir),
            download_date=download_date,
            scan_verdict=scan_verdict,
            llm_review=llm_review,
        ))

    return entries


def promote_from_quarantine(
    project_root: str,
    skill_id: str,
    acknowledge_warnings: bool = False,
    llm_review_fn=None,
    skip_stage3: bool = True,
) -> Tuple[bool, str]:
    """
    Promote a quarantined skill to active status.

    Runs the scan pipeline first. If BLOCKED, promotion is denied.
    If WARNINGS and acknowledge_warnings is False, promotion is denied.
    If CLEAN or WARNINGS+acknowledged, moves from quarantine to active.

    Args:
        llm_review_fn: Optional callable for Stage 3 LLM review
        skip_stage3: If True, skip Stage 3 LLM review

    Returns (success, message).
    """
    # Sanitize skill_id for filesystem — slug may contain '/' (e.g. "0x7466/bw-cli")
    fs_id = _fs_safe_id(skill_id)

    q_dir = _quarantine_dir(project_root) / fs_id
    if not q_dir.is_dir():
        return (False, f"Skill '{skill_id}' not found in quarantine")

    skill_md_path = q_dir / "SKILL.md"
    if not skill_md_path.is_file():
        return (False, f"Skill '{skill_id}' has no SKILL.md in quarantine")

    # Run scan
    from server.engine.skill_scanner import scan_skill_with_cache, Verdict
    from server.engine.skill_loader import parse_skill_md

    content = skill_md_path.read_text(encoding="utf-8")
    meta, instructions = parse_skill_md(content)

    verdict = scan_skill_with_cache(
        project_root=project_root,
        skill_id=fs_id,
        instructions=instructions,
        declared_tools=meta.get("required_tools", []),
        declared_permissions=meta.get("permissions", {}),
        llm_review_fn=llm_review_fn,
        skip_stage3=skip_stage3,
    )

    if verdict.verdict == Verdict.BLOCKED:
        return (False, f"Skill '{skill_id}' is BLOCKED by security scan ({len(verdict.findings)} findings). Cannot promote.")

    if verdict.verdict == Verdict.WARNINGS and not acknowledge_warnings:
        findings_summary = ", ".join(set(f.category for f in verdict.findings))
        return (False, f"Skill '{skill_id}' has WARNINGS: {findings_summary}. Set acknowledge_warnings=True to promote anyway.")

    # Move from quarantine to active — use fs_id for both paths
    active_dir = _skills_dir(project_root) / fs_id
    if active_dir.exists():
        return (False, f"Active skill '{skill_id}' already exists. Delete it first.")

    try:
        shutil.move(str(q_dir), str(active_dir))
        print(f"✅ [Skill Registry] Promoted '{skill_id}' from quarantine to active ({verdict.verdict})")
        return (True, f"Skill '{skill_id}' promoted to active ({verdict.verdict})")
    except Exception as e:
        return (False, f"Failed to move skill from quarantine: {e}")


def reject_from_quarantine(project_root: str, skill_id: str) -> Tuple[bool, str]:
    """
    Reject and delete a quarantined skill.

    Returns (success, message).
    """
    # Sanitize skill_id for filesystem — slug may contain '/' (e.g. "0x7466/bw-cli")
    fs_id = _fs_safe_id(skill_id)

    q_dir = _quarantine_dir(project_root) / fs_id
    if not q_dir.is_dir():
        return (False, f"Skill '{skill_id}' not found in quarantine")

    try:
        shutil.rmtree(str(q_dir))
        # Also invalidate any cached scan result
        from server.engine.skill_scanner import invalidate_cache
        invalidate_cache(project_root, fs_id)
        print(f"🗑️ [Skill Registry] Rejected and deleted '{skill_id}' from quarantine")
        return (True, f"Skill '{skill_id}' rejected and deleted from quarantine")
    except Exception as e:
        return (False, f"Failed to delete quarantined skill: {e}")


# ════════════════════════════════════════════════════════════════
# LOCAL IMPORT (file/folder import to quarantine)
# ════════════════════════════════════════════════════════════════

def import_skill_folder(
    project_root: str,
    source_path: str,
    skill_id: Optional[str] = None,
) -> QuarantineEntry:
    """
    Import a local skill folder into quarantine.

    The source folder must contain a SKILL.md file.
    The skill is copied (not moved) to quarantine.

    Returns a QuarantineEntry.
    """
    src = Path(source_path)
    if not src.is_dir():
        raise RegistryError(f"Source path is not a directory: {source_path}")

    skill_md = src / "SKILL.md"
    if not skill_md.is_file():
        raise RegistryError(f"No SKILL.md found in {source_path}")

    # Derive skill_id from folder name if not provided
    if not skill_id:
        skill_id = src.name

    # Check quarantine capacity
    existing = list_quarantine(project_root)
    if len(existing) >= MAX_QUARANTINE_ITEMS:
        raise RegistryError(f"Quarantine is full ({MAX_QUARANTINE_ITEMS} items)")

    q_dir = _quarantine_dir(project_root) / skill_id
    if q_dir.exists():
        raise RegistryError(f"Skill '{skill_id}' already in quarantine")

    # Copy to quarantine
    shutil.copytree(str(src), str(q_dir))

    # Compute hash and write origin
    content = skill_md.read_text(encoding="utf-8")
    content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()

    origin = OriginInfo(
        source_url=f"file://{src.resolve()}",
        registry="local_import",
        download_date=now,
        sha256_hash=content_hash,
        skill_id=skill_id,
        author="",
        version="",
    )
    origin_path = q_dir / ORIGIN_FILENAME
    origin_path.write_text(json.dumps(origin.to_dict(), indent=2), encoding="utf-8")

    # Parse name/description
    name = skill_id
    description = ""
    try:
        from server.engine.skill_loader import parse_skill_md
        meta, _ = parse_skill_md(content)
        name = str(meta.get("name", skill_id))
        description = str(meta.get("description", ""))
    except Exception:
        pass

    print(f"📂 [Skill Registry] Imported '{skill_id}' from local folder to quarantine")

    return QuarantineEntry(
        skill_id=skill_id,
        name=name,
        description=description,
        origin=origin,
        skill_dir=str(q_dir),
        download_date=now,
    )


# ════════════════════════════════════════════════════════════════
# PROMOTE INLINE TO FILE (convert existing inline skill)
# ════════════════════════════════════════════════════════════════

def promote_inline_to_file(
    project_root: str,
    skill_id: str,
) -> Tuple[bool, str]:
    """
    Convert an inline JSON skill (from customizations.json) to a file-based package.

    Reads the skill from customizations, writes it as .pinpals/skills/<id>/SKILL.md,
    and removes it from customizations.json.

    Returns (success, message).
    """
    from server.engine.customizations import load_customizations, save_customizations
    from server.engine.skill_loader import write_skill_to_file

    cust_path = str(pinpals_dir(project_root) / "customizations.json")
    if not os.path.isfile(cust_path):
        return (False, "customizations.json not found")

    cust = load_customizations(cust_path)
    skills = cust.get("skills", {}).get("items", [])

    # Find the inline skill
    target = None
    target_idx = -1
    for i, s in enumerate(skills):
        if isinstance(s, dict) and s.get("id") == skill_id:
            target = s
            target_idx = i
            break

    if target is None:
        return (False, f"Inline skill '{skill_id}' not found in customizations")

    # Check if file-based version already exists
    active_dir = _skills_dir(project_root) / skill_id
    if active_dir.is_dir():
        return (False, f"File-based skill '{skill_id}' already exists")

    # Write as file package
    write_skill_to_file(
        project_root=project_root,
        skill_id=skill_id,
        name=target.get("name", "Unnamed"),
        instructions=target.get("instructions", ""),
        description=target.get("description", ""),
        version=target.get("version", "1.0"),
        author=target.get("author", ""),
        source=target.get("source", "user"),
        required_tools=target.get("required_tools"),
        permissions=target.get("permissions"),
        tags=target.get("tags"),
    )

    # Remove from inline
    skills.pop(target_idx)
    cust["skills"]["items"] = skills
    cust["version"] = cust.get("version", 1) + 1
    save_customizations(cust, cust_path)

    print(f"📦 [Skill Registry] Promoted inline skill '{skill_id}' to file-based package")
    return (True, f"Skill '{skill_id}' converted from inline to file-based package")
