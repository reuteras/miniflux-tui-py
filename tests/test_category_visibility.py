# SPDX-License-Identifier: MIT
"""Tests for category counts, hiding categories and opening them."""

from unittest.mock import MagicMock, patch

import pytest
from miniflux import BadRequest  # type: ignore[import-untyped]
from textual.widgets import Label

from miniflux_tui.api.client import HidingUnavailableError, MinifluxClient
from miniflux_tui.api.models import Category, EntrySearch
from miniflux_tui.config import Config
from miniflux_tui.ui.app import MinifluxTuiApp
from miniflux_tui.ui.screens.category_management import CategoryListItem, CategoryManagementScreen
from miniflux_tui.ui.screens.entry_list import EntryListScreen
from miniflux_tui.ui.screens.entry_search import EntrySearchScreen


def test_category_fields():
    """Counts are None unless the server sent them."""
    category = Category.from_dict({"id": 1, "title": "a", "hide_globally": True, "feed_count": 0, "total_unread": 4})
    assert category == Category(id=1, title="a", hide_globally=True, feed_count=0, total_unread=4)
    assert Category.from_dict({"id": 1, "title": "a"}) == Category(id=1, title="a")


async def test_unread_list_leaves_out_hidden_entries():
    """Hidden categories and feeds are filtered by the server; starred is not."""
    client = MinifluxClient("http://localhost", "key")
    client.client = MagicMock()
    client.client.get_entries.return_value = {"total": 0, "entries": []}
    await client.get_unread_entries()
    assert client.client.get_entries.call_args.kwargs["globally_visible"] is True
    await client.get_starred_entries()
    assert "globally_visible" not in client.client.get_entries.call_args.kwargs


async def test_hiding_on_an_old_server():
    """Servers before 2.2.8 refuse the request; the message says why."""
    client = MinifluxClient("http://localhost", "key")
    client.client = MagicMock()
    client.client.update_category.side_effect = BadRequest(MagicMock(status_code=400))
    with pytest.raises(HidingUnavailableError, match=r"2\.2\.8"):
        await client.set_category_hidden(1, True)


@pytest.fixture
def client():
    """Client with two categories."""
    client = MagicMock(spec=MinifluxClient)
    client.get_categories.side_effect = lambda counts=False: [
        Category(id=1, title="News", feed_count=1 if counts else None, total_unread=3 if counts else None),
        Category(id=2, title="Rare [x]", hide_globally=True, feed_count=2 if counts else None, total_unread=9 if counts else None),
    ]
    client.get_feeds.return_value = []
    client.get_unread_entries.return_value = []
    client.search_entries.return_value = ([], 0)
    return client


@pytest.fixture
async def pilot(client):
    """The real app, showing category management."""
    config = Config(server_url="http://localhost", password=["command"])
    config._api_key_cache = "token"
    with patch("miniflux_tui.ui.app.MinifluxClient", return_value=client):
        app = MinifluxTuiApp(config)
        async with app.run_test(size=(100, 30)) as pilot:
            await _settle(pilot)
            await pilot.press("g", "C")
            await _settle(pilot)
            assert isinstance(app.screen, CategoryManagementScreen)
            yield pilot


async def _settle(pilot) -> None:
    for _ in range(2):
        await pilot.pause()
        await pilot.app.workers.wait_for_complete()
    await pilot.pause()


def _labels(pilot) -> list[str]:
    return [str(item.query_one(Label).content) for item in pilot.app.screen.query(CategoryListItem)]


async def test_counts_and_visibility_are_shown(pilot):
    """Counts come from the server, not from the loaded entries."""
    assert _labels(pilot) == ["📁 News (3 unread, 1 feed)", "📁 Rare [x] (9 unread, 2 feeds) - hidden"]


async def test_toggle_hidden(pilot, client):
    """The change is sent, shown and reversible, and the cursor stays."""
    await pilot.press("j", "v")
    await _settle(pilot)
    client.set_category_hidden.assert_awaited_once_with(2, False)
    assert _labels(pilot)[1] == "📁 Rare [x] (9 unread, 2 feeds)"
    await pilot.press("v")
    await _settle(pilot)
    client.set_category_hidden.assert_awaited_with(2, True)
    assert _labels(pilot)[1].endswith("- hidden")


async def test_failed_change_is_not_shown(pilot, client):
    """An error leaves the category as it was."""
    client.set_category_hidden.side_effect = HidingUnavailableError
    await pilot.press("v")
    await _settle(pilot)
    client.set_category_hidden.assert_awaited_once_with(1, True)
    assert "hidden" not in _labels(pilot)[0]


async def test_open_category(pilot, client):
    """Enter lists the unread entries, also of a hidden category."""
    await pilot.press("j", "enter")
    await _settle(pilot)
    client.search_entries.assert_awaited_once_with(EntrySearch(category_id=2, status="unread"), limit=200)
    assert isinstance(pilot.app.screen, EntrySearchScreen)
    assert pilot.app.screen.sub_title == "Search: Rare [x] | 0 found | Sort: Date"
    await pilot.press("escape")
    await _settle(pilot)
    assert isinstance(pilot.app.screen, CategoryManagementScreen)


async def test_changes_reach_the_rest_of_the_app(pilot, client):
    """Renaming keeps the counts and updates the shared list."""
    client.update_category.return_value = Category(id=1, title="Daily")
    await pilot.press("e")
    await pilot.pause()
    await pilot.press(*"Daily", "enter")
    await _settle(pilot)
    assert _labels(pilot)[0] == "📁 Daily (3 unread, 1 feed)"
    assert [category.title for category in pilot.app.categories] == ["Daily", "Rare [x]"]
    assert pilot.app.get_screen("entry_list").categories is pilot.app.categories


@pytest.mark.parametrize("key", ["b", "escape"])
async def test_back(pilot, key):
    """Both keys return from the entries to the categories, and then to the list."""
    await pilot.press("enter")
    await _settle(pilot)
    assert isinstance(pilot.app.screen, EntrySearchScreen)
    await pilot.press(key)
    await _settle(pilot)
    assert isinstance(pilot.app.screen, CategoryManagementScreen)
    await pilot.press(key)
    await _settle(pilot)
    assert type(pilot.app.screen) is EntryListScreen
