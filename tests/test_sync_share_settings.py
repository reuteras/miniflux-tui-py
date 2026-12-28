# SPDX-License-Identifier: MIT
"""Tests for ID-based sync, sharing and the newer feed settings."""

import json
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests
from textual.app import App
from textual.widgets import Checkbox, Input, TextArea

from miniflux_tui.api.client import MinifluxClient, SharingUnavailableError
from miniflux_tui.api.models import Entry, Feed
from miniflux_tui.ui.screens.confirm_dialog import ConfirmDialog
from miniflux_tui.ui.screens.entry_list import EntryListScreen
from miniflux_tui.ui.screens.entry_reader import EntryReaderScreen
from miniflux_tui.ui.screens.feed_settings import WIDGET_FIELD_MAPPING, FeedSettingsScreen
from miniflux_tui.ui.screens.rules_helper import RulesHelperScreen


def _response(status: int, body: object = None) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.headers["Content-Type"] = "application/json"
    response._content = b"" if body is None else json.dumps(body).encode()
    return response


def _entry(entry_id: int, **extra: object) -> dict:
    return {"id": entry_id, "feed_id": 1, "title": f"t{entry_id}", "status": "unread", **extra}


class FakeServer:
    """Answers the entry endpoints the way Miniflux does."""

    def __init__(self, unread: set[int], supports_ids: bool = True, hidden: frozenset[int] = frozenset(), ids_hide: bool = True) -> None:
        self.unread = unread
        self.supports_ids = supports_ids
        self.hidden = hidden
        self.ids_hide = ids_hide  # Miniflux 2.3.6 and newer
        self.sent: list[int] = []  # IDs of entries whose content was transferred

    def request(self, _method: str, url: str, params: dict | None = None, **_kwargs: object) -> requests.Response:
        path = url.split("/v1", 1)[1]
        params = params or {}
        limit, offset = params.get("limit", 100), params.get("offset", 0)
        if path == "/entries/ids":
            if not self.supports_ids:
                return _response(400, {"error_message": "invalid entry ID"})
            hide = self.ids_hide and params.get("globally_visible") == "true"
            ids = sorted(self.unread - self.hidden if hide else self.unread, reverse=True)
            return _response(200, {"total": len(ids), "entry_ids": ids[offset : offset + limit]})
        if path == "/entries":
            shown = self.unread - self.hidden if params.get("globally_visible") == "true" else self.unread
            ids = sorted((i for i in shown if i > params.get("after_entry_id", 0)), reverse=True)
            page = ids[offset : offset + limit]
            if limit > 1:  # A single entry is only fetched for the total
                self.sent += page
            return _response(200, {"total": len(ids), "entries": [_entry(i) for i in page]})
        entry_id = int(path.rsplit("/", 1)[1])
        self.sent.append(entry_id)
        return _response(200, _entry(entry_id)) if entry_id in self.unread else _response(404, {})


async def _sync(server: FakeServer, known: set[int]) -> tuple[list[int], set[int]]:
    with patch("requests.Session.request", side_effect=server.request):
        added, removed = await MinifluxClient("http://localhost", "key").sync_entries(known)
    return sorted(entry.id for entry in added), removed


class TestSyncEntries:
    """Only new entries are transferred, whatever changed."""

    async def test_no_changes_transfers_nothing(self):
        server = FakeServer({1, 2, 3})
        assert await _sync(server, {1, 2, 3}) == ([], set())
        assert server.sent == []

    async def test_new_and_removed(self):
        server = FakeServer({2, 3, 4, 5})
        assert await _sync(server, {1, 2, 3}) == ([4, 5], {1})
        assert sorted(server.sent) == [4, 5]

    async def test_old_entry_marked_unread_elsewhere(self):
        server = FakeServer({1, 2, 50, 51})
        assert await _sync(server, {2, 50}) == ([1, 51], set())
        assert sorted(server.sent) == [1, 51]

    async def test_many_old_entries_use_pages(self):
        server = FakeServer(set(range(1, 301)))
        added, removed = await _sync(server, {300})
        assert added == list(range(1, 300))
        assert removed == set()

    async def test_nothing_loaded_yet(self):
        server = FakeServer(set(range(1, 151)))
        assert await _sync(server, set()) == (list(range(1, 151)), set())

    async def test_ids_are_paged(self):
        server = FakeServer(set(range(1, 11)))
        with patch("miniflux_tui.api.client._ID_PAGE_SIZE", 5):
            assert await _sync(server, set(range(1, 11))) == ([], set())

    async def test_old_server_gives_same_result(self):
        server = FakeServer({2, 3, 4}, supports_ids=False)
        assert await _sync(server, {1, 2, 3}) == ([4], {1})

    @pytest.mark.parametrize("ids_hide", [True, False])
    async def test_hidden_entries_are_not_added(self, ids_hide):
        """Miniflux 2.3.2 to 2.3.5 list the IDs of hidden entries too."""
        server = FakeServer({1, 2, 3, 4}, hidden=frozenset({1, 4}), ids_hide=ids_hide)
        assert await _sync(server, {2}) == ([3], set())

    async def test_newly_hidden_entries_are_removed(self):
        server = FakeServer({1, 2}, hidden=frozenset({1}))
        assert await _sync(server, {1, 2}) == ([], {1})

    async def test_entry_removed_during_sync_is_skipped(self):
        server = FakeServer({1, 5})
        client = MinifluxClient("http://localhost", "key")
        with (
            patch("requests.Session.request", side_effect=server.request),
            patch.object(client, "_get_entry_ids", AsyncMock(return_value={1, 2, 5})),
        ):
            added, _ = await client.sync_entries({5})
        assert [entry.id for entry in added] == [1]


