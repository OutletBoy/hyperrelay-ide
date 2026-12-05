"""engineimports -- census of old-engine imports and skill_loader parity.

Plan: docs/PLANS/rebuild-engine/2026-11-21-engineimports-the-new-engine-stands-alone.md
Part a1 (M1 census + M2 skill_loader move): every test named in the plan's Inputs table.
"""
from __future__ import annotations

import ast
import contextlib
import importlib
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ENGINE_REBUILD_DIR = ROOT / "server" / "engine_rebuild"
SERVER_DIR = ROOT / "server"

# Remaining old-engine imports owned by later parts of engineimports.
# Keyed by (repo-relative POSIX path, imported old-engine module) -> (owner part, count).
# The count is how many import sites of that module the file may hold: one more fails
# as a violation, one fewer fails as stale. This list only shrinks.
ALLOWLIST: dict[tuple[str, str], tuple[str, int]] = {
    ("server/engine_rebuild/dynamic_registry.py", "server.engine.prompt_builder"): ("a2", 1),
    ("server/engine_rebuild/section_builders.py", "server.engine.storage_paths"): ("a2", 1),
    ("server/engine_rebuild/tools/soul_write.py", "server.engine.soul"): ("b", 1),
    ("server/engine_rebuild/tools/soul_write.py", "server.engine.soul_audit"): ("b", 1),
    # Part c moved wheel_stats and the 7-module history chain intact into server/engine_rebuild/
    # (R1/R2); wheel_stats' history_stats import left this list, while the other 7 lazy
    # context_stats imports stay tracked here until part f moves them.
    ("server/engine_rebuild/wheel_stats.py", "server.engine.context_utils"): (
        "engineimports part f (the history chain)",
        1,
    ),
    ("server/engine_rebuild/wheel_stats.py", "server.engine.customizations"): (
        "engineimports part f (the history chain)",
        2,
    ),
    ("server/engine_rebuild/wheel_stats.py", "server.engine.persistent_memory"): (
        "engineimports part f (the history chain)",
        2,
    ),
    ("server/engine_rebuild/wheel_stats.py", "server.engine.learning_store"): (
        "engineimports part f (the history chain)",
        2,
    ),
    ("server/engine_rebuild/wheel_stats.py", "server.engine.provider_dialects"): (
        "engineimports part f (the history chain)",
        2,
    ),
    ("server/engine_rebuild/wheel_stats.py", "server.engine.mcp_bridge"): (
        "engineimports part f (the history chain)",
        2,
    ),
    ("server/engine_rebuild/wheel_stats.py", "server.engine.checkpoint_manager"): (
        "engineimports part f (the history chain)",
        1,
    ),
}


# ---------------------------------------------------------------------------
# M1 census helpers
# ---------------------------------------------------------------------------

def _resolve_relative_module(rel_posix: str, level: int, module: str | None) -> str:
    parts = rel_posix.split("/")
    # Package parts exclude the filename unless __init__.py
    pkg = parts[:-1]
    if level > len(pkg):
        base: list[str] = []
    else:
        base = pkg[: len(pkg) - (level - 1)]
    if module:
        return ".".join(base + module.split("."))
    return ".".join(base)


def _old_engine_imports_in_tree(tree: ast.AST, rel_posix: str) -> list[tuple[int, str]]:
    """Return [(lineno, target_module)] for every import of server.engine or server.engine.*."""
    hits: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                name = alias.name
                if name == "server.engine" or name.startswith("server.engine."):
                    hits.append((node.lineno, name))
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                mod = _resolve_relative_module(rel_posix, node.level, node.module)
            else:
                mod = node.module or ""
            if mod == "server":
                for alias in node.names:
                    if alias.name == "engine":
                        hits.append((node.lineno, "server.engine"))
            elif mod == "server.engine":
                for alias in node.names:
                    target = "server.engine" if alias.name == "*" else f"server.engine.{alias.name}"
                    hits.append((node.lineno, target))
            elif mod.startswith("server.engine."):
                hits.append((node.lineno, mod))
    hits.sort()
    return hits


DYNAMIC = "<dynamic>"


def _is_old_engine(name: str) -> bool:
    return name == "server.engine" or name.startswith("server.engine.")


