# SPDX-License-Identifier: MIT
"""Tests for SettingsEditDialog."""

from typing import cast
from unittest.mock import patch

from textual.app import App
from textual.binding import Binding
from textual.screen import Screen

from miniflux_tui.ui.screens.settings_edit_dialog import SettingsEditDialog


def _bindings(screen: Screen) -> list[Binding]:
    """Return the screen's Binding objects (BINDINGS may also hold plain tuples)."""
    return [b for b in screen.BINDINGS if isinstance(b, Binding)]


class SettingsEditTestApp(App):
    """Test app for SettingsEditDialog testing."""

    def on_mount(self) -> None:
        """Mount the settings edit dialog."""
        current_settings = {
            "timezone": "UTC",
            "language": "en_US",
            "theme": "system_serif",
            "entries_per_page": 100,
            "entry_sorting_order": "published_at",
            "entry_sorting_direction": "desc",
            "keyboard_shortcuts": True,
            "show_reading_time": True,
            "mark_read_on_view": False,
        }
        self.push_screen(SettingsEditDialog(current_settings))


class TestSettingsEditDialogInitialization:
    """Test SettingsEditDialog initialization."""

    def test_dialog_creation(self) -> None:
        """Test creating a SettingsEditDialog."""
        settings = {"timezone": "UTC", "language": "en_US"}
        dialog = SettingsEditDialog(settings)
        assert dialog.current_settings == settings

    def test_dialog_has_bindings(self) -> None:
        """Test that dialog has proper key bindings."""
        dialog = SettingsEditDialog({})
        binding_keys = [binding.key for binding in _bindings(dialog)]
        assert "escape" in binding_keys


class TestSettingsEditDialogComposition:
    """Test SettingsEditDialog composition."""

    async def test_dialog_composes_with_widgets(self) -> None:
        """Test that dialog composes with all required widgets."""
        app = SettingsEditTestApp()

        async with app.run_test():
            # The dialog is pushed as a screen
            dialog = app.screen
            # Check that key widgets exist
            assert dialog.query_one("#timezone")
            assert dialog.query_one("#language")
            assert dialog.query_one("#theme")
            assert dialog.query_one("#entries_per_page")
            assert dialog.query_one("#entry_sorting_order")
            assert dialog.query_one("#entry_sorting_direction")
            assert dialog.query_one("#keyboard_shortcuts")
            assert dialog.query_one("#show_reading_time")
            assert dialog.query_one("#mark_read_on_view")
            assert dialog.query_one("#save")
            assert dialog.query_one("#cancel")


class TestSettingsEditDialogActions:
    """Test SettingsEditDialog actions."""

    async def test_cancel_dismisses_with_none(self) -> None:
        """Test that cancel button dismisses with None."""
        app = SettingsEditTestApp()

        async with app.run_test():
            dialog = cast(SettingsEditDialog, app.screen)

            # Mock dismiss to capture the result without dismissing
            with patch.object(dialog, "dismiss") as mock_dismiss:
                dialog.action_cancel()

            # Should dismiss with None
            mock_dismiss.assert_called_once_with(None)

    async def test_save_gathers_settings(self) -> None:
        """Test that save button gathers all settings."""
        app = SettingsEditTestApp()

        async with app.run_test():
            dialog = cast(SettingsEditDialog, app.screen)

            # Mock dismiss to capture the result without dismissing
            with patch.object(dialog, "dismiss") as mock_dismiss:
                dialog.action_save()

            # Should have dismissed once with the gathered settings
            mock_dismiss.assert_called_once()
            settings = mock_dismiss.call_args.args[0]
            assert isinstance(settings, dict)
            assert "timezone" in settings
            assert "language" in settings
            assert "theme" in settings
