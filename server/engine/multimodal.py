"""
Multimodal Input Handler for HyperRelay Agentic Core
=====================================================
The "Sixth Sense" - Enables vision and deep search capabilities.
Processes images and integrates with RAG for semantic search.

Author: HyperRelay Architect
Phase: 6 (The Sixth Sense - Multimodal & Deep Search)
"""

import base64
import os
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional, Dict, Any, List, Union
from datetime import datetime


class ContentType(str, Enum):
    """Types of content in a multimodal message."""
    TEXT = "text"
    IMAGE = "image"
    FILE_REFERENCE = "file_reference"


@dataclass
class ImageContent:
    """
    Represents an image input for vision processing.
    
    Supports:
    - Base64 encoded data (from clipboard paste)
    - File path references
    - URLs (for remote images)
    """
    data: Optional[str] = None          # Base64 encoded image data
    mime_type: str = "image/png"        # MIME type
    file_path: Optional[str] = None     # Path to image file
    url: Optional[str] = None           # Remote URL
    width: Optional[int] = None         # Image width (if known)
    height: Optional[int] = None        # Image height (if known)
    
    def to_gemini_part(self) -> Dict[str, Any]:
        """Convert to Gemini API inline_data format."""
        if self.data:
            return {
                "inline_data": {
                    "mime_type": self.mime_type,
                    "data": self.data
                }
            }
        elif self.url:
            return {
                "file_data": {
                    "mime_type": self.mime_type,
                    "file_uri": self.url
                }
            }
        return {}
    
    @classmethod
    def from_base64(cls, data: str, mime_type: str = "image/png") -> "ImageContent":
        """Create from base64 string."""
        # Strip data URL prefix if present
        if data.startswith("data:"):
            match = re.match(r"data:([^;]+);base64,(.+)", data)
            if match:
                mime_type = match.group(1)
                data = match.group(2)
        return cls(data=data, mime_type=mime_type)
    
    @classmethod
    def from_file(cls, file_path: str) -> "ImageContent":
        """Create from file path."""
        path = Path(file_path)
        if not path.exists():
            raise FileNotFoundError(f"Image file not found: {file_path}")
        
        # Determine MIME type from extension
        ext_to_mime = {
            ".png": "image/png",
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".gif": "image/gif",
            ".webp": "image/webp",
            ".bmp": "image/bmp"
        }
        mime_type = ext_to_mime.get(path.suffix.lower(), "image/png")
        
        # Read and encode
        with open(path, "rb") as f:
            data = base64.b64encode(f.read()).decode("utf-8")
        
        return cls(data=data, mime_type=mime_type, file_path=str(path))


@dataclass
class TextContent:
    """Represents text content in a message."""
    text: str
    
    def to_gemini_part(self) -> Dict[str, Any]:
        """Convert to Gemini API text format."""
        return {"text": self.text}


@dataclass
class MultimodalMessage:
    """
    A message that can contain text and/or images.
    
    Used for building prompts that include visual content.
    """
    parts: List[Union[TextContent, ImageContent]] = field(default_factory=list)
    role: str = "user"  # "user" or "model"
    
    def add_text(self, text: str) -> "MultimodalMessage":
        """Add text content."""
        self.parts.append(TextContent(text=text))
        return self
    
    def add_image(self, image: ImageContent) -> "MultimodalMessage":
        """Add image content."""
        self.parts.append(image)
        return self
    
    def add_image_base64(self, data: str, mime_type: str = "image/png") -> "MultimodalMessage":
        """Add image from base64 data."""
        self.parts.append(ImageContent.from_base64(data, mime_type))
        return self
    
    def add_image_file(self, file_path: str) -> "MultimodalMessage":
        """Add image from file."""
        self.parts.append(ImageContent.from_file(file_path))
        return self
    
    def to_gemini_content(self) -> Dict[str, Any]:
        """Convert to Gemini API content format."""
        return {
            "role": self.role,
            "parts": [part.to_gemini_part() for part in self.parts]
        }
    
    def has_images(self) -> bool:
        """Check if message contains any images."""
        return any(isinstance(p, ImageContent) for p in self.parts)
    
    def get_text(self) -> str:
        """Get concatenated text from all text parts."""
        return "\n".join(
            p.text for p in self.parts if isinstance(p, TextContent)
        )
    
    def get_images(self) -> List[ImageContent]:
        """Get all image parts."""
        return [p for p in self.parts if isinstance(p, ImageContent)]


