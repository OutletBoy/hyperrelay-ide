
/**
 * StreamSegmenter
 * Parses a continuous text stream into renderable segments (Text vs Actions).
 * 
 * Strategy:
 * - Accumulates text until a potential tag start `<` is seen.
 * - Buffers characters to detect if it matches a known action tag (e.g., `<patch>`).
 * - If match: Closes current TEXT segment, starts ACTION segment.
 * - If mismatch: Flushes buffer back to TEXT segment.
 * - Detects closing tag `</patch>` to finalize ACTION segment.
 */

class StreamSegmenter {
    constructor() {
        this.segments = []; // { type: 'text'|'action', content: '', status?: 'pending'|'done' }
        this.buffer = '';   // Temporary character buffer
        this.state = 'TEXT'; // 'TEXT' | 'BUFFERING_TAG' | 'INSIDE_ACTION'
        this.currentTagType = null; // 'patch' | 'file' | etc.
        
        // Initialize with one empty text segment
        this.segments.push({ type: 'text', content: '' });
    }

    /**
     * Process a new chunk of text from the stream
     * @param {string} chunk 
     * @returns {Array} Updated segments list
     */
    process(chunk) {
        for (let i = 0; i < chunk.length; i++) {
            const char = chunk[i];
            this._processChar(char);
        }
        return this.segments;
    }

    _processChar(char) {
        const currentSegment = this.segments[this.segments.length - 1];

        switch (this.state) {
            case 'TEXT':
                if (char === '<') {
                    this.state = 'BUFFERING_TAG';
                    this.buffer = '<';
                } else {
                    currentSegment.content += char;
                }
                break;

            case 'BUFFERING_TAG':
                this.buffer += char;
                
                // Check if buffer matches a known start tag
                if (this._isStartTag(this.buffer)) {
                    // 1. Close current Text segment (if it has content)
                    // (Actually we keep the text segment, just start a new Action one)
                    
                    // 2. Start new Action segment
                    const tagType = this._getTagType(this.buffer);
                    this.segments.push({ 
                        type: 'action', 
                        tag: tagType,
                        content: this.buffer, // Include the opening tag in content for now
                        status: 'streaming'
                    });
                    
                    this.state = 'INSIDE_ACTION';
                    this.currentTagType = tagType;
                    this.buffer = '';
                } 
                // Check if buffer is definitely NOT a tag (e.g. "< " or "<b")
                // Simplified check: if length > 10 and no match, assume text
                else if (this.buffer.length > 20) {
                     // Flush buffer to text
                     currentSegment.content += this.buffer;
                     this.state = 'TEXT';
                     this.buffer = '';
                }
                break;

            case 'INSIDE_ACTION':
                currentSegment.content += char;
                
                // Check for closing tag
                // We optimize by only checking if the last char is '>'
                if (char === '>') {
                    const closingTag = `</${this.currentTagType}>`;
                    if (currentSegment.content.endsWith(closingTag)) {
                        currentSegment.status = 'complete';
                        
                        // Start a new text segment for subsequent content
                        this.segments.push({ type: 'text', content: '' });
                        this.state = 'TEXT';
                        this.currentTagType = null;
                    }
                }
                break;
        }
    }

    _isStartTag(str) {
        // Supported tags
        return /^<(patch|file|shell|tool)/.test(str) && str.endsWith('>'); // Too strict? 
        // Actually, we need to detect the OPENING tag fully.
        // Regex for partial match is hard.
        // Let's assume standard format: <patch path="...">
    }

    // Improved tag detection helper needed...
    // For prototype, we'll assume strict format checking later.
    _getTagType(str) {
        if (str.includes('patch')) return 'patch';
        if (str.includes('file')) return 'file';
        if (str.includes('shell')) return 'shell';
        return 'unknown';
    }
}

// Export for testing
if (typeof module !== 'undefined') module.exports = StreamSegmenter;
