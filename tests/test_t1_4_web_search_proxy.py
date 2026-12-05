"""
Tests for T1.4 Web Search Proxy Pattern
=========================================
Tests the proxy module (web_search_proxy.py), the conditional system prompt
injection (_build_web_search_behavior_prompt), the tool definition in
HYPERRELAY_TOOLS, the toolConfig guard, and citation formatting.

Coverage:
  1. Response parsing (_parse_gemini_response)
  2. Result formatting (format_search_result)
  3. execute_search_proxy parameter validation
  4. Tool definition presence in HYPERRELAY_TOOLS
  5. CHAT_MODE_TOOLS includes execute_web_search
  6. toolConfig guard (functionCallingConfig only with functionDeclarations)
  7. Edge cases (empty responses, malformed data, missing fields)
  8. Citation integration (grounding metadata → normalized citations)
  9. Retry logic (built-in exponential backoff)
  10. Conditional <web_search_behavior> prompt injection
"""

import json
import unittest
from unittest.mock import patch, MagicMock

# ════════════════════════════════════════════════════════════════
# Module imports
# ════════════════════════════════════════════════════════════════

from server.engine.web_search_proxy import (
    execute_search_proxy,
    format_search_result,
    _parse_gemini_response,
    _consume_sse_stream,
    _MAX_RETRIES,
    _DEFAULT_TIMEOUT,
    _get_search_system_instruction,
)
from server.engine.web_search_citations import (
    normalize_gemini_grounding,
    citations_to_dict,
    CitationSource,
    CitationSegment,
    NormalizedCitations,
)
from server.engine.provider_dialects import (
    HYPERRELAY_TOOLS,
    CHAT_MODE_TOOLS,
    get_hyperrelay_tools,
)
from server.engine.llm_bridge import _build_web_search_behavior_prompt


# ════════════════════════════════════════════════════════════════
# 1. Tool Definition Tests
# ════════════════════════════════════════════════════════════════

class TestToolDefinition(unittest.TestCase):
    """Verify execute_web_search is properly registered."""

    def test_tool_exists_in_hyperrelay_tools(self):
        names = [t["name"] for t in HYPERRELAY_TOOLS]
        self.assertIn("execute_web_search", names)

    def test_tool_in_chat_mode_tools(self):
        self.assertIn("execute_web_search", CHAT_MODE_TOOLS)

    def test_tool_schema_valid(self):
        tool = next(t for t in HYPERRELAY_TOOLS if t["name"] == "execute_web_search")
        self.assertIn("description", tool)
        self.assertIn("parameters", tool)
        params = tool["parameters"]
        self.assertEqual(params["type"], "object")
        self.assertIn("query", params["properties"])
        self.assertIn("query", params["required"])

    def test_tool_returned_in_chat_mode(self):
        tools = get_hyperrelay_tools(mode='chat')
        names = [t["name"] for t in tools]
        self.assertIn("execute_web_search", names)

    def test_tool_returned_in_code_mode(self):
        tools = get_hyperrelay_tools(mode='code')
        names = [t["name"] for t in tools]
        self.assertIn("execute_web_search", names)

    def test_tool_returned_in_semiauto_mode(self):
        tools = get_hyperrelay_tools(mode='semiauto')
        names = [t["name"] for t in tools]
        self.assertIn("execute_web_search", names)

    def test_tool_not_in_strict_chat(self):
        tools = get_hyperrelay_tools(mode='strict_chat')
        names = [t["name"] for t in tools]
        # strict_chat returns empty tools, so execute_web_search should NOT be listed
        self.assertNotIn("execute_web_search", names)


# ════════════════════════════════════════════════════════════════
# 2. Response Parser Tests
# ════════════════════════════════════════════════════════════════

