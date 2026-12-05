"""
Phase 34: Image Engine - Gemini Native Image Generation
High-quality image generation using Gemini's native image generation models.
Uses gemini-2.5-flash-image (fast) or gemini-3-pro-image-preview (advanced).
Saves generated images directly to the project file structure.
"""

import urllib.request
import urllib.error
import json
import base64
import os
import ssl
from typing import Optional, Dict, Any

from server.engine_rebuild.timeout_config import resolve_timeout


class ImageGenerator:
    """
    Direct REST API wrapper for Gemini Native Image Generation.
    Uses generateContent endpoint with responseModalities: ["IMAGE"].
    No SDK dependency - uses urllib for maximum stability.
    """
    
    # Gemini image generation models
    MODEL_FAST = "gemini-2.5-flash-image"      # Fast, 1K resolution
    MODEL_PRO = "gemini-3-pro-image-preview"   # Advanced, up to 4K resolution
    
    # API endpoint template
    ENDPOINT_TEMPLATE = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    
    # Valid aspect ratios
    VALID_ASPECT_RATIOS = ["1:1", "2:3", "3:2", "3:4", "4:3", "4:5", "5:4", "9:16", "16:9", "21:9"]
    
    def __init__(self, api_key: str, project_root: str, model: str = None):
        """
        Initialize the ImageGenerator.
        
        Args:
            api_key: Google AI API key
            project_root: Absolute path to the active project root
            model: Model to use (default: gemini-2.5-flash-image)
        """
        self.api_key = api_key
        self.project_root = project_root
        self.model = model or self.MODEL_FAST
        print(f"🎨 [Image Engine] Initialized with model: {self.model}")
        print(f"   📂 Project root: {project_root}")
    
    def generate_and_save(
        self,
        prompt: str,
        relative_path: str,
        aspect_ratio: str = "1:1"
    ) -> Dict[str, Any]:
        """
        Generate an image from prompt and save to project structure.
        
        Args:
            prompt: Visual description of the image to generate
            relative_path: Path relative to project root (e.g., "assets/hero.png")
            aspect_ratio: Aspect ratio string (e.g., "1:1", "16:9", "9:16")
        
        Returns:
            Dict with status, path (on success) or error message (on failure)
        """
        print(f"🎨 [Image Engine] Generating image with {self.model}...")
        print(f"   📝 Prompt: {prompt[:100]}{'...' if len(prompt) > 100 else ''}")
        print(f"   📁 Path: {relative_path}")
        print(f"   📐 Aspect: {aspect_ratio}")
        
        # 1. Resolve absolute path
        abs_path = os.path.normpath(os.path.join(self.project_root, relative_path))
        
        # Security check: ensure path is within project root
        from server.pathguard import is_within
        if not is_within(self.project_root, abs_path):
            error_msg = f"Security error: Path '{relative_path}' resolves outside project root"
            print(f"   ❌ {error_msg}")
            return {"status": "error", "error": error_msg}
        
        # 2. Auto-create parent directories (CRITICAL)
        parent_dir = os.path.dirname(abs_path)
        if parent_dir:
            os.makedirs(parent_dir, exist_ok=True)
            print(f"   📂 Ensured directory exists: {parent_dir}")
        
        # 3. Validate aspect ratio
        if aspect_ratio not in self.VALID_ASPECT_RATIOS:
            aspect_ratio = "1:1"  # Default fallback
        
        # 4. Build request payload (Gemini generateContent format)
        request_body = {
            "contents": [{
                "parts": [
                    {"text": prompt}
                ]
            }],
            "generationConfig": {
                "responseModalities": ["IMAGE"],
                "imageConfig": {
                    "aspectRatio": aspect_ratio
                }
            }
        }
        
        # 5. Build URL with API key
        url = f"{self.ENDPOINT_TEMPLATE.format(model=self.model)}?key={self.api_key}"
        
        # 6. Make the API request
        try:
            headers = {
                "Content-Type": "application/json"
            }
            
            req_data = json.dumps(request_body).encode('utf-8')
            req = urllib.request.Request(url, data=req_data, headers=headers, method='POST')
            
            # Create SSL context
            ctx = ssl.create_default_context()
            
            print(f"   🌐 Calling Gemini Image API ({self.model})...")
            
            with urllib.request.urlopen(req, context=ctx, timeout=resolve_timeout("image_generation")) as response:
                result = json.loads(response.read().decode('utf-8'))
            
            # 7. Extract image from response
            # Response format: candidates[0].content.parts[].inlineData.data
            candidates = result.get("candidates", [])
            if not candidates:
                error_msg = "No candidates returned from Gemini API"
                print(f"   ❌ {error_msg}")
                # Check for blocked content
                if "promptFeedback" in result:
                    feedback = result["promptFeedback"]
                    if feedback.get("blockReason"):
                        error_msg = f"Content blocked: {feedback.get('blockReason')}"
                return {"status": "error", "error": error_msg}
            
            # Find the image part in the response
            content = candidates[0].get("content", {})
            parts = content.get("parts", [])
            
            b64_data = None
            mime_type = "image/png"
            
            for part in parts:
                if "inlineData" in part:
                    inline_data = part["inlineData"]
                    b64_data = inline_data.get("data")
                    mime_type = inline_data.get("mimeType", "image/png")
                    break
            
            if not b64_data:
                error_msg = "No image data in API response"
                print(f"   ❌ {error_msg}")
                print(f"   📋 Response structure: {json.dumps(result, indent=2)[:500]}")
                return {"status": "error", "error": error_msg}
            
            # 8. Decode base64 to bytes
            image_bytes = base64.b64decode(b64_data)
            print(f"   📊 Decoded image: {len(image_bytes)} bytes ({len(image_bytes) / 1024:.1f} KB)")
            
            # 9. Write to file
            with open(abs_path, 'wb') as img_file:
                img_file.write(image_bytes)
            
            # 10. Verify file was created
            if not os.path.exists(abs_path):
                error_msg = f"File write failed - file does not exist: {abs_path}"
                print(f"   ❌ {error_msg}")
                return {"status": "error", "error": error_msg}
            
            actual_size = os.path.getsize(abs_path)
            print(f"   ✅ Saved successfully: {abs_path} ({actual_size} bytes)")
            
            return {
                "status": "success",
                "path": relative_path,
                "absolute_path": abs_path,
                "size_bytes": actual_size,
                "mime_type": mime_type
            }
            
        except urllib.error.HTTPError as e:
            error_body = e.read().decode('utf-8')
            print(f"   ❌ HTTP Error {e.code}: {error_body}")
            return {"status": "error", "error": f"API Error {e.code}: {error_body}"}
        except urllib.error.URLError as e:
            print(f"   ❌ URL Error: {e.reason}")
            return {"status": "error", "error": f"Network error: {e.reason}"}
        except json.JSONDecodeError as e:
            print(f"   ❌ JSON Decode Error: {e}")
            return {"status": "error", "error": f"Invalid API response: {e}"}
        except Exception as e:
            print(f"   ❌ Unexpected error: {e}")
            import traceback
            traceback.print_exc()
            return {"status": "error", "error": str(e)}
    
    def set_project_root(self, project_root: str):
        """Update the project root (e.g., on workspace switch)."""
        self.project_root = project_root
        print(f"🎨 [Image Engine] Updated project root: {project_root}")
    
    def set_model(self, model: str):
        """Switch between fast (flash) and pro models."""
        if model in [self.MODEL_FAST, self.MODEL_PRO]:
            self.model = model
            print(f"🎨 [Image Engine] Switched to model: {model}")


# ================================================================
# Module-level singleton management (matches music_engine.py pattern)
# ================================================================

_image_engine_instance: Optional[ImageGenerator] = None


def initialize_image_engine(api_key: str, project_root: str) -> bool:
    """
    Initialize the global image engine instance.
    
    Args:
        api_key: Google AI API key
        project_root: Active project root path
    
    Returns:
        True if initialization successful, False otherwise
    """
    global _image_engine_instance
    
    try:
        _image_engine_instance = ImageGenerator(api_key, project_root)
        print("✅ [Image Engine] Initialized successfully")
        return True
    except Exception as e:
        print(f"❌ [Image Engine] Initialization failed: {e}")
        return False


def get_image_engine() -> Optional[ImageGenerator]:
    """Get the global image engine instance."""
    return _image_engine_instance


def is_image_available() -> bool:
    """Check if image generation is available."""
    return _image_engine_instance is not None


def update_image_engine_root(project_root: str):
    """Update the project root on the existing image engine instance."""
    if _image_engine_instance:
        _image_engine_instance.set_project_root(project_root)
