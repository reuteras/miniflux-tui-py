# SPDX-License-Identifier: MIT
"""Base class for entry lists that are opened on top of the main list."""

from textual.binding import Binding

from miniflux_tui.ui.screens.entry_list import EntryListScreen


class EntryResultsScreen(EntryListScreen):
    """An entry list with its own content, separate from the unread/starred view."""

    BINDINGS = [  # noqa: RUF012
        Binding("b", "back", "Back"),
        Binding("escape", "back", "Back", show=False),
    ]

    async def _load_results(self) -> None:
        """Fetch the entries of this screen and show them."""
        raise NotImplementedError

    def action_back(self) -> None:
        """Return to the previous screen."""
        self.app.pop_screen()

    def action_sync_entries(self) -> None:
        """Fetch this screen's entries again.

        The inherited sync compares with the unread/starred view and would
        replace the entries shown here.
        """
        self.run_worker(self._load_results(), exclusive=True)

    def action_show_unread(self) -> None:
        """Load unread entries and return to main entry list."""
        self.run_worker(self._do_show_unread(), exclusive=True)

    async def _do_show_unread(self) -> None:
        """Override: load unread entries then navigate back to main screen."""
        await self._show_main_view("unread")

    def action_show_starred(self) -> None:
        """Load starred entries and return to main entry list."""
        self.run_worker(self._do_show_starred(), exclusive=True)

    async def _do_show_starred(self) -> None:
        """Override: load starred entries then navigate back to main screen."""
        await self._show_main_view("starred")

    async def _show_main_view(self, view: str) -> None:
        """Load a view into the main list and close all result screens."""
        app = self.app
        if hasattr(app, "load_entries"):
            try:
                self._start_loading_animation(f"Loading {view} entries...")
                await app.load_entries(view)
            finally:
                self._stop_loading_animation()
        app.pop_screen()
        # Search can be opened from history, so there may be more than one
        while isinstance(app.screen, EntryResultsScreen):
            app.pop_screen()
