"""Confinement floor package (ADR-057).

The capability boundary under the classifier stack: bounds what an action CAN DO
(reach jail, egress lock, secret-path denial) so a misclassified action is a
CONTAINED failure, not a catastrophic one. T0 ships the secret-path denylist;
the reach jail, egress lock, and chokepoint land in later tranches.

Public surface (kept deliberately small — anti-monolith):
    is_secret_path(resolved_path) -> bool
    SecretPathClassifier            (the reusable object form)
    resolve_effects(tool_name, tool_input, working_dir) -> EffectSet
    EffectSet, Effect               (the T1-a pure-resolution contract; A3 input)
    GrantStore                      (the T1-b reach-axis grant model)
    location_verdict, pointed_paths (the T1-b reach axis 2 verdict + interim matcher)
    EgressPolicy                    (the T1-d egress host allowlist verdict)
    scrubbed_child_env              (the T1-d2 secret-scrubbed subprocess env)
"""
from server.engine_rebuild.confinement.child_env import scrubbed_child_env
from server.engine_rebuild.confinement.effects import (
    Effect,
    EffectSet,
    resolve_effects,
)
from server.engine_rebuild.confinement.egress import EgressPolicy
from server.engine_rebuild.confinement.grant_store import GrantStore
from server.engine_rebuild.confinement.reach import location_verdict, pointed_paths
from server.engine_rebuild.confinement.secret_paths import (
    SecretPathClassifier,
    is_secret_path,
)

__all__ = [
    "is_secret_path",
    "SecretPathClassifier",
    "resolve_effects",
    "EffectSet",
    "Effect",
    "GrantStore",
    "location_verdict",
    "pointed_paths",
    "EgressPolicy",
    "scrubbed_child_env",
]
