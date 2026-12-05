// ================================================================
// code-spans.js -- the one code-span rule for the chat (backslashpath)
// Classic script, loaded in index.html right before streaming-renderer.js.
// Shared by js/ui/streaming-renderer.js (live view) and
// js/components/format-pipeline.js (finished view) through window.CodeSpans.
// CommonMark: inside a code span or a fence a backslash is literal; only
// outside code does \` escape a backtick.
// ================================================================

window.CodeSpans = (function () {
    'use strict';

    /**
     * CommonMark-aligned inline code-span tokenizer (shared by both chat renderers).
     * Inside a code span of N backticks, backslashes are literal and never escape
     * the closing backticks. Outside a code span, `\`` escapes a literal backtick.
     * Unclosed or empty backtick runs stay literal plain text.
     *
     * @param {string} text
     * @returns {Array<{type: string, value: string}>}
     */
    function _tokenizeInlineCodeSpans(text) {
        var tokens = [];
        if (!text) return tokens;

        var len = text.length;
        var i = 0;
        var buf = '';
        var unmatchedLen = Object.create(null);

        function flushText() {
            if (buf) {
                tokens.push({ type: 'text', value: buf });
                buf = '';
            }
        }

        while (i < len) {
            var ch = text.charAt(i);

            if (ch === '\\' && i + 1 < len) {
                var bsStart = i;
                while (i < len && text.charAt(i) === '\\') i++;
                var bsCount = i - bsStart;
                if (i < len && text.charAt(i) === '`') {
                    if (bsCount % 2 === 1) {
                        if (bsCount > 1) buf += text.slice(bsStart, i - 1);
                        flushText();
                        tokens.push({ type: 'escaped-backtick', value: '`' });
                        i++;
                        continue;
                    }
                    buf += text.slice(bsStart, i);
                    continue;
                }
                buf += text.slice(bsStart, i);
                continue;
            }

            if (ch === '`') {
                var openStart = i;
                while (i < len && text.charAt(i) === '`') i++;
                var runLen = i - openStart;
                var closeStart = -1;

                if (!unmatchedLen[runLen]) {
                    var j = i;
                    while (j < len) {
                        if (text.charAt(j) === '`') {
                            var cStart = j;
                            while (j < len && text.charAt(j) === '`') j++;
                            if (j - cStart === runLen) {
                                closeStart = cStart;
                                break;
                            }
                        } else {
                            j++;
                        }
                    }
                    if (closeStart === -1) unmatchedLen[runLen] = true;
                }

                if (closeStart !== -1) {
                    var code = text.slice(i, closeStart);
                    if (code.length >= 2 &&
                        code.charAt(0) === ' ' &&
                        code.charAt(code.length - 1) === ' ' &&
                        /[^ ]/.test(code)) {
                        code = code.slice(1, -1);
                    }
                    flushText();
                    tokens.push({ type: 'code', value: code });
                    i = closeStart + runLen;
                } else {
                    buf += text.slice(openStart, i);
                }
                continue;
            }

            buf += ch;
            i++;
        }

        flushText();
        return tokens;
    }

    // Split fenced code blocks (``` or ~~~) line-by-line so backslashes inside fences stay literal
    // and fences ending at EOF without a trailing newline still close cleanly.
    function _splitFencedBlocks(text) {
        const segments = [];
        const lines = text.split('\n');
        let textLines = [];
        let i = 0;

        const flushTextLines = () => {
            if (textLines.length > 0) {
                segments.push({ type: 'text', value: textLines.join('\n') });
                textLines = [];
            }
        };

        while (i < lines.length) {
            const openMatch = lines[i].match(/^(`{3,}|~{3,})(\w*)\s*$/);
            if (openMatch) {
                const fenceChar = openMatch[1].charAt(0);
                const fenceLen = openMatch[1].length;
                const lang = openMatch[2] || '';
                let closeIdx = -1;
                for (let j = i + 1; j < lines.length; j++) {
                    const closeMatch = lines[j].match(/^(`{3,}|~{3,})\s*$/);
                    if (closeMatch && closeMatch[1].charAt(0) === fenceChar && closeMatch[1].length >= fenceLen) {
                        closeIdx = j;
                        break;
                    }
                }
                if (closeIdx !== -1) {
                    if (textLines.length > 0) {
                        segments.push({ type: 'text', value: textLines.join('\n') + '\n' });
                        textLines = [];
                    }
                    segments.push({
                        type: 'fence',
                        lang,
                        code: lines.slice(i + 1, closeIdx).join('\n')
                    });
                    i = closeIdx + 1;
                    if (i < lines.length) {
                        textLines.push('');
                    }
                    continue;
                }
            }
            textLines.push(lines[i]);
            i++;
        }

        flushTextLines();
        return segments;
    }

    return Object.freeze({
        tokenizeInlineCodeSpans: _tokenizeInlineCodeSpans,
        splitFencedBlocks: _splitFencedBlocks
    });
})();