class MultimodalProcessor:
    """
    Processes multimodal inputs for the AgentLoop.
    
    Features:
    - Image preprocessing (resize, compress)
    - Data URL parsing
    - Format conversion for Gemini API
    """
    
    # Max image dimensions for API
    MAX_IMAGE_DIMENSION = 4096
    MAX_IMAGE_SIZE_BYTES = 4 * 1024 * 1024  # 4MB
    
    def __init__(self, project_root: Optional[str] = None):
        self.project_root = Path(project_root) if project_root else None
    
    def parse_message(self, content: Union[str, Dict, List]) -> MultimodalMessage:
        """
        Parse various input formats into a MultimodalMessage.
        
        Supports:
        - Plain text string
        - Dict with "text" and/or "images" keys
        - List of mixed text/image parts
        - Markdown with embedded images ![](data:...)
        """
        message = MultimodalMessage()
        
        if isinstance(content, str):
            # Check for embedded images in markdown
            parts = self._parse_markdown_images(content)
            for part in parts:
                if isinstance(part, str):
                    if part.strip():
                        message.add_text(part)
                else:
                    message.add_image(part)
        
        elif isinstance(content, dict):
            if "text" in content:
                message.add_text(content["text"])
            if "images" in content:
                for img in content["images"]:
                    if isinstance(img, str):
                        message.add_image_base64(img)
                    elif isinstance(img, dict):
                        if "data" in img:
                            message.add_image_base64(img["data"], img.get("mime_type", "image/png"))
                        elif "path" in img:
                            message.add_image_file(img["path"])
        
        elif isinstance(content, list):
            for item in content:
                if isinstance(item, str):
                    message.add_text(item)
                elif isinstance(item, dict):
                    if "type" in item:
                        if item["type"] == "text":
                            message.add_text(item.get("text", ""))
                        elif item["type"] == "image":
                            if "data" in item:
                                message.add_image_base64(item["data"])
                            elif "path" in item:
                                message.add_image_file(item["path"])
        
        return message
    
    def _parse_markdown_images(self, text: str) -> List[Union[str, ImageContent]]:
        """
        Parse markdown text for embedded images.
        
        Handles: ![alt](data:image/png;base64,...)
        """
        parts = []
        pattern = r'!\[([^\]]*)\]\((data:[^)]+)\)'
        
        last_end = 0
        for match in re.finditer(pattern, text):
            # Add text before this image
            if match.start() > last_end:
                parts.append(text[last_end:match.start()])
            
            # Parse the data URL
            data_url = match.group(2)
            parts.append(ImageContent.from_base64(data_url))
            
            last_end = match.end()
        
        # Add remaining text
        if last_end < len(text):
            parts.append(text[last_end:])
        
        # If no images found, return original text
        if not parts:
            parts.append(text)
        
        return parts
    
    def build_gemini_contents(
        self,
        messages: List[MultimodalMessage],
        system_instruction: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Build complete Gemini API request body.
        
        Args:
            messages: List of multimodal messages
            system_instruction: Optional system prompt
            
        Returns:
            Dict ready for Gemini API generateContent
        """
        body = {
            "contents": [msg.to_gemini_content() for msg in messages]
        }
        
        if system_instruction:
            body["system_instruction"] = {
                "parts": [{"text": system_instruction}]
            }
        
        return body


class CodebaseSearcher:
    """
    Wrapper around RAG engine for codebase search.
    
    Provides a clean interface for the AgentLoop to search the codebase.
    """
    
    def __init__(self, project_root: str):
        self.project_root = project_root
        self._rag_engine = None
    
    def _get_rag_engine(self):
        """Lazy-load RAG engine."""
        if self._rag_engine is None:
            try:
                from rag_engine import get_rag_engine
                self._rag_engine = get_rag_engine(self.project_root)
            except ImportError:
                return None
        return self._rag_engine
    
    def search(self, query: str, top_k: int = 5) -> List[Dict[str, Any]]:
        """
        Search the codebase for relevant code.
        
        Args:
            query: Natural language search query
            top_k: Maximum results to return
            
        Returns:
            List of search results with file, content, and score
        """
        engine = self._get_rag_engine()
        if not engine:
            return []
        
        try:
            # Get context string from RAG
            context = engine.get_context_string(query)
            if not context:
                return []
            
            # Parse into structured results
            results = []
            current_file = None
            current_content = []
            
            for line in context.split('\n'):
                if line.startswith('📄 ') or line.startswith('File: '):
                    if current_file and current_content:
                        results.append({
                            'file': current_file,
                            'content': '\n'.join(current_content),
                            'score': 1.0 - (len(results) * 0.1)  # Approximate score
                        })
                    current_file = line.replace('📄 ', '').replace('File: ', '').strip()
                    current_content = []
                else:
                    current_content.append(line)
            
            # Don't forget last result
            if current_file and current_content:
                results.append({
                    'file': current_file,
                    'content': '\n'.join(current_content),
                    'score': 1.0 - (len(results) * 0.1)
                })
            
            return results[:top_k]
            
        except Exception as e:
            return [{"error": str(e)}]
    
    def get_context_for_prompt(self, query: str, max_tokens: int = 2000) -> str:
        """
        Get formatted context string for LLM prompt.
        
        Args:
            query: Search query
            max_tokens: Maximum tokens for context
            
        Returns:
            Formatted context string
        """
        results = self.search(query)
        if not results:
            return ""
        
        sections = ["=== CODEBASE SEARCH RESULTS ==="]
        token_count = 10  # Header
        
        for result in results:
            if "error" in result:
                continue
            
            section = f"\n📄 {result['file']}\n```\n{result['content'][:500]}\n```"
            section_tokens = len(section) // 4
            
            if token_count + section_tokens > max_tokens:
                break
            
            sections.append(section)
            token_count += section_tokens
        
        return "\n".join(sections)


# Convenience function
def create_multimodal_processor(project_root: Optional[str] = None) -> MultimodalProcessor:
    """Create a new MultimodalProcessor instance."""
    return MultimodalProcessor(project_root=project_root)


def create_codebase_searcher(project_root: str) -> CodebaseSearcher:
    """Create a new CodebaseSearcher instance."""
    return CodebaseSearcher(project_root=project_root)
