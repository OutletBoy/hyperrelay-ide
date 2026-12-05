"""
Patch Engine for Atomic Diffs (Surgical Patching)
==================================================
Enables search-and-replace editing instead of full file rewrites.
Now upgraded to "Antigravity Standard" (Tiered Cascade Protocol).

Tiers:
1. The Surgeon (Exact Match) - Fast, precise.
2. The Architect (Normalized Match) - Ignores whitespace/indentation.
3. The Detective (Fuzzy Match) - Tolerates minor typos/diffs (>85% similarity).

Author: Antigravity
Phase: 4.9.1 - Tiered Patch Engine Upgrade
"""

from typing import Tuple, Optional, List
import re
import difflib

class PatchEngine:
    """
    Static helper class for applying search-and-replace patches.
    Implements the 3-Tier "Antigravity" Cascade Protocol for maximum reliability.
    """
    
    @staticmethod
    def normalize_line_endings(text: str) -> str:
        """Normalize all line endings to Unix-style (\\n)."""
        if not text: return ""
        return text.replace('\r\n', '\n').replace('\r', '\n')
    
    @staticmethod
    def apply_patch(
        file_content: str, 
        search_block: str, 
        replace_block: str,
        replace_all: bool = False,
        strict_mode: bool = True
    ) -> Tuple[str, int]:
        """
        Apply patch using the 3-Tier Cascade Protocol.
        
        Tiers:
        1. Exact Match
        2. Normalized Match (Whitespace Agnostic)
        3. Fuzzy Match (Similarity > 85%)
        """
        # 0. Pre-process line endings
        content = PatchEngine.normalize_line_endings(file_content)
        search = PatchEngine.normalize_line_endings(search_block)
        replace = PatchEngine.normalize_line_endings(replace_block)
        
        if not search.strip():
            raise ValueError("Search block cannot be empty or whitespace-only.")

        # --- TIER 1: THE SURGEON (Exact Match) ---
        # Fast, safe, preferred if the AI is accurate.
        if search in content:
            occurrence_count = content.count(search)
            if occurrence_count > 1 and not replace_all and strict_mode:
                raise ValueError(
                    f"Ambiguous patch (Tier 1): Found {occurrence_count} exact matches. "
                    f"Use replace_all=True or provide more context."
                )
            
            # Apply Exact Match
            if replace_all:
                new_content = content.replace(search, replace)
                return new_content, occurrence_count
            else:
                new_content = content.replace(search, replace, 1)
                return new_content, 1

        # --- TIER 2: THE ARCHITECT (Normalized Match) ---
        # Ignores indentation, tabs vs spaces, and trailing whitespace.
        print("[PatchEngine] Tier 1 failed. Attempting Tier 2 (Normalized)...")
        
        # Strategy A: Trimmed Lines (Preserves line structure, ignores indentation)
        match_indices = PatchEngine._find_trimmed_lines_match(content, search)
        
        # Strategy B: Full Strip (If trimmed lines fail, ignore layout entirely)
        if not match_indices:
            match_indices = PatchEngine._find_char_normalized_matches(content, search)
        
        if match_indices:
            start_idx, end_idx = match_indices[0] # Take first match
            
            # Check for ambiguity
            if len(match_indices) > 1 and not replace_all and strict_mode:
                 raise ValueError(
                    f"Ambiguous patch (Tier 2): Found {len(match_indices)} normalized matches. "
                    f"Use replace_all=True or provide more context."
                )
            
            print(f"[PatchEngine] Tier 2 Success: Replaced normalized block at {start_idx}-{end_idx}")
            
            if replace_all:
                # Apply from back to front to preserve indices
                new_content = content
                count = 0
                for s, e in sorted(match_indices, key=lambda x: x[0], reverse=True):
                    new_content = new_content[:s] + replace + new_content[e:]
                    count += 1
                return new_content, count
            else:
                new_content = content[:start_idx] + replace + content[end_idx:]
                return new_content, 1

        # --- TIER 3: THE DETECTIVE (Fuzzy Match) ---
        # Uses SequenceMatcher to find blocks with >85% similarity.
        # Catches minor typos, comment changes, etc.
        print("[PatchEngine] Tier 2 failed. Attempting Tier 3 (Fuzzy)...")
        fuzzy_match = PatchEngine._find_fuzzy_match(content, search, threshold=0.85)
        
        if fuzzy_match:
            start_idx, end_idx = fuzzy_match
            print(f"[PatchEngine] Tier 3 Success: Fuzzy match found at {start_idx}-{end_idx}")
            # Apply Fuzzy Match
            new_content = content[:start_idx] + replace + content[end_idx:]
            return new_content, 1

        # --- FAILURE ---
        # Generate helpful error hint
        lines = search.strip().split('\n')
        first_line = lines[0].strip() if lines else ""
        hint = ""
        if first_line and first_line in content:
             hint = f" (Note: First line '{first_line[:50]}...' WAS found, but the block didn't match. Check massive logic differences.)"

        raise ValueError(
            f"Patch Failed (All Tiers): Could not find match.\n"
            f"- Tier 3 (Fuzzy): No block >85% similar found.{hint}\n"
            f"Search block start:\n{search[:200]}..."
        )

    @staticmethod
    def generate_micro_diff(original: str, new: str, context_lines: int = 3) -> str:
        """
        Generate a concise 'Micro-Diff' for LLM feedback.
        Uses difflib to show EXACTLY what changed, with minimal context.
        """
        original_lines = original.splitlines(keepends=True)
        new_lines = new.splitlines(keepends=True)
        
        diff_iter = difflib.unified_diff(
            original_lines, 
            new_lines, 
            fromfile="Original", 
            tofile="New", 
            n=context_lines
        )
        
        # Convert generator to string (skipping the first 2 header lines usually)
        diff_lines = list(diff_iter)
        
        if not diff_lines:
            return "(No text changes detected)"
            
        # Clean up header: Remove '--- Original', '+++ New' if they exist, 
        # but keep @@ header as it gives location context.
        clean_diff = []
        for line in diff_lines:
            if line.startswith('--- Original') or line.startswith('+++ New'):
                continue
            clean_diff.append(line.rstrip())
            
        return "\n".join(clean_diff)

    @staticmethod
    def _find_trimmed_lines_match(file_content: str, search_block: str) -> List[Tuple[int, int]]:
        """
        Matches by comparing trimmed lines. 
        Good for detecting blocks where indentation changed but content is same.
        """
        content_lines = file_content.splitlines(keepends=True)
        search_lines = search_block.splitlines(keepends=False) # search block usually doesn't capture line ends perfectly?
        
        # Normalize search lines: trim whitespace
        search_trimmed = [line.strip() for line in search_block.splitlines() if line.strip()]
        
        if not search_trimmed:
            return []
            
        matches = []
        
        # Naive window search (could be optimized, but files are small usually)
        # Scan through content lines
        for i in range(len(content_lines)):
            # Check if this line starts the block
            # Optimization: check first line match quickly
            if i + len(search_trimmed) > len(content_lines):
                break
                
            match = True
            current_idx = 0
            
            # We need to calculate exact start/end byte indices in file_content
            # This requires summing lengths of lines
            
            # But wait, identifying which lines match is hard if we skip empty lines in content?
            # Let's try a strict trimmed line sequence match first.
            
            candidate_lines = content_lines[i : i + len(search_trimmed)]
            # Verify correspondence
            for j, s_line in enumerate(search_trimmed):
                c_line = candidate_lines[j]
                if c_line.strip() != s_line:
                    match = False
                    break
            
            if match:
                # Found a line-sequence match!
                # Calculate absolute start index
                start_index = sum(len(x) for x in content_lines[:i])
                # Calculate absolute end index
                match_len = sum(len(x) for x in candidate_lines)
                end_index = start_index + match_len
                
                # Correction: The search block might not include the trailing newline of the last line,
                # but splitlines(keepends=True) does.
                # Use strict byte matching if possible? No.
                # Just replace the whole lines.
                
                matches.append((start_index, end_index))
                
        return matches

    @staticmethod
    def _find_char_normalized_matches(file_content: str, search_block: str) -> List[Tuple[int, int]]:
        """
        Finds matches by stripping all whitespace, then mapping back to original indices.
        Returns list of (start_index, end_index) tuples.
        """
        # 1. Create mapping from 'normalized index' to 'original index'
        # normalized_map[i] = index in file_content of the i-th non-whitespace char
        normalized_map = []
        normalized_content_chars = []
        
        for i, char in enumerate(file_content):
            if not char.isspace():
                normalized_map.append(i)
                normalized_content_chars.append(char)
                
        normalized_content = "".join(normalized_content_chars)
        
        # 2. Normalize search block
        normalized_search = "".join(c for c in search_block if not c.isspace())
        
        if not normalized_search:
            return [] 
            
        matches = []
        start_search = 0
        
        while True:
            # Find in normalized string
            norm_start = normalized_content.find(normalized_search, start_search)
            if norm_start == -1:
                break
                
            norm_end = norm_start + len(normalized_search) # Exclusive end in normalized
            
            # Map back to original indices
            # The start in original is normalized_map[norm_start]
            # The end in original is the char AFTER the last matched char
            
            orig_start = normalized_map[norm_start]
            orig_end_inclusive_char_idx = normalized_map[norm_end - 1] 
            orig_end = orig_end_inclusive_char_idx + 1
            
            matches.append((orig_start, orig_end))
            start_search = norm_end

        return matches

    @staticmethod
    def _find_fuzzy_match(file_content: str, search_block: str, threshold: float = 0.85) -> Optional[Tuple[int, int]]:
        """
        Uses difflib to find the best matching block in the file.
        Returns (start, end) or None.
        """
        # 1. Fast Anchor: Find longest exact match to guess location
        matcher = difflib.SequenceMatcher(None, file_content, search_block, autojunk=False)
        match = matcher.find_longest_match(0, len(file_content), 0, len(search_block))
        
        if match.size < 10: # If best exact match is tiny, probably no match
            return None
            
        # 2. Window Extraction: Estimate bounds based on anchor
        estimated_start = match.a - match.b
        search_len = len(search_block)
        
        # Add slack for length differences
        slack = int(search_len * 0.2) + 20 
        
        start_idx = max(0, estimated_start - slack)
        end_idx = min(len(file_content), estimated_start + search_len + slack)
        
        candidate = file_content[start_idx:end_idx]
        
        # 3. Precision Check
        s = difflib.SequenceMatcher(None, candidate, search_block)
        
        if s.real_quick_ratio() < threshold - 0.2: 
             return None
        
        if s.ratio() >= threshold:
             # 4. Boundary Refinement
             blocks = s.get_matching_blocks()
             valid_blocks = [b for b in blocks if b.size > 0]
             if not valid_blocks:
                 return None
                 
             first_match = valid_blocks[0]
             last_match = valid_blocks[-1]
             
             rel_start = first_match.a 
             rel_end = last_match.a + last_match.size
             
             final_start = start_idx + rel_start
             final_end = start_idx + rel_end
             
             return (final_start, final_end)
             
        return None
