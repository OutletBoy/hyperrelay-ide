import traceback

from server.engine.security import ActionScanRequest, ActionScanner
from server.routes.handler_utils import read_json_body, send_json_error, send_json_response
from server.routes.shared_state import state


def handle_get(handler, path, query):
    return False


def handle_post(handler, path):
    if path == "/api/security/evaluate":
        return _post_evaluate(handler)
    return False


def _post_evaluate(handler):
    try:
        data = read_json_body(handler)
        if data is None:
            return True
        request = ActionScanRequest.from_dict(data)
        if not request.tool_name:
            send_json_error(handler, "Missing tool_name", status=400)
            return True

        project_root = request.project_root or state.get_active_project_root()
        hydrated_request = ActionScanRequest(
            tool_name=request.tool_name,
            tool_params=dict(request.tool_params or {}),
            interaction_mode=request.interaction_mode,
            transport=request.transport,
            chat_id=request.chat_id,
            session_id=request.session_id,
            agent_id=request.agent_id,
            project_root=str(project_root or ""),
            active_terminal_cwd=request.active_terminal_cwd or state.active_terminal_cwd,
            auto_approve_requested=request.auto_approve_requested,
        )

        scanner = ActionScanner(state.relay_dir)
        verdict = scanner.evaluate(hydrated_request)
        send_json_response(
            handler,
            {
                "ok": True,
                "request": hydrated_request.to_dict(),
                "verdict": verdict.to_dict(),
                "policy_version": scanner.policy.version,
            },
        )
    except Exception as exc:
        traceback.print_exc()
        send_json_error(handler, str(exc), status=500)
    return True
