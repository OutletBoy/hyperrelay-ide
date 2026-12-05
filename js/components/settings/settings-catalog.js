/*
 * PF-3b settings-ia: section and group catalogs.
 * Descriptor `group` (label + order) is resolved from GROUPS.
 * A setting whose section or group is not in these arrays does not home.
 */
'use strict';

// settingslift S7: every not-yet-working row says the same two words (Revision 2 pills).
const COMING_WITH_COMPACTION = 'Coming soon';
const COMING_LATER_COPY = 'Not finished yet. Planned for a later update.';
const COMING_LATER_GROUP = 'coming-later';
const SOON_NOTICE = 'Coming in a later update. You can look around: these settings show what is on the way, '
    + 'and nothing here changes anything yet.';

const SECTION_IDS = Object.freeze([
    'model-providers',
    'behaviour',
    'chat-history',
    'compaction',
    'speech',
    'appearance',
    'sound',
    'shortcuts',
    'loop',
    'integrations',
    'agent-identity',
    'usage-cost',
    'advanced'
]);

/*
 * settingslift S1 (spec Revision 2, C2): every section opens with ONE friendly
 * sentence saying what it changes (`sentence`, shown in the section header and
 * at the top of the phone's section screen). The phone's section list shows
 * its first clause (`blurb`), derived here so the two can never drift.
 */
function firstClause(sentence) {
    var text = String(sentence || '');
    var cut = -1;
    [', ', ': ', '. '].forEach(function (mark) {
        var at = text.indexOf(mark);
        if (at !== -1 && (cut === -1 || at < cut)) cut = at;
    });
    if (cut === -1) return text;
    return text.slice(0, cut) + '.';
}

function section(id, label, icon, sentence) {
    return Object.freeze({
        id: id,
        label: label,
        icon: icon,
        sentence: sentence,
        blurb: firstClause(sentence)
    });
}

const SECTIONS = Object.freeze([
    section('model-providers', 'Model & providers', 'ri-cpu-line',
        'Choose which AI models you chat with, and connect them with your API keys.'),
    section('behaviour', 'Behaviour & permissions', 'ri-shield-check-line',
        'Decide what the assistant may do on its own, and when it should stop and ask you first.'),
    // settingslift S7 (LA, 2026-09-23): renamed "Chats"; the id stays `chat-history`.
    section('chat-history', 'Chats', 'ri-chat-3-line',
        'Where your chats are kept on this PC, and how to download or tidy them.'),
    section('compaction', 'Compaction', 'ri-contract-left-right-line',
        'Long chats will stay smooth (coming soon): older messages will be summarised when a chat gets full.'),
    section('speech', 'Speech', 'ri-volume-up-line',
        'Pick the voice that reads replies aloud, and how it sounds.'),
    // S7: Appearance holds real appearance; the sound and the shortcut map
    // moved to their own sections (LA, 2026-09-23).
    section('appearance', 'Appearance', 'ri-palette-line',
        'How HyperRelay looks: theme, colours, text size and fonts.'),
    section('sound', 'Sound & notifications', 'ri-notification-3-line',
        'Choose the sounds HyperRelay plays, so you know when a reply is ready.'),
    section('shortcuts', 'Keyboard shortcuts', 'ri-keyboard-line',
        'Every keyboard shortcut in one list, with a search to find the one you need.'),
    // sf-4: labelled Routines; the id stays `loop` (frozen inventory, phone cells and tests use it).
    section('loop', 'Routines', 'ri-time-line',
        'Let the assistant work by itself on a timer, and choose the hours it may work.'),
    section('integrations', 'Integrations', 'ri-plug-line',
        "Connect HyperRelay to your phone, to extra tools, and to your project's documents."),
    section('agent-identity', 'Agent identity', 'ri-user-3-line',
        'Shape who the assistant is: its personality, what it remembers about you, and what it knows about this project.'),
    section('usage-cost', 'Usage & cost', 'ri-bar-chart-2-line',
        'See what your AI models have cost, and set a limit so there are no surprises.'),
    section('advanced', 'Advanced', 'ri-equalizer-line',
        'Fine-tuning for experienced users. The defaults work well for most people.')
]);

function g(section, id, label, order, blurb, extra) {
    var group = {
        id: id,
        section: section,
        label: label,
        order: order,
        blurb: blurb || ''
    };
    // C15: one line naming what the group's "More options" fold holds.
    if (extra && extra.moreHelp) group.moreHelp = extra.moreHelp;
    // S7: a dashed notice above the card when nothing in the group works yet.
    if (extra && extra.notice) group.notice = extra.notice;
    return Object.freeze(group);
}

