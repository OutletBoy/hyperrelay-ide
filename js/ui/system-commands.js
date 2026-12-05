/**
 * System Slash Commands Registry (Sprint 12.7 K4)
 *
 * Self-contained IIFE module.  Exposes window.SystemCommands with:
 * - getSystemCommands()  -- returns a shallow copy of the registry array.
 *
 * Registry entries: { name, desc, action } where:
 *   name   -- command name WITHOUT leading slash (matches skill-commands.js
 *             _render display convention which prefixes '/' at render time).
 *   desc   -- human-readable description shown in the dropdown.
 *   action -- callback fired when the user commits this entry via Enter /
 *             Tab / click.  Receives no arguments; expected to fire its
 *             own side effects (toast / future real handler).
 *
 * Loaded as a classic <script> (NOT an ES module).  bootstrap.js binds
 * window.compactConversation; this module's action callback invokes
 * window.compactConversation() so the chip onclick AND the autocomplete
 * commit converge on a single entry point.
 *
 * K4 ships exactly one entry: /compact.  Future slices (K5/K6/K7 or
 * beyond) append /clear, /fork, /help by extending the array.
 *
 * See: docs/superpowers/specs/2026-05-22-k4-compact-chip-design.md §3.1
 */
(function () {
    'use strict';

    var SYSTEM_COMMANDS = [
        {
            name: 'compact',
            desc: 'compact conversation history',
            action: function () {
                if (typeof window.compactConversation === 'function') {
                    window.compactConversation();
                }
            }
        }
    ];

    function getSystemCommands() {
        return SYSTEM_COMMANDS.slice();
    }

    window.SystemCommands = {
        getSystemCommands: getSystemCommands
    };
})();
