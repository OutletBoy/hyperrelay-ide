from server.engine.heartbeat.heartbeat_service import get_heartbeat_service
from server.routes.chat_helpers import resolve_chat_for_session


def record_heartbeat_staging_accept(
    *,
    project_root: str,
    relay_dir: str,
    chats_dir: str,
    route_handler_factory,
    session_id: str,
    chat_file: str,
    accepted_records,
):
    if not accepted_records:
        return
    heartbeat_service = get_heartbeat_service(
        project_root=project_root,
        relay_dir=relay_dir,
        chats_dir=chats_dir,
        route_handler_factory=route_handler_factory,
    )
    heartbeat_service.record_staging_accept(
        session_id=session_id,
        chat_file=chat_file or resolve_chat_for_session(session_id) or "",
        accepted_records=list(accepted_records),
    )
