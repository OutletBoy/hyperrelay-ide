"""
Deep Context RAG Engine ("The Brain") for HyperRelay
======================================================
Hybrid Cloud RAG with SOTA Semantic Search using OpenAI Embeddings.

Architecture:
- Event-Driven: watchdog monitors file changes for live re-indexing
- Non-Blocking: All indexing happens in background threads
- Clean Upserts: Old chunks deleted before adding new ones
- AST-Aware Chunking: Uses langchain splitters to keep code structures intact
- Cloud Embeddings: OpenAI text-embedding-3-small for SOTA quality
- Pure Python: No numpy/scipy - uses math module for cosine similarity

Author: Windsurf Claude (Implementation) / Gemini 3 Pro (Architecture)
"""

import os
import json
import threading
import time
import math
from datetime import datetime
from typing import List, Dict, Optional, Tuple
from pathlib import Path

# OpenAI for SOTA embeddings
from openai import OpenAI

# Text splitting for AST-aware chunking (LAZY LOADED)
# langchain_text_splitters triggers a slow Pydantic V1 compatibility import
# on Python 3.14+ (~10s). Deferring to first RAG use keeps server startup fast.
_langchain_splitters = {}

def _load_splitters():
    """Lazy-load langchain text splitters on first use."""
    if _langchain_splitters:
        return
    import warnings
    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message=".*Pydantic V1.*", category=UserWarning)
        from langchain_text_splitters import (
            PythonCodeTextSplitter,
            RecursiveCharacterTextSplitter,
            Language
        )
    _langchain_splitters['PythonCodeTextSplitter'] = PythonCodeTextSplitter
    _langchain_splitters['RecursiveCharacterTextSplitter'] = RecursiveCharacterTextSplitter
    _langchain_splitters['Language'] = Language

# File watching for event-driven re-indexing
from watchdog.observers import Observer
from watchdog.events import FileSystemEventHandler

# =============================================================================
# CONFIGURATION
# =============================================================================

# Directories to ignore during indexing
IGNORE_DIRS = {
    '.git', 'node_modules', '__pycache__', '.hyperrelay', '.pinpals', 'venv', 'env',
    '.idea', '.vscode', 'dist', 'build', '__MACOSX', '.next', 'coverage',
    'relay'  # Don't index chat history
}

# File extensions to index
CODE_EXTENSIONS = {'.py', '.js', '.ts', '.jsx', '.tsx', '.html', '.css', '.md', '.json'}

# Storage paths — Phase 18 M0: Use .pinpals/ (centralized)
from server.engine.storage_paths import pinpals_dir as _pinpals_dir
DB_DIR = str(_pinpals_dir(os.path.dirname(os.path.abspath(__file__))))
VECTORS_FILE = os.path.join(DB_DIR, 'vectors.json')
METADATA_FILE = os.path.join(DB_DIR, 'file_metadata.json')

# OpenAI Embedding Model
EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536  # text-embedding-3-small output dimensions

# Chunking settings
CHUNK_SIZE = 1000  # tokens target
CHUNK_OVERLAP = 100
MAX_CHUNKS_PER_FILE = 50  # Prevent huge files from dominating

# Query settings
TOP_K_RESULTS = 5
MIN_SIMILARITY = 0.1  # Minimum cosine similarity to include in results


# =============================================================================
# CODE SPLITTERS
# =============================================================================

def get_splitter_for_extension(ext: str):
    """Get the appropriate text splitter based on file extension."""
    _load_splitters()
    PythonCodeTextSplitter = _langchain_splitters['PythonCodeTextSplitter']
    RecursiveCharacterTextSplitter = _langchain_splitters['RecursiveCharacterTextSplitter']
    Language = _langchain_splitters['Language']

    if ext == '.py':
        return PythonCodeTextSplitter(
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP
        )
    elif ext in {'.js', '.jsx', '.ts', '.tsx'}:
        return RecursiveCharacterTextSplitter.from_language(
            language=Language.JS,
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP
        )
    elif ext == '.html':
        return RecursiveCharacterTextSplitter.from_language(
            language=Language.HTML,
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP
        )
    elif ext == '.css':
        return RecursiveCharacterTextSplitter(
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP,
            separators=['\n\n', '\n', ' ', '']
        )
    elif ext == '.md':
        return RecursiveCharacterTextSplitter.from_language(
            language=Language.MARKDOWN,
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP
        )
    else:
        # Default splitter for unknown types
        return RecursiveCharacterTextSplitter(
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP
        )