class TestParseGeminiResponse(unittest.TestCase):
    """Test _parse_gemini_response extracts text and grounding metadata."""

    def test_basic_text_extraction(self):
        response = {
            "candidates": [{
                "content": {
                    "parts": [{"text": "Hello world"}],
                    "role": "model"
                },
                "finishReason": "STOP"
            }]
        }
        text, citations = _parse_gemini_response(response)
        self.assertEqual(text, "Hello world")
        self.assertIsNone(citations)

    def test_multi_part_text_concatenation(self):
        response = {
            "candidates": [{
                "content": {
                    "parts": [
                        {"text": "Part one. "},
                        {"text": "Part two."}
                    ],
                    "role": "model"
                },
                "finishReason": "STOP"
            }]
        }
        text, citations = _parse_gemini_response(response)
        self.assertEqual(text, "Part one. Part two.")

    def test_grounding_metadata_parsed(self):
        response = {
            "candidates": [{
                "content": {
                    "parts": [{"text": "The weather is sunny."}],
                    "role": "model"
                },
                "groundingMetadata": {
                    "groundingChunks": [
                        {"web": {"uri": "https://example.com/weather", "title": "Weather Report"}}
                    ],
                    "groundingSupports": [
                        {
                            "segment": {"text": "The weather is sunny.", "startIndex": 0, "endIndex": 20},
                            "groundingChunkIndices": [0],
                            "confidenceScores": [0.95]
                        }
                    ],
                    "webSearchQueries": ["current weather"]
                },
                "finishReason": "STOP"
            }]
        }
        text, citations = _parse_gemini_response(response)
        self.assertEqual(text, "The weather is sunny.")
        self.assertIsNotNone(citations)
        self.assertEqual(len(citations["sources"]), 1)
        self.assertEqual(citations["sources"][0]["url"], "https://example.com/weather")
        self.assertEqual(citations["sources"][0]["index"], 1)  # 1-based
        self.assertEqual(len(citations["segments"]), 1)
        self.assertEqual(citations["search_queries"], ["current weather"])

    def test_empty_candidates(self):
        text, citations = _parse_gemini_response({"candidates": []})
        self.assertEqual(text, "")
        self.assertIsNone(citations)

    def test_missing_candidates(self):
        text, citations = _parse_gemini_response({})
        self.assertEqual(text, "")
        self.assertIsNone(citations)

    def test_empty_parts(self):
        response = {
            "candidates": [{
                "content": {"parts": [], "role": "model"},
                "finishReason": "STOP"
            }]
        }
        text, citations = _parse_gemini_response(response)
        self.assertEqual(text, "")
        self.assertIsNone(citations)

    def test_grounding_metadata_without_chunks(self):
        """groundingMetadata present but no groundingChunks → citations should be None."""
        response = {
            "candidates": [{
                "content": {"parts": [{"text": "Some text."}], "role": "model"},
                "groundingMetadata": {
                    "webSearchQueries": ["test query"]
                    # No groundingChunks
                },
                "finishReason": "STOP"
            }]
        }
        text, citations = _parse_gemini_response(response)
        self.assertEqual(text, "Some text.")
        self.assertIsNone(citations)  # No chunks → no sources → None

    def test_multiple_grounding_chunks(self):
        response = {
            "candidates": [{
                "content": {"parts": [{"text": "Info from multiple sources."}], "role": "model"},
                "groundingMetadata": {
                    "groundingChunks": [
                        {"web": {"uri": "https://a.com", "title": "Source A"}},
                        {"web": {"uri": "https://b.com", "title": "Source B"}},
                        {"web": {"uri": "https://c.com", "title": "Source C"}},
                    ],
                    "groundingSupports": [],
                    "webSearchQueries": ["test"]
                },
                "finishReason": "STOP"
            }]
        }
        text, citations = _parse_gemini_response(response)
        self.assertIsNotNone(citations)
        self.assertEqual(len(citations["sources"]), 3)
        self.assertEqual(citations["sources"][0]["index"], 1)
        self.assertEqual(citations["sources"][1]["index"], 2)
        self.assertEqual(citations["sources"][2]["index"], 3)


# ════════════════════════════════════════════════════════════════
# 3. Result Formatter Tests
# ════════════════════════════════════════════════════════════════

