// The explorer's corner logo fades when the file list grows tall enough to
// reach it. A classic script loaded inside .file-explorer in index.html.
// persona b2 fix1 F9: whatever sits under the file list (the Personas and
// Built-in roles roots, explorer-persona-roots.js) is never covered: the logo
// sits above it, and fades when the list above or the roots below leave it no room.
function _checkExplorerLogoOverlap() {
    const tree = document.getElementById('file-tree');
    const logo = document.getElementById('explorer-corner-logo');
    if (!tree || !logo || !logo.parentNode) return;
    const box = logo.parentNode.getBoundingClientRect();
    const area = tree.getBoundingClientRect();
    const below = Math.max(0, Math.round(box.bottom - area.bottom));   // the roots' height, 0 without them
    const lift = (below + 24) + 'px';
    if (logo.style.bottom !== lift) logo.style.bottom = lift;
    let contentHeight = 0;
    for (let i = 0; i < tree.children.length; i++) {
        contentHeight += tree.children[i].offsetHeight || 0;
    }
    const logoTop = area.bottom - 24 - (logo.offsetHeight || 0);
    const noRoom = logo.offsetHeight > 0 && logoTop < area.top;
    if (contentHeight > tree.clientHeight - 180 || noRoom) {
        logo.style.opacity = '0.08';
    } else {
        logo.style.opacity = '1';
    }
}
setInterval(_checkExplorerLogoOverlap, 500);
