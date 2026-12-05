function escapeHtml(text) {
    if (!text) return '';
    if (typeof text !== 'string') text = String(text);
    return text
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#039;");
}

export function renderTaskArtifactWidget(title, content, msgId, toolId, isApplied = false) {
    const widgetId = `artifact-${msgId}-${toolId}`;

    // Decode HTML entities (&#10; -> newline, &#13; -> carriage return)
    content = (content || '').replace(/&#10;/g, '\n').replace(/&#13;/g, '').replace(/&amp;/g, '&');

    const safeTitle = escapeHtml(title || 'Untitled');
    const rawContent = typeof content === 'string' ? content : '';

    let filesEditedHtml = '';
    let progressHtml = '';
    let otherContentHtml = '';

    const filesMatch = rawContent.match(/###\s*Files Edited\s*\n([\s\S]*?)(?=###|$)/i);
    if (filesMatch) {
        const fileLines = filesMatch[1]
            .trim()
            .split('\n')
            .map(l => l.trim())
            .filter(l => l.length > 0);

        if (fileLines.length > 0) {
            filesEditedHtml = `
                    <div class="artifact-section">
                        <div class="artifact-section-title">
                            <i class="fa-solid fa-folder-open"></i> Files Edited
                        </div>
                        <div class="flex flex-wrap gap-1">
                            ${fileLines.map(line => {
                                const filePath = line.replace(/^[-*]\s*/, '').replace(/`/g, '').trim();
                                const safeFilePath = escapeHtml(filePath).replace(/'/g, "\\'");
                                return `<span class="file-link" onclick="openFileInEditor('${safeFilePath}'); if(window.FileReferences) window.FileReferences.highlightInExplorer('${safeFilePath}');">
                                    <i class="fa-solid fa-file-code"></i> ${escapeHtml(filePath)}
                                </span>`;
                            }).join('')}
                        </div>
                    </div>`;
        }
    }

    let progressLines = [];
    const progressMatch = rawContent.match(/###\s*Progress Updates?\s*\n([\s\S]*?)(?=###|$)/i);
    if (progressMatch) {
        progressLines = progressMatch[1]
            .trim()
            .split('\n')
            .map(l => l.trim())
            .filter(l => l.length > 0);
    } else {
        progressLines = rawContent
            .split('\n')
            .map(l => l.trim())
            .filter(l => /^(-\s*)?\[[ xX]\]\s+/.test(l) || /^\d+\.\s*\[[ xX]\]\s+/.test(l) || /^-\s*\[[ xX]\]\s+/.test(l));
    }

    if (progressLines.length > 0) {
        const items = progressLines.map((line, idx) => {
            const isComplete = /\[[xX]\]/.test(line);
            const text = line
                .replace(/^\d+\.\s*/, '')
                .replace(/^[-*]\s*/, '')
                .replace(/\[[ xX]\]\s*/, '')
                .trim();
            const statusClass = isComplete ? 'completed' : '';
            const stepNumber = isComplete ? '&#10003;' : (idx + 1);
            return `<li class="${statusClass}">
                    <span class="step-number">${stepNumber}</span>
                    <span class="step-text">${escapeHtml(text)}</span>
                </li>`;
        });

        const allComplete = progressLines.length > 0 && progressLines.every(l => /\[[xX]\]/.test(l));
        const badgeClass = allComplete ? 'completed' : 'in-progress';
        const badgeText = allComplete ? 'Completed' : 'In Progress';

        progressHtml = `
                <div class="artifact-section">
                    <div class="artifact-section-title">
                        <i class="fa-solid fa-spinner"></i> Progress
                    </div>
                    <ul class="progress-list">
                        ${items.join('')}
                    </ul>
                </div>`;

        const remainingContent = rawContent
            .replace(/###\s*Files Edited[\s\S]*?(?=###|$)/gi, '')
            .replace(/###\s*Progress Updates?[\s\S]*?(?=###|$)/gi, '')
            .trim();
        if (remainingContent) {
            otherContentHtml = `<div class="artifact-section text-sm text-gray-400">${escapeHtml(remainingContent).replace(/\n/g, '<br>')}</div>`;
        }

        return `
                <div class="artifact-block" data-artifact-id="${escapeHtml(widgetId)}" data-type="task">
                    <div class="artifact-header" onclick="this.parentElement.classList.toggle('collapsed')">
                        <div class="artifact-title">
                            <i class="fa-solid fa-list-check"></i>
                            <span>${safeTitle}</span>
                            <span class="status-badge ${badgeClass}">${badgeText}</span>
                        </div>
                        <i class="fa-solid fa-chevron-down chevron"></i>
                    </div>
                    <div class="artifact-content">
                        ${filesEditedHtml}
                        ${progressHtml}
                        ${otherContentHtml}
                    </div>
                </div>`;
    }

    const other = rawContent.trim();
    if (other) {
        otherContentHtml = `<div class="artifact-section text-sm text-gray-400">${escapeHtml(other).replace(/\n/g, '<br>')}</div>`;
    }

    return `
            <div class="artifact-block" data-artifact-id="${escapeHtml(widgetId)}" data-type="task">
                <div class="artifact-header" onclick="this.parentElement.classList.toggle('collapsed')">
                    <div class="artifact-title">
                        <i class="fa-solid fa-list-check"></i>
                        <span>${safeTitle}</span>
                        <span class="status-badge ${isApplied ? 'completed' : 'in-progress'}">${isApplied ? 'Completed' : 'In Progress'}</span>
                    </div>
                    <i class="fa-solid fa-chevron-down chevron"></i>
                </div>
                <div class="artifact-content">
                    ${filesEditedHtml}
                    ${otherContentHtml}
                </div>
            </div>`;
}