def _const_str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _string_imports_in_tree(tree: ast.AST, rel_posix: str) -> list[tuple[int, str, str]]:
    """Return [(lineno, target, how)] for import_module(...) / __import__(...) calls.

    *target* is the old-engine module named by a constant string, or DYNAMIC when the
    name is not a constant (named for a check by hand). Calls naming any other module
    with a constant string are not returned.
    """
    hits: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        how = func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else ""
        if how not in ("import_module", "__import__"):
            continue
        kw = {k.arg: k.value for k in node.keywords if k.arg}
        name_node = node.args[0] if node.args else kw.get("name")
        name = _const_str(name_node)
        if name is None:
            hits.append((node.lineno, DYNAMIC, how))
            continue
        if how == "import_module" and name.startswith("."):
            pkg_node = node.args[1] if len(node.args) > 1 else kw.get("package")
            pkg = _const_str(pkg_node)
            if pkg is None:
                hits.append((node.lineno, DYNAMIC, how))
                continue
            dots = len(name) - len(name.lstrip("."))
            base = pkg.split(".")
            base = base[: len(base) - (dots - 1)] if dots - 1 <= len(base) else []
            rest = name[dots:]
            name = ".".join(base + ([rest] if rest else []))
        if _is_old_engine(name):
            hits.append((node.lineno, name, how))
        elif how == "__import__" and name == "server":
            fl_node = node.args[3] if len(node.args) > 3 else kw.get("fromlist")
            if isinstance(fl_node, (ast.List, ast.Tuple)):
                names = [_const_str(e) for e in fl_node.elts]
                if "engine" in names:
                    hits.append((node.lineno, "server.engine", how))
                elif None in names:
                    hits.append((node.lineno, DYNAMIC, how))
            elif fl_node is not None:
                hits.append((node.lineno, DYNAMIC, how))
    hits.sort()
    return hits


def format_violation(rel_posix: str, lineno: int, target: str, how: str = "") -> str:
    if target == DYNAMIC:
        return f"{rel_posix}:{lineno} dynamic import by {how}, check by hand (engineimports)"
    by = f" by {how}" if how else ""
    return f"{rel_posix}:{lineno} imports {target}{by}; move it (engineimports)"


def scan_old_engine_imports(
    scan_root: Path,
    base_root: Path | None = None,
    allowlist: dict[tuple[str, str], tuple[str, int]] | None = None,
) -> tuple[int, list[str]]:
    """Walk every .py module under *scan_root*.

    Returns (module_count, errors). Fails when zero modules are found, when any module
    fails to parse, when an unallowlisted old-engine import is found, or when an
    allowlisted import is no longer present on disk.
    """
    rel_base = base_root if base_root is not None else ROOT
    allowed = ALLOWLIST if allowlist is None else allowlist
    py_files = sorted(scan_root.rglob("*.py")) if scan_root.is_dir() else []
    errors: list[str] = []
    if not py_files:
        return (0, [f"no python modules found under {scan_root.as_posix()}"])

    seen_allow: dict[tuple[str, str], int] = {}
    for py_file in py_files:
        rel_posix = py_file.relative_to(rel_base).as_posix()
        try:
            source = py_file.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=rel_posix)
        except SyntaxError as exc:
            errors.append(f"{rel_posix}:{exc.lineno or 1} failed to parse: {exc.msg}")
            continue
        found = [(ln, t, "") for ln, t in _old_engine_imports_in_tree(tree, rel_posix)]
        found += _string_imports_in_tree(tree, rel_posix)
        for lineno, target, how in sorted(found):
            key = (rel_posix, target)
            # Counted per (file, module): imports past the allowed count are violations.
            if key in allowed and seen_allow.get(key, 0) < allowed[key][1]:
                seen_allow[key] = seen_allow.get(key, 0) + 1
            else:
                errors.append(format_violation(rel_posix, lineno, target, how))

    for key, (owner, count) in sorted(allowed.items()):
        have = seen_allow.get(key, 0)
        if have < count:
            errors.append(
                f"stale allowlist entry ({owner}): {key[0]} imports {key[1]} {have} of {count} "
                f"allowed time(s) -- lower or remove it"
            )
    return (len(py_files), errors)


def _new_skill_loader():
    return importlib.import_module("server.engine_rebuild.skill_loader")


def _old_skill_loader():
    return importlib.import_module("server.engine.skill_loader")


def _write_skill(root: Path, skill_id: str, text: str, extra_files: dict[str, str] | None = None) -> Path:
    sdir = root / skill_id
    sdir.mkdir(parents=True, exist_ok=True)
    (sdir / "SKILL.md").write_text(text, encoding="utf-8")
    for fname, fbody in (extra_files or {}).items():
        (sdir / fname).write_text(fbody, encoding="utf-8")
    return sdir


