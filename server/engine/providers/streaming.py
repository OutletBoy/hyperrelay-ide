"""
Streaming Utilities — Tool JSON filter + Thought tag parser
============================================================
Extracted from ``llm_bridge.py`` in T7.1 Phase 4 Step 1.

Classes:
- ``ToolJsonStreamFilter`` — Detects and extracts tool JSON from text streams
- ``sanitize_streaming_text()`` — Strips model-generated guidance echoes
- ``ContentStreamParser`` — Parses ``<thought>`` tags during streaming

T7.1 Phase 4 — created 2026-03-06
"""

from __future__ import annotations

import re
import time
import uuid
from typing import Any, Callable, Dict, List, Optional


class ToolJsonStreamFilter:
    """
    Advanced filter that detects tool JSON, extracts it from the visible stream,
    AND emits real-time deltas via send_event callback (Phase 4.5).
    """
    
    def __init__(self, send_event: Optional[Callable[[str, Dict], None]] = None):
        self.send_event = send_event
        
        self.in_tool = False
        self.tool_name = None
        self.brace_depth = 0
        self.in_quote = False
        self.escape_next = False
        self.buffer = ""
        self.call_id = None
        
        # Buffer for detecting tool start pattern
        self.potential_start_buffer = ""
    
    def filter_chunk(self, text: str) -> tuple[str, str]:
        """
        Process a chunk of text.
        
        Returns:
            (visible_text, raw_text) - visible_text (streamed to UI), raw_text (accumulated for parsing)
        """
        visible_output = ""
        raw_output = text # Always pass through raw for full accumulation
        
        for char in text:
            if not self.in_tool:
                self.potential_start_buffer += char
                
                # Robust Regex Trigger: Matches { "tool" : or {"tool":
                match = re.search(r'\{\s*"tool"\s*:', self.potential_start_buffer)
                if match:
                    # FOUND START
                    self.in_tool = True
                    self.brace_depth = 1 # We passed the first { (implied by match)
                    
                    start_idx = match.start()
                    
                    # Flush visible text BEFORE the tool
                    visible_output += self.potential_start_buffer[:start_idx]
                    
                    # Consume the start pattern into main processing buffer
                    self.buffer = self.potential_start_buffer[start_idx:]
                    self.potential_start_buffer = "" 
                    
                elif len(self.potential_start_buffer) > 40:
                    # Flush old chars, keep tail (larger tail for safety)
                    # Keep enough context to catch split patterns like { "to | ol":
                    flush_len = len(self.potential_start_buffer) - 20
                    visible_output += self.potential_start_buffer[:flush_len]
                    self.potential_start_buffer = self.potential_start_buffer[flush_len:]
            
            else:
                # IN TOOL MODE
                self.buffer += char
                
                # Check for Tool Name Extraction (One-off)
                if not self.tool_name and '"tool":' in self.buffer:
                    match = re.search(r'"tool"\s*:\s*"([^"]+)"', self.buffer)
                    if match:
                        self.tool_name = match.group(1)
                        if self.send_event:
                            self.call_id = f"call_{uuid.uuid4().hex[:12]}"
                            self.send_event("tool_start", {"tool": self.tool_name, "name": self.tool_name, "call_id": self.call_id, "id": self.call_id})
                
                # Emit Delta (if we have a name)
                if self.tool_name and self.send_event:
                    self.send_event("tool_delta", {"call_id": self.call_id, "id": self.call_id, "chunk": char})
                
                # Update brace depth to detect end
                if not self.escape_next:
                    if char == '"':
                        self.in_quote = not self.in_quote
                    elif not self.in_quote:
                        if char == '{':
                            self.brace_depth += 1
                        elif char == '}':
                            self.brace_depth -= 1
                    
                    if char == '\\':
                        self.escape_next = True
                else:
                    self.escape_next = False

                # Check for End
                if self.brace_depth == 0:
                    if self.tool_name and self.send_event:
                        self.send_event("tool_end", {"call_id": self.call_id, "id": self.call_id, "tool": self.tool_name, "name": self.tool_name})
                    self.in_tool = False
                    self.tool_name = None
                    self.call_id = None
                    self.buffer = ""
                    # Tool done. All content in this block was absorbed (not visible)
        
        return visible_output, raw_output

    def flush(self) -> str:
        # If we have leftover potential buffer, it wasn't a tool.
        res = self.potential_start_buffer
        self.potential_start_buffer = ""
        return res


