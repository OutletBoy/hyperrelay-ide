"""
Phase 17: Agent Name Resolver for Relay System
Allows fuzzy matching of agent names for !Name summoning.
"""
from typing import Dict, List, Optional, Tuple
import re


def _normalize_name(name: str) -> str:
    """Normalize agent name for matching - convert hyphens to spaces, lowercase, strip."""
    return name.lower().strip().replace('-', ' ').replace('_', ' ')


def _collapse_name(name: str) -> str:
    """
    Aggressively collapse name for fuzzy matching.
    Removes ALL separators (spaces, hyphens, underscores, dots) so:
    - GPT-5.1 → gpt51
    - GPT5.1 → gpt51  
    - GPT 5.1 → gpt51
    - Gemini 3 Pro → gemini3pro
    All would match each other!
    """
    import re
    # Remove all non-alphanumeric characters and lowercase
    return re.sub(r'[^a-z0-9]', '', name.lower())


def resolve_agent_from_query(query: str, roster: Dict, current_agent_id: str = None) -> Optional[Tuple[Dict, str]]:
    """
    Phase 17: Resolve an agent from a fuzzy name query (!Dave, !Gemini 2, etc.)
    
    Priority Hierarchy:
    1. Exact name match (case-insensitive)
    2. Partial name match (contains query, case-insensitive)
    3. Role name fallback
    4. Conflict handling: Prefer agent that is NOT the current active agent
    
    Args:
        query: The name/query to search for (e.g., "Dave", "Gemini 2", "Architect")
        roster: The roster dict containing 'agents' list
        current_agent_id: The ID of the currently active agent (to avoid self-summon)
    
    Returns:
        Tuple of (agent_dict, match_type) if found, None if no match
        match_type: 'exact', 'partial', 'role', or 'conflict_resolved'
    """
    if not query or not roster:
        return None
    
    query_lower = query.lower().strip()
    query_normalized = _normalize_name(query)  # "GPT 5.1" and "GPT-5.1" both become "gpt 5.1"
    # Filter out summarizer agents — they exist solely for checkpoint summarization
    # and must NEVER be handoff targets in chat or heartbeat mode
    agents = [a for a in roster.get('agents', []) if not a.get('is_summarizer')]
    
    if not agents:
        return None
    
    # MINIMUM LENGTH CHECK: Prevent single-letter matches like "I" matching "Gemini"
    if len(query_lower) < 2:
        print(f"⚠️ [Agent Resolver] Query too short: '{query}' - minimum 2 characters required")
        return None
    
    # PRIORITY 0: SLUG Match (new bracketed protocol - e.g., "gpt51", "gem3", "opus")
    # This is the primary method for the new [!slug] format
    for agent in agents:
        agent_slug = agent.get('slug', '').lower().strip()
        if agent_slug and agent_slug == query_lower:
            print(f"✅ [Agent Resolver] SLUG match: '{query}' → '{agent.get('name')}' (slug={agent_slug})")
            return (agent, 'slug_match')
    
    # PRIORITY 0.5: Exact ID Match (e.g., "gemini-3-pro-r7wa")
    # This allows precise selection when multiple agents have similar names
    for agent in agents:
        agent_id = agent.get('id', '').lower().strip()
        if agent_id == query_lower:
            print(f"✅ [Agent Resolver] ID match: '{query}' → '{agent.get('name')}' (id={agent.get('id')})")
            return (agent, 'id_match')
    
    # PRIORITY 0.5: Name + Role Match (e.g., "!Gemini architect" or "!Gemini 3 Pro architect")
    # Check if query ends with a role identifier
    query_words = query_normalized.split()
    if len(query_words) >= 2:
        potential_role = query_words[-1]  # Last word might be a role
        name_part = ' '.join(query_words[:-1])  # Everything except last word
        
        for agent in agents:
            agent_name_normalized = _normalize_name(agent.get('name', ''))
            agent_role = agent.get('role_id', '').lower().strip()
            
            # Check if name matches (partial or word-set) AND role matches
            name_matches = (name_part in agent_name_normalized) or (set(name_part.split()) == set(agent_name_normalized.split()))
            role_matches = (potential_role == agent_role) or (potential_role in agent_role)
            
            if name_matches and role_matches:
                print(f"✅ [Agent Resolver] Name+Role match: '{query}' → '{agent.get('name')}' (role={agent_role})")
                return (agent, 'name_role')
    
    # PRIORITY 1: Exact Name Match (case-insensitive, normalized for hyphens/spaces)
    # "GPT 5.1" matches "GPT-5.1", "Claude_Haiku" matches "Claude Haiku"
    for agent in agents:
        agent_name_normalized = _normalize_name(agent.get('name', ''))
        if agent_name_normalized == query_normalized:
            print(f"✅ [Agent Resolver] Normalized exact match: '{query}' → '{agent.get('name')}'")
            return (agent, 'exact')
    
    # PRIORITY 1.5: Word-Set Match (same words, any order)
    # Handles "Gemini Pro 3" matching "Gemini 3 Pro"
    query_words_set = set(query_normalized.split())
    for agent in agents:
        agent_name_normalized = _normalize_name(agent.get('name', ''))
        agent_words = set(agent_name_normalized.split())
        if query_words_set == agent_words:
            print(f"✅ [Agent Resolver] Word-set match: '{query}' → '{agent.get('name')}'")
            return (agent, 'word_set')
    
    # PRIORITY 1.75: Collapsed Match (ignore ALL separators)
    # "GPT5.1" matches "GPT-5.1", "Gemini3Pro" matches "Gemini 3 Pro"
    query_collapsed = _collapse_name(query)
    for agent in agents:
        agent_collapsed = _collapse_name(agent.get('name', ''))
        agent_id_collapsed = _collapse_name(agent.get('id', ''))
        if query_collapsed == agent_collapsed or query_collapsed == agent_id_collapsed:
            print(f"✅ [Agent Resolver] Collapsed match: '{query}' → '{agent.get('name')}' (collapsed: {query_collapsed}={agent_collapsed})")
            return (agent, 'collapsed')
    
    # PRIORITY 2: Partial Name Match (contains query, normalized)
    partial_matches = []
    for agent in agents:
        agent_name_normalized = _normalize_name(agent.get('name', ''))
        if query_normalized in agent_name_normalized:
            partial_matches.append(agent)
    
    if len(partial_matches) == 1:
        return (partial_matches[0], 'partial')
    elif len(partial_matches) > 1:
        # Conflict: Multiple partial matches
        # Prefer agent that is NOT the current agent
        for agent in partial_matches:
            if agent.get('id') != current_agent_id:
                return (agent, 'conflict_resolved')
        # If all matches are current agent, return first one
        return (partial_matches[0], 'partial')
    
    # PRIORITY 3: Role Fallback (LAST RESORT ONLY)
    # Phase 17 Update: Heavily deprioritize role matching
    # Only check roles if query looks like a role ID (all lowercase, no spaces)
    # This prevents "detective" from matching when user meant an agent named "Detective Dave"
    if query_lower.islower() and ' ' not in query_lower:
        # Query looks like a role ID, check as fallback
        for agent in agents:
            role_id = agent.get('role_id', '').lower().strip()
            if role_id == query_lower:
                # Prefer agent that is NOT current
                if agent.get('id') != current_agent_id:
                    return (agent, 'role_fallback')
        
        # If no non-current agent found, return any role match
        for agent in agents:
            role_id = agent.get('role_id', '').lower().strip()
            if role_id == query_lower:
                return (agent, 'role_fallback')
    
    # No match found
    return None


