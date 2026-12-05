"""
Web Search Engine for HyperRelay (Phase 5)
Uses Tavily API for real-time web search capabilities.
"""

import os
import json
from typing import Optional

# Lazy import to avoid breaking the server if tavily isn't installed
TavilyClient = None


def _get_tavily_client():
    """Lazily import TavilyClient to avoid import errors if not installed."""
    global TavilyClient
    if TavilyClient is None:
        try:
            from tavily import TavilyClient as TC
            TavilyClient = TC
        except ImportError:
            return None
    return TavilyClient


class WebSearchEngine:
    """
    Web search engine using Tavily API.
    Loads API key from config and provides search functionality.
    """
    
    def __init__(self, config_path: Optional[str] = None):
        """
        Initialize the web search engine.
        
        Args:
            config_path: Path to relay/config.json. If None, uses default.
        """
        self.api_key: Optional[str] = None
        self.config_path = config_path or self._get_default_config_path()
        self._load_api_key()
    
    def _get_default_config_path(self) -> str:
        """Get the default config path relative to this file."""
        server_dir = os.path.dirname(os.path.abspath(__file__))
        project_dir = os.path.dirname(server_dir)
        return os.path.join(project_dir, 'relay', 'config.json')
    
    def _load_api_key(self) -> None:
        """Load the Tavily API key from config."""
        try:
            if os.path.exists(self.config_path):
                with open(self.config_path, 'r', encoding='utf-8-sig') as f:
                    config = json.load(f)
                    # Look in tools section first, then fallback to external_ai
                    tools = config.get('tools', {})
                    self.api_key = tools.get('tavily_api_key', '')
                    
                    if not self.api_key:
                        # Fallback: check if it's under external_ai
                        external = config.get('external_ai', {})
                        self.api_key = external.get('tavily_api_key', '')
        except Exception as e:
            print(f"[WebSearchEngine] Error loading config: {e}")
            self.api_key = None
    
    def reload_config(self) -> None:
        """Reload the API key from config (useful after settings change)."""
        self._load_api_key()
    
    def is_available(self) -> bool:
        """Check if web search is available (API key configured and tavily installed)."""
        return bool(self.api_key) and _get_tavily_client() is not None
    
    def perform_search(self, query: str, max_results: int = 3) -> str:
        """
        Perform a web search using Tavily API.
        
        Args:
            query: The search query string.
            max_results: Maximum number of results to return (default 3).
            
        Returns:
            A formatted string with search results, or an error message.
        """
        # Auto-reload config to pick up any new API key without server restart
        self._load_api_key()
        
        # Check if tavily is installed
        TC = _get_tavily_client()
        if TC is None:
            return "[System: Web search failed. The 'tavily-python' package is not installed. Run: pip install tavily-python]"
        
        # Check for API key
        if not self.api_key:
            return "[System: Web search failed. No Tavily API Key configured. Please add your API key in Settings > Tools.]"
        
        try:
            # Initialize client and perform search
            client = TC(api_key=self.api_key)
            response = client.search(
                query=query,
                search_depth="basic",
                max_results=max_results
            )
            
            # Format results
            results = response.get('results', [])
            if not results:
                return f"[System: Web search for '{query}' returned no results.]"
            
            formatted = f"[System: Web search results for '{query}']\n\n"
            for i, result in enumerate(results, 1):
                title = result.get('title', 'No title')
                url = result.get('url', '')
                content = result.get('content', '')
                
                # Truncate content if too long
                if len(content) > 500:
                    content = content[:500] + "..."
                
                formatted += f"[Result {i}]\n"
                formatted += f"Title: {title}\n"
                formatted += f"URL: {url}\n"
                formatted += f"Content: {content}\n\n"
            
            return formatted.strip()
            
        except Exception as e:
            error_msg = str(e)
            if "Invalid API key" in error_msg or "Unauthorized" in error_msg:
                return "[System: Web search failed. Invalid Tavily API Key. Please check your API key in Settings.]"
            return f"[System: Web search failed. Error: {error_msg}]"


# Singleton instance for use across the server
_search_engine: Optional[WebSearchEngine] = None


def get_search_engine() -> WebSearchEngine:
    """Get or create the singleton WebSearchEngine instance."""
    global _search_engine
    if _search_engine is None:
        _search_engine = WebSearchEngine()
    return _search_engine


def reload_search_engine() -> None:
    """Reload the search engine config (call after settings change)."""
    global _search_engine
    if _search_engine is not None:
        _search_engine.reload_config()


# Quick test
if __name__ == "__main__":
    engine = WebSearchEngine()
    print(f"API Key configured: {bool(engine.api_key)}")
    print(f"Tavily available: {engine.is_available()}")
    
    if engine.is_available():
        print("\nTesting search...")
        result = engine.perform_search("Python asyncio tutorial", max_results=2)
        print(result)
    else:
        print("\nSearch not available - check API key or install tavily-python")
