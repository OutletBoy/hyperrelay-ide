"""providers/ -- Native web-search handlers for the Rebuild engine.

Each provider exposes a single handler callable that receives a query
string + ToolContext and returns a `WebSearchResult`. Handlers are
registered into `tools.web_search._PROVIDER_HANDLERS` at import time
so the dispatch shell can route queries by the active session's
provider without ad-hoc wiring.
"""
