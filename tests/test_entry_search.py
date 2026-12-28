# SPDX-License-Identifier: MIT
"""Tests for server-side search and the shared result list behaviour."""

from datetime import date, datetime
from unittest.mock import MagicMock, patch

import pytest
from textual.widgets import Checkbox, Input, Select, Static

from miniflux_tui.api.client import MinifluxClient
from miniflux_tui.api.models import Category, Entry, EntrySearch, Feed
from miniflux_tui.config import Config
from miniflux_tui.ui.app import MinifluxTuiApp
from miniflux_tui.ui.screens.entry_history import EntryHistoryScreen
from miniflux_tui.ui.screens.entry_list import EntryListItem, EntryListScreen
from miniflux_tui.ui.screens.entry_reader import EntryReaderScreen
from miniflux_tui.ui.screens.entry_search import EntrySearchForm, EntrySearchScreen, _parse_date


def _entry(entry_id: int, status: str = "unread") -> Entry:
    return Entry.from_dict(
        {
            "id": entry_id,
            "feed_id": 7,
            "title": f"entry {entry_id}",
            "status": status,
            "published_at": "2026-01-01T00:00:00Z",
            "feed": {"id": 7, "title": "Feed [x]"},
        }
    )


class TestSearchClient:
    """The search is translated to the server's query parameters."""

    async def _params(self, search: EntrySearch) -> dict:
        client = MinifluxClient("http://localhost", "key")
        client.client = MagicMock()
        client.client.get_entries.return_value = {"total": 5, "entries": [{"id": 1, "feed_id": 1, "title": "t"}]}
        entries, total = await client.search_entries(search, limit=50)
        assert [entry.id for entry in entries] == [1]
        assert total == 5
        return client.client.get_entries.call_args.kwargs

    async def test_text_only_searches_read_and_unread(self):
        assert await self._params(EntrySearch(query="python")) == {
            "search": "python",
            "status": ["read", "unread"],
            "limit": 50,
            "offset": 0,
            "order": "published_at",
            "direction": "desc",
        }

    async def test_all_filters(self):
        day = date(2026, 3, 5)
        params = await self._params(
            EntrySearch(category_id=2, feed_id=3, status="read", starred=True, published_from=day, published_to=day)
        )
        assert "search" not in params
        assert (params["category_id"], params["feed_id"], params["status"], params["starred"]) == (2, 3, ["read"], True)
        # Exclusive limits around the whole local day
        start = int(datetime(2026, 3, 5).astimezone().timestamp())
        end = int(datetime(2026, 3, 6).astimezone().timestamp())
        assert (params["published_after"], params["published_before"]) == (start - 1, end)


@pytest.mark.parametrize("text", ["2026-13-01", "yesterday", "1969-01-01", "9999-12-31"])
def test_invalid_dates(text):
    """Dates the server cannot use are refused."""
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        _parse_date(text)


@pytest.fixture
def client():
    """Client with one unread entry loaded and two search results."""
    client = MagicMock(spec=MinifluxClient)
    client.get_categories.return_value = [Category(id=2, title="News [a]")]
    client.get_feeds.return_value = [Feed(id=7, title="Feed [x]", site_url="", feed_url="", category_id=2)]
    client.get_unread_entries.return_value = [_entry(1)]
    client.get_starred_entries.return_value = [_entry(1)]
    client.get_read_entries.return_value = [_entry(20, "read"), _entry(21, "read")]
    client.search_entries.return_value = ([_entry(10, "read"), _entry(11)], 2)
    return client


@pytest.fixture
async def pilot(client):
    """The real app, showing the entry list."""
    config = Config(server_url="http://localhost", password=["command"])
    config._api_key_cache = "token"
    with patch("miniflux_tui.ui.app.MinifluxClient", return_value=client):
        app = MinifluxTuiApp(config)
        async with app.run_test(size=(100, 40)) as pilot:
            await _settle(pilot)
            assert type(app.screen) is EntryListScreen
            yield pilot


async def _settle(pilot) -> None:
    for _ in range(2):
        await pilot.pause()
        await pilot.app.workers.wait_for_complete()
    await pilot.pause()


def _shown(pilot) -> list[int]:
    return sorted(item.entry.id for item in pilot.app.screen.query(EntryListItem))


async def _search(pilot, *keys: str) -> None:
    await pilot.press("F")
    await pilot.pause()
    await pilot.press(*keys, "enter")
    await _settle(pilot)