def sanitize_streaming_text(text: str) -> str:
    """
    PHASE 9.9.5: Strip model-generated self-guidance echoes from visible output.
    
    Some models (notably Gemini) occasionally echo internal guidance/instructions
    into their visible response, which can appear corrupted due to streaming
    buffer overlaps. This filter removes these unwanted patterns.
    
    Patterns removed:
    - "You previously failed..." / "You previoued..." (corrupted)
    - "The previous tool successfully completed..." 
    - "You must now evaluate the results..."
    - "adjust your plan and try a different approach" (duplicated)
    """
    if not text:
        return text
    
    # Patterns that indicate model is echoing internal guidance
    guidance_patterns = [
        # Corrupted/duplicated guidance patterns
        r'You previo?u?s?e?d?\.?\s*Fix the error.*?again\.?',
        r'sly failed\.?\s*Fix the error.*?again\.?',
        r'The previous tool successfully completed\.?[\s\S]*?different approach\.?',
        r'You must now evaluate the results\.?[\s\S]*?different approach\.?',
        r'adjust y\s*and try.*?approach\.?',
        r'our plan and try a different approach\.?',
        r'\n\n and try a different approach\.?',
        # Clean versions (in case model outputs them cleanly)
        r'You previously failed\.\s*Fix the error and try again\.?',
        r'If you have the answer, output the final answer to the user\.?',
        r'If you need more information, call the next tool\.?',
        r'Do NOT simply state what you did\.?.*?move forward\.?',
        r'If the tool failed or produced unexpected results.*?approach\.?',
    ]
    
    result = text
    for pattern in guidance_patterns:
        result = re.sub(pattern, '', result, flags=re.IGNORECASE | re.MULTILINE)
    
    # PHASE 06.1: Strip handoff tags [!slug] from visible text to prevent scrambled UI
    # These tags are for internal relay routing and should never be shown to users
    result = re.sub(r'\[![a-zA-Z0-9_-]+\]', '', result)
    
    # Clean up excessive whitespace left behind (but NOT leading/trailing spaces)
    # IMPORTANT: Do NOT strip() - chunks may have boundary spaces that are significant!
    # Stripping each chunk causes "to roll" → "toroll" when "to " and "roll" are separate chunks.
    result = re.sub(r'\n{3,}', '\n\n', result)
    
    return result


class ContentStreamParser:
    """
    Parses visible text stream into structured content events.
    
    Handles <thought>...</thought> tag streaming and emits:
    - thought_start
    - thought_delta
    - thought_end
    - text_delta
    
    Also updates the content_parts accumulator state.
    """
    def __init__(
        self, 
        send_event: Callable[[str, Dict], None],
        accumulator_fn: Callable[[List[Dict], str, str], None],
        content_parts: List[Dict]
    ):
        self.send_event = send_event
        self.accumulator_fn = accumulator_fn
        self.content_parts = content_parts
        
        self.start_tag = "<thought>"
        self.end_tag = "</thought>"
        self.start_len = len(self.start_tag)
        self.end_len = len(self.end_tag)
        
        self.in_tag_thought = False
        self.pending_tag_text = ""
        self.thought_start_time = None  # PHASE 06.1C: Track thought duration
        
    def _emit(self, chunk: str, is_thought: bool):
        if not chunk: 
            return
        
        if is_thought:
            # print(f"[StreamParser] Emitting thought_delta: {chunk!r}")
            self.send_event("thought_delta", {"chunk": chunk})
            self.accumulator_fn(self.content_parts, "thought", chunk)
        else:
            # PHASE 9.9.5: Sanitize visible text to strip model-generated guidance echoes
            sanitized_chunk = sanitize_streaming_text(chunk)
            if not sanitized_chunk:
                return  # Skip empty chunks after sanitization
            # print(f"[StreamParser] Emitting text_delta: {sanitized_chunk!r}")
            self.send_event("text_delta", {"chunk": sanitized_chunk})
            self.accumulator_fn(self.content_parts, "text", sanitized_chunk)

    def process(self, chunk: str):
        if not chunk: 
            return
        self.pending_tag_text += chunk
        
        while True:
            if self.in_tag_thought:
                # Look for closing </thought>
                idx = self.pending_tag_text.find(self.end_tag)
                if idx == -1:
                    # No closing tag yet: emit all but a small tail to
                    # allow boundary-spanning tags.
                    safe_len = max(0, len(self.pending_tag_text) - (self.end_len - 1))
                    if safe_len > 0:
                        self._emit(self.pending_tag_text[:safe_len], True)
                        self.pending_tag_text = self.pending_tag_text[safe_len:]
                    break
                
                # Emit reasoning text up to the closing tag
                if idx > 0:
                    self._emit(self.pending_tag_text[:idx], True)
                    
                # Skip the closing tag itself and emit end event
                self.pending_tag_text = self.pending_tag_text[idx + self.end_len:]
                # print("[StreamParser] Emitting thought_end")
                # PHASE 06.1C: Calculate and emit duration
                duration = round(time.time() - self.thought_start_time, 1) if self.thought_start_time else 0
                self.send_event("thought_end", {"duration": duration})
                # PHASE 06.1C: Stamp duration on last thought part for persistence
                for part in reversed(self.content_parts):
                    if part.get("type") == "thought":
                        part["duration"] = duration
                        break
                self.thought_start_time = None
                self.in_tag_thought = False
                # Continue loop in case more tags are present
            else:
                # Look for opening <thought>
                idx = self.pending_tag_text.find(self.start_tag)
                if idx == -1:
                    # No opening tag yet: emit all but a small tail
                    safe_len = max(0, len(self.pending_tag_text) - (self.start_len - 1))
                    if safe_len > 0:
                        self._emit(self.pending_tag_text[:safe_len], False)
                        self.pending_tag_text = self.pending_tag_text[safe_len:]
                    break
                
                # Emit any plain text before the tag
                if idx > 0:
                    self._emit(self.pending_tag_text[:idx], False)
                    
                # Skip the opening tag and enter thought mode
                self.pending_tag_text = self.pending_tag_text[idx + self.start_len:]
                # print("[StreamParser] Emitting thought_start")
                self.thought_start_time = time.time()  # PHASE 06.1C: Track start time
                self.send_event("thought_start", {})
                self.in_tag_thought = True

    def flush(self):
        """Flush any remaining text as current type."""
        if self.pending_tag_text:
            self._emit(self.pending_tag_text, self.in_tag_thought)
            self.pending_tag_text = ""
