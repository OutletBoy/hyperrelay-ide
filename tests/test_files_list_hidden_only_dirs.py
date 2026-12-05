import io
import json
import os
import tempfile
from unittest import mock

from server.routes.files import _get_files_list
from server.routes.shared_state import state


class _FakeHandler:
    def __init__(self):
        self.status_code = None
        self.headers = []
        self.wfile = io.BytesIO()

    def send_response(self, status):
        self.status_code = status

    def send_header(self, key, value):
        self.headers.append((key, value))

    def end_headers(self):
        return None


def _invoke_files_list(project_root):
    handler = _FakeHandler()
    with mock.patch.object(state, "get_active_project_root", return_value=project_root):
        handled = _get_files_list(handler)
    assert handled is True
    assert handler.status_code == 200
    return json.loads(handler.wfile.getvalue().decode("utf-8"))


def test_hidden_only_directory_is_listed_for_explorer():
    with tempfile.TemporaryDirectory() as temp_dir:
        os.makedirs(os.path.join(temp_dir, "TESTING"), exist_ok=True)
        os.makedirs(os.path.join(temp_dir, "nested", "ghost"), exist_ok=True)
        os.makedirs(os.path.join(temp_dir, "visible"), exist_ok=True)

        with open(os.path.join(temp_dir, "TESTING", ".keep"), "w", encoding="utf-8") as handle:
            handle.write("anchor")
        with open(os.path.join(temp_dir, "nested", "ghost", ".gitkeep"), "w", encoding="utf-8") as handle:
            handle.write("anchor")
        with open(os.path.join(temp_dir, "visible", "note.txt"), "w", encoding="utf-8") as handle:
            handle.write("hello")

        payload = _invoke_files_list(temp_dir)

        assert "TESTING/" in payload
        assert "nested/ghost/" in payload
        assert "visible/note.txt" in payload
        assert "TESTING/.keep" not in payload
        assert "nested/ghost/.gitkeep" not in payload
