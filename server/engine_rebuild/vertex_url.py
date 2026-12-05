"""
Rebuild Engine -- the one Vertex URL builder (argonglobal)
==========================================================
Every per-model Vertex call builds its URL here: the chat stream
(``vertex_stream``), Google Search grounding (``providers/gemini_grounding``),
the reviewer (``confinement/a3_client``), the save-time probe
(``routes/agent_probe``) and the free count check
(``capabilities/adapters/google.count_tokens_probe``).

The default is Google's global region (vertexglobal): a model with no
manifest ``vertex_location`` row goes to
``v1/projects/<p>/locations/global/...`` whenever a Google Cloud project is
known, so a model Google ships tomorrow works without a row. With no project
the project-less URL is the only one possible; Google serves it from its
default region (us-central1). A row is the exception, read from the
record-less capability view (``model_router.get_model_config``) so no saved
per-agent override can move a request: ``global`` (Gemini 4 Argon, measured
2026-10-25) needs a project and is refused without one;
``us-central1-default`` keeps the project-less URL for a model Google serves
only there.

No single-region location is accepted until its regional host name is
measured (plan fold A5), so any value outside ``MEASURED_LOCATIONS`` is
refused before a call is made. The ``us`` and ``eu`` multi-regions are
accepted (vertexpriority P7) with the hosts Google's locations page names
(``aiplatform.us.rep.googleapis.com`` / ``aiplatform.eu.rep.googleapis.com``,
read 2026-11-18): Priority PayGo serves global, us and eu. A call bound for
global goes to one of them when the region setting ``vertex.location`` names
it and the model's own row lists it (``vertex_priority.chosen_location``),
so the IDE and the loop's headless seats build the same URL.

The project comes from the caller -- the agent record or the request,
whichever carries the key -- and from nowhere else (slice B removed the
temporary environment switch, plan round 5 answer 2-3). A bad project is
refused for every model, before any call.

Plans: docs/PLANS/rebuild-engine/2026-10-25-argonglobal-argon-on-vertex-in-the-global-region.md,
docs/PLANS/rebuild-engine/2026-11-17-vertexglobal-every-vertex-model-goes-to-the-global-region.md,
docs/PLANS/rebuild-engine/2026-11-18-vertexpriority-a-low-tier-project-still-gets-served.md
"""
from __future__ import annotations

import re
from urllib.parse import urlparse

HOST = "https://aiplatform.googleapis.com"
_HOST_NAME = urlparse(HOST).hostname
MODEL_PREFIX = "publishers/google/models/"
_API = HOST + "/v1/"

# A row value: Google serves this model only from its default region, so it
# keeps the project-less URL even when a project is known (vertexglobal G2).
DEFAULT_REGION = "us-central1-default"
# The locations a row may name: measured ones only (fold A5).
MEASURED_LOCATIONS = frozenset({"global", DEFAULT_REGION, "us", "eu"})
# The multi-regions' own hosts (Google's locations page, read 2026-11-18).
REGIONAL_HOSTS = {"us": "https://aiplatform.us.rep.googleapis.com",
                  "eu": "https://aiplatform.eu.rep.googleapis.com"}
_REGIONAL_HOST_NAMES = frozenset(urlparse(h).hostname for h in REGIONAL_HOSTS.values())
_LOCATION_SHAPE = re.compile(r"^[a-z0-9-]+$")
# Google's project-id shape: 6-30 characters, a lower-case letter first,
# then letters, digits and hyphens, no trailing hyphen. A project NUMBER is
# refused: it has the shape of the loop's key fingerprints (round 3 fold 4).
_PROJECT_ID = re.compile(r"^[a-z][a-z0-9-]{4,28}[a-z0-9]$")
_MAX_RAW_PROJECT = 200

PROJECT_NUMBER_MESSAGE = (
    "Use your Google Cloud project ID (the name with letters, shown in the "
    "console's project picker), not the project number."
)
PROJECT_SHAPE_MESSAGE = (
    "That is not a Google Cloud project ID. A project ID is 6 to 30 "
    "lower-case letters, digits and hyphens, starting with a letter; find "
    "it in the console's project picker."
)


