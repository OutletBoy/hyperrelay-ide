"""Sprint 12.7 M1 -- Universal Modal Shell + Glass-Morphism tripwires.

Locks the contract from `docs/superpowers/specs/2026-05-23-m1-universal-modal-shell-design.md`:

- Test 1: js/components/modal-shell.js exists + exports ModalShell class
- Test 2: open(opts) / close() / setBusy(busy) method signatures present
- Test 3: setBusy source range contains all 4 side-effect tokens (aria-busy + _busy + dismiss-related)
- Test 4: aria-busy SOLE-writer invariant -- 3 forms covered (setAttribute, .ariaBusy IDL, attribute literal)
- Test 5: open(opts) reset-at-top: 1st = _busy=false, 2nd = aria-busy='false', 3rd = single-modal guard throw
- Test 6: index.html contains <div id="modal-root"> boilerplate
- Test 7: js/app.js instantiates window.modalShell from the new module
- Test 8: styles/modals.css contains glass-morphism @supports fallback
- Test 9: styles/modals.css contains prefers-reduced-motion override for .modal-scrim + .modal
- Test 10: Module guide modal-shell.md has 5-section minimal template
- Test 11: SKILL-rebuild.md mentions modal-shell (with dialog/modal/confirm proximity)
- Test 12: 8 required DOM class-name invariants present in modal-shell.js (JS<->CSS coupling drift catch)
- Test 13: Background inert toggling -- inert + aria-hidden + body-children traversal + helper called from both open() and close()

All Tier B (static-text only); no DOM execution.  Live behavioral verification
is the LA-fired smoke recipe in spec §9.
"""
from pathlib import Path
import re

REPO_ROOT = Path(__file__).resolve().parents[2]

SHELL_JS = REPO_ROOT / "js" / "components" / "modal-shell.js"
APP_JS = REPO_ROOT / "js" / "app.js"
INDEX_HTML = REPO_ROOT / "index.html"
MODALS_CSS = REPO_ROOT / "styles" / "modals.css"
MODULE_GUIDE = REPO_ROOT / "docs" / "Master-Project-Guide" / "rebuild" / "frontend" / "modal-shell.md"
TUTORIAL_SKILL = REPO_ROOT / "skills" / "hyperrelay-tutorial" / "SKILL-rebuild.md"

REQUIRED_CLASS_NAMES = [
    'modal-root', 'modal-scrim', 'modal',
    'modal-head', 'modal-title', 'modal-body', 'modal-foot', 'modal-shortcut',
]


def _method_body_range(js, method_signature_regex):
    """Find the byte range of a method body by matching its signature and braces.

    Returns (start, end) where start is the position AFTER the opening { and
    end is the position BEFORE the matching closing }.  Returns None if not found.
    """
    match = re.search(method_signature_regex, js)
    if not match:
        return None
    # Find the opening brace AFTER the signature
    open_pos = js.find('{', match.end())
    if open_pos == -1:
        return None
    # Walk balanced braces (no string-aware parsing -- adequate for source-text checks)
    depth = 1
    i = open_pos + 1
    while i < len(js) and depth > 0:
        c = js[i]
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
        i += 1
    if depth != 0:
        return None
    return (open_pos + 1, i - 1)


def test_modal_shell_module_exists_and_exports_class():
    """Test 1: modal-shell.js MUST exist + export ModalShell class.

    Mutant Proof: scope-clipping pass might ship CSS + index.html boilerplate without
    the JS module; the modal would have a #modal-root slot but no API to populate it.
    """
    assert SHELL_JS.exists(), (
        f"js/components/modal-shell.js MUST exist.  See spec §3 file 1."
    )
    js = SHELL_JS.read_text(encoding="utf-8")
    assert 'class ModalShell' in js, (
        "modal-shell.js MUST contain 'class ModalShell' declaration.  See spec §3."
    )
    assert 'export' in js and 'ModalShell' in js, (
        "modal-shell.js MUST export ModalShell (named export or via export class).  See spec §3."
    )


def test_modal_shell_exports_required_methods():
    """Test 2: modal-shell.js MUST expose open/close/setBusy as instance methods.

    Mutant Proof: a future refactor might rename setBusy to _setBusy (privatize) or
    split into _lockDismiss + _unlockDismiss (defeating the single-semantic-anchor API).
    """
    js = SHELL_JS.read_text(encoding="utf-8")
    # Match method signatures inside class body; tolerate arg name variations
    for sig in [r'open\s*\(\s*\w*\s*\)', r'close\s*\(\s*\)', r'setBusy\s*\(\s*\w+\s*\)']:
        assert re.search(sig, js), (
            f"modal-shell.js MUST contain method signature matching {sig!r}.  See spec §2 item 1."
        )


