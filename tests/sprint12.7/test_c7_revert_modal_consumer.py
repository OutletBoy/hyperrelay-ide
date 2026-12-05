"""
Sprint 12.7 C7 -- Revert Modal Consumer (M1 migration) tripwires.

5 Tier B static-text assertions verifying:
  1. Consumer module exists and exports openActionRevert + openCardRevert.
  2. Consumer module calls window.modalShell.open (M1 delegation).
  3. B3 CSS rule .modal-body-busy present in styles/modals.css.
  4. Old standalone modal class revert-preview-modal.js is DELETED.
  5. revert_service.js imports from revert-modal-consumer (not revert-preview-modal).
"""
import os
import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TestC7RevertModalConsumer:
    """C7 Tier B tripwires -- static file content assertions."""

    def test_consumer_module_exports(self):
        """Tripwire 1: consumer module exists with both public API exports."""
        path = os.path.join(ROOT, 'js', 'components', 'revert-modal-consumer.js')
        assert os.path.isfile(path), (
            f'revert-modal-consumer.js does not exist at {path}'
        )
        content = open(path, encoding='utf-8').read()
        assert 'export function openActionRevert(' in content, (
            'openActionRevert export not found in revert-modal-consumer.js'
        )
        assert 'export function openCardRevert(' in content, (
            'openCardRevert export not found in revert-modal-consumer.js'
        )

    def test_consumer_uses_modal_shell(self):
        """Tripwire 2: consumer delegates to M1 via window.modalShell.open."""
        path = os.path.join(ROOT, 'js', 'components', 'revert-modal-consumer.js')
        assert os.path.isfile(path), 'Consumer module missing'
        content = open(path, encoding='utf-8').read()
        assert 'window.modalShell.open(' in content, (
            'M1 delegation (window.modalShell.open) not found in consumer module'
        )

    def test_b3_busy_css_rule(self):
        """Tripwire 3: B3 busy-state CSS class present in modals.css."""
        path = os.path.join(ROOT, 'styles', 'modals.css')
        assert os.path.isfile(path), 'styles/modals.css missing'
        content = open(path, encoding='utf-8').read()
        assert '.modal-body-busy' in content, (
            'B3 .modal-body-busy CSS rule not found in styles/modals.css'
        )
        assert 'opacity' in content[content.index('.modal-body-busy'):
                                     content.index('.modal-body-busy') + 200], (
            'B3 rule missing opacity property'
        )

    def test_old_modal_deleted(self):
        """Tripwire 4: standalone revert-preview-modal.js is GONE."""
        path = os.path.join(ROOT, 'js', 'components', 'revert-preview-modal.js')
        assert not os.path.isfile(path), (
            'revert-preview-modal.js still exists -- should be deleted by C7'
        )

    def test_service_imports_consumer(self):
        """Tripwire 5: revert_service.js imports from consumer, not old modal."""
        path = os.path.join(ROOT, 'js', 'services', 'revert_service.js')
        assert os.path.isfile(path), 'revert_service.js missing'
        content = open(path, encoding='utf-8').read()
        assert 'revert-modal-consumer' in content, (
            'revert_service.js does not import from revert-modal-consumer'
        )
        assert "from '../components/revert-preview-modal.js'" not in content, (
            'revert_service.js still imports the old revert-preview-modal.js'
        )