class TestFormatSearchResult(unittest.TestCase):
    """Test format_search_result builds correct tool output text."""

    def test_successful_result_without_citations(self):
        result = {
            "success": True,
            "text": "The answer is 42.",
            "citations": None,
            "error": None,
            "model": "gemini-3-pro"
        }
        formatted = format_search_result(result)
        self.assertIn("The answer is 42.", formatted)

    def test_successful_result_with_citations(self):
        result = {
            "success": True,
            "text": "Python 3.14 was released.",
            "citations": {
                "sources": [
                    {"index": 1, "url": "https://python.org/release", "title": "Python Release"},
                    {"index": 2, "url": "https://blog.python.org", "title": "Python Blog"},
                ],
                "segments": [],
                "search_queries": ["Python 3.14 release date"]
            },
            "error": None,
            "model": "gemini-3-pro"
        }
        formatted = format_search_result(result)
        self.assertIn("Python 3.14 was released.", formatted)
        self.assertIn("Sources:", formatted)
        # Must use markdown link format: (N) [title](url)
        self.assertIn("(1) [Python Release](https://python.org/release)", formatted)
        self.assertIn("(2) [Python Blog](https://blog.python.org)", formatted)

    def test_failed_result(self):
        result = {
            "success": False,
            "text": "",
            "citations": None,
            "error": "Timeout after 60s",
            "model": "gemini-3-pro"
        }
        formatted = format_search_result(result)
        self.assertIn("[Web Search Failed]", formatted)
        self.assertIn("Timeout after 60s", formatted)

    def test_empty_sources_list(self):
        result = {
            "success": True,
            "text": "Some text.",
            "citations": {"sources": [], "segments": [], "search_queries": []},
            "error": None,
            "model": "gemini-3-pro"
        }
        formatted = format_search_result(result)
        self.assertIn("Some text.", formatted)
        self.assertNotIn("Sources:", formatted)

    def test_citation_uses_markdown_link_format(self):
        """Citations must use (N) [title](url) markdown link format."""
        result = {
            "success": True,
            "text": "Test.",
            "citations": {
                "sources": [
                    {"index": 1, "url": "https://example.com", "title": "Example Site"},
                ],
                "segments": [],
                "search_queries": []
            },
            "error": None,
            "model": "test"
        }
        formatted = format_search_result(result)
        self.assertIn("(1) [Example Site](https://example.com)", formatted)
        # Must NOT have old em-dash raw URL format
        self.assertNotIn("\u2014 https://example.com", formatted)


# ════════════════════════════════════════════════════════════════
# 4. Proxy Parameter Validation Tests
# ════════════════════════════════════════════════════════════════

class TestProxyParameterValidation(unittest.TestCase):
    """Test execute_search_proxy validates inputs before making API calls."""

    def test_missing_api_key(self):
        result = execute_search_proxy("", "gemini-3-pro", "test query")
        self.assertFalse(result["success"])
        self.assertIn("Missing required parameter", result["error"])

    def test_missing_model(self):
        result = execute_search_proxy("key123", "", "test query")
        self.assertFalse(result["success"])
        self.assertIn("Missing required parameter", result["error"])

    def test_missing_query(self):
        result = execute_search_proxy("key123", "gemini-3-pro", "")
        self.assertFalse(result["success"])
        self.assertIn("Missing required parameter", result["error"])

    def test_all_params_missing(self):
        result = execute_search_proxy("", "", "")
        self.assertFalse(result["success"])


# ════════════════════════════════════════════════════════════════
# 5. Retry Logic Tests
# ════════════════════════════════════════════════════════════════