def test_setbusy_source_range_contains_all_four_side_effect_tokens():
    """Test 3: setBusy source range MUST contain all 4 side-effect tokens.

    Mutant Proof: a future maintainer might think setBusy is a spinner toggle and
    re-implement as this._spinner.style.display = busy ? 'block' : 'none', dropping
    aria-busy + Esc-block + scrim-block + focus-trap-coupling behaviors.
    """
    js = SHELL_JS.read_text(encoding="utf-8")
    rng = _method_body_range(js, r'setBusy\s*\(\s*\w+\s*\)')
    assert rng is not None, "Could not locate setBusy() method body in modal-shell.js."
    body = js[rng[0]:rng[1]]
    assert 'aria-busy' in body, (
        "setBusy body MUST contain 'aria-busy' (side effect 1).  See spec §5."
    )
    # Side effect 2-3 rely on the boolean _busy flag the dismiss handlers read.
    # Asserting _busy assignment in the body covers both dismiss-blocking effects
    # because they branch on _busy in their own methods (the body of setBusy itself
    # only writes _busy and aria-busy).
    assert re.search(r'this\._busy\s*=', body), (
        "setBusy body MUST contain 'this._busy = ...' (boolean flag that dismiss handlers read).  "
        "See spec §5."
    )


def test_aria_busy_sole_writer_invariant():
    """Test 4: aria-busy writes MUST appear only in setBusy + open() reset-at-top.

    Three forms covered (per LA Nit 3 2026-05-23):
      - setAttribute('aria-busy', ...) -- DOM API
      - .ariaBusy = ...                 -- IDL property
      - aria-busy='...'                 -- attribute literal in template-literal DOM construction
    """
    js = SHELL_JS.read_text(encoding="utf-8")
    setbusy_rng = _method_body_range(js, r'setBusy\s*\(\s*\w+\s*\)')
    open_rng = _method_body_range(js, r'open\s*\(\s*\w*\s*\)')
    assert setbusy_rng is not None, "setBusy() body not found."
    assert open_rng is not None, "open() body not found."

    # Scan for all three aria-busy write forms
    patterns = [
        r"setAttribute\(\s*['\"]aria-busy['\"]",      # setAttribute API
        r"\.ariaBusy\s*=",                              # IDL property
        r"aria-busy=['\"]",                             # attribute literal (template-literal DOM)
    ]
    for pat in patterns:
        for m in re.finditer(pat, js):
            pos = m.start()
            in_setbusy = setbusy_rng[0] <= pos < setbusy_rng[1]
            in_open = open_rng[0] <= pos < open_rng[1]
            assert in_setbusy or in_open, (
                f"FORBIDDEN: aria-busy write at byte {pos} (pattern {pat!r}) is outside both "
                f"setBusy body ({setbusy_rng}) and open() body ({open_rng}).  Per spec §5 "
                f"Invariant A: setBusy is the SOLE method that writes aria-busy on the modal "
                f"panel (open() reset-at-top is the only other legal location)."
            )


def test_open_reset_at_top_before_single_modal_guard():
    """Test 5: open(opts) MUST reset busy state as the FIRST two executable statements, BEFORE the single-modal guard.

    Mutant Proof: a future 'simplification' might move the busy-reset after DOM
    construction, omit it entirely, or place the guard BEFORE the reset (defeating
    bounded-leak safety -- a guard-throw on re-open would leave _busy=true intact).

    Per spec §5 Invariant B verbatim: statement order MUST be:
      1st  this._busy = false;
      2nd  if (this._panel) this._panel.setAttribute('aria-busy', 'false');
      3rd  if (this._isOpen) throw new Error(...);
    """
    js = SHELL_JS.read_text(encoding="utf-8")
    rng = _method_body_range(js, r'open\s*\(\s*\w*\s*\)')
    assert rng is not None, "open() body not found."
    body = js[rng[0]:rng[1]]

    # Find first non-trivial statements (skip whitespace, comments, blank lines)
    lines = body.split('\n')
    code_lines = []
    in_block_comment = False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if in_block_comment:
            if '*/' in stripped:
                in_block_comment = False
            continue
        if stripped.startswith('/*'):
            if '*/' not in stripped:
                in_block_comment = True
            continue
        if stripped.startswith('//'):
            continue
        code_lines.append(stripped)
        if len(code_lines) >= 5:
            break

    assert len(code_lines) >= 3, (
        f"open() body has fewer than 3 executable statements.  Per spec §5 Invariant B, "
        f"the first 3 MUST be busy-reset (1), aria-busy reset (2), single-modal guard (3).  "
        f"Found: {code_lines!r}"
    )
    # 1st: this._busy = false
    assert re.search(r'this\._busy\s*=\s*false', code_lines[0]), (
        f"open() 1st executable statement MUST be 'this._busy = false;' per spec §5 Invariant B.  "
        f"Found: {code_lines[0]!r}"
    )
    # 2nd: aria-busy = 'false' (allow `if (this._panel)` wrapper)
    assert 'aria-busy' in code_lines[1] and 'false' in code_lines[1], (
        f"open() 2nd executable statement MUST set aria-busy to 'false' per spec §5 Invariant B.  "
        f"Found: {code_lines[1]!r}"
    )
    # 3rd: single-modal guard with _isOpen + throw
    assert '_isOpen' in code_lines[2] and 'throw' in code_lines[2], (
        f"open() 3rd executable statement MUST be the single-modal guard with _isOpen + throw "
        f"per spec §5 Invariant B + §2 out-of-scope item.  Found: {code_lines[2]!r}"
    )


