"""
Unit & Resolution Tests for Universal Dialog Interruption Handler.
Verifies modal popup detection, multi-lingual button resolution (Save, Discard, Cancel),
and graceful fallback handling.
"""

from unittest.mock import MagicMock, patch
import pytest
from tennenanchor.core.interruption_handler import UniversalDialogResolver, DialogInfo, DialogButton


class TestUniversalDialogResolver:
    """Evaluates modal dialog interception, button classification, and resolution policies."""

    @pytest.fixture
    def mock_controller(self):
        return MagicMock()

    @pytest.fixture
    def resolver(self, mock_controller):
        return UniversalDialogResolver(controller=mock_controller)

    def test_discard_intent_picks_dont_save(self, resolver):
        """Tests that 'discard' policy selects 'Don't Save' / 'No' buttons."""
        dialog = DialogInfo(
            hwnd=1001,
            title="LTspice",
            class_name="#32770",
            pid=5000,
            prompt_text="Do you want to save changes to circuit.asc?",
            buttons=[
                DialogButton(hwnd=2001, text="Yes", control_id=1),
                DialogButton(hwnd=2002, text="No", control_id=2),
                DialogButton(hwnd=2003, text="Cancel", control_id=3),
            ],
        )

        with patch("win32gui.SendMessage") as mock_send_msg:
            res = resolver.resolve_dialog(dialog, intent="discard")
            assert res is True
            # Should click button 2002 ("No")
            mock_send_msg.assert_called_once()
            args, _ = mock_send_msg.call_args
            assert args[0] == 2002  # hwnd of "No"

    def test_confirm_intent_picks_save(self, resolver):
        """Tests that 'confirm' policy selects 'Save' / 'Yes' button."""
        dialog = DialogInfo(
            hwnd=1001,
            title="Microsoft Word",
            class_name="#32770",
            pid=5000,
            prompt_text="Want to save your changes?",
            buttons=[
                DialogButton(hwnd=3001, text="Save", control_id=1, is_default=True),
                DialogButton(hwnd=3002, text="Don't Save", control_id=2),
                DialogButton(hwnd=3003, text="Cancel", control_id=3),
            ],
        )

        with patch("win32gui.SendMessage") as mock_send_msg:
            res = resolver.resolve_dialog(dialog, intent="confirm")
            assert res is True
            args, _ = mock_send_msg.call_args
            assert args[0] == 3001  # hwnd of "Save"

    def test_german_dialog_support(self, resolver):
        """Tests multi-lingual resolution on German Windows desktop prompts (e.g. Chrome crash restore)."""
        dialog = DialogInfo(
            hwnd=1001,
            title="Seiten wiederherstellen?",
            class_name="Chrome_WidgetWin_1",
            pid=6000,
            prompt_text="Chrome wurde nicht richtig beendet.",
            buttons=[
                DialogButton(hwnd=4001, text="Wiederherstellen", control_id=1),
                DialogButton(hwnd=4002, text="Abbrechen", control_id=2),
            ],
        )

        with patch("win32gui.SendMessage") as mock_send_msg:
            # Discard should pick 'Abbrechen'
            res = resolver.resolve_dialog(dialog, intent="discard")
            assert res is True
            args, _ = mock_send_msg.call_args
            assert args[0] == 4002

    def test_fallback_escape_on_unknown_buttons(self, resolver, mock_controller):
        """Tests that if no matching button keyword exists, discard falls back to sending Escape."""
        dialog = DialogInfo(
            hwnd=1001,
            title="Custom Alert",
            class_name="#32770",
            pid=7000,
            prompt_text="An unexpected state has occurred.",
            buttons=[
                DialogButton(hwnd=5001, text="Details >>", control_id=1),
            ],
        )

        with patch("win32gui.SetForegroundWindow"):
            res = resolver.resolve_dialog(dialog, intent="discard")
            assert res is True
            mock_controller.press_key.assert_called_once_with("escape")