def _run_both_loaders(project: Path, bundled_dir: Path | None = None):
    old_sl = _old_skill_loader()
    new_sl = _new_skill_loader()
    old_sl.invalidate_snapshot()
    new_sl.invalidate_snapshot()

    def _run(mod):
        buf = io.StringIO()
        ctx = (
            patch.object(mod, "_bundled_skills_dir", return_value=bundled_dir)
            if bundled_dir is not None
            else contextlib.nullcontext()
        )
        with ctx, contextlib.redirect_stdout(buf):
            loaded = mod.load_skills(str(project))
            snap = mod.get_or_build_snapshot(loaded, watcher_version=0)
            inj = mod.get_skills_for_injection(loaded)
        return loaded, snap.catalog_prompt, inj, buf.getvalue()

    try:
        return _run(old_sl), _run(new_sl)
    finally:
        old_sl.invalidate_snapshot()
        new_sl.invalidate_snapshot()


# ---------------------------------------------------------------------------
# M1 tests: a new-engine import (Inputs table row 2)
# ---------------------------------------------------------------------------

def test_census_finds_modules(tmp_path):
    empty_dir = tmp_path / "empty_pkg"
    empty_dir.mkdir()
    count, errors = scan_old_engine_imports(empty_dir, base_root=tmp_path, allowlist={})
    assert count == 0
    assert errors and "no python modules found" in errors[0]

    real_count, _ = scan_old_engine_imports(ENGINE_REBUILD_DIR, base_root=ROOT)
    assert real_count >= 50


def test_census_unparseable_module(tmp_path):
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    bad = pkg / "broken_mod.py"
    bad.write_text("def broken(:\n    pass\n", encoding="utf-8")
    count, errors = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist={})
    assert count == 1
    assert len(errors) == 1
    assert "server/engine_rebuild/broken_mod.py" in errors[0]
    assert "failed to parse" in errors[0]


def test_census_finds_function_imports(tmp_path):
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    mod = pkg / "lazy_user.py"
    mod.write_text(
        "def run():\n"
        "    if True:\n"
        "        from server.engine.secret_helper import do_work\n"
        "        return do_work()\n",
        encoding="utf-8",
    )
    _, errors = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist={})
    assert errors == [
        "server/engine_rebuild/lazy_user.py:3 imports server.engine.secret_helper; move it (engineimports)"
    ]


def test_census_new_engine_not_flagged(tmp_path):
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    mod = pkg / "clean_mod.py"
    mod.write_text(
        "import server.engine_rebuild.skill_loader\n"
        "from server.engine_rebuild.skill_catalog import get_skill_catalog_for_injection\n"
        "from server import engine_rebuild\n",
        encoding="utf-8",
    )
    count, errors = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist={})
    assert count == 1
    assert errors == []


def test_census_list_only_shrinks(tmp_path):
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    (pkg / "clean_mod.py").write_text("x = 1\n", encoding="utf-8")
    stale = {("server/engine_rebuild/clean_mod.py", "server.engine.old_mod"): ("a2", 1)}
    _, errors = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist=stale)
    assert len(errors) == 1
    assert "stale allowlist entry" in errors[0]
    assert "server.engine.old_mod" in errors[0]

    # Part c's two old rows are gone and the live tree has zero violations or stale rows.
    assert ("server/engine_rebuild/linear_tokenizer.py", "server.engine.token_counter") not in ALLOWLIST
    assert ("server/engine_rebuild/context_wheel_stats.py", "server.engine.context_stats") not in ALLOWLIST
    _, live_errors = scan_old_engine_imports(ENGINE_REBUILD_DIR, base_root=ROOT)
    assert live_errors == [], "\n".join(live_errors)


def test_census_finds_package_import(tmp_path):
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    mod = pkg / "pkg_user.py"
    mod.write_text(
        "from server import engine\n"
        "import server.engine as old_eng\n",
        encoding="utf-8",
    )
    _, errors = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist={})
    assert errors == [
        "server/engine_rebuild/pkg_user.py:1 imports server.engine; move it (engineimports)",
        "server/engine_rebuild/pkg_user.py:2 imports server.engine; move it (engineimports)",
    ]


def test_census_words(tmp_path):
    # Verify exact wording contract on a synthetic violation at line 12
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    lines = ["\n"] * 11 + ["from server.engine.y import z\n"]
    (pkg / "x.py").write_text("".join(lines), encoding="utf-8")
    _, synth_errors = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist={})
    assert synth_errors == [
        "server/engine_rebuild/x.py:12 imports server.engine.y; move it (engineimports)"
    ]

    # Verify the live server/engine_rebuild/ tree obeys the allow-list with zero violations
    # and zero stale entries (mutating dynamic_registry back to server.engine.skill_loader
    # turns this test red with the exact wording above).
    count, live_errors = scan_old_engine_imports(ENGINE_REBUILD_DIR, base_root=ROOT)
    assert count >= 50
    assert live_errors == [], "\n".join(live_errors)


# ---------------------------------------------------------------------------
# M2 tests: a skills folder (Inputs table row 1)
# ---------------------------------------------------------------------------