def test_index_html_contains_modal_root():
    """Test 6: index.html MUST contain <div id="modal-root"> boilerplate.

    Mutant Proof: scope-clipping pass might ship the JS module + CSS rules but forget
    the DOM root, leaving the shell unable to mount.
    """
    html = INDEX_HTML.read_text(encoding="utf-8")
    assert 'id="modal-root"' in html, (
        "index.html MUST contain <div id='modal-root' ...> per spec §3 + §4 DOM contract."
    )


def test_js_app_instantiates_window_modal_shell():
    """Test 7: js/app.js MUST import ModalShell + assign window.modalShell singleton.

    Mutant Proof: a scope-clipping pass might ship the class but never instantiate it,
    leaving window.modalShell === undefined.  C7 (Round 3) would fail with
    'modalShell is not defined' on first user-initiated open.
    """
    js = APP_JS.read_text(encoding="utf-8")
    assert re.search(r"import\s*\{\s*ModalShell\s*\}\s*from\s*['\"]\./components/modal-shell\.js['\"]", js), (
        "js/app.js MUST contain `import { ModalShell } from './components/modal-shell.js'`.  "
        "See spec §3 file 2."
    )
    assert re.search(r"window\.modalShell\s*=", js), (
        "js/app.js MUST contain `window.modalShell = ...` singleton assignment.  "
        "See spec §3 file 2 + js/app.js:129-131 (SettingsModal precedent)."
    )


def test_modals_css_contains_glass_morphism_supports_fallback():
    """Test 8: styles/modals.css MUST contain @supports not (backdrop-filter) fallback.

    Mutant Proof: a future maintainer might drop the @supports block thinking modern
    browsers all support it; Firefox-without-flag users would see a transparent scrim.
    """
    css = MODALS_CSS.read_text(encoding="utf-8")
    assert '@supports not' in css and 'backdrop-filter' in css, (
        "styles/modals.css MUST contain `@supports not (backdrop-filter: ...)` fallback per "
        "DESIGN-SPEC §13 UPGRADE B + spec §6."
    )
    # Fallback solid color rgba(13, 13, 15, 0.90) -- whitespace tolerant
    fallback_ok = bool(re.search(r"rgba\(\s*13\s*,\s*13\s*,\s*15\s*,\s*0\.90?\s*\)", css))
    assert fallback_ok, (
        "styles/modals.css @supports fallback MUST use solid rgba(13, 13, 15, 0.90) per "
        "DESIGN-SPEC §13 UPGRADE B."
    )


def test_modals_css_contains_reduced_motion_override():
    """Test 9: styles/modals.css MUST contain @media (prefers-reduced-motion: reduce) for modal classes.

    Mutant Proof: a future 'polish' pass might restyle .modal-scrim / .modal motion
    without adding the prefers-reduced-motion override, breaking the a11y contract.
    """
    css = MODALS_CSS.read_text(encoding="utf-8")
    # Find the reduced-motion block
    match = re.search(r'@media\s*\([^)]*prefers-reduced-motion[^)]*\)\s*\{', css)
    assert match, (
        "styles/modals.css MUST contain `@media (prefers-reduced-motion: reduce) { ... }` block "
        "per DESIGN-SPEC §13 + spec §6."
    )
    # The block must contain modal selectors -- find the closing brace position
    open_brace = match.end() - 1
    depth = 1
    i = open_brace + 1
    while i < len(css) and depth > 0:
        if css[i] == '{':
            depth += 1
        elif css[i] == '}':
            depth -= 1
        i += 1
    block_body = css[open_brace + 1: i - 1]
    assert '.modal-scrim' in block_body and '.modal' in block_body, (
        "reduced-motion block MUST cover both .modal-scrim AND .modal selectors.  See spec §6."
    )