class SyncApp(App):
    """Hosts the entry list with what the sync needs."""

    current_view = "unread"
    feed_category_map: dict[int, int] = {}  # noqa: RUF012
    feeds: list[Feed] = []  # noqa: RUF012
    load_feeds = AsyncMock()

    def __init__(self, client: MagicMock) -> None:
        super().__init__()
        self.client = client
        self.entries = [Entry.from_dict(_entry(i)) for i in (1, 2)]
        self.reconnect_client = AsyncMock(return_value=True)
        self.messages: list[str] = []

    def on_mount(self) -> None:
        self.push_screen(EntryListScreen(entries=self.entries))

    def notify(self, message: str, **_kwargs: object) -> None:  # type: ignore[override]
        self.messages.append(message)


class TestSyncScreen:
    """The comma key applies the result and reports errors."""

    async def test_applies_changes(self):
        client = MagicMock(spec=MinifluxClient)
        client.sync_entries.return_value = ([Entry.from_dict(_entry(3))], {1})
        app = SyncApp(client)
        async with app.run_test() as pilot:
            await pilot.press("comma")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert isinstance(app.screen, EntryListScreen)
            assert sorted(entry.id for entry in app.screen.entries) == [2, 3]
        client.sync_entries.assert_awaited_once_with({1, 2}, starred=False)
        assert "Synced entries: +1 new, -1 removed" in app.messages

    async def test_connection_error_reconnects(self):
        client = MagicMock(spec=MinifluxClient)
        client.sync_entries.side_effect = [requests.exceptions.ConnectionError("gone"), ([], set())]
        app = SyncApp(client)
        async with app.run_test() as pilot:
            await pilot.press("comma")
            await app.workers.wait_for_complete()
        app.reconnect_client.assert_awaited_once()
        assert "Entries are up to date after reconnection" in app.messages

    async def test_api_error_is_not_reported_as_up_to_date(self):
        client = MagicMock(spec=MinifluxClient)
        client.sync_entries.side_effect = RuntimeError("denied")
        app = SyncApp(client)
        async with app.run_test() as pilot:
            await pilot.press("comma")
            await app.workers.wait_for_complete()
        assert "Error syncing entries: denied" in app.messages
        assert "Entries are up to date" not in app.messages


class TestShareClient:
    """The client builds the public URL and explains missing support."""

    async def test_share_returns_public_url(self):
        with patch("requests.Session.request", return_value=_response(201, {"share_code": "abc"})):
            assert await MinifluxClient("https://rss.example.com/miniflux/", "key").share_entry(1) == (
                "abc",
                "https://rss.example.com/miniflux/share/abc",
            )

    @pytest.mark.parametrize("method", ["share_entry", "unshare_entry"])
    async def test_old_server(self, method):
        client = MinifluxClient("http://localhost", "key")
        with patch("requests.Session.request", return_value=_response(404, {})), pytest.raises(SharingUnavailableError, match=r"2\.3\.6"):
            await getattr(client, method)(1)


class ReaderApp(App):
    """Hosts the entry reader."""

    def __init__(self, entry: Entry) -> None:
        super().__init__()
        self.client = MagicMock(spec=MinifluxClient)
        self.client.share_entry.return_value = ("abc", "http://localhost/share/abc")
        self.entry = entry

    def on_mount(self) -> None:
        self.push_screen(EntryReaderScreen(entry=self.entry, entry_list=[self.entry]))