def test_parity_no_skills_folder(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    missing_bundled = tmp_path / "no_bundled"

    (old_l, old_cat, old_inj, _), (new_l, new_cat, new_inj, _) = _run_both_loaders(
        project, bundled_dir=missing_bundled
    )
    assert old_l == []
    assert new_l == []
    assert new_cat == old_cat == ""
    assert new_inj == old_inj == ""


def test_parity_broken_skill_md(tmp_path):
    project = tmp_path / "project"
    ws_skills = project / ".pinpals" / "skills"
    ws_skills.mkdir(parents=True)
    missing_bundled = tmp_path / "no_bundled"

    # Unclosed YAML list + invalid mapping in frontmatter, plus a folder missing SKILL.md
    _write_skill(
        ws_skills,
        "broken-fm",
        "---\nname: [unclosed\n  bad: : :\n---\nBroken body stays readable.",
    )
    (ws_skills / "empty-dir").mkdir()
    _write_skill(
        ws_skills,
        "good-skill",
        "---\nname: Good Skill\ndescription: Works fine\n---\nFollow these steps.",
    )

    (old_l, old_cat, old_inj, old_out), (new_l, new_cat, new_inj, new_out) = _run_both_loaders(
        project, bundled_dir=missing_bundled
    )
    assert [s.to_dict() for s in new_l] == [s.to_dict() for s in old_l]
    assert new_cat.encode("utf-8") == old_cat.encode("utf-8")
    assert new_inj.encode("utf-8") == old_inj.encode("utf-8")
    assert new_out == old_out


def test_parity_huge_catalog(tmp_path):
    project = tmp_path / "project"
    ws_skills = project / ".pinpals" / "skills"
    ws_skills.mkdir(parents=True)
    missing_bundled = tmp_path / "no_bundled"

    for idx in range(205):
        _write_skill(
            ws_skills,
            f"skill-{idx:03d}",
            f"---\nname: Skill {idx:03d}\ndescription: Description for skill number {idx:03d} doing useful work\n---\n"
            f"Instructions for skill {idx:03d}. " + ("detail " * 25),
        )

    (old_l, old_cat, old_inj, old_out), (new_l, new_cat, new_inj, new_out) = _run_both_loaders(
        project, bundled_dir=missing_bundled
    )
    assert len(old_l) == 200
    assert len(new_l) == len(old_l)
    assert [s.id for s in new_l] == [s.id for s in old_l]
    assert new_cat.encode("utf-8") == old_cat.encode("utf-8")
    assert new_inj.encode("utf-8") == old_inj.encode("utf-8")
    # Token cut fired identically on both loaders (excess skills dropped)
    assert 0 < new_cat.count("<skill ") < len(new_l)
    assert "dropped -- over token budget" in old_out
    assert "dropped -- over token budget" in new_out
    assert new_out == old_out


def test_parity_odd_skill_name(tmp_path):
    project = tmp_path / "project"
    ws_skills = project / ".pinpals" / "skills"
    ws_skills.mkdir(parents=True)
    missing_bundled = tmp_path / "no_bundled"

    odd_name = "Caf\u00e9 & Code <v2> \"Pro\" 'Helper'"
    _write_skill(
        ws_skills,
        "odd skill folder",
        f"---\nname: {json.dumps(odd_name)}\ndescription: Handles \"quotes\" & <tags> in \u2603 weather\n---\nUse carefully.",
    )

    (old_l, old_cat, old_inj, _), (new_l, new_cat, new_inj, _) = _run_both_loaders(
        project, bundled_dir=missing_bundled
    )
    assert len(new_l) == 1
    assert new_l[0].name == old_l[0].name == odd_name
    assert new_cat.encode("utf-8") == old_cat.encode("utf-8")
    assert new_inj.encode("utf-8") == old_inj.encode("utf-8")


def test_parity_snapshot_rebuild(tmp_path):
    project = tmp_path / "project"
    ws_skills = project / ".pinpals" / "skills"
    ws_skills.mkdir(parents=True)
    missing_bundled = tmp_path / "no_bundled"
    sdir = _write_skill(
        ws_skills,
        "live-skill",
        "---\nname: Live Skill\ndescription: Version one\n---\nStep one.",
    )

    old_sl = _old_skill_loader()
    new_sl = _new_skill_loader()
    old_sl.invalidate_snapshot()
    new_sl.invalidate_snapshot()

    try:
        with patch.object(old_sl, "_bundled_skills_dir", return_value=missing_bundled), \
             patch.object(new_sl, "_bundled_skills_dir", return_value=missing_bundled):
            old_v1 = old_sl.get_or_build_snapshot(old_sl.load_skills(str(project)), watcher_version=1)
            new_v1 = new_sl.get_or_build_snapshot(new_sl.load_skills(str(project)), watcher_version=1)
            assert new_v1.catalog_prompt.encode("utf-8") == old_v1.catalog_prompt.encode("utf-8")

            # Edit the skill on disk
            (sdir / "SKILL.md").write_text(
                "---\nname: Live Skill\ndescription: Version two edited\n---\nStep two.",
                encoding="utf-8",
            )

            # Same watcher_version returns cached snapshot (identical rule)
            old_same = old_sl.get_or_build_snapshot(old_sl.load_skills(str(project)), watcher_version=1)
            new_same = new_sl.get_or_build_snapshot(new_sl.load_skills(str(project)), watcher_version=1)
            assert old_same is old_v1
            assert new_same is new_v1
            assert new_same.catalog_prompt.encode("utf-8") == old_same.catalog_prompt.encode("utf-8")

            # Bumped watcher_version rebuilds with the edited description
            old_v2 = old_sl.get_or_build_snapshot(old_sl.load_skills(str(project)), watcher_version=2)
            new_v2 = new_sl.get_or_build_snapshot(new_sl.load_skills(str(project)), watcher_version=2)
            assert "Version two edited" in new_v2.catalog_prompt
            assert new_v2.catalog_prompt.encode("utf-8") == old_v2.catalog_prompt.encode("utf-8")
    finally:
        old_sl.invalidate_snapshot()
        new_sl.invalidate_snapshot()


def test_parity_bundled_and_project(tmp_path):
    project = tmp_path / "project"
    ws_skills = project / ".pinpals" / "skills"
    ws_skills.mkdir(parents=True)
    bundled = tmp_path / "bundled_skills"
    bundled.mkdir()

    # Inline skill in customizations.json (lowest precedence)
    cust_path = project / ".pinpals" / "customizations.json"
    cust_path.write_text(
        json.dumps({
            "version": 1,
            "skills": {
                "enabled": True,
                "items": [
                    {
                        "id": "shared-all",
                        "name": "Shared Inline",
                        "description": "From inline",
                        "instructions": "Inline body.",
                        "enabled": True,
                    },
                    {
                        "id": "inline-and-bundled",
                        "name": "IB Inline",
                        "description": "Inline copy",
                        "instructions": "Inline ib.",
                        "enabled": True,
                    },
                    {
                        "id": "inline-only",
                        "name": "Inline Only",
                        "description": "Only inline",
                        "instructions": "Inline only body.",
                        "enabled": True,
                    },
                ],
            },
        }),
        encoding="utf-8",
    )

    # Bundled skills (beat inline, lose to workspace)
    _write_skill(
        bundled,
        "shared-all",
        "---\nname: Shared Bundled\ndescription: From bundled\n---\nBundled body.",
    )
    _write_skill(
        bundled,
        "inline-and-bundled",
        "---\nname: IB Bundled\ndescription: Bundled copy\n---\nBundled ib.",
    )

    # Workspace skill (highest precedence)
    _write_skill(
        ws_skills,
        "shared-all",
        "---\nname: Shared Project\ndescription: From project\n---\nProject body.",
    )

    (old_l, old_cat, old_inj, _), (new_l, new_cat, new_inj, _) = _run_both_loaders(
        project, bundled_dir=bundled
    )
    old_by_id = {s.id: s for s in old_l}
    new_by_id = {s.id: s for s in new_l}
    assert new_by_id["shared-all"].origin == old_by_id["shared-all"].origin == "file"
    assert new_by_id["inline-and-bundled"].origin == old_by_id["inline-and-bundled"].origin == "bundled"
    assert new_by_id["inline-only"].origin == old_by_id["inline-only"].origin == "inline"
    assert [s.to_dict() for s in new_l] == [s.to_dict() for s in old_l]
    assert new_cat.encode("utf-8") == old_cat.encode("utf-8")
    assert new_inj.encode("utf-8") == old_inj.encode("utf-8")


def test_parity_unreadable_folder(tmp_path):
    project = tmp_path / "project"
    ws_skills = project / ".pinpals" / "skills"
    ws_skills.mkdir(parents=True)
    missing_bundled = tmp_path / "no_bundled"

    _write_skill(ws_skills, "alpha", "---\nname: Alpha\ndescription: Readable\n---\nAlpha body.")
    blocked_dir = _write_skill(ws_skills, "beta", "---\nname: Beta\ndescription: Unreadable\n---\nBeta body.")
    blocked_md = blocked_dir / "SKILL.md"

    real_read_text = Path.read_text

    def _guarded_read_text(self, *args, **kwargs):
        if self == blocked_md:
            raise PermissionError(f"Permission denied: {self}")
        return real_read_text(self, *args, **kwargs)

    with patch.object(Path, "read_text", _guarded_read_text):
        (old_l, old_cat, old_inj, old_out), (new_l, new_cat, new_inj, new_out) = _run_both_loaders(
            project, bundled_dir=missing_bundled
        )

    assert [s.id for s in new_l] == [s.id for s in old_l] == ["alpha"]
    assert new_cat.encode("utf-8") == old_cat.encode("utf-8")
    assert new_inj.encode("utf-8") == old_inj.encode("utf-8")
    assert new_out == old_out


def test_parity_catalog_bytes(tmp_path):
    """End-to-end byte-for-byte parity using real bundled skills + workspace skills."""
    project = tmp_path / "project"
    ws_skills = project / ".pinpals" / "skills"
    ws_skills.mkdir(parents=True)
    _write_skill(
        ws_skills,
        "custom-inline",
        "---\nname: Custom Inline\ndescription: Forced inline\ninjection_mode: inline\n---\nAlways follow this.",
    )
    _write_skill(
        ws_skills,
        "custom-catalog",
        "---\nname: Custom Catalog\ndescription: Forced catalog\ninjection_mode: catalog\n---\nDetailed manual.",
        extra_files={"helper.txt": "extra"},
    )

    (old_l, old_cat, old_inj, _), (new_l, new_cat, new_inj, _) = _run_both_loaders(
        project, bundled_dir=None
    )
    assert len(new_l) >= 5
    assert [s.to_dict() for s in new_l] == [s.to_dict() for s in old_l]
    assert new_cat.encode("utf-8") == old_cat.encode("utf-8")
    assert new_inj.encode("utf-8") == old_inj.encode("utf-8")


# ---------------------------------------------------------------------------
# M2 tests: a user of the moved loader (Inputs table row 3)
# ---------------------------------------------------------------------------

def test_no_server_user_of_old_skill_loader():
    """No module under server/ outside server/engine/ may import server.engine.skill_loader."""
    offenders: list[str] = []
    for py_file in sorted(SERVER_DIR.rglob("*.py")):
        rel_posix = py_file.relative_to(ROOT).as_posix()
        if rel_posix.startswith("server/engine/"):
            continue
        tree = ast.parse(py_file.read_text(encoding="utf-8"), filename=rel_posix)
        found = list(_old_engine_imports_in_tree(tree, rel_posix))
        found += [(ln, t) for ln, t, _ in _string_imports_in_tree(tree, rel_posix)]
        for lineno, target in found:
            if target == "server.engine.skill_loader" or target.startswith("server.engine.skill_loader."):
                offenders.append(f"{rel_posix}:{lineno} imports {target}")
    assert offenders == [], "old skill_loader imports left under server/:\n" + "\n".join(offenders)


def test_old_engine_untouched(tmp_path):
    """server/engine/skill_loader.py stays intact and importable for old-engine callers."""
    old_path = ROOT / "server" / "engine" / "skill_loader.py"
    assert old_path.is_file()
    old_sl = _old_skill_loader()
    project = tmp_path / "legacy_proj"
    ws_skills = project / ".pinpals" / "skills"
    _write_skill(ws_skills, "legacy-one", "---\nname: Legacy One\ndescription: Still works\n---\nBody.")
    loaded = old_sl.load_file_based_skills(str(project))
    assert [s.id for s in loaded] == ["legacy-one"]


def test_skills_route_same_list(tmp_path, monkeypatch):
    """GET /api/skills returns the same skills list after switching to the moved loader."""
    from server.routes import skills as skills_route
    from server.routes.shared_state import state

    project = tmp_path / "route_proj"
    ws_skills = project / ".pinpals" / "skills"
    _write_skill(
        ws_skills,
        "route-skill",
        "---\nname: Route Skill\ndescription: Shown on the skills screen\n---\nInstructions here.",
    )

    class _CaptureHandler:
        def __init__(self):
            self.status = None
            self.headers = []
            self.wfile = io.BytesIO()

        def send_response(self, code):
            self.status = code

        def send_header(self, k, v):
            self.headers.append((k, v))

        def end_headers(self):
            pass

    monkeypatch.setattr(state, "get_active_project_root", lambda: str(project))
    handler = _CaptureHandler()
    handled = skills_route.handle_get(handler, "/api/skills", {})
    assert handled is True
    assert handler.status == 200
    payload = json.loads(handler.wfile.getvalue().decode("utf-8"))
    assert payload["ok"] is True

    old_skills = _old_skill_loader().load_skills(str(project))
    assert payload["total"] == len(old_skills)
    assert [s["id"] for s in payload["skills"]] == [s.id for s in old_skills]
    assert payload["skills"] == [s.to_dict() for s in old_skills]


# ---------------------------------------------------------------------------
# Fix round 1, R1: a project root spelling (plan revision 2026-11-21 12:11)
# ---------------------------------------------------------------------------

_CATALOG_SKILL = "---\nname: Alpha\ndescription: Alpha skill\ninjection_mode: catalog\n---\nAlpha body."


def _project_with_catalog_skill(base: Path, name: str = "Proj") -> Path:
    project = base / name
    _write_skill(project / ".pinpals" / "skills", "alpha", _CATALOG_SKILL)
    return project


def _assert_same(old, new):
    (old_l, old_cat, old_inj, _), (new_l, new_cat, new_inj, _) = old, new
    assert [s.to_dict() for s in new_l] == [s.to_dict() for s in old_l]
    assert new_cat.encode("utf-8") == old_cat.encode("utf-8")
    assert new_inj.encode("utf-8") == old_inj.encode("utf-8")


def test_parity_relative_root(tmp_path, monkeypatch):
    _project_with_catalog_skill(tmp_path)
    monkeypatch.chdir(tmp_path)
    old, new = _run_both_loaders(Path("Proj"), bundled_dir=tmp_path / "no_bundled")
    assert len(new[0]) == 1
    _assert_same(old, new)
    # The per-skill config helpers resolve the same root as the loader.
    new_sl = _new_skill_loader()
    assert new_sl.write_skill_config("Proj", "alpha", {"injection_mode": "inline"})
    assert new_sl.read_skill_config(str(tmp_path / "Proj"), "alpha") == {"injection_mode": "inline"}
    assert _old_skill_loader().read_skill_config("Proj", "alpha") == {"injection_mode": "inline"}


@pytest.mark.skipif(sys.platform != "win32", reason="case-insensitive paths are a Windows spelling")
def test_parity_case_spelling_root(tmp_path):
    project = _project_with_catalog_skill(tmp_path)
    lowered = Path(str(project).lower())
    old, new = _run_both_loaders(lowered, bundled_dir=tmp_path / "no_bundled")
    assert len(new[0]) == 1
    _assert_same(old, new)


def test_parity_missing_root(tmp_path):
    gone = tmp_path / "was_here"
    old, new = _run_both_loaders(gone, bundled_dir=tmp_path / "no_bundled")
    assert new[0] == [] and old[0] == []
    _assert_same(old, new)
    assert new[1] == ""


def test_parity_catalog_path_absolute(tmp_path, monkeypatch):
    project = _project_with_catalog_skill(tmp_path)
    monkeypatch.chdir(tmp_path)
    _, (_, new_cat, _, _) = _run_both_loaders(Path("Proj"), bundled_dir=tmp_path / "no_bundled")
    expected = str(project.resolve() / ".pinpals" / "skills" / "alpha" / "SKILL.md")
    assert f'path="{expected}"' in new_cat


# ---------------------------------------------------------------------------
# Fix round 1, R2: customizations.json -- three named changes in load_inline_skills
# ---------------------------------------------------------------------------

_INLINE_DOC = {"skills": {"enabled": True, "items": [{"id": "inl", "name": "Inline One"}]}}


def _write_customizations(project: Path, raw: bytes) -> None:
    pdir = project / ".pinpals"
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "customizations.json").write_bytes(raw)