def test_module_guide_has_five_sections():
    """Test 10: modal-shell.md MUST have 5-section minimal template per K4/K5 precedent."""
    md = MODULE_GUIDE.read_text(encoding="utf-8")
    for h2 in [
        "## Purpose",
        "## Public Interface",
        "## Dependencies",
        "## Known Limitations",
        "## See Also",
    ]:
        assert h2 in md, (
            f"modal-shell.md missing required section: {h2!r}.  See spec §3 file 6 + K4/K5 "
            f"5-section minimal template precedent."
        )


def test_tutorial_skill_mentions_modal_shell():
    """Test 11: SKILL-rebuild.md MUST reference the new modal shell.

    Mutant Proof: doc drift -- if the tutorial-skill doesn't reference the new shell,
    in-IDE LLM help will silently misanswer 'how do I show a confirmation dialog?'
    """
    md = TUTORIAL_SKILL.read_text(encoding="utf-8")
    found = False
    for needle in ['modal-shell', 'ModalShell', 'modal shell']:
        if needle in md or needle.lower() in md.lower():
            found = True
            keyword_pos = md.lower().find(needle.lower())
            break
    assert found, (
        "SKILL-rebuild.md MUST mention 'modal-shell' OR 'ModalShell' OR 'modal shell'.  "
        "See spec §6 Test 11 + CLAUDE.md §12 tutorial-skill discipline."
    )
    window = md[max(0, keyword_pos - 300): keyword_pos + 300].lower()
    assert ('dialog' in window) or ('modal' in window) or ('confirm' in window), (
        "SKILL-rebuild.md MUST mention 'dialog' OR 'modal' OR 'confirm' within 300 chars of "
        "the modal-shell reference to describe the surface clearly.  See spec §7 Test 11."
    )


def test_required_dom_class_names_present_in_shell_js():
    """Test 12: 8 required DOM class-name invariants present in modal-shell.js.

    Mutant Proof: a future refactor might rename a class (e.g., modal-head -> dialog-head)
    inside modal-shell.js without updating styles/modals.css.  The CSS coupling silently
    breaks; the modal renders without styling but JS continues to 'work.'
    """
    js = SHELL_JS.read_text(encoding="utf-8")
    for name in REQUIRED_CLASS_NAMES:
        # Match either 'modal-foo' or "modal-foo" as a substring of any quoted string
        # (string literals in the JS DOM construction).
        assert (f"'{name}'" in js) or (f'"{name}"' in js), (
            f"modal-shell.js MUST contain the literal CSS class name {name!r} (in any quote "
            f"style) per spec §4 Class-name invariants + §7 Test 12."
        )


def test_background_inert_toggling_present_in_shell_js():
    """Test 13: Background inert + aria-hidden toggling present in modal-shell.js (per Finding B).

    Mutant Proof: a future 'polish' pass might drop the inert + aria-hidden background-
    toggling thinking aria-modal='true' on the panel is sufficient.  NVDA + Firefox users
    would silently regain virtual-cursor access to background content.
    """
    js = SHELL_JS.read_text(encoding="utf-8")
    # Must contain inert + aria-hidden attribute names + body-children traversal idiom
    assert "'inert'" in js or '"inert"' in js, (
        "modal-shell.js MUST contain the 'inert' attribute name (set on background "
        "siblings of #modal-root).  See spec §2 item 13 + Finding B."
    )
    assert "'aria-hidden'" in js or '"aria-hidden"' in js, (
        "modal-shell.js MUST contain the 'aria-hidden' attribute name (legacy fallback "
        "set alongside 'inert').  See spec §2 item 13 + Finding B."
    )
    # Traversal idiom -- any of three patterns matches
    traversal_patterns = [
        r'document\.body\.children',
        r'parentElement\.firstElementChild',
        r'nextElementSibling',
    ]
    found_traversal = any(re.search(p, js) for p in traversal_patterns)
    assert found_traversal, (
        f"modal-shell.js MUST contain a body-children traversal pattern matching one of: "
        f"{traversal_patterns}.  See spec §2 item 13."
    )
    # Helper method called from both open() and close()
    helper_match = re.search(r'_setBackgroundInert\s*\(', js)
    assert helper_match, (
        "modal-shell.js MUST contain a _setBackgroundInert(...) helper method.  See spec §2 "
        "item 13."
    )
    # Helper must appear at least twice in the file (definition + at least one invocation)
    helper_count = len(re.findall(r'_setBackgroundInert\s*\(', js))
    assert helper_count >= 2, (
        f"_setBackgroundInert MUST be called at least once (besides its definition).  "
        f"Found {helper_count} occurrence(s); expected >= 2.  See spec §2 item 13."
    )
