# SPDX-License-Identifier: MIT
"""Tests for saving original articles and the related feed settings."""

from unittest.mock import MagicMock

import pytest
from textual.app import App
from textual.widgets import Checkbox

from miniflux_tui.api.client import MinifluxClient, SavingUnavailableError
from miniflux_tui.api.models import Entry, Feed
from miniflux_tui.ui.screens.confirm_dialog import ConfirmDialog
from miniflux_tui.ui.screens.entry_reader import EntryReaderScreen
from miniflux_tui.ui.screens.feed_settings import FeedSettingsScreen


def _entry(entry_id: int) -> Entry:
    return Entry.from_dict({"id": entry_id, "feed_id": 7, "title": f"t{entry_id}", "content": "short", "status": "unread"})


class TestClient:
    """The save request is only sent to servers that honour it."""

    def _client(self, version: str) -> tuple[MinifluxClient, MagicMock]:
        client = MinifluxClient("http://localhost", "key")
        api = MagicMock()
        api.get_version.return_value = {"version": version}
        api.fetch_entry_content.return_value = {"content": "<p>full</p>"}
        client.client = api
        return client, api

    @pytest.mark.parametrize("version", ["2.2.8", "2.3.0", "3.0.0", "2.3.x-dev"])
    async def test_saves(self, version):
        client, api = self._client(version)
        assert await client.save_original_content(5) == "<p>full</p>"
        api.fetch_entry_content.assert_called_once_with(5, update_content=True)

    @pytest.mark.parametrize("version", ["2.2.7", "2.1.10", "2.0.50"])
    async def test_old_server_is_refused(self, version):
        """These servers would answer normally without saving."""
        client, api = self._client(version)
        with pytest.raises(SavingUnavailableError, match=r"2\.2\.8"):
            await client.save_original_content(5)
        api.fetch_entry_content.assert_not_called()


class ReaderApp(App):
    """Hosts the reader with two entries and records notifications."""

    def __init__(self, **feed: object) -> None:
        super().__init__()
        self.client = MagicMock(spec=MinifluxClient)
        self.client.save_original_content.return_value = "<p>full article</p>"
        self.client.get_feed.return_value = Feed.from_dict({"id": 7, **feed})
        self.entries = [_entry(1), _entry(2)]
        self.messages: list[str] = []

    def on_mount(self) -> None:
        self.push_screen(EntryReaderScreen(entry=self.entries[0], entry_list=self.entries))

    def notify(self, message: str, **_kwargs: object) -> None:  # type: ignore[override]
        self.messages.append(message)


async def _save(app: ReaderApp, pilot, answer: str) -> None:
    await pilot.press("D")
    await pilot.pause()
    assert isinstance(app.screen, ConfirmDialog)
    app.client.save_original_content.assert_not_called()
    await pilot.press(answer)
    await app.workers.wait_for_complete()
    await pilot.pause()


class TestReader:
    """D asks first, saves, and explains how to keep the result."""

    async def test_save_warns_that_a_refresh_can_undo_it(self):
        app = ReaderApp()
        async with app.run_test() as pilot:
            await _save(app, pilot, "y")
            assert isinstance(app.screen, EntryReaderScreen)
            assert "full article" in app.screen.original_content
        app.client.save_original_content.assert_awaited_once_with(1)
        assert app.entries[0].content == "<p>full article</p>"
        assert "Ignore entry updates" in app.messages[-1]

    @pytest.mark.parametrize("setting", ["crawler", "ignore_entry_updates"])
    async def test_no_warning_when_the_feed_keeps_it(self, setting):
        app = ReaderApp(**{setting: True})
        async with app.run_test() as pilot:
            await _save(app, pilot, "y")
        assert app.messages[-1] == "Original article saved on the server"

    async def test_failed_hint_does_not_hide_the_success(self):
        app = ReaderApp()
        app.client.get_feed.side_effect = RuntimeError("gone")
        async with app.run_test() as pilot:
            await _save(app, pilot, "y")
        assert app.messages[-1] == "Original article saved on the server"

    async def test_cancel(self):
        app = ReaderApp()
        async with app.run_test() as pilot:
            await _save(app, pilot, "n")
        app.client.save_original_content.assert_not_called()

    async def test_failure_keeps_the_content(self):
        app = ReaderApp()
        app.client.save_original_content.side_effect = SavingUnavailableError
        async with app.run_test() as pilot:
            await _save(app, pilot, "y")
        assert app.entries[0].content == "short"
        assert app.messages[-1] == "Failed to save article: Saving articles needs Miniflux 2.2.8 or newer"

    async def test_next_entry_opened_while_saving(self):
        """The result goes to the entry it was requested for."""
        app = ReaderApp()
        async with app.run_test() as pilot:
            screen = app.screen
            assert isinstance(screen, EntryReaderScreen)
            await pilot.press("J")
            await screen._do_save_original(app.entries[0])
            assert "full article" not in screen.original_content
        assert [entry.content for entry in app.entries] == ["<p>full article</p>", "short"]


class SettingsApp(App):
    """Hosts the feed settings screen."""

    def __init__(self) -> None:
        super().__init__()
        self.client = MagicMock(spec=MinifluxClient)
        self.client.get_categories.return_value = []
        self.feed = Feed.from_dict({"id": 1, "title": "f", "fetch_via_proxy": True})
        self.client.update_feed.return_value = self.feed

    def on_mount(self) -> None:
        self.push_screen(FeedSettingsScreen(1, self.feed, self.client))


async def test_feed_settings_are_loaded_and_saved():
    """Both options show the feed's value and are sent when changed."""
    app = SettingsApp()
    async with app.run_test(size=(100, 60)) as pilot:
        await pilot.pause()
        screen = app.screen
        assert isinstance(screen, FeedSettingsScreen)
        proxy = screen.query_one("#fetch-via-proxy", Checkbox)
        ignore = screen.query_one("#ignore-entry-updates", Checkbox)
        assert (proxy.value, ignore.value) == (True, False)
        assert screen._count_changed_fields() == 0
        proxy.value, ignore.value = False, True
        await pilot.pause()
        await pilot.press("ctrl+s")
        await pilot.pause()
    app.client.update_feed.assert_awaited_once_with(1, ignore_entry_updates=True, fetch_via_proxy=False)