def _load_quiet(mod, project: Path, bundled_dir: Path):
    buf = io.StringIO()
    with patch.object(mod, "_bundled_skills_dir", return_value=bundled_dir), contextlib.redirect_stdout(buf):
        return mod.load_skills(str(project))


def test_inline_no_file(tmp_path):
    project = tmp_path / "proj"
    project.mkdir()
    assert _new_skill_loader().load_inline_skills(str(project)) == []
    assert _old_skill_loader().load_inline_skills(str(project)) == []


def test_inline_bom_json_loads(tmp_path):
    # Named change 1: the old loader read utf-8 and dropped a BOM-prefixed file whole.
    project = tmp_path / "proj"
    _write_customizations(project, b"\xef\xbb\xbf" + json.dumps(_INLINE_DOC).encode("utf-8"))
    with contextlib.redirect_stdout(io.StringIO()):
        new_ids = [s.id for s in _new_skill_loader().load_inline_skills(str(project))]
    assert new_ids == ["inl"]


def test_inline_empty_file(tmp_path):
    project = tmp_path / "proj"
    _write_customizations(project, b"")
    with contextlib.redirect_stdout(io.StringIO()):
        assert _new_skill_loader().load_inline_skills(str(project)) == []


def test_inline_list_json_no_crash(tmp_path):
    # Named change 2: a top-level JSON list raised AttributeError in the old loader.
    project = _project_with_catalog_skill(tmp_path)
    _write_customizations(project, b"[1, 2, 3]")
    loaded = _load_quiet(_new_skill_loader(), project, tmp_path / "no_bundled")
    assert [s.id for s in loaded] == ["alpha"]