class TestShareReader:
    """Publishing needs a confirmation; copying an existing link does not."""

    async def test_share_after_confirmation(self):
        app = ReaderApp(Entry.from_dict(_entry(1)))
        async with app.run_test() as pilot:
            await pilot.press("y")
            await pilot.pause()
            assert isinstance(app.screen, ConfirmDialog)
            app.client.share_entry.assert_not_called()
            await pilot.press("y")
            await app.workers.wait_for_complete()
            assert app.clipboard == "http://localhost/share/abc"
        assert app.entry.share_code == "abc"

    async def test_cancel_does_not_share(self):
        app = ReaderApp(Entry.from_dict(_entry(1)))
        async with app.run_test() as pilot:
            await pilot.press("y")
            await pilot.pause()
            await pilot.press("n")
            await app.workers.wait_for_complete()
        app.client.share_entry.assert_not_called()

    async def test_shared_entry_copies_directly_and_can_be_unshared(self):
        app = ReaderApp(Entry.from_dict(_entry(1, share_code="abc")))
        async with app.run_test() as pilot:
            await pilot.press("y")
            await app.workers.wait_for_complete()
            assert isinstance(app.screen, EntryReaderScreen)
            assert app.clipboard == "http://localhost/share/abc"
            await pilot.press("U")
            await pilot.pause()
        app.client.unshare_entry.assert_awaited_once_with(1)
        assert app.entry.share_code == ""


class SettingsApp(App):
    """Hosts the feed settings screen."""

    def __init__(self) -> None:
        super().__init__()
        self.client = MagicMock(spec=MinifluxClient)
        self.client.get_categories.return_value = []
        self.feed = Feed.from_dict(
            {
                "id": 1,
                "title": "f",
                "scraper_rules": "div",
                "urlrewrite_rules": 'rewrite("a"|"b")',
                "block_filter_entry_rules": "EntryTitle=ads\nEntryTag=promo",
                "keep_filter_entry_rules": "",
                "disable_http2": True,
            }
        )
        self.client.update_feed.return_value = self.feed

    def on_mount(self) -> None:
        self.push_screen(FeedSettingsScreen(1, self.feed, self.client))


class TestFeedSettings:
    """The new fields load, count as changes and are saved."""

    async def test_loads_without_unsaved_changes(self):
        app = SettingsApp()
        async with app.run_test(size=(100, 60)) as pilot:
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, FeedSettingsScreen)
            assert screen.query_one("#disable-http2", Checkbox).value is True
            assert screen.query_one("#block-filter-entry-rules", TextArea).text == "EntryTitle=ads\nEntryTag=promo"
            assert not screen.is_dirty
            assert screen._count_changed_fields() == 0
            assert all(screen._get_widget_value_for_field(widget_id) is not None for widget_id in WIDGET_FIELD_MAPPING)

    async def test_saves_only_changed_fields(self):
        app = SettingsApp()
        async with app.run_test(size=(100, 60)) as pilot:
            await pilot.pause()
            screen = app.screen
            assert isinstance(screen, FeedSettingsScreen)
            screen.query_one("#disable-http2", Checkbox).value = False
            screen.query_one("#urlrewrite-rules", Input).value = ""
            screen.query_one("#keep-filter-entry-rules", TextArea).focus()
            await pilot.press("a", "enter", "b")
            await pilot.pause()
            assert screen._count_changed_fields() == 3
            await pilot.press("ctrl+s")
            await pilot.pause()
        app.client.update_feed.assert_awaited_once_with(1, disable_http2=False, urlrewrite_rules="", keep_filter_entry_rules="a\nb")

    @pytest.mark.parametrize(
        ("widget_id", "rule_type"), [("scraper-rules", "scraper_rules"), ("block-filter-entry-rules", "entry_blocking_rules")]
    )
    async def test_f1_opens_help_from_a_text_field(self, widget_id, rule_type):
        app = SettingsApp()
        async with app.run_test(size=(100, 60)) as pilot:
            await pilot.pause()
            app.screen.query_one(f"#{widget_id}").focus()
            with patch.object(RulesHelperScreen, "on_mount", lambda _self: None):
                await pilot.press("f1")
                await pilot.pause()
            assert isinstance(app.screen, RulesHelperScreen)
            assert app.screen.rule_type == rule_type