const GROUPS = Object.freeze([
    // persona-d2 (the LA, 12-02 19:38): your models first, right at the top;
    // the keys, key pools and provider setup fold away under them (the ids stay).
    g('model-providers', 'roster', 'Your models', 5,
        'Enable models, pick defaults, and add or edit an agent.'),
    g('model-providers', 'api-keys', 'API keys and providers', 10,
        'Your keys, key pools and step-by-step provider setup. One key works for every model from that provider.'),
    g('model-providers', 'web-search', 'Web search', 30,
        'Who runs search for models that cannot.'),

    // settingslift S6: titles and lines from the mockup v2 Behaviour frame.
    g('behaviour', 'overseer', 'Safety review', 10,
        'Nothing risky runs without a second look.',
        { moreHelp: 'A backup reviewer, the reasons an action gets reviewed, and the protections that are always on' }),
    g('behaviour', 'bypass-walls', 'What still stops in bypass mode', 15,
        'Even in bypass mode, HyperRelay still refuses these without asking.'),
    g('behaviour', 'tools', 'Tools', 20,
        'What the assistant may use while it works.',
        { moreHelp: 'Step limit, skill safety checks, and the safety editor' }),
    g('behaviour', 'rules-workflows-roles', 'Rules and roles', 30,
        'Instructions and recipes the assistant follows, and the personalities it can take on.'),

    g('chat-history', 'your-chats', 'Your chats', 10,
        'Your chats are saved as files on this PC as you go.'),
    g('chat-history', 'tidy', 'Tidying up', 20,
        'Free up space. Your current chats are never touched without asking.'),

    g('compaction', 'compaction', 'Compaction', 10, '',
        { moreHelp: 'Token cap, what to keep, summary length, and history',
            notice: SOON_NOTICE }),
    g('compaction', COMING_LATER_GROUP, 'Coming later', 90,
        COMING_LATER_COPY),

    g('speech', 'pc-voice', 'PC voice', 5,
        'A natural voice made on this PC, free and private. It sounds the same on your phone.'),
    g('speech', 'voice', 'Voice', 10,
        'The voice that reads replies aloud, and how it sounds.'),
    g('speech', 'reading', 'What gets read', 20,
        'Replies are always read. Choose what else is read with them.',
        { moreHelp: 'A step-by-step log to attach to a bug report' }),

    g('appearance', 'look', 'Look and feel', 10, '', { notice: SOON_NOTICE }),

    g('sound', 'sounds', 'Sounds', 10,
        'A short chime tells you a reply is ready, even when you are in another window.'),

    g('shortcuts', 'all-shortcuts', 'All shortcuts', 10,
        'Press ? anywhere outside a text box to see this list over your work. Changing shortcuts comes later.'),

    g('loop', 'heartbeat', 'Heartbeat', 10,
        'Enable, dispatch, and beat interval.'),
    g('loop', 'schedule', 'Schedule', 20,
        'When the planner may run.'),
    g('loop', 'runtime-pins', 'Runtime and pins', 30,
        'Start and stop Heartbeat, and standing pins.'),

    g('integrations', 'tailscale', 'Tailscale', 5,
        'Use HyperRelay from your phone, anywhere. Five steps, each checked live on this PC.'),
    g('integrations', 'mcp', 'MCP', 20,
        'Installed servers, marketplace, start and stop.'),
    g('integrations', 'skills', 'Skills and skill store', 30,
        'Your skills, the store, and quarantine.'),
    g('integrations', 'rag', 'RAG', 40,
        'Retrieval index and the embedding key.'),
    g('integrations', COMING_LATER_GROUP, 'Coming later', 90,
        COMING_LATER_COPY),

    // persona b2: the folders a persona's files live in, first in Agent identity
    g('agent-identity', 'persona-places', 'Personas', 5,
        'Your personas, personalities and roles: folders of text files you own.'),
    g('agent-identity', 'profile-library', 'Profile library', 10,
        'Reusable SOUL, IDENTITY, and MEMORY bundles.'),
    g('agent-identity', 'project-identity', 'Project identity', 20,
        'Workspace-local PROJECT.md editor.'),
    g('agent-identity', 'soul', 'Saved notes', 30,
        'This project\'s saved notes, audited and reversible.'),
    g('agent-identity', 'dreams', 'Dreams', 40,
        'Dreams document and compiled mission surface.'),
    // S7: moved from Chats -- what the assistant remembers is part of who it is.
    g('agent-identity', 'memory-learning', 'Memory and learning', 50,
        'What the assistant remembers about you between chats, and what it learns from your project.'),

    g('usage-cost', 'cost', 'Cost', 10,
        'How much of each prompt your providers served from their cache.'),

    // settingslift S6: titles and lines from the mockup v2 Advanced frame.
    g('advanced', 'timeouts', 'Time limits', 10,
        'How long each kind of work may run before HyperRelay stops it.',
        { moreHelp: 'Waits on models, the web, and background work' }),
    g('advanced', 'prompt-version', 'Prompt version', 20,
        'Which built-in instructions the assistant starts from.'),
    g('advanced', 'presets', 'Starter kits', 30,
        'Ready-made rules and skills to start a project with.')
]);

function findGroup(sectionId, groupId) {
    for (var i = 0; i < GROUPS.length; i++) {
        if (GROUPS[i].section === sectionId && GROUPS[i].id === groupId) {
            return GROUPS[i];
        }
    }
    return null;
}

function getGroupsForSection(sectionId) {
    return GROUPS.filter(function (group) {
        return group.section === sectionId;
    }).slice().sort(function (a, b) {
        return a.order - b.order;
    });
}

function resolveGroup(sectionId, groupId) {
    var group = findGroup(sectionId, groupId);
    if (!group) {
        return { id: groupId || '', label: groupId || '', order: 0 };
    }
    return { id: group.id, label: group.label, order: group.order };
}

const api = {
    SECTION_IDS: SECTION_IDS,
    SECTIONS: SECTIONS,
    GROUPS: GROUPS,
    COMING_WITH_COMPACTION: COMING_WITH_COMPACTION,
    COMING_LATER_COPY: COMING_LATER_COPY,
    COMING_LATER_GROUP: COMING_LATER_GROUP,
    firstClause: firstClause,
    findGroup: findGroup,
    getGroupsForSection: getGroupsForSection,
    resolveGroup: resolveGroup
};

if (typeof window !== 'undefined') {
    window.SettingsCatalog = api;
}

export {
    SECTION_IDS,
    SECTIONS,
    GROUPS,
    COMING_WITH_COMPACTION,
    COMING_LATER_COPY,
    COMING_LATER_GROUP,
    firstClause,
    findGroup,
    getGroupsForSection,
    resolveGroup
};