# =============================================================================
# PURE PYTHON VECTOR MATH (No numpy required)
# =============================================================================

def dot_product(a: List[float], b: List[float]) -> float:
    """Calculate dot product of two vectors."""
    return sum(x * y for x, y in zip(a, b))


def magnitude(v: List[float]) -> float:
    """Calculate magnitude (length) of a vector."""
    return math.sqrt(sum(x * x for x in v))


def cosine_similarity(a: List[float], b: List[float]) -> float:
    """
    Calculate cosine similarity between two vectors.
    Formula: dot_product(a,b) / (magnitude(a) * magnitude(b))
    """
    mag_a = magnitude(a)
    mag_b = magnitude(b)
    if mag_a == 0 or mag_b == 0:
        return 0.0
    return dot_product(a, b) / (mag_a * mag_b)


# =============================================================================
# OPENAI EMBEDDINGS CLIENT
# =============================================================================

def get_openai_client() -> Optional[OpenAI]:
    """
    Get OpenAI client with API key via 4-tier resolution.

    Resolution order (T1.0 §3A):
    1. relay/config.json → rag.openai_api_key  (dedicated RAG field)
    2. relay/roster.json → first OpenAI agent   (auto-detect from roster)
    3. OPENAI_API_KEY environment variable
    4. relay/config.json → external_ai.providers (legacy backward compat)
    """
    api_key = None
    relay_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'relay')
    config_path = os.path.join(relay_dir, 'config.json')

    # Priority 1: Dedicated RAG key in config.json
    if os.path.exists(config_path):
        try:
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)
            rag_cfg = config.get('rag', {})
            if rag_cfg.get('enabled', True):
                key = rag_cfg.get('openai_api_key', '').strip()
                if key:
                    api_key = key
        except Exception as e:
            print(f"⚠️ [RAG] Error reading rag config: {e}")

    # Priority 2: Roster agents with OpenAI provider
    if not api_key:
        roster_path = os.path.join(relay_dir, 'roster.json')
        if os.path.exists(roster_path):
            try:
                with open(roster_path, 'r', encoding='utf-8-sig') as f:
                    roster = json.load(f)
                for agent in roster.get('agents', []):
                    if agent.get('enabled', True) and agent.get('api_key'):
                        provider = (agent.get('provider', '') or '').lower()
                        model = (agent.get('model', '') or '').lower()
                        if 'openai' in provider or 'gpt' in model or 'o1' in model or 'o3' in model or 'o4' in model:
                            api_key = agent['api_key']
                            break
            except Exception:
                pass

    # Priority 3: Environment variable
    if not api_key:
        api_key = os.environ.get('OPENAI_API_KEY')

    # Priority 4: Legacy external_ai.providers in config.json
    if not api_key and os.path.exists(config_path):
        try:
            with open(config_path, 'r', encoding='utf-8-sig') as f:
                config = json.load(f)
            providers = config.get('external_ai', {}).get('providers', {})
            for provider_key, provider in providers.items():
                if 'openai' in provider_key.lower() or 'gpt' in provider.get('model', '').lower():
                    api_key = provider.get('api_key')
                    if api_key:
                        break
        except Exception as e:
            print(f"⚠️ [RAG] Error reading legacy config for API key: {e}")

    if not api_key:
        print("⚠️ [RAG] No OpenAI API key found. Set via Settings → Customizations → RAG Engine, or OPENAI_API_KEY env var.")
        return None

    return OpenAI(api_key=api_key)


def get_embedding(client: OpenAI, text: str) -> Optional[List[float]]:
    """Get embedding vector for text using OpenAI API."""
    try:
        # Truncate text if too long (max ~8000 tokens for embedding model)
        if len(text) > 30000:
            text = text[:30000]
        
        response = client.embeddings.create(
            input=text,
            model=EMBEDDING_MODEL
        )
        return response.data[0].embedding
    except Exception as e:
        print(f"⚠️ [RAG] Embedding error: {e}")
        return None


