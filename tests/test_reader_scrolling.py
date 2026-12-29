# SPDX-License-Identifier: MIT
"""Tests for scrolling in the entry reader with the keyboard."""

import pytest
from textual.app import App
from textual.widgets import Markdown

from miniflux_tui.api.models import Entry
from miniflux_tui.ui.screens.entry_reader import EntryReaderScreen

ENTRY = Entry.from_dict(
    {
        "id": 1,
        "feed_id": 7,
        "title": "Entry",
        "url": "https://example.com/a",
        "content": "<p>line</p>" * 100,
        "status": "unread",
        "published_at": "2026-12-28T10:15:00Z",
        "feed": {"id": 7, "title": "Feed"},
    }
)


class ReaderApp(App):
    """Hosts the reader."""

    client = None

    def on_mount(self) -> None:
        self.push_screen(EntryReaderScreen(entry=ENTRY, entry_list=[ENTRY]))


@pytest.mark.parametrize(("down", "up"), [("j", "k"), ("down", "up")])
async def test_scroll_keys(down, up):
    """The arrow keys scroll like j and k."""
    app = ReaderApp()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        content = app.screen.query_one(Markdown)
        await pilot.press(down, down)
        await pilot.pause()
        assert content.scroll_target_y == 2
        await pilot.press(up)
        await pilot.pause()
        assert content.scroll_target_y == 1
