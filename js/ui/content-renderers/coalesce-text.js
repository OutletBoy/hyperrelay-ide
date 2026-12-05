// Extracted from js/renderer.js -- static _coalesceTextParts
// Part of Sprint 11 Wave 1A monolith decomposition.
// No escapeHtml dependency -- pure data manipulation.

// ════════════════════════════════════════════════════════════════════════
// PHASE 9.9.9: CONTENT PART COALESCING
// Merges adjacent text parts to prevent fragmented/scrambled display.
// During relay handoffs, streaming can fragment text into many small parts.
// This also deduplicates text that appears multiple times.
// ════════════════════════════════════════════════════════════════════════
export function _coalesceTextParts(contentArray) {
    if (!Array.isArray(contentArray) || contentArray.length === 0) {
        return contentArray;
    }

    const result = [];
    let pendingText = null;

    for (const part of contentArray) {
        if (!part || typeof part !== 'object') continue;

        if (part.type === 'text') {
            const text = (part.text || part.content || '').trim();
            if (!text) continue;

            if (pendingText === null) {
                // Start accumulating text
                pendingText = text;
            } else {
                // Check if this text is a duplicate or subset of pending
                if (pendingText.includes(text)) {
                    // Skip duplicate/subset text
                    continue;
                }
                if (text.includes(pendingText)) {
                    // New text contains old - replace with new
                    pendingText = text;
                    continue;
                }
                // Merge adjacent text parts with proper spacing
                pendingText += '\n\n' + text;
            }
        } else {
            // Non-text part - flush pending text first
            if (pendingText !== null) {
                result.push({ type: 'text', text: pendingText });
                pendingText = null;
            }
            result.push(part);
        }
    }

    // Flush any remaining text
    if (pendingText !== null) {
        result.push({ type: 'text', text: pendingText });
    }

    return result;
}