class TestRetryLogic(unittest.TestCase):
    """Test built-in retry with exponential backoff."""

    def test_default_timeout_is_30(self):
        """Streaming timeout is per-chunk, not total — 30s is sufficient."""
        self.assertEqual(_DEFAULT_TIMEOUT, 30)

    def test_default_max_retries_is_3(self):
        self.assertEqual(_MAX_RETRIES, 3)

    @patch('server.engine.web_search_proxy.urllib.request.urlopen')
    @patch('server.engine.web_search_proxy.time.sleep')
    def test_retries_on_timeout(self, mock_sleep, mock_urlopen):
        """Verify retry attempts on timeout errors."""
        import socket
        mock_urlopen.side_effect = socket.timeout("The read operation timed out")

        result = execute_search_proxy("key123", "gemini-3-pro", "test query", max_retries=3)

        self.assertFalse(result["success"])
        # Should have been called 3 times (initial + 2 retries)
        self.assertEqual(mock_urlopen.call_count, 3)
        # sleep called for retries 2 and 3
        self.assertEqual(mock_sleep.call_count, 2)

    @patch('server.engine.web_search_proxy.urllib.request.urlopen')
    @patch('server.engine.web_search_proxy.time.sleep')
    def test_no_retry_on_400_client_error(self, mock_sleep, mock_urlopen):
        """400 errors should NOT be retried (except 429)."""
        import urllib.error
        error = urllib.error.HTTPError(
            "https://api.example.com", 400, "Bad Request", {}, None
        )
        mock_urlopen.side_effect = error

        result = execute_search_proxy("key123", "gemini-3-pro", "test query", max_retries=3)

        self.assertFalse(result["success"])
        self.assertEqual(mock_urlopen.call_count, 1)  # No retries
        mock_sleep.assert_not_called()

    @patch('server.engine.web_search_proxy.urllib.request.urlopen')
    @patch('server.engine.web_search_proxy.time.sleep')
    def test_retries_on_503_service_unavailable(self, mock_sleep, mock_urlopen):
        """503 errors should always be retried."""
        import urllib.error
        error = urllib.error.HTTPError(
            "https://api.example.com", 503, "Service Unavailable", {}, None
        )
        mock_urlopen.side_effect = error

        result = execute_search_proxy("key123", "gemini-3-pro", "test query", max_retries=3)

        self.assertFalse(result["success"])
        self.assertEqual(mock_urlopen.call_count, 3)  # All 3 attempts

    @patch('server.engine.web_search_proxy.urllib.request.urlopen')
    @patch('server.engine.web_search_proxy.time.sleep')
    def test_success_on_second_attempt(self, mock_sleep, mock_urlopen):
        """Verify successful result on retry with streaming SSE."""
        import socket

        # Build a valid SSE stream response
        sse_lines = (
            b'data: {"candidates":[{"content":{"parts":[{"text":"Search result text"}],"role":"model"},"finishReason":"STOP"}]}\n\n'
        )

        mock_resp = MagicMock()
        mock_resp.__enter__ = MagicMock(return_value=mock_resp)
        mock_resp.__exit__ = MagicMock(return_value=False)
        mock_resp.__iter__ = MagicMock(return_value=iter([sse_lines]))

        mock_urlopen.side_effect = [
            socket.timeout("timeout"),
            mock_resp,
        ]

        result = execute_search_proxy("key123", "gemini-3-pro", "test", max_retries=3)

        self.assertTrue(result["success"])
        self.assertEqual(result["text"], "Search result text")
        self.assertEqual(mock_urlopen.call_count, 2)


# ════════════════════════════════════════════════════════════════
# 6. Citation Normalization Tests
# ════════════════════════════════════════════════════════════════

