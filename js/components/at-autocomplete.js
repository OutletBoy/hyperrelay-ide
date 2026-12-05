// js/components/at-autocomplete.js
// T6.8e: @ Reference File Autocomplete system
// Extracted from index.html inline script

(function initAtAutocomplete() {
    const input = document.getElementById('prompt-input');
    const chatHistory = document.getElementById('chat-history');
    const suggestionsBox = document.getElementById('file-suggestions');
    if (!input || !suggestionsBox) return;

    let projectFiles = [];
    let activeIndex = 0;

    // Expose for file-references.js (Phase 30) and file-explorer refresh
    window.projectFiles = projectFiles;

    // Fetch file list on load
    async function loadProjectFiles() {
        try {
            const response = await fetch('/api/files/list');
            if (response.ok) {
                const data = await response.json();
                projectFiles = data.files || data;
                window.projectFiles = projectFiles; // Keep window ref in sync
                console.log('[@ System] Loaded', projectFiles.length, 'files');
            }
        } catch (err) {
            console.error('[@ System] Failed to load file list:', err);
        }
    }
    window.loadProjectFiles = loadProjectFiles;

    // Phase 33: Auto-expand input + @ file autocomplete
    input.addEventListener('input', function (e) {
        // ContentEditable auto-expands via CSS (min/max-height + overflow-y)

        const text = window.getComposerText ? window.getComposerText() : (input.textContent || '');
        const cursorPosition = window.getComposerCursorOffset ? window.getComposerCursorOffset() : text.length;

        // Find the last "@" before the cursor
        const lastAt = text.lastIndexOf('@', cursorPosition - 1);

        if (lastAt !== -1) {
            // Get text between @ and cursor (the search term)
            const query = text.substring(lastAt + 1, cursorPosition);

            // If query contains spaces, user isn't trying to mention anymore
            if (query.includes(' ') || query.includes('\n')) {
                hideSuggestions();
                return;
            }

            showSuggestions(query, lastAt);
        } else {
            hideSuggestions();
        }
    });

    // Show and filter suggestions
    function showSuggestions(query, atIndex) {
        const matches = projectFiles.filter(file =>
            file.toLowerCase().includes(query.toLowerCase())
        ).slice(0, 15); // Limit to 15 results

        if (matches.length === 0) {
            hideSuggestions();
            return;
        }

        const html = matches.map((file, index) => {
            const ext = file.split('.').pop().toLowerCase();
            const icon = getFileIcon(ext);
            return `<div class="suggestion-item ${index === 0 ? 'active' : ''}" 
                     data-file="${file}" data-at="${atIndex}">
                    <i class="fa-solid ${icon}"></i>
                    <span>${file}</span>
                </div>`;
        }).join('');

        suggestionsBox.innerHTML = html;
        // Position fixed popup above the textarea
        var rect = input.getBoundingClientRect();
        suggestionsBox.style.left = rect.left + 'px';
        suggestionsBox.style.width = rect.width + 'px';
        suggestionsBox.style.bottom = (window.innerHeight - rect.top + 4) + 'px';
        suggestionsBox.style.display = 'block';
        activeIndex = 0;

        // Add click handlers
        document.querySelectorAll('.suggestion-item').forEach(item => {
            item.addEventListener('click', function () {
                selectFile(this.dataset.file, parseInt(this.dataset.at));
            });
        });
    }

    function getFileIcon(ext) {
        const icons = {
            'js': 'fa-js', 'ts': 'fa-code', 'py': 'fa-python',
            'html': 'fa-html5', 'css': 'fa-css3-alt', 'json': 'fa-brackets-curly',
            'md': 'fa-file-lines', 'txt': 'fa-file-lines',
            'jsx': 'fa-react', 'tsx': 'fa-react'
        };
        return icons[ext] || 'fa-file-code';
    }

    function hideSuggestions() {
        suggestionsBox.style.display = 'none';
        suggestionsBox.innerHTML = '';
    }

    // Map a clean-text offset (ZWSP-stripped) to a DOM node+offset pair
    function _findDomPosition(root, cleanOffset) {
        var walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null, false);
        var count = 0;
        var node;
        while ((node = walker.nextNode())) {
            var raw = node.textContent;
            var cleanLen = 0;
            for (var c = 0; c < raw.length; c++) {
                if (raw.charCodeAt(c) !== 0x200B) cleanLen++;
            }
            if (count + cleanLen >= cleanOffset) {
                var target = cleanOffset - count;
                var seen = 0;
                for (var j = 0; j < raw.length; j++) {
                    if (raw.charCodeAt(j) !== 0x200B) {
                        if (seen === target) return { node: node, offset: j };
                        seen++;
                    }
                }
                return { node: node, offset: raw.length };
            }
            count += cleanLen;
        }
        return null;
    }

    // Insert selected file as a styled chip
    function selectFile(filename, atIndex) {
        // Re-focus first: clicking a suggestion item moves focus out of the
        // contenteditable, which makes getComposerCursorOffset() unreliable.
        input.focus();

        // Compute cursor position from text content rather than the browser
        // selection (which may still point at the clicked suggestion item).
        // The query runs from @+1 to the next whitespace or end-of-text.
        var text = window.getComposerText ? window.getComposerText() : (input.textContent || '');
        var rest = text.substring(atIndex + 1);
        var endIdx = rest.search(/[\s\n]/);
        var cursorPos = endIdx === -1 ? text.length : atIndex + 1 + endIdx;

        var startPos = _findDomPosition(input, atIndex);
        var endPos = _findDomPosition(input, cursorPos);

        if (!startPos || !endPos) {
            var before = text.substring(0, atIndex);
            var after = text.substring(cursorPos);
            if (window.setComposerText) {
                window.setComposerText(before + '@' + filename + ' ' + after);
            }
            hideSuggestions();
            return;
        }

        var chip = document.createElement('span');
        chip.className = 'at-mention';
        chip.setAttribute('data-file', filename);
        chip.setAttribute('contenteditable', 'false');
        chip.textContent = '@' + filename;

        var range = document.createRange();
        range.setStart(startPos.node, startPos.offset);
        range.setEnd(endPos.node, endPos.offset);
        range.deleteContents();
        range.insertNode(chip);

        var space = document.createTextNode(' ');
        if (chip.nextSibling) {
            chip.parentNode.insertBefore(space, chip.nextSibling);
        } else {
            chip.parentNode.appendChild(space);
        }

        var sel = window.getSelection();
        var newRange = document.createRange();
        newRange.setStartAfter(space);
        newRange.collapse(true);
        sel.removeAllRanges();
        sel.addRange(newRange);

        hideSuggestions();
        input.dispatchEvent(new Event('input', { bubbles: true }));
    }

    // Keyboard navigation for suggestions AND Enter key handling
    input.addEventListener('keydown', function (e) {
        // Handle @ autocomplete navigation when suggestions are visible
        if (suggestionsBox.style.display !== 'none') {
            const items = document.querySelectorAll('.suggestion-item');
            if (items.length > 0) {
                if (e.key === 'ArrowDown') {
                    e.preventDefault();
                    activeIndex = (activeIndex + 1) % items.length;
                    updateActiveItem(items);
                    return;
                } else if (e.key === 'ArrowUp') {
                    e.preventDefault();
                    activeIndex = (activeIndex - 1 + items.length) % items.length;
                    updateActiveItem(items);
                    return;
                } else if (e.key === 'Tab') {
                    e.preventDefault();
                    items[activeIndex].click();
                    return;
                } else if (e.key === 'Escape') {
                    hideSuggestions();
                    return;
                }
            }
        }

        // Enter-to-send moved to composer-input.js (contenteditable handler)

        // Phase 25: Up arrow in empty input → edit last user message (Phase 23)
        if (e.key === 'ArrowUp' && !e.shiftKey && !e.ctrlKey && !e.altKey) {
            if (!(window.getComposerText ? window.getComposerText() : (input.textContent || '')).trim() && suggestionsBox.style.display === 'none') {
                e.preventDefault();
                const userMsgs = chatHistory.querySelectorAll('.user-msg[data-msg-id]');
                if (userMsgs.length > 0) {
                    const lastMsg = userMsgs[userMsgs.length - 1];
                    const msgId = lastMsg.getAttribute('data-msg-id');
                    if (msgId && typeof editMessage === 'function') editMessage(msgId);
                }
            }
        }
    });

    function updateActiveItem(items) {
        items.forEach(item => item.classList.remove('active'));
        if (items[activeIndex]) {
            items[activeIndex].classList.add('active');
            items[activeIndex].scrollIntoView({ block: 'nearest' });
        }
    }

    // Auto-load on init
    loadProjectFiles();
})();