def test_inline_skills_list_no_crash(tmp_path):
    # Named change 3: a list-shaped `skills` raised AttributeError in the old loader.
    project = _project_with_catalog_skill(tmp_path)
    _write_customizations(project, json.dumps({"skills": [{"id": "x"}]}).encode("utf-8"))
    loaded = _load_quiet(_new_skill_loader(), project, tmp_path / "no_bundled")
    assert [s.id for s in loaded] == ["alpha"]


def test_inline_malformed_keeps_others(tmp_path, monkeypatch):
    """The skills screen still lists the file and bundled skills when customizations.json is malformed."""
    from server.routes import skills as skills_route
    from server.routes.shared_state import state

    project = _project_with_catalog_skill(tmp_path)
    _write_customizations(project, json.dumps({"skills": ["not", "a", "map"]}).encode("utf-8"))
    monkeypatch.setattr(state, "get_active_project_root", lambda: str(project))

    class _Capture:
        status = None

        def __init__(self):
            self.wfile = io.BytesIO()

        def send_response(self, code):
            self.status = code

        def send_header(self, k, v):
            pass

        def end_headers(self):
            pass

    handler = _Capture()
    with contextlib.redirect_stdout(io.StringIO()):
        assert skills_route.handle_get(handler, "/api/skills", {}) is True
    payload = json.loads(handler.wfile.getvalue().decode("utf-8"))
    assert handler.status == 200 and payload["ok"] is True
    assert "alpha" in [s["id"] for s in payload["skills"]]
    assert "bundled" in {s["origin"] for s in payload["skills"]}


