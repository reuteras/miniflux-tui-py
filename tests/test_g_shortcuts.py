# SPDX-License-Identifier: MIT
"""Tests for the two-key shortcuts that start with g."""

from unittest.mock import patch

import pytest
from textual.app import App

from miniflux_tui.api.models import Entry
from miniflux_tui.ui.screens.entry_list import EntryListScreen

ENTRY = Entry.from_dict(
    {
        "id": 1,
        "feed_id": 7,
        "title": "Entry",
        "url": "https://example.com/a",
        "content": "",
        "status": "unread",
        "published_at": "2026-12-28T10:15:00Z",
        "feed": {"id": 7, "title": "Feed"},
    }
)


class ListApp(App):
    """Hosts the entry list."""

    def on_mount(self) -> None:
        self.push_screen(EntryListScreen(entries=[ENTRY], categories=[]))


@pytest.mark.parametrize(
    ("key", "expected", "own"),
    [
        ("h", "show_history", "collapse_fold"),
        ("f", "show_feeds", "toggle_star"),
        ("s", "show_settings", "cycle_sort"),
        ("C", "show_categories", "toggle_group_category"),
    ],
)
async def test_only_the_shortcut_runs(key, expected, own):
    """The second key does not also run the action it has on its own."""
    app = ListApp()
    with patch.object(EntryListScreen, f"action_{expected}") as shortcut, patch.object(EntryListScreen, f"action_{own}") as own_action:
        async with app.run_test() as pilot:
            await pilot.press("g", key)
            await pilot.pause()
    shortcut.assert_called_once()
    own_action.assert_not_called()