def extract_relay_tags(text: str, roster: Dict = None) -> List[str]:
    """
    Phase 17+: Extract relay tags from text.
    
    BRACKETED SLUG PROTOCOL (PRIMARY):
    Matches: [!gpt51], [!gem3], [!opus], etc.
    The brackets provide unambiguous boundaries - no more name guessing.
    
    LEGACY FALLBACK:
    Matches: !Dave, !Gemini 2, !Claude_Haiku, etc.
    Used if no bracketed slug is found.
    
    Args:
        text: The text to search for relay tags
        roster: Optional roster dict - if provided, matches against known agents/slugs
    
    Returns:
        List of extracted slugs/names (without the ! prefix or brackets)
    """
    if not text:
        return []
    
    # ================================================================
    # PHASE 1: BRACKETED SLUG PROTOCOL [!slug]
    # Pattern is defined in AgentManager (Single Source of Truth)
    # Fallback to local pattern if AgentManager not available
    # ================================================================
    try:
        from server.agent_manager import get_agent_manager
        agent_manager = get_agent_manager()
        bracketed_pattern = agent_manager.get_relay_regex()
    except Exception:
        # Fallback if AgentManager not initialized yet
        bracketed_pattern = r'\[!([a-z0-9]+)\]'
    
    bracketed_matches = re.findall(bracketed_pattern, text)
    
    if bracketed_matches:
        print(f"[DEBUG RELAY] Found bracketed slugs: {bracketed_matches}")
        # Return the slugs directly - they're already clean
        return bracketed_matches
    
    # ================================================================
    # PHASE 2: LEGACY FALLBACK - !Name pattern
    # Only used if no bracketed slug found
    # ================================================================
    print(f"[DEBUG RELAY] No bracketed slugs found, falling back to legacy !Name pattern")
    
    # Match !Name pattern - strip markdown formatting first
    text = re.sub(r'\*\*(![\w\s().\-]+?)\*\*', r'\1', text)  # Remove **!Name**
    text = re.sub(r'\*(![\w\s().\-]+?)\*', r'\1', text)      # Remove *!Name*
    
    # BLOCKLIST: Common placeholder/example names to ignore
    RELAY_BLOCKLIST = {
        'name', 'agentname', 'agent', 'example', 'placeholder', 'target',
        'username', 'user', 'here', 'someone', 'anybody', 'anyone',
        'todo', 'fixme', 'note', 'important', 'warning', 'error',
        'teamname', 'botname', 'ainame', 'modelname'
    }
    
    # Build set of known agent names, IDs, and SLUGS for smart matching
    known_agents = set()
    known_slugs = {}  # slug -> agent name mapping
    if roster:
        for agent in roster.get('agents', []):
            if agent.get('enabled', True):
                # Add name (lowercase for matching)
                name = agent.get('name', '').lower().strip()
                if name:
                    known_agents.add(name)
                # Add ID
                agent_id = agent.get('id', '').lower().strip()
                if agent_id:
                    known_agents.add(agent_id)
                # Add SLUG (new protocol)
                slug = agent.get('slug', '').lower().strip()
                if slug:
                    known_agents.add(slug)
                    known_slugs[slug] = agent.get('name', slug)
    
    print(f"[DEBUG RELAY] Known agents for matching: {known_agents}")
    
    # Find all positions where ! appears followed by text
    unique_matches = []
    seen = set()
    
    # Pattern to find ! followed by potential agent name text
    # Captures up to 8 words (generous limit for names like "Gemini 3 Pro (2nd)")
    pattern = r'!([A-Za-z0-9_()\-. ]+)'
    
    for match in re.finditer(pattern, text):
        candidate = match.group(1).strip()
        print(f"[DEBUG RELAY] Raw candidate: '{candidate}'")
        
        if not candidate:
            continue
        
        # Try to find the best matching agent name by progressively shortening
        # Start with full candidate and try shorter prefixes
        words = candidate.split()
        matched_name = None
        
        # If we have a roster, try to match against known agents
        if known_agents:
            # Try progressively shorter word combinations (up to 5 words max for agent names)
            max_words = min(len(words), 5)
            for num_words in range(max_words, 0, -1):
                test_name = ' '.join(words[:num_words]).lower().strip()
                
                # Check for exact match
                if test_name in known_agents:
                    matched_name = ' '.join(words[:num_words])
                    print(f"[DEBUG RELAY] Matched agent: '{matched_name}' (exact)")
                    break
                
                # Check for word-set match (same words, any order)
                test_words = set(test_name.split())
                for known in known_agents:
                    if set(known.split()) == test_words:
                        matched_name = ' '.join(words[:num_words])
                        print(f"[DEBUG RELAY] Matched agent: '{matched_name}' (word-set)")
                        break
                if matched_name:
                    break
        
        # If no roster or no match found, fall back to limiting to 4 words max
        if not matched_name:
            # Limit to 4 words as a reasonable agent name length
            max_name_words = min(len(words), 4)
            matched_name = ' '.join(words[:max_name_words])
            print(f"[DEBUG RELAY] No roster match, using first {max_name_words} words: '{matched_name}'")
        
        # Skip blocklisted names
        if matched_name.lower() in RELAY_BLOCKLIST:
            print(f"[DEBUG RELAY] Blocked placeholder: '{matched_name}'")
            continue
        
        # Add to unique matches
        if matched_name and matched_name not in seen:
            seen.add(matched_name)
            unique_matches.append(matched_name)
    
    print(f"[DEBUG RELAY] Final matches: {unique_matches}")
    return unique_matches


def format_relay_context(summoner_name: str, original_query: str, summoned_name: str) -> str:
    """
    Phase 17+: Format the context message for a summoned agent.
    
    Args:
        summoner_name: Name of the agent who summoned
        original_query: The original user query or AI response
        summoned_name: Name of the agent being summoned
    
    Returns:
        Formatted context string
    """
    context = f"""[RELAY HANDOFF]
You ({summoned_name}) have been summoned into this conversation by {summoner_name}.

**IMPORTANT RELAY RULES:**
1. DO NOT fabricate or hallucinate actions you haven't taken (no fake file writes, no fake tool calls)
2. Respond naturally to continue the conversation
3. To hand off to another agent, use the BRACKETED SLUG format `[!slug]` at the END of your message
4. Check your RELAY DIRECTORY in the system prompt for available slugs
5. Keep the conversation flowing naturally - don't over-explain the relay system

**Previous context from {summoner_name}:**
{original_query}

Now respond as {summoned_name}, continuing the conversation naturally.
"""
    return context
