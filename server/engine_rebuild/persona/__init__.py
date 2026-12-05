"""
persona (part b1) -- the person's personas, roles and personalities, as files they own
======================================================================================
places.py    the persona home (default ~/HyperRelay/, never inside the IDE or relay
             folder), its folders, the project layer, which persona each profile uses
store.py     a persona: its folder and persona.json; list, read, create (blank or
             Copy from), duplicate, rename, delete to the trash and its Undo
parts.py     each part own / shared / copy, Make it its own, the usual setup, Repair,
             the Dreams append under the file's lock, and the readers' follow
library.py   the roles and personalities, one .md each: built-in (read only), the
             person's own, the project's
migrate.py   the move of today's files, with a backup, a journal, resume and Undo
builtin_roles/  the four built-in roles that ship with the IDE (read only)

Routes: server/routes/persona.py (``/api/persona/...``, person-only).
Guides: docs/Master-Project-Guide/rebuild/backend/prompt/persona-store.md and
docs/Master-Project-Guide/rebuild/backend/routes/persona.md.
"""

from server.engine_rebuild.persona.places import (
    PersonaRefused,
    bind,
    bound_persona,
    check_home,
    ensure_home,
    folder_paths,
    home,
    set_home,
)
from server.engine_rebuild.persona.store import (
    create_persona,
    delete_persona,
    duplicate_persona,
    get_persona,
    list_personas,
    rename_persona,
    undo_delete,
)
from server.engine_rebuild.persona.parts import (
    append_dreams,
    copy_part,
    make_own,
    persona_diary_folder,
    persona_doc_path,
    repair_persona,
    set_part,
    set_usual,
    undo_copy,
    undo_make_own,
)

__all__ = [
    "PersonaRefused", "bind", "bound_persona", "check_home", "ensure_home", "home",
    "folder_paths", "set_home",
    "create_persona", "delete_persona", "duplicate_persona", "get_persona",
    "list_personas", "rename_persona", "undo_delete",
    "append_dreams", "make_own", "persona_diary_folder", "persona_doc_path",
    "repair_persona", "set_part", "set_usual", "undo_make_own",
    "copy_part", "undo_copy",
]
