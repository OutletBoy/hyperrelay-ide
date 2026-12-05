"""The AI's make-up: the five layers a profile is built from (aimakeup).

model.py     the Makeup object and its never-raising reader
store.py     soul.md / dreams.md per profile, the AI's last edit of each and its
             Undo (b1), and the personality library
prompts.py   the person's own system prompts library (b1)
resolve.py   the one read order: chat > seat (override on) > profile > default (b1)
sections.py  the prompt sections and what a replaced system prompt keeps
diary.py     the AI's diary: the switch, the person's folder, one page per day
             (never read back into a prompt; part c2; per profile since b1)

Guide: docs/Master-Project-Guide/rebuild/backend/prompt/makeup.md
"""

from server.engine_rebuild.makeup.model import (
    DEFAULT_MAKEUP,
    MAX_PROMPT_CHARS,
    LAYER_KEYS,
    PROMPT_MODES,
    Makeup,
    PersonalityLayer,
    PromptLayer,
    Switch,
    makeup_to_dict,
    parse_makeup,
    parse_partial,
)
from server.engine_rebuild.makeup.store import (
    BAD_PERSONALITY_ID_REFUSAL,
    DOC_KINDS,
    LIBRARY_UNREADABLE_REFUSAL,
    MAX_DOC_CHARS,
    NO_PROFILE_REFUSAL,
    MakeupRefused,
    PersonalityStore,
    doc_folder_name,
    read_doc,
    valid_id,
    write_doc,
)
from server.engine_rebuild.makeup.diary import (
    MAX_ENTRY_CHARS,
    any_diary_ready,
    append_entry,
    check_folder,
    diary_ready,
    has_own_diary,
    read_diary,
    set_diary,
)
from server.engine_rebuild.makeup.prompts import PromptStore
from server.engine_rebuild.makeup.resolve import effective_makeup, resolve_makeup
from server.engine_rebuild.makeup.sections import (
    REPLACE_DROP,
    REPLACE_KEEP,
    REPLACED_PROMPT_SECTION,
    unclassified_sections,
)

__all__ = [
    "DEFAULT_MAKEUP", "LAYER_KEYS", "MAX_PROMPT_CHARS", "PROMPT_MODES", "Makeup",
    "PersonalityLayer", "PromptLayer", "Switch", "makeup_to_dict", "parse_makeup",
    "parse_partial", "PromptStore", "effective_makeup", "resolve_makeup",
    "any_diary_ready", "has_own_diary",
    "BAD_PERSONALITY_ID_REFUSAL", "DOC_KINDS", "LIBRARY_UNREADABLE_REFUSAL",
    "MAX_DOC_CHARS", "NO_PROFILE_REFUSAL", "MakeupRefused", "PersonalityStore",
    "doc_folder_name", "read_doc", "valid_id", "write_doc",
    "REPLACE_DROP", "REPLACE_KEEP", "REPLACED_PROMPT_SECTION", "unclassified_sections",
    "MAX_ENTRY_CHARS", "append_entry", "check_folder", "diary_ready", "read_diary", "set_diary",
]