def get_embeddings_batch(client: OpenAI, texts: List[str]) -> List[Optional[List[float]]]:
    """Get embeddings for multiple texts in a batch (more efficient)."""
    try:
        # Truncate texts if too long
        truncated = [t[:30000] if len(t) > 30000 else t for t in texts]
        
        # OpenAI allows up to 2048 items per batch
        batch_size = 100  # Conservative batch size
        all_embeddings = []
        
        for i in range(0, len(truncated), batch_size):
            batch = truncated[i:i + batch_size]
            response = client.embeddings.create(
                input=batch,
                model=EMBEDDING_MODEL
            )
            # Extract embeddings in order
            batch_embeddings = [item.embedding for item in response.data]
            all_embeddings.extend(batch_embeddings)
        
        return all_embeddings
    except Exception as e:
        print(f"⚠️ [RAG] Batch embedding error: {e}")
        return [None] * len(texts)


# =============================================================================
# FILE WATCHER (Event-Driven Re-indexing)
# =============================================================================

class RAGFileHandler(FileSystemEventHandler):
    """Handles file system events to trigger re-indexing."""
    
    def __init__(self, rag_engine: 'RAGEngine'):
        self.rag_engine = rag_engine
        self._debounce_timers: Dict[str, threading.Timer] = {}
        self._debounce_lock = threading.Lock()
        self._debounce_delay = 1.0  # 1 second debounce
    
    def _should_process(self, path: str) -> bool:
        """Check if this path should be processed."""
        if os.path.isdir(path):
            return False
        
        ext = os.path.splitext(path)[1].lower()
        if ext not in CODE_EXTENSIONS:
            return False
        
        path_parts = Path(path).parts
        for ignore_dir in IGNORE_DIRS:
            if ignore_dir in path_parts:
                return False
        
        return True
    
    def _debounced_reindex(self, path: str, delete: bool = False):
        """Debounce rapid file changes to prevent excessive re-indexing."""
        with self._debounce_lock:
            if path in self._debounce_timers:
                self._debounce_timers[path].cancel()
            
            def do_reindex():
                if delete:
                    self.rag_engine._delete_file_vectors(path)
                else:
                    self.rag_engine._process_file(path)
                self.rag_engine._save_vectors()
                with self._debounce_lock:
                    if path in self._debounce_timers:
                        del self._debounce_timers[path]
            
            timer = threading.Timer(self._debounce_delay, do_reindex)
            self._debounce_timers[path] = timer
            timer.start()
    
    def on_modified(self, event):
        if not event.is_directory and self._should_process(event.src_path):
            print(f"🔄 [RAG] File modified: {event.src_path}")
            self._debounced_reindex(event.src_path)
    
    def on_created(self, event):
        if not event.is_directory and self._should_process(event.src_path):
            print(f"➕ [RAG] File created: {event.src_path}")
            self._debounced_reindex(event.src_path)
    
    def on_deleted(self, event):
        if not event.is_directory and self._should_process(event.src_path):
            print(f"➖ [RAG] File deleted: {event.src_path}")
            self._debounced_reindex(event.src_path, delete=True)


# =============================================================================
# RAG ENGINE - Hybrid Cloud with OpenAI Embeddings
# =============================================================================