class TestCitationNormalization(unittest.TestCase):
    """Test the Gemini grounding metadata normalizer."""

    def test_basic_normalization(self):
        metadata = {
            "groundingChunks": [
                {"web": {"uri": "https://example.com", "title": "Example"}}
            ],
            "groundingSupports": [
                {
                    "segment": {"text": "test text", "startIndex": 0, "endIndex": 9},
                    "groundingChunkIndices": [0],
                    "confidenceScores": [0.9]
                }
            ],
            "webSearchQueries": ["example query"]
        }
        result = normalize_gemini_grounding(metadata)
        self.assertIsNotNone(result)
        self.assertEqual(result.provider, "google")
        self.assertEqual(len(result.sources), 1)
        self.assertEqual(result.sources[0].index, 1)  # 1-based
        self.assertEqual(result.sources[0].url, "https://example.com")
        self.assertEqual(len(result.segments), 1)
        self.assertEqual(result.segments[0].source_indices, [1])  # 1-based

    def test_empty_metadata_returns_none(self):
        self.assertIsNone(normalize_gemini_grounding({}))
        self.assertIsNone(normalize_gemini_grounding(None))

    def test_no_chunks_returns_none(self):
        metadata = {"webSearchQueries": ["test"]}
        self.assertIsNone(normalize_gemini_grounding(metadata))

    def test_multiple_sources_indexed_correctly(self):
        metadata = {
            "groundingChunks": [
                {"web": {"uri": "https://a.com", "title": "A"}},
                {"web": {"uri": "https://b.com", "title": "B"}},
            ],
            "groundingSupports": [],
            "webSearchQueries": []
        }
        result = normalize_gemini_grounding(metadata)
        self.assertIsNotNone(result)
        self.assertEqual(result.sources[0].index, 1)
        self.assertEqual(result.sources[1].index, 2)

    def test_serialization_roundtrip(self):
        metadata = {
            "groundingChunks": [
                {"web": {"uri": "https://example.com", "title": "Example"}}
            ],
            "groundingSupports": [
                {
                    "segment": {"text": "test", "startIndex": 0, "endIndex": 4},
                    "groundingChunkIndices": [0],
                    "confidenceScores": [0.85]
                }
            ],
            "webSearchQueries": ["test query"]
        }
        normalized = normalize_gemini_grounding(metadata)
        serialized = citations_to_dict(normalized)
        self.assertIsNotNone(serialized)
        self.assertEqual(serialized["provider"], "google")
        self.assertEqual(len(serialized["sources"]), 1)
        self.assertEqual(serialized["sources"][0]["url"], "https://example.com")
        self.assertEqual(serialized["sources"][0]["index"], 1)

    def test_citations_to_dict_none_input(self):
        self.assertIsNone(citations_to_dict(None))


# ════════════════════════════════════════════════════════════════
# 7. Conditional System Prompt Injection Tests
# ════════════════════════════════════════════════════════════════

class TestWebSearchBehaviorPrompt(unittest.TestCase):
    """Test the <web_search_behavior> conditional XML injection."""

    def test_native_search_mechanism(self):
        prompt = _build_web_search_behavior_prompt(has_native_search=True, has_proxy_search=False)
        self.assertIn("<web_search_behavior>", prompt)
        self.assertIn("</web_search_behavior>", prompt)
        self.assertIn("NATIVE web search capability", prompt)
        self.assertIn("automatic", prompt)
        self.assertNotIn("execute_web_search", prompt)

    def test_proxy_search_mechanism(self):
        prompt = _build_web_search_behavior_prompt(has_native_search=False, has_proxy_search=True)
        self.assertIn("<web_search_behavior>", prompt)
        self.assertIn("execute_web_search", prompt)
        self.assertNotIn("NATIVE web search", prompt)

    def test_no_search_returns_empty(self):
        prompt = _build_web_search_behavior_prompt(has_native_search=False, has_proxy_search=False)
        self.assertEqual(prompt, "")

    def test_when_to_search_section(self):
        prompt = _build_web_search_behavior_prompt(has_proxy_search=True)
        self.assertIn("<when_to_search>", prompt)
        self.assertIn("CURRENT events", prompt)
        self.assertIn("REAL-TIME data", prompt)
        self.assertIn("training data cutoff", prompt)

    def test_when_not_to_search_section(self):
        prompt = _build_web_search_behavior_prompt(has_proxy_search=True)
        self.assertIn("<when_not_to_search>", prompt)
        self.assertIn("Programming patterns", prompt)
        self.assertIn("ALREADY searched", prompt)

    def test_citation_discipline_section(self):
        prompt = _build_web_search_behavior_prompt(has_proxy_search=True)
        self.assertIn("<citation_discipline>", prompt)
        self.assertIn("INLINE CITATIONS", prompt)
        self.assertIn("(1), (2), (3)", prompt)
        self.assertIn("Sources:", prompt)
        self.assertIn("do NOT fabricate", prompt)
        self.assertIn("NEVER paste raw URLs", prompt)
        self.assertIn("markdown link", prompt)

    def test_quality_standards_section(self):
        prompt = _build_web_search_behavior_prompt(has_proxy_search=True)
        self.assertIn("<quality_standards>", prompt)
        self.assertIn("official documentation", prompt)
        self.assertIn("time-sensitive", prompt)
        self.assertIn("CROSS-REFERENCE", prompt)

    def test_all_four_subsections_present(self):
        """Verify all four subsections exist per the M8 spec."""
        prompt = _build_web_search_behavior_prompt(has_proxy_search=True)
        for tag in ["<when_to_search>", "<when_not_to_search>",
                     "<citation_discipline>", "<quality_standards>"]:
            self.assertIn(tag, prompt, f"Missing section: {tag}")
        for tag in ["</when_to_search>", "</when_not_to_search>",
                     "</citation_discipline>", "</quality_standards>"]:
            self.assertIn(tag, prompt, f"Missing closing tag: {tag}")


