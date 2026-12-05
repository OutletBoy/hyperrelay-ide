"""Azure OpenAI -- endpoint normalisation, the deployments listing, and the chat
base URL that routes an Azure deployment through the EXISTING ``openai``
provider path (plan decision 13: never a new bridge).

Docs read 2026-09-22 (Microsoft Learn, "Azure OpenAI v1 API" + the v1 REST
reference):

* the v1 chat surface is ``https://<resource>.openai.azure.com/openai/v1/``;
  ``/responses`` and ``/chat/completions`` hang off it, which is the exact
  shape ``responses_stream`` already calls (``{base_url}/responses``) -- the
  relay's AZURE-1 seat runs this path live today;
* ``api-version`` is an OPTIONAL query parameter on v1 (``v1`` when absent;
  ``preview`` for preview features). When the user sets one it rides the base
  URL's query string and the bridge keeps it on the request;
* an API key is accepted either in the ``api-key`` header or in the
  ``Authorization`` header -- the bridge's existing ``Bearer`` form is valid.

Deployments: the only DOCUMENTED deployments list today is the MANAGEMENT
plane (``management.azure.com/.../accounts/{name}/deployments``), which needs a
Microsoft Entra token, subscription and resource group -- an API key cannot
call it. The data-plane ``GET {endpoint}/openai/deployments`` belongs to the
retired ``2022-12-01`` data-plane contract (INFERRED from that contract; not
on a current page). It is tried with the key; any failure degrades to the
typed deployment name, labelled "typed, not verified" by the client. A
failure here is never fatal.

Endpoint hygiene: the server makes this call on the user's behalf, so the
endpoint is restricted to https on an Azure OpenAI host suffix. An arbitrary
URL would let the browser point the server at any address (loopback, cloud
metadata) carrying a key header.
"""
from __future__ import annotations

from typing import Any
from urllib.parse import quote, urlsplit

import httpx

from server.engine_rebuild.capabilities.shared_tls import shared_tls
from server.engine_rebuild.capabilities.roster_listing import AZURE_HOST_SUFFIXES

DEPLOYMENTS_API_VERSION = "2022-12-01"
_TIMEOUT = 15.0


class AzureEndpointError(ValueError):
    """The endpoint is not an https Azure OpenAI resource address."""


def normalize_endpoint(raw: str) -> str:
    """``https://<resource>.openai.azure.com`` from whatever the user pasted
    (a trailing ``/``, ``/openai``, ``/openai/v1/`` are all accepted)."""
    text = (raw or "").strip()
    if not text:
        raise AzureEndpointError("Enter your Azure OpenAI endpoint.")
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https":
        raise AzureEndpointError("The endpoint must start with https://.")
    if not any(host.endswith(sfx) for sfx in AZURE_HOST_SUFFIXES):
        raise AzureEndpointError(
            "That does not look like an Azure OpenAI endpoint. It ends in "
            ".openai.azure.com (or .cognitiveservices.azure.com).")
    port = f":{parts.port}" if parts.port else ""
    return f"https://{host}{port}"


def normalize_api_version(raw: str | None) -> str:
    """The user's api-version, or '' (the v1 default applies)."""
    text = (raw or "").strip()
    if len(text) > 40 or any(c.isspace() for c in text):
        raise AzureEndpointError("The API version should look like v1 or preview.")
    return text


def chat_base_url(endpoint: str, api_version: str = "") -> str:
    """The base URL an Azure agent record stores (provider ``openai``)."""
    base = f"{normalize_endpoint(endpoint)}/openai/v1"
    version = normalize_api_version(api_version)
    return f"{base}?api-version={quote(version, safe='')}" if version else base


def map_deployments(raw: Any) -> list[dict[str, str]]:
    """``{"data": [{"id", "model"}]}`` -> ``[{"deployment", "model"}]``.
    Reject-per-entry, never crash on a malformed body."""
    rows = raw.get("data") if isinstance(raw, dict) else None
    out: list[dict[str, str]] = []
    for entry in rows if isinstance(rows, list) else []:
        if not isinstance(entry, dict):
            continue
        name = entry.get("id")
        if not isinstance(name, str) or not name.strip():
            continue
        model = entry.get("model")
        out.append({"deployment": name.strip(),
                    "model": model.strip() if isinstance(model, str) else ""})
    return out


async def list_deployments(endpoint: str, api_key: str,
                           client: httpx.AsyncClient | None = None,
                           ) -> list[dict[str, str]]:
    """Deployments on the resource. RAISES on a transport or HTTP failure so the
    route can report the failure class; the key travels only in the header."""
    url = (f"{normalize_endpoint(endpoint)}/openai/deployments"
           f"?api-version={DEPLOYMENTS_API_VERSION}")
    headers = {"api-key": api_key}
    if client is None:
        async with httpx.AsyncClient(verify=shared_tls(), timeout=_TIMEOUT) as own:
            resp = await own.get(url, headers=headers)
    else:
        resp = await client.get(url, headers=headers)
    resp.raise_for_status()
    return map_deployments(resp.json())