# ---------------------------------------------------------------------------
# Fix round 1, R3: an import by string, and per-(file, module) counts
# ---------------------------------------------------------------------------

def test_census_finds_import_module(tmp_path):
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    lines = ["import importlib\n"] + ["\n"] * 10 + ["m = importlib.import_module('server.engine.y')\n"]
    (pkg / "x.py").write_text("".join(lines), encoding="utf-8")
    _, errors = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist={})
    assert errors == [
        "server/engine_rebuild/x.py:12 imports server.engine.y by import_module; move it (engineimports)"
    ]


def test_census_finds_dunder_import(tmp_path):
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    (pkg / "d.py").write_text(
        "a = __import__('server.engine.soul')\n"
        "b = __import__('server', fromlist=['engine'])\n"
        "from importlib import import_module\n"
        "c = import_module('server.engine_rebuild.skill_loader')\n",
        encoding="utf-8",
    )
    _, errors = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist={})
    assert errors == [
        "server/engine_rebuild/d.py:1 imports server.engine.soul by __import__; move it (engineimports)",
        "server/engine_rebuild/d.py:2 imports server.engine by __import__; move it (engineimports)",
    ]


def test_census_dynamic_string_named(tmp_path):
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    (pkg / "dyn.py").write_text(
        "import importlib\n"
        "name = 'server.' + 'engine'\n"
        "m = importlib.import_module(name)\n",
        encoding="utf-8",
    )
    _, errors = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist={})
    assert errors == [
        "server/engine_rebuild/dyn.py:3 dynamic import by import_module, check by hand (engineimports)"
    ]


