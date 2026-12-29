# SPDX-License-Identifier: MIT
"""Tests that use feed management in the real app with key presses."""

from unittest.mock import MagicMock, patch

import pytest
from textual.widgets import Label

from miniflux_tui.api.client import MinifluxClient
from miniflux_tui.api.models import Feed
from miniflux_tui.config import Config
from miniflux_tui.ui.app import MinifluxTuiApp
from miniflux_tui.ui.screens.entry_list import EntryListScreen
from miniflux_tui.ui.screens.feed_management import FeedListItem, FeedManagementScreen


def _feed(feed_id: int, title: str) -> Feed:
    return Feed(id=feed_id, title=title, site_url="https://example.com", feed_url=f"https://example.com/{feed_id}")


async def _settle(pilot) -> None:
    for _ in range(2):
        await pilot.pause()
        await pilot.app.workers.wait_for_complete()
    await pilot.pause()


def _labels(pilot) -> list[str]:
    return [str(item.query_one(Label).content) for item in pilot.app.screen.query(FeedListItem)]


@pytest.fixture
def client():
    """Client with two feeds."""
    client = MagicMock(spec=MinifluxClient)
    client.get_categories.return_value = []
    client.get_feeds.return_value = [_feed(1, "First [/x]"), _feed(2, "Second")]
    client.get_unread_entries.return_value = []
    client.create_feed.return_value = _feed(3, "Third")
    return client


@pytest.fixture
async def pilot(client):
    """The real app, showing feed management."""
    config = Config(server_url="http://localhost", password=["command"])
    config._api_key_cache = "token"
    with patch("miniflux_tui.ui.app.MinifluxClient", return_value=client):
        app = MinifluxTuiApp(config)
        async with app.run_test(size=(100, 30)) as pilot:
            await _settle(pilot)
            await pilot.press("g", "f")
            await _settle(pilot)
            assert isinstance(app.screen, FeedManagementScreen)
            yield pilot


async def test_feeds_are_listed(pilot):
    """The list is filled when the screen opens."""
    assert _labels(pilot) == ["✓ First [/x]", "✓ Second"]


@pytest.mark.parametrize("key", ["b", "escape"])
async def test_back(pilot, key):
    """Both keys return to the entry list."""
    await pilot.press(key)
    await _settle(pilot)
    assert type(pilot.app.screen) is EntryListScreen


async def test_details(pilot):
    """Enter shows the details of the first feed without moving the cursor."""
    await pilot.press("enter")
    await _settle(pilot)
    messages = [notification.message for notification in pilot.app._notifications]
    assert any(message.startswith("Feed: First [/x]") for message in messages)


async def test_refresh(pilot, client):
    """R refreshes the selected feed."""
    await pilot.press("j", "r")
    await _settle(pilot)
    client.refresh_feed.assert_awaited_once_with(2)


async def test_delete(pilot, client):
    """Deleting asks first, removes the feed and selects another one."""
    await pilot.press("d", "n")
    await _settle(pilot)
    client.delete_feed.assert_not_awaited()
    await pilot.press("d", "y")
    await _settle(pilot)
    client.delete_feed.assert_awaited_once_with(1)
    assert _labels(pilot) == ["✓ Second"]
    assert [feed.id for feed in pilot.app.feeds] == [2]
    assert pilot.app.screen._get_selected_feed().id == 2


async def test_add(pilot, client):
    """A new feed appears in the list."""
    with patch("miniflux_tui.ui.screens.feed_management.validate_feed_url", return_value=(True, "")):
        await pilot.press("n")
        await pilot.pause()
        await pilot.press(*"https://e.org", "enter")
        await _settle(pilot)
    client.create_feed.assert_awaited_once_with("https://e.org")
    assert _labels(pilot)[-1] == "✓ Third"