class RAGEngine:
    """
    Deep Context RAG Engine for HyperRelay.
    
    Hybrid Cloud RAG with SOTA Semantic Search:
    - OpenAI text-embedding-3-small for embeddings
    - Pure Python cosine similarity (no numpy)
    - JSON-based vector storage
    - Non-blocking background indexing
    - Event-driven re-indexing via watchdog
    - Clean upserts (delete before insert)
    - AST-aware code chunking
    """
    
    def __init__(self, project_root: str = None):
        """Initialize the RAG Engine."""
        self.project_root = project_root or os.path.dirname(os.path.abspath(__file__))
        
        # Vector store: list of {path, rel_path, chunk, chunk_index, total_chunks, embedding}
        self.vectors: List[Dict] = []
        self.file_metadata: Dict[str, Dict] = {}  # {path: {mtime, chunk_count}}
        
        # OpenAI client (lazy-loaded)
        self._client: Optional[OpenAI] = None
        
        # Threading
        self._lock = threading.RLock()
        self._indexing_in_progress = False
        
        # File watcher
        self._observer: Optional[Observer] = None
        self._handler: Optional[RAGFileHandler] = None
        
        # Ensure storage directory exists
        os.makedirs(DB_DIR, exist_ok=True)
        
        print(f"🧠 [RAG] Hybrid Cloud RAG Engine initialized")
        print(f"📂 [RAG] Project root: {self.project_root}")
        print(f"💾 [RAG] Storage: {VECTORS_FILE}")
        print(f"🔗 [RAG] Embeddings: OpenAI {EMBEDDING_MODEL}")
    
    @property
    def client(self) -> Optional[OpenAI]:
        """Lazy-load OpenAI client."""
        if self._client is None:
            self._client = get_openai_client()
        return self._client
    
    def start(self):
        """Start the RAG engine in a background thread."""
        def _background_start():
            self._load_vectors()
            self._index_project()
            self._start_watcher()
        
        thread = threading.Thread(target=_background_start, daemon=True)
        thread.start()
        print("🚀 [RAG] Started background indexing thread")
    
    def stop(self):
        """Stop the RAG engine and file watcher."""
        if self._observer:
            self._observer.stop()
            self._observer.join()
            print("🛑 [RAG] File watcher stopped")
        self._save_vectors()
    
    def set_root(self, new_project_root: str, new_storage_path: str = None):
        """
        Hot-swap to a new project root without restarting the engine.
        Phase 14: Multi-Project Workspace Support
        
        Args:
            new_project_root: New project directory path
            new_storage_path: New vectors.json path (optional, uses default if not provided)
        """
        print(f"🔄 [RAG] Hot-swapping project root...")
        print(f"   From: {self.project_root}")
        print(f"   To:   {new_project_root}")
        
        with self._lock:
            # Stop existing file watcher
            if self._observer:
                self._observer.stop()
                self._observer.join()
                print("🛑 [RAG] Stopped old file watcher")
            
            # Save current vectors before switching
            self._save_vectors()
            
            # Update project root
            old_root = self.project_root
            self.project_root = new_project_root
            
            # Update storage path if provided
            if new_storage_path:
                global VECTORS_FILE
                VECTORS_FILE = new_storage_path
                print(f"💾 [RAG] Updated storage path: {VECTORS_FILE}")
            
            # Clear existing vectors and metadata
            self.vectors = []
            self.file_metadata = {}
            print("🧹 [RAG] Cleared old index")
            
            # Load vectors from new storage location (if exists)
            self._load_vectors()
            
            # Start new file watcher on new path
            self._start_watcher()
            
            print(f"✅ [RAG] Hot-swap complete: {new_project_root}")
        
        # Trigger immediate re-indexing in background
        def _background_index():
            self._index_project()
        
        thread = threading.Thread(target=_background_index, daemon=True)
        thread.start()
        print("🚀 [RAG] Started background re-indexing for new project")
    
    # -------------------------------------------------------------------------
    # Indexing
    # -------------------------------------------------------------------------
    
    def _index_project(self):
        """Walk the project tree and index all relevant files."""
        with self._lock:
            if self._indexing_in_progress:
                print("⏳ [RAG] Indexing already in progress, skipping...")
                return
            self._indexing_in_progress = True
        
        try:
            if not self.client:
                print("❌ [RAG] Cannot index: No OpenAI API key available")
                return
            
            print("📖 [RAG] Starting project indexing with OpenAI embeddings...")
            start_time = time.time()
            files_to_process = []
            files_skipped = 0
            
            # Collect files that need processing
            for root, dirs, files in os.walk(self.project_root):
                dirs[:] = [d for d in dirs if d not in IGNORE_DIRS]
                
                for filename in files:
                    ext = os.path.splitext(filename)[1].lower()
                    if ext not in CODE_EXTENSIONS:
                        continue
                    
                    filepath = os.path.join(root, filename)
                    
                    try:
                        mtime = os.path.getmtime(filepath)
                    except OSError:
                        continue
                    
                    # Skip if unchanged
                    if filepath in self.file_metadata:
                        if self.file_metadata[filepath].get('mtime') == mtime:
                            files_skipped += 1
                            continue
                    
                    files_to_process.append((filepath, mtime))
            
            # Process files
            files_processed = 0
            for filepath, mtime in files_to_process:
                self._process_file(filepath, mtime)
                files_processed += 1
                if files_processed % 10 == 0:
                    print(f"📊 [RAG] Progress: {files_processed}/{len(files_to_process)} files")
            
            # Save vectors
            self._save_vectors()
            
            elapsed = time.time() - start_time
            print(f"✅ [RAG] Indexing complete: {files_processed} processed, {files_skipped} unchanged ({elapsed:.2f}s)")
            print(f"📊 [RAG] Total vectors: {len(self.vectors)}")
        
        finally:
            with self._lock:
                self._indexing_in_progress = False
    
    def _process_file(self, filepath: str, mtime: float = None):
        """Process a single file: chunk, embed, and store."""
        try:
            if not self.client:
                return
            
            if mtime is None:
                mtime = os.path.getmtime(filepath)
            
            with open(filepath, 'r', encoding='utf-8', errors='replace') as f:
                content = f.read()
            
            if not content.strip():
                return
            
            # Get appropriate splitter
            ext = os.path.splitext(filepath)[1].lower()
            splitter = get_splitter_for_extension(ext)
            
            # Split into chunks
            chunks = splitter.split_text(content)
            chunks = chunks[:MAX_CHUNKS_PER_FILE]
            
            if not chunks:
                return
            
            # Get embeddings for all chunks in batch
            embeddings = get_embeddings_batch(self.client, chunks)
            
            # Clean upsert: DELETE existing vectors for this file first
            with self._lock:
                self._delete_file_vectors(filepath)
                
                rel_path = os.path.relpath(filepath, self.project_root)
                
                # Add new vectors
                for i, (chunk_text, embedding) in enumerate(zip(chunks, embeddings)):
                    if embedding is not None:
                        self.vectors.append({
                            'path': filepath,
                            'rel_path': rel_path,
                            'chunk': chunk_text,
                            'chunk_index': i,
                            'total_chunks': len(chunks),
                            'embedding': embedding
                        })
                
                # Update metadata
                self.file_metadata[filepath] = {
                    'mtime': mtime,
                    'chunk_count': len(chunks)
                }
            
            print(f"✨ [RAG] Indexed: {rel_path} ({len(chunks)} chunks)")
            
        except Exception as e:
            print(f"⚠️ [RAG] Error processing {filepath}: {e}")
    
    def _delete_file_vectors(self, filepath: str):
        """Delete all vectors for a specific file."""
        with self._lock:
            self.vectors = [v for v in self.vectors if v['path'] != filepath]
            if filepath in self.file_metadata:
                del self.file_metadata[filepath]
    
    # -------------------------------------------------------------------------
    # File Watching
    # -------------------------------------------------------------------------
    
    def _start_watcher(self):
        """Start the file system watcher for event-driven re-indexing."""
        self._handler = RAGFileHandler(self)
        self._observer = Observer()
        self._observer.schedule(self._handler, self.project_root, recursive=True)
        self._observer.start()
        print(f"👁️ [RAG] File watcher active on: {self.project_root}")
    
    # -------------------------------------------------------------------------
    # Persistence - JSON Vector Store
    # -------------------------------------------------------------------------
    
    def _save_vectors(self):
        """Save vectors to JSON file."""
        try:
            with self._lock:
                # Save vectors
                with open(VECTORS_FILE, 'w', encoding='utf-8') as f:
                    json.dump(self.vectors, f)
                
                # Save metadata
                with open(METADATA_FILE, 'w', encoding='utf-8') as f:
                    json.dump(self.file_metadata, f, indent=2)
            
            print(f"💾 [RAG] Saved {len(self.vectors)} vectors to {VECTORS_FILE}")
        except Exception as e:
            print(f"⚠️ [RAG] Error saving vectors: {e}")
    
    def _load_vectors(self):
        """Load vectors from JSON file."""
        try:
            if os.path.exists(VECTORS_FILE):
                with open(VECTORS_FILE, 'r', encoding='utf-8') as f:
                    self.vectors = json.load(f)
            
            if os.path.exists(METADATA_FILE):
                with open(METADATA_FILE, 'r', encoding='utf-8') as f:
                    self.file_metadata = json.load(f)
            
            print(f"📂 [RAG] Loaded {len(self.vectors)} vectors from cache")
        except Exception as e:
            print(f"⚠️ [RAG] Error loading vectors (starting fresh): {e}")
            self.vectors = []
            self.file_metadata = {}
    
    # -------------------------------------------------------------------------
    # Query - Pure Python Cosine Similarity
    # -------------------------------------------------------------------------
    
    def query(self, query_text: str, top_k: int = TOP_K_RESULTS) -> List[Dict]:
        """
        Query the index for relevant code chunks using semantic search.
        
        Args:
            query_text: The search query
            top_k: Number of results to return
        
        Returns:
            List of {path, rel_path, chunk, similarity} dicts
        """
        with self._lock:
            if not self.vectors or not self.client:
                return []
            
            try:
                # Get query embedding
                query_embedding = get_embedding(self.client, query_text)
                if query_embedding is None:
                    return []
                
                # Calculate similarities using pure Python
                scored_results = []
                for v in self.vectors:
                    if v.get('embedding'):
                        sim = cosine_similarity(query_embedding, v['embedding'])
                        if sim >= MIN_SIMILARITY:
                            scored_results.append({
                                'path': v['path'],
                                'rel_path': v['rel_path'],
                                'chunk': v['chunk'],
                                'chunk_index': v['chunk_index'],
                                'total_chunks': v['total_chunks'],
                                'similarity': sim
                            })
                
                # Sort by similarity descending
                scored_results.sort(key=lambda x: x['similarity'], reverse=True)
                
                return scored_results[:top_k]
            
            except Exception as e:
                print(f"⚠️ [RAG] Query error: {e}")
                return []
    
    def get_context_string(self, query_text: str, max_chars: int = 8000) -> str:
        """
        Get a formatted context string for injection into AI prompts.
        
        Args:
            query_text: The user's query
            max_chars: Maximum characters in the context string
        
        Returns:
            Formatted string with relevant code chunks
        """
        results = self.query(query_text)
        
        if not results:
            return ""
        
        lines = ["--- RELEVANT CODE CONTEXT (Semantic RAG) ---"]
        total_chars = len(lines[0])
        
        for r in results:
            chunk_header = f"\n📄 {r['rel_path']} (chunk {r['chunk_index']+1}/{r['total_chunks']}, similarity: {r['similarity']:.3f}):"
            chunk_content = f"\n```\n{r['chunk']}\n```\n"
            
            chunk_total = len(chunk_header) + len(chunk_content)
            if total_chars + chunk_total > max_chars:
                break
            
            lines.append(chunk_header)
            lines.append(chunk_content)
            total_chars += chunk_total
        
        lines.append("--- END SEMANTIC RAG CONTEXT ---")
        
        return "\n".join(lines)
    
    def get_stats(self) -> Dict:
        """Get statistics about the index."""
        with self._lock:
            return {
                'total_vectors': len(self.vectors),
                'files_indexed': len(self.file_metadata),
                'indexing_in_progress': self._indexing_in_progress,
                'watcher_active': self._observer is not None and self._observer.is_alive(),
                'openai_connected': self.client is not None,
                'embedding_model': EMBEDDING_MODEL
            }