class VertexRouteError(ValueError):
    """A Vertex request that cannot be built; raised before any call.

    ``message`` is plain words for the person; ``code`` is stable for
    callers that sort errors."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def bare_model_id(model_id: str) -> str:
    """``publishers/google/models/x`` -> ``x``; any other id unchanged."""
    model_id = (model_id or "").strip()
    if model_id.startswith(MODEL_PREFIX):
        return model_id[len(MODEL_PREFIX):]
    return model_id


_REGION_PREFIX = re.compile(r"^[a-z0-9-]+-$")


def is_vertex_address(base_url: str) -> bool:
    """True when a saved endpoint address points at a Vertex host: the global
    one or a regional ``<region>-aiplatform.googleapis.com`` (any case; a
    hand-saved record may carry either)."""
    try:
        host = (urlparse((base_url or "").strip()).hostname or "").rstrip(".")
    except ValueError:
        return False
    if host == _HOST_NAME or host in _REGIONAL_HOST_NAMES:
        return True
    return host.endswith(_HOST_NAME) and bool(
        _REGION_PREFIX.match(host[:-len(_HOST_NAME)]))


def clean_project(raw) -> str:
    """A project id trimmed and lower-cased, ``""`` when none was given.

    Raises :class:`VertexRouteError` for a project number or any other
    shape, so a bad value is never sent."""
    if raw is None:
        return ""
    if not isinstance(raw, str):
        raise VertexRouteError("vertex_project_invalid", PROJECT_SHAPE_MESSAGE)
    value = raw.strip().lower()
    if not value:
        return ""
    if len(value) > _MAX_RAW_PROJECT or not value.isascii():
        raise VertexRouteError("vertex_project_invalid", PROJECT_SHAPE_MESSAGE)
    if value.isdigit():
        raise VertexRouteError("vertex_project_number", PROJECT_NUMBER_MESSAGE)
    if not _PROJECT_ID.match(value):
        raise VertexRouteError("vertex_project_invalid", PROJECT_SHAPE_MESSAGE)
    return value


def model_location(model_id: str) -> str:
    """Where Google serves *model_id* (``""`` = no location row), read from
    the record-less capability view: either spelling of the id, never a
    saved override."""
    from server.engine_rebuild.model_router import get_model_config  # local: no cycle
    if not (model_id or "").strip():
        return ""
    return get_model_config(model_id.strip()).vertex_location or ""


def model_display(model_id: str) -> str:
    """The model's display name, else its bare id (for plain messages)."""
    from server.engine_rebuild.capabilities import resolve  # local: no cycle
    try:
        name = resolve(model_id, {"provider": "vertex", "model": model_id}).display_name
    except Exception:  # noqa: BLE001 -- a message never fails a request
        name = ""
    return name or bare_model_id(model_id)


def _checked_location(location: str, model_id: str) -> str:
    if not isinstance(location, str) or not _LOCATION_SHAPE.match(location) \
            or location not in MEASURED_LOCATIONS:
        raise VertexRouteError(
            "vertex_location_unsupported",
            f"{model_display(model_id)} is listed as served in a Google Cloud "
            "region HyperRelay cannot reach yet, so nothing was sent.",
        )
    return location


def project_needed_message(model_id: str, location: str) -> str:
    """The plain refusal for a located model with no project."""
    return (
        f"{model_display(model_id)} runs in Google's {location} region, which "
        "needs your Google Cloud project -- add it in this agent's settings."
    )


def model_url(model_id: str, *, project: str = "", location: str | None = None) -> str:
    """The Vertex URL for one model (no ``:method`` suffix).

    ``location`` defaults to the manifest's; pass the ``ModelConfig``'s
    ``vertex_location`` when the caller already holds it (``""`` = no row).
    A model with no row goes to the global region when a project is given,
    else to the project-less URL; ``DEFAULT_REGION`` always keeps the
    project-less URL. A global call follows the region setting to a
    multi-region the model's own row lists (vertexpriority P7), on that
    region's own host. A bad project raises for every model."""
    bare = bare_model_id(model_id)
    where = model_location(model_id) if location is None else location
    chosen = clean_project(project)
    if not where:
        where = "global" if chosen else ""
    if not where or where == DEFAULT_REGION:
        return f"{_API}{MODEL_PREFIX}{bare}"
    if where == "global":
        from server.engine_rebuild.vertex_priority import chosen_location  # local: no cycle
        where = chosen_location(model_id, where)
    where = _checked_location(where, model_id)
    if not chosen:
        raise VertexRouteError(
            "vertex_project_needed", project_needed_message(model_id, where))
    api = REGIONAL_HOSTS.get(where, HOST) + "/v1/"
    return f"{api}projects/{chosen}/locations/{where}/{MODEL_PREFIX}{bare}"


def method_url(model_id: str, method: str, *, project: str = "",
               location: str | None = None) -> str:
    """``model_url(...)`` plus ``:<method>`` (generateContent, countTokens...)."""
    return f"{model_url(model_id, project=project, location=location)}:{method}"


def route_of(url: str) -> tuple[str, str]:
    """``(project, location)`` named in a Vertex URL, ``("", "")`` when the
    URL names none (for error messages)."""
    match = re.search(r"/projects/([^/]+)/locations/([^/]+)/", url or "")
    return (match.group(1), match.group(2)) if match else ("", "")
