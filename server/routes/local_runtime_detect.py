"""local_runtime_detect.py -- the local-runtime classification probe (Epic B B6-a2).

    POST /api/engine-rebuild/local-runtimes/detect   {base_url?}

Classifies a local LLM runtime by RESPONSE SHAPE against fixed well-known
suffixes: an Ollama-shaped ``GET /api/tags`` answer classifies ``ollama``; else a
``GET /v1/models`` answer classifies ``lmstudio`` (only on the LM Studio default
port) or the generic ``openai_compat``. With no ``base_url`` the two default
runtime ports are probed CONCURRENTLY (zero-typing happy path); with a ``base_url``
that single operator-supplied endpoint is probed. The route is DATA-ONLY: an
unreachable candidate is silently absent from ``runtimes`` and response bodies are
never echoed into errors or logs -- the add-flow UI words the empty case.

This module is the THIN BRIDGE per sec-9 layering (validation + output only);
the probe's network I/O, concurrency, and shape mapping live in the service
module ``server/engine_rebuild/capabilities/local_probe.py`` (the a2 CQ
extraction, mirroring detection.py behind agent_key_detect).

THE SAFETY ARGUMENT (spec Sec 4 -- NOT the SSRF guard, which deliberately does
not apply here):

  OPERATOR-INPUT INVARIANT (BINDING): the ``base_url`` reaching this probe is
  FIRST-PARTY OPERATOR INPUT -- typed into the add flow or already durable in the
  operator's own roster. It is NEVER populated from an untrusted or laundered
  source (imported preset, project-file content, agent/model-authored roster
  write, MCP payload). Local runtimes REQUIRE loopback/LAN reachability, which is
  exactly what ``validate_outbound_url`` (the SSRF guard on the MODEL-accessible
  fetch path) forbids; the two paths stay disjoint by construction and this route
  never accepts model-authored input.

  ADR-049 ESCALATION RULE: if any FUTURE feature can write ``base_url`` from an
  untrusted or laundered-untrusted source, that feature enters the ADR-049
  untrusted-input -> egress class and takes mandatory Full SDD + its own guard
  design -- it does NOT inherit this route's operator-input clearance. A source
  tripwire pins this route's call sites to the add-flow/roster path.

  PROBE GUARDRAILS (the actual bounds, all in code + tripwired): GET-only;
  redirects NOT followed; short per-request timeouts; a fixed two-suffix allowlist
  (the path is bounded; the host is the operator's choice by design). Response
  bodies are shape-classified and mined for model-id/display strings only, through
  the SAME single sanitizer detect-key uses.
"""
from __future__ import annotations

import asyncio

from server.routes.handler_utils import (
    read_json_body, send_json_response, send_json_error,
)
from server.engine_rebuild.capabilities.local_probe import detect_runtimes


def _handle_detect(handler) -> bool:
    body = read_json_body(handler)
    if body is None:
        return True  # read_json_body already sent a 400
    if not isinstance(body, dict):
        send_json_error(handler, "Body must be a JSON object", status=400)
        return True
    base_url = body.get("base_url")
    if base_url is not None and not isinstance(base_url, str):
        send_json_error(handler, "'base_url' must be a string", status=400)
        return True
    runtimes = asyncio.run(detect_runtimes(base_url or None))
    send_json_response(handler, {"runtimes": runtimes})
    return True


def handle_post(handler, path) -> bool:
    if path == "/api/engine-rebuild/local-runtimes/detect":
        return _handle_detect(handler)
    return False
