"""Sprint 12.7 Failure-Persistence frontend tripwires.

Tier B static-text checks on ``js/features/history-poller.js`` (the
production-shell-mode live rendering loop). The legacy
``js/components/poll-history.js`` defers to the shell-mode pollHistory
(see poll-history.js lines 5-7) so patching history-poller.js alone is
sufficient for production. Both files have rendering loops but only
history-poller.js fires in the shell-mode call path.

Run with:
    py -m pytest tests/sprint12.7/test_failure_persistence_frontend.py -v
"""
from __future__ import annotations

import re
from pathlib import Path


_RENDERER_PATH = Path("js/features/history-poller.js")


def test_history_poller_detects_role_error_entries():
    """history-poller.js detects role==='error' chat entries and routes
    them away from the standard bubble-render path. The branch must
    use STRICT === so legacy entries without a role field pass
    through unchanged.
    """
    src = _RENDERER_PATH.read_text(encoding="utf-8")
    assert re.search(r"msg\.role\s*===\s*['\"]error['\"]", src), (
        "expected msg.role === 'error' branch in history-poller.js"
    )


def test_history_poller_mounts_render_error_card():
    """The post-swap walk in history-poller.js mounts the persisted
    role='error' entries via window.ErrorHandler.renderErrorCard,
    re-creating the .eh-error-card across pollHistory innerHTML
    swaps (the root cause this slice addresses).
    """
    src = _RENDERER_PATH.read_text(encoding="utf-8")
    assert "window.ErrorHandler.renderErrorCard" in src, (
        "expected window.ErrorHandler.renderErrorCard call in "
        "history-poller.js (post-swap mount walk)"
    )
    # The mount loop must iterate history entries with msg.role !== 'error' guard
    assert re.search(
        r"history\.forEach[\s\S]{0,600}?msg\.role\s*!==\s*['\"]error['\"]",
        src,
    ), (
        "expected post-swap history.forEach loop guarded by "
        "msg.role !== 'error' to mount cards from the persisted JSON"
    )


def test_history_poller_short_circuits_error_branch():
    """The role==='error' branch must short-circuit the standard
    bubble-render path so the chat-history loop does not also emit a
    blank AI bubble for the error entry. forEach arrow callbacks use
    ``return`` for the per-iteration short-circuit (continue is not
    valid in arrow callbacks).
    """
    src = _RENDERER_PATH.read_text(encoding="utf-8")
    # Within ~400 chars of the role === 'error' check, expect a return
    # (the standard arrow-callback short-circuit). The pattern captures
    # the placeholder emission + short-circuit together.
    pattern = re.compile(
        r"msg\.role\s*===\s*['\"]error['\"][\s\S]{0,500}?\breturn\b"
    )
    assert pattern.search(src), (
        "role === 'error' branch must short-circuit the standard "
        "render path via return (forEach arrow callback)"
    )


def test_history_poller_uses_error_anchor_placeholder():
    """The forEach loop builds an HTML string then innerHTML-swaps it
    into chatContainer; the .eh-error-card must be mounted AFTER the
    swap (because the swap would wipe any pre-swap DOM child). The
    branch emits a placeholder ``.eh-error-anchor`` div with a
    data-error-anchor attribute that the post-swap walk finds to
    mount the real card in the right chronological slot.
    """
    src = _RENDERER_PATH.read_text(encoding="utf-8")
    assert "eh-error-anchor" in src, (
        "expected eh-error-anchor placeholder class in the role-error branch"
    )
    assert "data-error-anchor" in src, (
        "expected data-error-anchor attribute for post-swap mount lookup"
    )


def test_history_poller_dismiss_button_posts_to_backend():
    """When the user clicks Dismiss on a persisted error card, the
    click handler MUST post to /api/chat/dismiss-error BEFORE removing
    the card from the DOM. Without this, the next pollHistory tick
    re-fetches the chat (still containing the error entry) and the
    walk re-mounts the card (LA-reported 2026-05-22).

    Tier B static-text tripwire on the dismiss-intercept block in
    history-poller.js's post-swap walk.
    """
    src = _RENDERER_PATH.read_text(encoding="utf-8")
    # The dismiss-button selector + click wiring
    assert ".eh-dismiss-btn" in src, (
        "expected .eh-dismiss-btn selector in history-poller.js "
        "dismiss-intercept block"
    )
    # Cloning is the strategy used to strip the original DOM-only
    # listener that error-handler.js attached inside renderErrorCard
    import re
    assert re.search(
        r"\.cloneNode\(\s*true\s*\)",
        src,
    ), (
        "expected cloneNode(true) to strip original dismiss-button "
        "listener before attaching the backend-aware wrapper"
    )
    # The fetch must target the dismiss-error endpoint
    assert "/api/chat/dismiss-error" in src, (
        "expected /api/chat/dismiss-error fetch URL in dismiss handler"
    )
    # Fingerprint reset so the next poll unconditionally rebuilds
    assert "lastHistoryFingerprint = null" in src, (
        "expected lastHistoryFingerprint reset after successful dismiss "
        "so the next pollHistory tick unconditionally rebuilds with "
        "the freshly-deleted entry absent"
    )
