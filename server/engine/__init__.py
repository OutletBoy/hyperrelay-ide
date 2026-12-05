"""
HyperRelay Engine Module - Phase 0 Isolation
=============================================
Async execution logic. Imports from server/core/ only.
May import from server.session_memory, server.checkpoint_engine (existing modules).

This module contains:
- loop.py: AgentLoop (Cognitive Engine)
- tools.py: ToolExecutor (Transactional wrapper)
- events.py: EventBus (Real-time SSE pipeline)
- context.py: ContextAggregator (RAG + IDE state)
- multimodal.py: MultimodalProcessor (Vision + Deep Search)
- diagnostics.py: LinterLoop (Self-healing)

Author: HyperRelay Architect
Phase: 7 (The Final 1% - Self-Healing & Voice)
"""

from .loop import AgentLoop, TickResult, LLMResponse, create_agent_loop
from .tools import ToolExecutor, ToolType, create_tool_executor
from .events import EventBus, EventType, Event, EventBusIntegration, get_event_bus
from .context import ContextAggregator, ContextVector, create_context_aggregator
from .multimodal import (
    MultimodalProcessor, MultimodalMessage, ImageContent, TextContent,
    CodebaseSearcher, create_multimodal_processor, create_codebase_searcher
)
from .diagnostics import (
    LinterLoop, LintResult, Diagnostic, DiagnosticSeverity,
    AudioFeedback, create_linter_loop, create_audio_feedback
)
from .routes import (
    AgentRouteHandler, AgentRequest, SSEEvent, FeatureFlags,
    create_route_handler, get_feature_flags
)
from .llm_bridge import (
    LLMBridge, LLMProvider, LLMMessage, LLMRequest, LLMResponse, AgentConfig,
    create_llm_bridge, create_llm_callback
)
from .lsp import (
    LSPEngine, Symbol, SymbolType, Location, Reference, RefactorPlan,
    PythonAnalyzer, create_lsp_engine
)
from .identity import (
    CompiledIdentityBlock, IdentityCompilationCache, IdentityFileRef,
    build_identity_file_refs, compile_identity_payload, load_profile_registry
)
from .heartbeat import (
    HeartbeatService,
    HeartbeatV2Config,
    get_heartbeat_service,
    reset_heartbeat_service_cache,
)
from .security import (
    ActionFinding,
    ActionFindingSeverity,
    ActionScanDecision,
    ActionScanRequest,
    ActionScanVerdict,
    ActionScanner,
    ActionScannerPolicy,
    PROMPT_INJECTION_POLICY_VERSION,
    PromptFragment,
    PromptFragmentSourceKind,
    PromptFragmentTrustLevel,
    PromptFragmentVerdict,
    PromptHandlingAction,
    PromptInjectionFinding,
    PromptInjectionFirewall,
    PromptInjectionSeverity,
    PromptScanReport,
    SanitizedPromptFragment,
    default_action_scanner_policy,
)

__all__ = [
    # Phase 2: Cognitive Loop
    'AgentLoop',
    'TickResult', 
    'LLMResponse',
    'create_agent_loop',
    # Phase 3: Tool Executor
    'ToolExecutor',
    'ToolType',
    'create_tool_executor',
    # Phase 4: Event Bus
    'EventBus',
    'EventType',
    'Event',
    'EventBusIntegration',
    'get_event_bus',
    # Phase 5: Context Aggregator
    'ContextAggregator',
    'ContextVector',
    'create_context_aggregator',
    # Phase 6: Multimodal & Deep Search
    'MultimodalProcessor',
    'MultimodalMessage',
    'ImageContent',
    'TextContent',
    'CodebaseSearcher',
    'create_multimodal_processor',
    'create_codebase_searcher',
    # Phase 7: Self-Healing & Voice
    'LinterLoop',
    'LintResult',
    'Diagnostic',
    'DiagnosticSeverity',
    'AudioFeedback',
    'create_linter_loop',
    'create_audio_feedback',
    # Phase 8: Route Handlers (Switch-Over)
    'AgentRouteHandler',
    'AgentRequest',
    'SSEEvent',
    'FeatureFlags',
    'create_route_handler',
    'get_feature_flags',
    # Phase 9: Code Intelligence (LSP)
    'LSPEngine',
    'Symbol',
    'SymbolType',
    'Location',
    'Reference',
    'RefactorPlan',
    'PythonAnalyzer',
    'create_lsp_engine',
    # Phase A: LLM Bridge Integration
    'LLMBridge',
    'LLMProvider',
    'LLMMessage',
    'LLMRequest',
    'LLMResponse',
    'AgentConfig',
    'create_llm_bridge',
    'create_llm_callback',
    # T3 Phase 1: Identity Substrate
    'CompiledIdentityBlock',
    'IdentityCompilationCache',
    'IdentityFileRef',
    'build_identity_file_refs',
    'compile_identity_payload',
    'load_profile_registry',
    # T3: Heartbeat V2
    'HeartbeatService',
    'HeartbeatV2Config',
    'get_heartbeat_service',
    'reset_heartbeat_service_cache',
    # T2.1: Auto-mode scanner
    'ActionFinding',
    'ActionFindingSeverity',
    'ActionScanDecision',
    'ActionScanRequest',
    'ActionScanVerdict',
    'ActionScanner',
    'ActionScannerPolicy',
    'default_action_scanner_policy',
    # T2.3: Prompt injection firewall
    'PromptFragment',
    'PromptFragmentSourceKind',
    'PromptFragmentTrustLevel',
    'PromptFragmentVerdict',
    'PromptHandlingAction',
    'PromptInjectionFinding',
    'PromptInjectionFirewall',
    'PromptInjectionSeverity',
    'PromptScanReport',
    'SanitizedPromptFragment',
    'PROMPT_INJECTION_POLICY_VERSION',
]