# =============================================================================
# SINGLETON INSTANCE
# =============================================================================

_rag_engine: Optional[RAGEngine] = None
_rag_lock = threading.Lock()


def get_rag_engine(project_root: str = None) -> RAGEngine:
    """Get or create the global RAG engine instance."""
    global _rag_engine
    
    with _rag_lock:
        if _rag_engine is None:
            _rag_engine = RAGEngine(project_root)
            _rag_engine.start()
        return _rag_engine


def shutdown_rag_engine():
    """Shutdown the global RAG engine."""
    global _rag_engine
    
    with _rag_lock:
        if _rag_engine:
            _rag_engine.stop()
            _rag_engine = None


def invalidate_rag_client():
    """T1.0 §3A: Invalidate the cached OpenAI client so the next call picks up a new key."""
    global _rag_engine
    with _rag_lock:
        if _rag_engine:
            _rag_engine._client = None
            print("🔄 [RAG] OpenAI client cache invalidated (key changed)")


# =============================================================================
# CLI TEST
# =============================================================================

if __name__ == '__main__':
    import sys
    
    print("=" * 60)
    print("Hybrid Cloud RAG Engine Test")
    print("OpenAI Embeddings + Pure Python Cosine Similarity")
    print("=" * 60)
    
    # Initialize
    engine = RAGEngine()
    engine.start()
    
    # Wait for indexing
    print("\nWaiting for initial indexing...")
    time.sleep(5)
    
    # Test query
    test_query = sys.argv[1] if len(sys.argv) > 1 else "file handling server"
    print(f"\n🔍 Test query: '{test_query}'")
    
    context = engine.get_context_string(test_query)
    print("\n" + context if context else "No relevant context found.")
    
    # Stats
    stats = engine.get_stats()
    print(f"\n📊 Stats: {stats}")
    
    # Keep alive for watcher demo
    print("\n👁️ Watching for file changes (Ctrl+C to stop)...")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        engine.stop()
        print("\n👋 Bye!")
