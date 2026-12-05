"""Capability-resolution layer (Epic B spine). Public surface only."""
from server.engine_rebuild.capabilities.profile import (
    AXIS_CLASSES, AxisClass, CapabilityProfile, Layer,
)
from server.engine_rebuild.capabilities.resolver import resolve

__all__ = ["AXIS_CLASSES", "AxisClass", "CapabilityProfile", "Layer", "resolve"]
