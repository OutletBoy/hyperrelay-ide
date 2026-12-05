"""Preset distribution endpoints.

GET  /api/presets/list   -> {"presets": [{"name": "default", "nickname": "Default",
                              "file": "pinpals.md"}]}
POST /api/presets/apply  -> body {"preset": "default", "target": "pinpals"|"skills"}
                            copies the LIVE files from HyperRelay's repo root into
                            the user's ACTIVE project root. Overwrites are the
                            user-confirmed contract (the UI shows the warning);
                            the server still refuses the two unsafe roots.
"""
import os
import shutil
import tempfile

from server.routes.shared_state import state
from server.routes.handler_utils import (
    send_json_response, send_json_error, read_json_body,
)

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PRESETS_DIR = os.path.join(_REPO_ROOT, "Presets")
_SKILLS_DIR = os.path.join(_REPO_ROOT, "BUNDLED-SKILLS")

_NICKNAMES = {"default": "Default"}


def handle_get(handler, path, query):
    if path == "/api/presets/list":
        return _list_presets(handler)
    return False


def handle_post(handler, path):
    if path == "/api/presets/apply":
        return _apply_preset(handler)
    return False


def _list_presets(handler):
    presets = []
    if os.path.isdir(_PRESETS_DIR):
        for name in sorted(os.listdir(_PRESETS_DIR)):
            pin = os.path.join(_PRESETS_DIR, name, "pinpals.md")
            if os.path.isfile(pin):
                presets.append({
                    "name": name,
                    "nickname": _NICKNAMES.get(name, name.title()),
                    "file": "pinpals.md",
                })
    send_json_response(handler, {"presets": presets})
    return True


def _resolve_target_root(handler):
    """Active-project root, refused when absent or equal to HyperRelay itself."""
    get_root = getattr(state, "get_active_project_root", None)
    root = get_root() if callable(get_root) else ""
    if not root or not os.path.isdir(root):
        send_json_response(handler, {
            "error": "No active project open. Open the target project first."
        }, status=409)
        return None
    if os.path.normcase(os.path.abspath(root)) == os.path.normcase(_REPO_ROOT):
        send_json_response(handler, {
            "error": "Refusing to apply the preset onto HyperRelay itself."
        }, status=409)
        return None
    return root


def _count_skills(root):
    """Skills in a copied library: non-dot folders holding SKILL.md (tools/skill_lint.py's
    definition; tests/test_presets_routes.py holds the two to the same count)."""
    return sum(1 for name in os.listdir(root)
               if not name.startswith(".") and os.path.isfile(os.path.join(root, name, "SKILL.md")))


def _apply_preset(handler):
    body = read_json_body(handler)
    preset = (body or {}).get("preset", "default")
    target = (body or {}).get("target", "")

    src_dir = os.path.join(_PRESETS_DIR, preset)
    if not os.path.isdir(src_dir):
        send_json_response(handler, {"error": f"Unknown preset: {preset}"}, status=404)
        return True

    root = _resolve_target_root(handler)
    if root is None:
        return True

    try:
        if target == "pinpals":
            src = os.path.join(src_dir, "pinpals.md")
            dst = os.path.join(root, "pinpals.md")
            shutil.copyfile(src, dst)
            send_json_response(handler, {"ok": True, "copied": "pinpals.md", "to": dst})
        elif target == "skills":
            dst = os.path.join(root, "BUNDLED-SKILLS")
            tmp = tempfile.mkdtemp(prefix="bundled-skills-", dir=root)
            staged = os.path.join(tmp, "BUNDLED-SKILLS")
            shutil.copytree(_SKILLS_DIR, staged)
            if os.path.isdir(dst):
                shutil.rmtree(dst)
            os.replace(staged, dst)
            os.rmdir(tmp)
            count = sum(len(f) for _, _, f in os.walk(dst))
            send_json_response(handler, {"ok": True, "copied": "BUNDLED-SKILLS", "files": count,
                                         "skills": _count_skills(dst), "to": dst})
        else:
            send_json_response(handler, {"error": f"Unknown target: {target}"}, status=400)
    except Exception as exc:
        send_json_error(handler, f"Preset apply failed: {exc}")
    return True
