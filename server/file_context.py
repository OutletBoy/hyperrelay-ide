"""What the model is shown about the person's files.

Three things, and they are all about turning a project on disk into text a
model can read:

* ``is_safe_path`` -- the check that a requested path really resolves inside
  the directory it claims to be in, so an ``@../../secrets`` cannot walk out
  of the project.  Used well beyond this module.
* ``build_file_context`` -- expands the ``@filename`` mentions in a message
  into the files' contents, truncated at 50,000 characters each.
* ``get_file_tree`` -- a compact listing of the project, heavy folders and
  binaries left out to keep the token count down.

Lifted out of ``server.py`` on 2026-09-16 (serverbody), unchanged except for
where the active project root comes from: it is imported from
``server.workspace`` rather than read off the server module.
"""
import os
import re

from server.pathguard import is_within
from server.workspace import get_active_project_root

def is_safe_path(basedir, path):
    """True when ``path``, links resolved, lies inside ``basedir`` (or is it).

    A thin call to ``server.pathguard.is_within``: compared by path component,
    never by string prefix, so a sibling folder whose name starts with the
    project's name is outside.
    """
    return is_within(basedir, path)

def build_file_context(user_message):
    """
    Scans message for @filename, reads files, and returns a context string.
    Returns: (original_message, context_string)
    """
    # Regex to find filenames after @ (letters, numbers, dots, slashes, underscores, dashes)
    pattern = r'@([a-zA-Z0-9_\-\./]+)'
    matches = re.findall(pattern, user_message)
    
    if not matches:
        return user_message, ""

    context_parts = []
    
    print(f"🔍 Found file references: {matches}")

    for filename in matches:
        full_path = os.path.join(get_active_project_root(), filename)
        
        # Security & Existence Check
        if is_safe_path(get_active_project_root(), full_path) and os.path.exists(full_path) and os.path.isfile(full_path):
            try:
                with open(full_path, 'r', encoding='utf-8', errors='replace') as f:
                    content = f.read()
                    if len(content) > 50000:
                        content = content[:50000] + "\n\n... [TRUNCATED]"
                    # Format clearly for the AI
                    context_parts.append(f"--- START FILE: {filename} ---\n{content}\n--- END FILE ---\n")
                    print(f"✅ Loaded file: {filename} ({len(content)} chars)")
            except Exception as e:
                print(f"⚠️ Error reading {filename}: {e}")
        else:
            print(f"⚠️ Skipped unsafe or missing file: {filename}")

    # Combine all file contents
    file_context = "\n".join(context_parts)
    
    return user_message, file_context

def get_file_tree(startpath, max_depth=3):
    """
    Generate a lightweight file tree string for AI context.
    Ignores heavy folders to keep token count low.
    """
    tree_lines = ["📁 PROJECT STRUCTURE:"]
    ignore_dirs = {'.git', '__pycache__', 'node_modules', 'venv', '.venv', 'env', 
                   '.DS_Store', '.idea', '.vscode', 'dist', 'build', '__MACOSX'}
    ignore_files = {'.pyc', '.pyo', '.exe', '.dll', '.so', '.dylib', '.class',
                    '.jpg', '.jpeg', '.png', '.gif', '.ico', '.svg', '.webp',
                    '.mp3', '.mp4', '.wav', '.avi', '.mov', '.pdf', '.zip', '.tar', '.gz'}
    
    for root, dirs, files in os.walk(startpath):
        # Calculate depth
        level = root.replace(startpath, '').count(os.sep)
        if level >= max_depth:
            dirs[:] = []  # Don't recurse deeper
            continue
            
        # Filter ignored directories in-place
        dirs[:] = [d for d in sorted(dirs) if d not in ignore_dirs and not d.startswith('.')]
        
        indent = '  ' * level
        folder_name = os.path.basename(root) or os.path.basename(startpath)
        tree_lines.append(f"{indent}📂 {folder_name}/")
        
        # Add files (filtered)
        subindent = '  ' * (level + 1)
        for f in sorted(files):
            ext = os.path.splitext(f)[1].lower()
            if ext not in ignore_files and not f.startswith('.'):
                # Add file icon based on extension
                icon = '📄'
                if ext in {'.py'}: icon = '🐍'
                elif ext in {'.js', '.ts'}: icon = '📜'
                elif ext in {'.html', '.htm'}: icon = '🌐'
                elif ext in {'.css'}: icon = '🎨'
                elif ext in {'.json'}: icon = '📋'
                elif ext in {'.md'}: icon = '📝'
                tree_lines.append(f"{subindent}{icon} {f}")
    
    return "\n".join(tree_lines)