class TestSearchFlow:
    """Searching with key presses in the real app."""

    async def test_search_shows_results_in_own_list(self, pilot, client):
        await _search(pilot, "f", "o", "o")
        client.search_entries.assert_awaited_once_with(EntrySearch(query="foo"), limit=200)
        assert isinstance(pilot.app.screen, EntrySearchScreen)
        assert _shown(pilot) == [10, 11]
        assert pilot.app.screen.sub_title == "Search: foo | 2 found | Sort: Date"
        # Categories are filled in for grouping
        assert all(entry.feed.category_id == 2 for entry in pilot.app.screen.entries)

        await pilot.press("escape")
        await _settle(pilot)
        assert type(pilot.app.screen) is EntryListScreen
        assert _shown(pilot) == [1]

    async def test_form_filters(self, pilot, client):
        await pilot.press("F")
        await pilot.pause()
        form = pilot.app.screen
        assert isinstance(form, EntrySearchForm)
        form.query_one("#search-scope", Select).value = "category:2"
        form.query_one("#search-status", Select).value = "read"
        form.query_one("#search-starred", Checkbox).value = True
        form.query_one("#search-from", Input).value = "2026-01-01"
        form.query_one("#search-to", Input).value = "2026-01-31"
        await pilot.click("#search-submit")
        await _settle(pilot)
        client.search_entries.assert_awaited_once_with(
            EntrySearch(category_id=2, status="read", starred=True, published_from=date(2026, 1, 1), published_to=date(2026, 1, 31)),
            limit=200,
        )

    @pytest.mark.parametrize(
        ("start", "end", "message"),
        [("", "", "Enter a search text"), ("soon", "", "Invalid date"), ("2026-02-01", "2026-01-01", "after the to date")],
    )
    async def test_form_errors_keep_the_form_open(self, pilot, client, start, end, message):
        await pilot.press("F")
        await pilot.pause()
        form = pilot.app.screen
        form.query_one("#search-from", Input).value = start
        form.query_one("#search-to", Input).value = end
        await pilot.press("enter")
        await pilot.pause()
        assert pilot.app.screen is form
        assert message in str(form.query_one("#search-error", Static).content)
        client.search_entries.assert_not_called()

    async def test_cancel(self, pilot, client):
        await pilot.press("F")
        await pilot.pause()
        await pilot.press("escape")
        await _settle(pilot)
        assert type(pilot.app.screen) is EntryListScreen
        client.search_entries.assert_not_called()

    async def test_changing_the_search_reuses_the_list(self, pilot, client):
        await _search(pilot, "a")
        screen = pilot.app.screen
        screen.set_search_term("entry 10")
        client.search_entries.return_value = ([_entry(30), _entry(31)], 500)
        await pilot.press("F")
        await pilot.pause()
        assert pilot.app.screen.query_one("#search-query", Input).value == "a"
        await pilot.press("end", "b", "enter")
        await _settle(pilot)
        assert pilot.app.screen is screen
        assert _shown(pilot) == [30, 31]
        assert screen.sub_title == "Search: ab | 2 of 500 found | Sort: Date"

    async def test_sync_repeats_the_search(self, pilot, client):
        await _search(pilot, "a")
        client.search_entries.return_value = ([_entry(12)], 1)
        await pilot.press("comma")
        await _settle(pilot)
        assert _shown(pilot) == [12]
        client.sync_entries.assert_not_called()
        assert [entry.id for entry in pilot.app.entries] == [1]

    async def test_failed_search_is_reported(self, pilot, client):
        client.search_entries.side_effect = RuntimeError("no such category")
        with patch.object(pilot.app, "notify") as notify:
            await _search(pilot, "a")
        assert "Search failed: no such category" in [call.args[0] for call in notify.call_args_list]
        assert _shown(pilot) == []

    async def test_open_result_in_reader_and_return(self, pilot):
        await _search(pilot, "a")
        await pilot.press("enter")
        await _settle(pilot)
        assert isinstance(pilot.app.screen, EntryReaderScreen)
        assert [entry.id for entry in pilot.app.screen.entry_list] == [10, 11]
        await pilot.press("escape")
        await _settle(pilot)
        assert _shown(pilot) == [10, 11]


async def test_filter_loaded_entries_with_enter(pilot, client):
    """Enter in the / dialog applies the filter."""
    await _search(pilot, "a")
    await pilot.press("slash")
    await pilot.pause()
    await pilot.press(*"entry", "space", "1", "0", "enter")
    await _settle(pilot)
    assert isinstance(pilot.app.screen, EntrySearchScreen)
    assert _shown(pilot) == [10]
    client.search_entries.assert_awaited_once()


class TestResultScreenNavigation:
    """History and search are lists on top of the main list."""

    async def test_history_sync_reloads_history(self, pilot, client):
        await pilot.press("H")
        await _settle(pilot)
        assert _shown(pilot) == [20, 21]
        await pilot.press("comma")
        await _settle(pilot)
        assert _shown(pilot) == [20, 21]
        assert client.get_read_entries.await_count == 2
        client.sync_entries.assert_not_called()

    @pytest.mark.parametrize("key", ["u", "b"])
    async def test_main_view_closes_search_opened_from_history(self, pilot, key):
        await pilot.press("H")
        await _settle(pilot)
        await _search(pilot, "a")
        await pilot.press("g", key)
        await _settle(pilot)
        assert type(pilot.app.screen) is EntryListScreen
        assert _shown(pilot) == [1]

    @pytest.mark.parametrize("from_history", [True, False])
    async def test_history_from_search(self, pilot, from_history):
        if from_history:
            await pilot.press("H")
            await _settle(pilot)
        await _search(pilot, "a")
        await pilot.press("H")
        await _settle(pilot)
        assert isinstance(pilot.app.screen, EntryHistoryScreen)
        assert not any(isinstance(screen, EntrySearchScreen) for screen in pilot.app.screen_stack)