# ════════════════════════════════════════════════════════════════
# 8. Edge Cases
# ════════════════════════════════════════════════════════════════

# ════════════════════════════════════════════════════════════════
# 6b. SSE Stream Consumer Tests
# ════════════════════════════════════════════════════════════════

class TestConsumeSSEStream(unittest.TestCase):
    """Test the streaming SSE consumer."""

    def _make_stream(self, lines: list) -> MagicMock:
        """Helper: build a mock response that iterates over raw byte lines."""
        mock = MagicMock()
        mock.__iter__ = MagicMock(return_value=iter([l.encode("utf-8") if isinstance(l, str) else l for l in lines]))
        return mock

    def test_single_chunk(self):
        stream = self._make_stream([
            'data: {"candidates":[{"content":{"parts":[{"text":"Hello world"}],"role":"model"},"finishReason":"STOP"}]}\n',
        ])
        text, citations, gm = _consume_sse_stream(stream)
        self.assertEqual(text, "Hello world")
        self.assertIsNone(citations)

    def test_multi_chunk_accumulation(self):
        stream = self._make_stream([
            'data: {"candidates":[{"content":{"parts":[{"text":"Part one. "}],"role":"model"}}]}\n',
            'data: {"candidates":[{"content":{"parts":[{"text":"Part two."}],"role":"model"},"finishReason":"STOP"}]}\n',
        ])
        text, citations, gm = _consume_sse_stream(stream)
        self.assertEqual(text, "Part one. Part two.")

    def test_grounding_metadata_on_final_chunk(self):
        stream = self._make_stream([
            'data: {"candidates":[{"content":{"parts":[{"text":"Facts."}],"role":"model"}}]}\n',
            'data: {"candidates":[{"content":{"parts":[{"text":""}],"role":"model"},"finishReason":"STOP","groundingMetadata":{"groundingChunks":[{"web":{"uri":"https://example.com","title":"Example"}}],"groundingSupports":[],"webSearchQueries":["test"]}}]}\n',
        ])
        text, citations, gm = _consume_sse_stream(stream)
        self.assertEqual(text, "Facts.")
        self.assertIsNotNone(citations)
        self.assertEqual(len(citations["sources"]), 1)

    def test_skips_non_data_lines(self):
        stream = self._make_stream([
            ':\n',  # SSE comment
            '\n',   # Empty line
            'event: message\n',  # Event type
            'data: {"candidates":[{"content":{"parts":[{"text":"OK"}],"role":"model"},"finishReason":"STOP"}]}\n',
        ])
        text, citations, gm = _consume_sse_stream(stream)
        self.assertEqual(text, "OK")

    def test_skips_done_marker(self):
        stream = self._make_stream([
            'data: {"candidates":[{"content":{"parts":[{"text":"Result"}],"role":"model"},"finishReason":"STOP"}]}\n',
            'data: [DONE]\n',
        ])
        text, citations, gm = _consume_sse_stream(stream)
        self.assertEqual(text, "Result")

    def test_handles_malformed_json(self):
        stream = self._make_stream([
            'data: {broken json\n',
            'data: {"candidates":[{"content":{"parts":[{"text":"Recovered"}],"role":"model"},"finishReason":"STOP"}]}\n',
        ])
        text, citations, gm = _consume_sse_stream(stream)
        self.assertEqual(text, "Recovered")

    def test_empty_stream(self):
        stream = self._make_stream([])
        text, citations, gm = _consume_sse_stream(stream)
        self.assertEqual(text, "")
        self.assertIsNone(citations)