def test_census_second_import_of_allowed_fails(tmp_path):
    pkg = tmp_path / "server" / "engine_rebuild"
    pkg.mkdir(parents=True)
    (pkg / "a.py").write_text(
        "def f():\n"
        "    from server.engine.prompt_builder import get_user_rules\n"
        "def g():\n"
        "    from server.engine.prompt_builder import get_user_rules\n",
        encoding="utf-8",
    )
    allowed = {("server/engine_rebuild/a.py", "server.engine.prompt_builder"): ("a2", 1)}
    _, errors = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist=allowed)
    assert errors == [
        "server/engine_rebuild/a.py:4 imports server.engine.prompt_builder; move it (engineimports)"
    ]
    # The exact count passes; a count above what is on disk is stale and fails.
    allowed2 = {("server/engine_rebuild/a.py", "server.engine.prompt_builder"): ("a2", 2)}
    assert scan_old_engine_imports(pkg, base_root=tmp_path, allowlist=allowed2)[1] == []
    allowed3 = {("server/engine_rebuild/a.py", "server.engine.prompt_builder"): ("a2", 3)}
    errs3 = scan_old_engine_imports(pkg, base_root=tmp_path, allowlist=allowed3)[1]
    assert len(errs3) == 1 and "stale allowlist entry (a2)" in errs3[0] and "2 of 3" in errs3[0]
