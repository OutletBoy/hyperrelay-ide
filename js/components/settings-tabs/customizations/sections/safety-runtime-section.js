function renderAgentSafetySection(container) {
    if (typeof window.renderAgentSafetyEditor === 'function') {
        window.renderAgentSafetyEditor(container);
        return;
    }
    container.innerHTML = '<p class="text-gray-500 text-sm py-8 text-center">Agent Safety editor module not loaded.</p>';
}

function renderSummarizerSection(container) {
    if (typeof window.renderSummarizerEditor === 'function') {
        window.renderSummarizerEditor(container);
        return;
    }
    container.innerHTML = '<p class="text-gray-500 text-sm py-8 text-center">Summarizer editor module not loaded.</p>';
}

export {
    renderAgentSafetySection,
    renderSummarizerSection,
};