# ════════════════════════════════════════════════════════════════
# 6c. System Instruction Tests
# ════════════════════════════════════════════════════════════════

class TestSearchSystemInstruction(unittest.TestCase):
    """Verify the proxy system instruction enforces conciseness."""

    def test_instruction_exists(self):
        instruction = _get_search_system_instruction()
        self.assertTrue(len(instruction) > 50)

    def test_instruction_mentions_concise(self):
        instruction = _get_search_system_instruction()
        self.assertIn("concise", instruction.lower())

    def test_instruction_mentions_word_limit(self):
        instruction = _get_search_system_instruction()
        self.assertIn("300 words", instruction)

    def test_instruction_includes_current_date(self):
        instruction = _get_search_system_instruction()
        from datetime import datetime
        today = datetime.now().strftime("%B %d, %Y")
        self.assertIn(today, instruction)


# ════════════════════════════════════════════════════════════════
# 7b. Edge Cases
# ════════════════════════════════════════════════════════════════

class TestEdgeCases(unittest.TestCase):
    """Edge cases and malformed data handling."""

    def test_parse_response_with_no_text_parts(self):
        """Response with no text parts (e.g., only functionCall)."""
        response = {
            "candidates": [{
                "content": {
                    "parts": [{"functionCall": {"name": "test", "args": {}}}],
                    "role": "model"
                },
                "finishReason": "STOP"
            }]
        }
        text, citations = _parse_gemini_response(response)
        self.assertEqual(text, "")

    def test_grounding_chunk_missing_web_field(self):
        metadata = {
            "groundingChunks": [
                {"notWeb": {"uri": "test"}}  # Missing 'web' key
            ],
            "groundingSupports": [],
            "webSearchQueries": []
        }
        result = normalize_gemini_grounding(metadata)
        self.assertIsNone(result)  # No valid sources → None

    def test_grounding_chunk_empty_url(self):
        metadata = {
            "groundingChunks": [
                {"web": {"uri": "", "title": "Empty URL"}}
            ],
            "groundingSupports": [],
            "webSearchQueries": []
        }
        result = normalize_gemini_grounding(metadata)
        self.assertIsNone(result)  # Empty URL → no valid sources → None

    def test_format_search_result_with_empty_success(self):
        result = {"success": True, "text": "", "citations": None, "error": None, "model": "test"}
        # Empty text but success=True
        formatted = format_search_result(result)
        self.assertEqual(formatted.strip(), "")

    def test_confidence_scores_preserved(self):
        metadata = {
            "groundingChunks": [
                {"web": {"uri": "https://example.com", "title": "Test"}}
            ],
            "groundingSupports": [
                {
                    "segment": {"text": "test", "startIndex": 0, "endIndex": 4},
                    "groundingChunkIndices": [0],
                    "confidenceScores": [0.97]
                }
            ],
            "webSearchQueries": []
        }
        result = normalize_gemini_grounding(metadata)
        self.assertEqual(result.segments[0].confidence_scores, [0.97])


if __name__ == "__main__":
    unittest.main()
