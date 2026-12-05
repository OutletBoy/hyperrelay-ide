import {
    renderRolesSection,
    renderRulesEditor,
    renderWorkflowsSection,
} from './sections/instructions-section.js';
import {
    renderLearningSection,
    renderMcpSection,
    renderMemoriesSection,
    renderRagSection,
    renderSkillsSection,
} from './sections/knowledge-section.js';
import { renderIdentityDreamsSection, renderLegacySoulSection } from './sections/identity-dreams-section.js';
import { renderIdentityProfilesSection } from './sections/identity-profiles-dom.js';
import { renderIdentityProjectSection } from './sections/identity-project-section.js';
import { renderHeartbeatPinsSection } from './sections/heartbeat-pins-section.js';
import { renderHeartbeatRuntimeSection } from './sections/heartbeat-runtime-section.js';
import { renderAgentSafetySection, renderSummarizerSection } from './sections/safety-runtime-section.js';

const DEFAULT_CUSTOMIZATIONS_SECTION_ID = 'rules';

const CUSTOMIZATIONS_SECTIONS = [
    {
        id: 'rules',
        label: 'Rules',
        icon: 'fa-scroll',
        tone: 'amber',
        group: 'Instructions',
        description: 'Project-wide rules injected at the top of prompt compilation.',
        render: renderRulesEditor,
    },
    {
        id: 'workflows',
        label: 'Workflows',
        icon: 'fa-diagram-project',
        tone: 'cyan',
        group: 'Instructions',
        description: 'Step-by-step procedures agents can reference while working.',
        render: renderWorkflowsSection,
    },
    {
        id: 'roles',
        label: 'Roles',
        icon: 'fa-masks-theater',
        tone: 'orange',
        group: 'Instructions',
        description: 'Reusable personality roles that can be assigned or auto-selected.',
        render: renderRolesSection,
    },
    {
        id: 'memories',
        label: 'Memories',
        icon: 'fa-brain',
        tone: 'purple',
        group: 'Knowledge',
        description: 'Long-lived memory rules and stored project facts.',
        render: renderMemoriesSection,
    },
    {
        id: 'continuous_learning',
        label: 'Learning',
        icon: 'fa-graduation-cap',
        tone: 'emerald',
        group: 'Knowledge',
        description: 'Continuous learning sources and project feedback loops.',
        render: renderLearningSection,
    },
    {
        id: 'skills',
        label: 'Skills',
        icon: 'fa-puzzle-piece',
        tone: 'blue',
        group: 'Knowledge',
        description: 'Installable skill packs and local skill references.',
        render: renderSkillsSection,
    },
    {
        id: 'mcp',
        label: 'MCP',
        icon: 'fa-plug',
        tone: 'indigo',
        group: 'Knowledge',
        description: 'Model Context Protocol servers and marketplace integrations.',
        render: renderMcpSection,
    },
    {
        id: 'rag',
        label: 'RAG',
        icon: 'fa-database',
        tone: 'lime',
        group: 'Knowledge',
        description: 'Retrieval-Augmented Generation indexing and embedding controls.',
        render: renderRagSection,
    },
    {
        id: 'profile_library',
        label: 'Profile Library',
        icon: 'fa-id-badge',
        tone: 'fuchsia',
        group: 'Identity',
        description: 'Reusable SOUL, IDENTITY, and MEMORY bundles with bind/import flows.',
        render: renderIdentityProfilesSection,
    },
    {
        id: 'project_identity',
        label: 'Project Identity',
        icon: 'fa-diagram-project',
        tone: 'cyan',
        group: 'Identity',
        description: 'Workspace-local PROJECT.md editor backed by the verified identity bridge.',
        render: renderIdentityProjectSection,
    },
    {
        id: 'soul',
        label: 'Saved notes',
        icon: 'fa-ghost',
        tone: 'pink',
        group: 'Identity',
        description: 'This project\'s saved notes, read before every reply. A model\'s soul is in its persona, under Your models, Persona.',
        render: renderLegacySoulSection,
    },
    {
        id: 'dreams',
        label: 'Dreams',
        icon: 'fa-cloud-moon',
        tone: 'violet',
        group: 'Identity',
        description: 'Dreams document editor and compiled mission surface for V2 prompts.',
        render: renderIdentityDreamsSection,
    },
    {
        id: 'heartbeat_runtime',
        label: 'Heartbeat Runtime',
        icon: 'fa-heart-pulse',
        tone: 'rose',
        group: 'Runtime',
        description: 'Interval, dispatch kill switch, and live runtime status for the active agent/chat.',
        render: renderHeartbeatRuntimeSection,
    },
    {
        id: 'heartbeat_pins',
        label: 'Heartbeat Pins',
        icon: 'fa-thumbtack',
        tone: 'rose',
        group: 'Runtime',
        description: 'Managed standing instructions extracted from chat with source-linked editing, scope promotion, and archival controls.',
        render: renderHeartbeatPinsSection,
    },
    {
        id: 'agent_safety',
        label: 'Safety',
        icon: 'fa-shield-halved',
        tone: 'red',
        group: 'Runtime',
        description: 'Agent safety rails and feature-flag overrides.',
        render: renderAgentSafetySection,
    },
    {
        id: 'summarizer',
        label: 'Summarizer',
        icon: 'fa-compress',
        tone: 'teal',
        group: 'Runtime',
        description: 'Background summarizer configuration and model selection.',
        render: renderSummarizerSection,
    },
];

function getCustomizationsSections() {
    return [...CUSTOMIZATIONS_SECTIONS];
}

function getCustomizationSection(sectionId) {
    const normalizedSectionId = String(sectionId || '').trim();
    return CUSTOMIZATIONS_SECTIONS.find((section) => section.id === normalizedSectionId) || null;
}

function normalizeCustomizationSectionId(sectionId) {
    return getCustomizationSection(sectionId)?.id || DEFAULT_CUSTOMIZATIONS_SECTION_ID;
}

function getCustomizationSectionGroups() {
    const groups = [];
    const seen = new Map();
    CUSTOMIZATIONS_SECTIONS.forEach((section) => {
        if (!seen.has(section.group)) {
            const entry = { id: section.group.toLowerCase().replace(/\s+/g, '-'), label: section.group, sections: [] };
            seen.set(section.group, entry);
            groups.push(entry);
        }
        seen.get(section.group).sections.push(section);
    });
    return groups;
}

export {
    CUSTOMIZATIONS_SECTIONS,
    DEFAULT_CUSTOMIZATIONS_SECTION_ID,
    getCustomizationSection,
    getCustomizationSectionGroups,
    getCustomizationsSections,
    normalizeCustomizationSectionId,
};
