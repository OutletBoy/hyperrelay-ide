/*
 * Settings rows for Chats, Compaction, Speech, Appearance, Sound &
 * notifications and Keyboard shortcuts (plus the two Agent identity rows
 * moved out of Chats), in registry order. Split from settings-registry.js
 * (settingslift S7 review N4); ids and stores unchanged.
 */
'use strict';

import { COMING_LATER_GROUP } from './settings-catalog.js';
import { SUMMARIZER_PARKED, NOT_BUILT_YET, ctrl, save, d } from './settings-descriptors.js';

const CHATS_TO_SHORTCUTS_ROWS = Object.freeze([
    // -- Chats (section id chat-history) ----------------------------------
    // settingslift S7 (LA, 2026-09-23): only what people use. The summarizer
    // rows moved to Compaction's shelf (PF-3c decision 3); memories and
    // learning moved to Agent identity. Ids unchanged, stores unchanged.
    d('chat-history.location', 'chat-history', 'your-chats', 'Where your chats are saved',
        'On this PC, in one folder for each project.',
        { control: ctrl('readout', { button: 'Copy path' }), save: save('local', ''),
            keywords: ['folder', 'location', 'path', 'saved', 'where', 'disk', 'storage'] }),
    d('chat-history.export', 'chat-history', 'your-chats', 'Download all chats',
        'Saves every chat in this project to one file, as a backup.',
        { control: ctrl('action', { button: 'Download' }), save: save('local', ''),
            keywords: ['export', 'download', 'backup', 'save', 'file'] }),
    d('chat-history.import', 'chat-history', 'your-chats', 'Bring chats back from a file',
        'Adds the chats from a downloaded file to this project.',
        { ...NOT_BUILT_YET, control: ctrl('action', { button: 'Import' }), save: save('local', ''),
            keywords: ['import', 'restore', 'upload', 'backup'] }),
    d('chat-history.auto-titles', 'chat-history', 'your-chats', 'Name new chats automatically',
        'Gives each new chat a short name from its first message.',
        { ...NOT_BUILT_YET, save: save('config', 'chats.auto_titles'), defaultValue: false,
            keywords: ['title', 'name', 'rename', 'automatic'] }),
    d('chat-history.storage-cleanup', 'chat-history', 'tidy', 'Clean up old chat files',
        'Removes what deleted chats and undone messages left behind.',
        { control: ctrl('action', { button: 'Clean up' }), save: save('local', ''),
            keywords: ['storage', 'cleanup', 'orphans', 'delete', 'old', 'space', 'checkpoints', 'backups'],
            searchGroup: 'History' }),
    d('chat-history.auto-delete', 'chat-history', 'tidy', 'Delete old chats automatically',
        'Deletes chats you have not opened for a while.',
        { ...NOT_BUILT_YET, control: ctrl('select', { options: [
            { value: 'never', label: 'Never' },
            { value: '30', label: 'After 30 days' },
            { value: '90', label: 'After 90 days' },
            { value: '365', label: 'After a year' }
        ] }), save: save('config', 'chats.auto_delete_days'), defaultValue: 'never',
            keywords: ['delete', 'auto', 'old', 'days', 'retention', 'cleanup'] }),

    // -- Agent identity > Memory and learning (moved from Chats in S7) ------
    d('chat-history.memories', 'agent-identity', 'memory-learning', 'Memories',
        'Long-lived memory rules and stored project facts.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'memories'),
            keywords: ['memories', 'facts'], searchGroup: 'History' }),
    d('chat-history.learning', 'agent-identity', 'memory-learning', 'Learning',
        'Continuous learning sources and project feedback loops.',
        { kind: 'surface', control: ctrl('surface'), save: save('customizations', 'learning'),
            keywords: ['learning', 'feedback'], searchGroup: 'History' }),

    // -- Compaction -------------------------------------------------------
    // settingslift S7: friendlier names (mockup v2); the old names stay searchable.
    d('compaction.auto', 'compaction', 'compaction', 'Summarise long chats automatically',
        'Shortens a chat before it runs out of room.',
        { save: save('config', 'compaction.auto_enabled'), defaultValue: true,
            comingSoon: true, keywords: ['compact', 'auto', 'auto-compact'], searchGroup: 'Compaction' }),
    d('compaction.trigger-percent', 'compaction', 'compaction', 'Start when the chat is this full',
        'A share of the model\'s memory for one chat (50-95%).',
        { control: ctrl('number', { min: 50, max: 95, unit: '%' }),
            save: save('config', 'compaction.trigger_percent', 400), defaultValue: 80,
            comingSoon: true, keywords: ['compact', 'trigger', 'percent', 'trigger percent'], searchGroup: 'Compaction' }),
    d('compaction.trigger-token-cap', 'compaction', 'compaction', 'Absolute token cap',
        'Optional token cap. Wins when it is lower than the percent trigger.',
        { control: ctrl('number', { min: 0, unit: 'tokens' }),
            save: save('config', 'compaction.trigger_token_cap', 400), defaultValue: 0,
            comingSoon: true, more: true, keywords: ['compact', 'tokens', 'cap'], searchGroup: 'Compaction' }),
    d('compaction.model', 'compaction', 'compaction', 'Summary written by',
        'The model that writes the summary.',
        { control: ctrl('select', { options: [
            { value: 'same', label: 'Same as the chat\'s model' }
        ] }), save: save('config', 'compaction.model'), defaultValue: 'same',
            comingSoon: true, keywords: ['compact', 'model', 'compaction model'], searchGroup: 'Compaction' }),
    d('compaction.focus', 'compaction', 'compaction', 'Focus instructions',
        'What to keep and what to drop. Applied to manual and auto compacts.',
        { control: ctrl('action'), save: save('config', 'compaction.focus_instructions', 400),
            defaultValue: '', comingSoon: true, more: true,
            keywords: ['compact', 'focus', 'instructions'], searchGroup: 'Compaction' }),
    d('compaction.keep-last-n', 'compaction', 'compaction', 'Always kept',
        'Last N turns stay verbatim (default 2). Pinned messages and open file-diff cards always stay.',
        { kind: 'locked', control: ctrl('locked'), save: save('config', 'compaction.keep_last_n'),
            defaultValue: 2, comingSoon: true, more: true,
            keywords: ['compact', 'keep', 'verbatim'], searchGroup: 'Compaction' }),
    d('compaction.summary-card', 'compaction', 'compaction', 'Show summary card',
        'Show the compaction summary in the chat.',
        { save: save('config', 'compaction.summary_card'), defaultValue: true,
            comingSoon: true, more: true, keywords: ['compact', 'summary', 'card'], searchGroup: 'Compaction' }),
    d('compaction.summary-length', 'compaction', 'compaction', 'Summary length',
        'Short, standard, or detailed. Language follows the chat.',
        { control: ctrl('select', { options: [
            { value: 'short', label: 'Short' },
            { value: 'standard', label: 'Standard' },
            { value: 'detailed', label: 'Detailed' }
        ] }), save: save('config', 'compaction.summary_length'), defaultValue: 'standard',
            comingSoon: true, more: true, keywords: ['compact', 'summary', 'length'], searchGroup: 'Compaction' }),
    d('compaction.context-usage', 'compaction', 'compaction', 'Context usage',
        'Live meter of used / limit and the per-component breakdown.',
        { kind: 'surface', control: ctrl('surface'), save: save('config', 'compaction.context_usage'),
            comingSoon: true, more: true, keywords: ['compact', 'meter', 'context'], searchGroup: 'Compaction' }),
    d('compaction.history', 'compaction', 'compaction', 'Compaction history',
        'Compactions in this chat, each with its rewind point.',
        { kind: 'surface', control: ctrl('surface'), save: save('config', 'compaction.history'),
            comingSoon: true, more: true, keywords: ['compact', 'history', 'rewind'], searchGroup: 'Compaction' }),
    d('chat-history.summarizer-enabled', 'compaction', COMING_LATER_GROUP, 'Enable summarizer',
        'Background summarizer for long conversations.',
        { save: save('config', 'summarizer.enabled'), defaultValue: false,
            ...SUMMARIZER_PARKED,
            keywords: ['summarizer', 'sre', 'legacy', 'compact'], searchGroup: 'History' }),
    d('chat-history.summarizer', 'compaction', COMING_LATER_GROUP, 'Summarizer',
        'Assigned summarizer model and the original summarizer editor.',
        { kind: 'surface', control: ctrl('surface'), save: save('config', 'summarizer'),
            ...SUMMARIZER_PARKED,
            keywords: ['summarizer', 'sre', 'checkpoint', 'legacy', 'compact'], searchGroup: 'History' }),

    // -- Speech -----------------------------------------------------------
    // settingslift S7: two groups (mockup v2); every slider prints its value.
    // localvoice D1 amended / D4: which voice reads, then the PC voice's setup
    // guide. No pick saved ('') = automatic: the PC voice once it is set up
    // on this device, the browser voice until then.
    d('speech.engine', 'speech', 'pc-voice', 'Read aloud with',
        'The PC voice sounds the same on this PC and on your phone. The browser voice uses the voices built into this device.',
        { control: ctrl('segmented', { options: [
            { value: 'pc', label: 'PC voice' },
            { value: 'browser', label: 'Browser voice' }
        ] }), save: save('readaloud', 'engine'), defaultValue: '',
            keywords: ['pc voice', 'browser voice', 'engine', 'kokoro', 'speech', 'readaloud'] }),
    d('speech.pc-voice', 'speech', 'pc-voice', 'PC voice setup',
        'Four steps, each checked live on this PC. Nothing downloads until you press a button that says how big it is.',
        { kind: 'surface', control: ctrl('surface'), save: save('none', ''), bare: true,
            keywords: ['pc voice', 'kokoro', 'natural voice', 'download', 'install', 'speech'] }),
    d('speech.voice', 'speech', 'voice', 'Voice',
        'Voices installed on this device.',
        { control: ctrl('select'), save: save('readaloud', 'voiceURI'), defaultValue: '',
            keywords: ['voice', 'speech', 'readaloud'] }),
    d('speech.speed', 'speech', 'voice', 'Speed',
        'How fast the voice reads.',
        { control: ctrl('slider', { min: 0.5, max: 2, step: 0.1, format: 'times' }),
            save: save('readaloud', 'rate'), defaultValue: 1,
            keywords: ['speed', 'rate', 'speech'] }),
    d('speech.pitch', 'speech', 'voice', 'Pitch',
        'How high or low the voice sounds.',
        { control: ctrl('slider', { min: 0.5, max: 2, step: 0.1, format: 'decimal' }),
            save: save('readaloud', 'pitch'), defaultValue: 1,
            keywords: ['pitch', 'speech'] }),
    d('speech.volume', 'speech', 'voice', 'Volume',
        'How loud the voice is.',
        { control: ctrl('slider', { min: 0, max: 1, step: 0.05, format: 'percent' }),
            save: save('readaloud', 'volume'), defaultValue: 1,
            keywords: ['volume', 'speech'] }),
    d('speech.preview', 'speech', 'voice', 'Hear a sample',
        'One sentence in the voice, speed, pitch and volume above.',
        { control: ctrl('action', { button: 'Play sample' }), save: save('readaloud', ''),
            keywords: ['preview', 'speech', 'sample'] }),
    d('speech.read-thinking', 'speech', 'reading', 'Read the thinking aloud',
        'Also read the model\'s reasoning, not just the answer.',
        { save: save('readaloud', 'includeThinking'), defaultValue: false,
            keywords: ['thinking', 'speech', 'readaloud'] }),
    d('speech.read-tools', 'speech', 'reading', 'Read tool cards aloud',
        'Also read the cards that show files and commands.',
        { save: save('readaloud', 'includeTools'), defaultValue: false,
            keywords: ['tools', 'speech', 'readaloud'] }),
    d('speech.copy-log', 'speech', 'reading', 'Copy speech log',
        'A step-by-step record of what the voice did, for a bug report.',
        { control: ctrl('action'), save: save('readaloud', ''), more: true,
            keywords: ['log', 'copy', 'debug', 'bug', 'speech', 'readaloud'] }),

    // -- Appearance (settingslift S7, LA 2026-09-23) -----------------------
    // Real appearance only. None of it is built yet: HyperRelay draws one dark
    // theme, so every row is Coming soon and its control is switched off.
    d('appearance.theme', 'appearance', 'look', 'Theme',
        'Dark, light, or the same as your computer.',
        { ...NOT_BUILT_YET, control: ctrl('select', { options: [
            { value: 'dark', label: 'Dark' },
            { value: 'light', label: 'Light' },
            { value: 'system', label: 'Match the computer' }
        ] }), save: save('local', 'hr.appearance.theme'), defaultValue: 'dark',
            keywords: ['theme', 'dark', 'light', 'mode', 'color', 'colour'] }),
    d('appearance.accent', 'appearance', 'look', 'Accent colour',
        'The colour of buttons, switches and links.',
        { ...NOT_BUILT_YET, control: ctrl('select', { options: [
            { value: 'violet', label: 'Violet' },
            { value: 'blue', label: 'Blue' },
            { value: 'green', label: 'Green' },
            { value: 'amber', label: 'Amber' }
        ] }), save: save('local', 'hr.appearance.accent'), defaultValue: 'violet',
            keywords: ['accent', 'color', 'colour', 'highlight'] }),
    d('appearance.text-size', 'appearance', 'look', 'Text size',
        'Makes every word in HyperRelay bigger or smaller.',
        { ...NOT_BUILT_YET, control: ctrl('select', { options: [
            { value: 'small', label: 'Small' },
            { value: 'default', label: 'Default' },
            { value: 'large', label: 'Large' },
            { value: 'larger', label: 'Larger' }
        ] }), save: save('local', 'hr.appearance.text_size'), defaultValue: 'default',
            keywords: ['text', 'font', 'size', 'zoom', 'bigger', 'smaller'] }),
    d('appearance.density', 'appearance', 'look', 'Density',
        'Roomy spacing, or more on the screen at once.',
        { ...NOT_BUILT_YET, control: ctrl('select', { options: [
            { value: 'comfortable', label: 'Comfortable' },
            { value: 'compact', label: 'Compact' }
        ] }), save: save('local', 'hr.appearance.density'), defaultValue: 'comfortable',
            keywords: ['density', 'compact', 'spacing', 'comfortable'] }),
    d('appearance.code-font', 'appearance', 'look', 'Code font',
        'The font for code, file names and the terminal.',
        { ...NOT_BUILT_YET, control: ctrl('select', { options: [
            { value: 'default', label: 'Default' },
            { value: 'system', label: 'System monospace' }
        ] }), save: save('local', 'hr.appearance.code_font'), defaultValue: 'default',
            keywords: ['font', 'code', 'monospace', 'editor', 'typeface'] }),

    // -- Sound & notifications (split from Appearance in S7) --------------
    d('appearance.audio-notifications', 'sound', 'sounds', 'Play a sound when a reply is ready',
        'A short, gentle chime.',
        { save: save('local', 'audioNotificationsEnabled'), defaultValue: true,
            keywords: ['sound', 'audio', 'chime', 'notification', 'Sound on AI Response'],
            searchGroup: 'Sound' }),

    // -- Keyboard shortcuts (split from Appearance in S7) -----------------
    // The whole map, searchable in place (settings-shortcuts.js). Editing a
    // shortcut is a later step (LA, 2026-09-23).
    d('appearance.keyboard-shortcuts', 'shortcuts', 'all-shortcuts', 'Keyboard shortcuts',
        'Every keyboard shortcut, with a search.',
        { kind: 'surface', control: ctrl('surface'), save: save('local', ''), bare: true,
            keywords: ['keyboard', 'shortcuts', 'chords', 'keys', 'hotkeys', 'keybindings'],
            searchGroup: 'Shortcuts' }),
]);

export { CHATS_TO_SHORTCUTS_ROWS };
