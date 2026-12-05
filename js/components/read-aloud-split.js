/*
 * readaloud-2 -- pure spoken-chunk splitter.
 *
 * Strips markdown punctuation, then queues sentences / headings / list
 * items / code-block phrases as separate utterances with pause metadata.
 * Toggle flags (thinking, tools) are inputs; persistence lives elsewhere.
 *
 * Plan: docs/PLANS/done/ide-phone/2026-09-18-readaloud-a-play-button-reads-the-last-reply-with-the-devices-own-voice.md
 */
(function () {
    'use strict';

    var PAUSE_PARAGRAPH = 350;
    var PAUSE_HEADING = 500;
    var PAUSE_LIST = 350;
    var TOOL_CARD_CAP = 200;

    function asSentence(text) {
        var t = stripSpokenMarkdown(text).replace(/\s+/g, ' ').trim();
        if (!t) return '';
        if (/[.!?]$/.test(t)) return t;
        return t + '.';
    }

    function stripSpokenMarkdown(text) {
        var t = String(text == null ? '' : text);
        t = t.replace(/`([^`]+)`/g, '$1');
        t = t.replace(/\[([^\]]+)\]\([^)]*\)/g, '$1');
        t = t.replace(/[*_~]+/g, '');
        t = t.replace(/^#{1,6}\s+/gm, '');
        t = t.replace(/[#>]+/g, '');
        t = t.replace(/\s+/g, ' ').trim();
        return t;
    }

    function splitSentences(text) {
        var t = stripSpokenMarkdown(text);
        if (!t) return [];
        var parts = t.split(/(?<=[.!?])\s+/);
        var out = [];
        for (var i = 0; i < parts.length; i++) {
            var s = asSentence(parts[i]);
            if (s) out.push(s);
        }
        return out;
    }

    function oneLine(value) {
        var t = String(value == null ? '' : value);
        t = t.replace(/\s+/g, ' ').trim();
        return t;
    }

    function firstLine(value) {
        var t = String(value == null ? '' : value).replace(/\r\n/g, '\n');
        var line = t.split('\n')[0] || '';
        return line.replace(/\s+/g, ' ').trim();
    }

    function toolSentence(tool) {
        tool = tool || {};
        var name = oneLine(tool.name || 'tool');
        var input = oneLine(tool.input);
        var result = firstLine(tool.result);
        var s = name + ' input: ' + input + ' result: ' + result;
        if (s.length > TOOL_CARD_CAP) s = s.slice(0, TOOL_CARD_CAP);
        return s;
    }

    function blocksFromMarkdown(md) {
        var text = String(md == null ? '' : md).replace(/\r\n/g, '\n');
        var lines = text.split('\n');
        var blocks = [];
        var para = [];
        var i = 0;

        function flushPara() {
            if (!para.length) return;
            var raw = para.join('\n').trim();
            para = [];
            if (raw) blocks.push({ type: 'paragraph', text: raw });
        }

        while (i < lines.length) {
            var line = lines[i];
            if (line.slice(0, 3) === '```') {
                flushPara();
                var code = [];
                i += 1;
                while (i < lines.length && lines[i].slice(0, 3) !== '```') {
                    code.push(lines[i]);
                    i += 1;
                }
                if (i < lines.length) i += 1;
                blocks.push({ type: 'code-block', lines: code.length });
                continue;
            }
            var heading = /^(#{1,6})\s+(.+)$/.exec(line);
            if (heading) {
                flushPara();
                blocks.push({ type: 'heading', text: heading[2] });
                i += 1;
                continue;
            }
            var list = /^\s*([-*+]|\d+\.)\s+(.+)$/.exec(line);
            if (list) {
                flushPara();
                blocks.push({ type: 'list-item', text: list[2] });
                i += 1;
                continue;
            }
            if (!String(line).trim()) {
                flushPara();
                i += 1;
                continue;
            }
            para.push(line);
            i += 1;
        }
        flushPara();
        return blocks;
    }

    function pushSentences(out, sentences, lastPause) {
        for (var i = 0; i < sentences.length; i++) {
            out.push({
                text: sentences[i],
                pauseAfterMs: i === sentences.length - 1 ? lastPause : 0
            });
        }
    }

    function chunksFromBlocks(blocks) {
        var out = [];
        var list = blocks || [];
        for (var i = 0; i < list.length; i++) {
            var b = list[i];
            if (!b) continue;
            if (b.type === 'heading') {
                var h = asSentence(b.text);
                if (h) out.push({ text: h, pauseAfterMs: PAUSE_HEADING });
                continue;
            }
            if (b.type === 'list-item') {
                var item = asSentence(b.text);
                if (item) out.push({ text: item, pauseAfterMs: PAUSE_LIST });
                continue;
            }
            if (b.type === 'code-block') {
                var n = b.lines;
                if (typeof n !== 'number') n = lineCount(b.text);
                var phrase = 'code block, ' + n + ' line' + (n === 1 ? '' : 's');
                out.push({ text: asSentence(phrase), pauseAfterMs: PAUSE_PARAGRAPH });
                continue;
            }
            if (b.type === 'thinking') {
                var thought = splitSentences(b.text);
                if (thought.length) {
                    thought[0] = 'Thinking: ' + thought[0].replace(/^Thinking:\s*/i, '');
                    pushSentences(out, thought, PAUSE_PARAGRAPH);
                }
                continue;
            }
            if (b.type === 'tool') {
                var spoken = asSentence(toolSentence(b));
                if (spoken.length > TOOL_CARD_CAP) spoken = spoken.slice(0, TOOL_CARD_CAP);
                if (spoken) out.push({ text: spoken, pauseAfterMs: PAUSE_PARAGRAPH });
                continue;
            }
            pushSentences(out, splitSentences(b.text || ''), PAUSE_PARAGRAPH);
        }
        return out;
    }

    function lineCount(text) {
        var normalized = String(text == null ? '' : text).replace(/\r\n/g, '\n');
        var parts = normalized.split('\n');
        if (parts.length && parts[parts.length - 1] === '') parts.pop();
        return parts.length;
    }

    function splitSpokenChunks(input) {
        if (typeof input === 'string') input = { reply: input };
        input = input || {};
        var blocks = [];
        if (input.includeThinking && input.thinking) {
            blocks.push({ type: 'thinking', text: input.thinking });
        }
        var replyBlocks = input.replyBlocks || blocksFromMarkdown(input.reply || '');
        for (var r = 0; r < replyBlocks.length; r++) blocks.push(replyBlocks[r]);
        if (input.includeTools && input.tools && input.tools.length) {
            for (var t = 0; t < input.tools.length; t++) {
                var tool = input.tools[t] || {};
                blocks.push({
                    type: 'tool',
                    name: tool.name,
                    input: tool.input,
                    result: tool.result
                });
            }
        }
        return chunksFromBlocks(blocks);
    }

    function shouldSkipReply(node) {
        if (!node || node.nodeType !== 1) return false;
        var list = node.classList;
        if (!list) return false;
        if (list.contains('tool-card')) return true;
        if (list.contains('file-diff-card') || list.contains('fdc-root')) return true;
        if (list.contains('hr-msg-actions')) return true;
        if (list.contains('thought-accordion')) return true;
        return false;
    }

    function collectInline(node, parts) {
        if (!node) return;
        if (node.nodeType === 3) {
            var raw = node.textContent || '';
            if (!/\S/.test(raw)) return;
            parts.push(raw);
            return;
        }
        if (node.nodeType !== 1) return;
        if (shouldSkipReply(node)) return;
        if (node.nodeName === 'BR') {
            parts.push(' ');
            return;
        }
        if (node.nodeName === 'PRE' || node.nodeName === 'LI') return;
        if (/^H[1-6]$/.test(node.nodeName)) return;
        if (node.nodeName === 'SUMMARY') return;
        var kids = node.childNodes || node.children || [];
        for (var i = 0; i < kids.length; i++) collectInline(kids[i], parts);
    }

    function inlineText(node) {
        var parts = [];
        collectInline(node, parts);
        return parts.join(' ');
    }

    function extractTool(node) {
        var name = (node.getAttribute && (node.getAttribute('data-tool-name') || node.getAttribute('data-tool')))
            || '';
        if (!name) {
            var named = node.querySelector && (
                node.querySelector('.tool-name')
                || node.querySelector('[data-tool-name]')
            );
            if (named) {
                name = named.getAttribute && named.getAttribute('data-tool-name')
                    ? named.getAttribute('data-tool-name')
                    : (named.textContent || '');
            }
        }
        if (!name) {
            var spans = node.querySelectorAll ? node.querySelectorAll('span') : [];
            if (spans.length) name = spans[0].textContent || '';
        }
        var inputNode = node.querySelector && (
            node.querySelector('.args-container')
            || node.querySelector('.tool-input')
            || node.querySelector('pre')
        );
        var resultNode = node.querySelector && (
            node.querySelector('.tool-result')
            || node.querySelector('.tool-output')
        );
        return {
            type: 'tool',
            name: oneLine(name) || 'tool',
            input: inputNode ? (inputNode.textContent || '') : '',
            result: resultNode ? (resultNode.textContent || '') : ''
        };
    }

    function thinkingTextFromTurn(turn) {
        if (!turn || !turn.querySelectorAll) return '';
        var nodes = turn.querySelectorAll('.thought-accordion');
        var parts = [];
        for (var i = 0; i < nodes.length; i++) {
            var acc = nodes[i];
            var body = acc.querySelector
                && (acc.querySelector('.thought-content') || acc.querySelector('.thought-body'));
            if (body) {
                parts.push(inlineText(body));
                continue;
            }
            var kids = acc.childNodes || acc.children || [];
            for (var k = 0; k < kids.length; k++) {
                if (kids[k].nodeName === 'SUMMARY') continue;
                parts.push(inlineText(kids[k]));
            }
        }
        return parts.join(' ').replace(/\s+/g, ' ').trim();
    }

    function walkReply(node, blocks, opts) {
        if (!node) return;
        if (node.nodeType !== 1) {
            if (node.nodeType === 3 && /\S/.test(node.textContent || '')) {
                blocks.push({ type: 'paragraph', text: node.textContent });
            }
            return;
        }
        if (node.classList && node.classList.contains('thought-accordion')) return;
        if (node.classList && node.classList.contains('hr-msg-actions')) return;
        if (node.classList && (node.classList.contains('file-diff-card') || node.classList.contains('fdc-root'))) return;
        if (node.classList && node.classList.contains('tool-card')) {
            if (opts && opts.includeTools) blocks.push(extractTool(node));
            return;
        }
        if (node.nodeName === 'PRE') {
            blocks.push({ type: 'code-block', lines: lineCount(node.textContent || '') });
            return;
        }
        if (/^H[1-6]$/.test(node.nodeName)) {
            blocks.push({ type: 'heading', text: inlineText(node) || (node.textContent || '') });
            return;
        }
        if (node.nodeName === 'LI') {
            var itemParts = [];
            var liKids = node.childNodes || [];
            for (var li = 0; li < liKids.length; li++) collectInline(liKids[li], itemParts);
            for (var lj = 0; lj < liKids.length; lj++) {
                if (liKids[lj].nodeName === 'PRE') {
                    itemParts.push('code block, ' + lineCount(liKids[lj].textContent || '') + ' lines');
                }
            }
            blocks.push({ type: 'list-item', text: itemParts.join(' ') });
            return;
        }
        if (node.nodeName === 'P') {
            var pText = inlineText(node);
            if (pText && /\S/.test(pText)) blocks.push({ type: 'paragraph', text: pText });
            var pKids = node.childNodes || [];
            for (var pk = 0; pk < pKids.length; pk++) {
                if (pKids[pk].nodeName === 'PRE') {
                    blocks.push({ type: 'code-block', lines: lineCount(pKids[pk].textContent || '') });
                }
            }
            return;
        }
        if (node.nodeName === 'UL' || node.nodeName === 'OL') {
            var items = node.childNodes || [];
            for (var u = 0; u < items.length; u++) walkReply(items[u], blocks, opts);
            return;
        }
        var children = node.childNodes || node.children || [];
        var leftover = [];
        for (var i = 0; i < children.length; i++) {
            var child = children[i];
            if (child.nodeType === 3) {
                leftover.push(child.textContent || '');
                continue;
            }
            if (child.nodeType !== 1) continue;
            if (leftover.length) {
                var joined = leftover.join(' ');
                leftover = [];
                if (/\S/.test(joined)) blocks.push({ type: 'paragraph', text: joined });
            }
            walkReply(child, blocks, opts);
        }
        if (leftover.length) {
            var tail = leftover.join(' ');
            if (/\S/.test(tail)) blocks.push({ type: 'paragraph', text: tail });
        }
    }

    function chunksForTurn(turn, opts) {
        opts = opts || {};
        var blocks = [];
        if (opts.includeThinking) {
            var thinking = thinkingTextFromTurn(turn);
            if (thinking) blocks.push({ type: 'thinking', text: thinking });
        }
        var body = (turn && turn.querySelector && turn.querySelector('.chat-body')) || turn;
        walkReply(body, blocks, opts);
        return chunksFromBlocks(blocks);
    }

    window.ReadAloudSplit = {
        PAUSE_PARAGRAPH: PAUSE_PARAGRAPH,
        PAUSE_HEADING: PAUSE_HEADING,
        PAUSE_LIST: PAUSE_LIST,
        stripSpokenMarkdown: stripSpokenMarkdown,
        asSentence: asSentence,
        splitSentences: splitSentences,
        blocksFromMarkdown: blocksFromMarkdown,
        chunksFromBlocks: chunksFromBlocks,
        splitSpokenChunks: splitSpokenChunks,
        chunksForTurn: chunksForTurn,
        thinkingTextFromTurn: thinkingTextFromTurn
    };
})();
