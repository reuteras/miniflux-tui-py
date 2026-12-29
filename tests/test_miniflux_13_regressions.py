# SPDX-License-Identifier: MIT
"""Regression tests that run the real client and error handling against fake HTTP responses."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import requests
from miniflux import AccessUnauthorized  # type: ignore[import-untyped]
from textual.app import App

from miniflux_tui.api.client import MinifluxClient, ServerRedirectError
from miniflux_tui.api.models import Category, Entry, Feed
from miniflux_tui.ui.screens.category_management import CategoryManagementScreen
from miniflux_tui.ui.screens.confirm_dialog import ConfirmDialog
from miniflux_tui.ui.screens.entry_list import EntryListScreen
from miniflux_tui.ui.screens.rules_helper import RulesHelperScreen
from miniflux_tui.utils import api_call


def _response(status: int, body: object = None, **headers: str) -> requests.Response:
    response = requests.Response()
    response.status_code = status
    response.headers.update({"Content-Type": "application/json", **headers})
    response._content = b"" if body is None else json.dumps(body).encode()
    return response


@pytest.fixture
def http():
    """Replace the HTTP layer below the official client."""
    with patch("requests.Session.request") as request:
        yield request


@pytest.fixture
def client(http) -> MinifluxClient:
    return MinifluxClient("http://localhost:8080", "test-key")


class TestSetStarred:
    """Starring must never be undone by a retry."""

    async def test_retry_sends_same_state(self, client, http):
        http.side_effect = [requests.exceptions.ReadTimeout("lost"), _response(204)]
        with patch("asyncio.sleep", AsyncMock()):
            await client.set_starred(7, True)
        bodies = [call.kwargs["json"] for call in http.call_args_list]
        assert bodies == [{"entry_ids": [7], "starred": True}] * 2

    async def test_old_server_falls_back_to_toggle(self, client, http):
        http.side_effect = [_response(400, {"error_message": "invalid entry status"}), _response(204)]
        await client.set_starred(7, True)
        assert http.call_args.args[1].endswith("/entries/7/bookmark")

    async def test_toggle_fallback_is_not_retried(self, client, http):
        http.side_effect = [_response(400, {}), requests.exceptions.ReadTimeout("lost"), _response(204)]
        with pytest.raises(requests.exceptions.ReadTimeout):
            await client.set_starred(7, True)
        assert http.call_count == 2


async def test_redirect_points_at_config(client, http):
    """A redirect is refused, not retried, and names the setting to change."""
    http.return_value = _response(301, Location="https://localhost/v1/version")
    with pytest.raises(ServerRedirectError, match="server_url") as error:
        await client.get_version()
    assert "https://localhost" in str(error.value)
    assert http.call_count == 1


def _raise(error: Exception) -> None:
    raise error


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (requests.exceptions.ConnectionError("refused"), "Connection failed"),
        (requests.exceptions.ReadTimeout("slow"), "timeout"),
        (requests.exceptions.SSLError("bad cert"), "TLS certificate"),
        (AccessUnauthorized(_response(401, {"error_message": "Access [/x] Unauthorized"})), "Access [/x] Unauthorized"),
    ],
)
def test_api_call_shows_library_errors(error, expected):
    """Errors raised by requests and miniflux must reach the user."""
    screen = MagicMock()
    with api_call(screen, "test operation"):
        _raise(error)
    screen.notify.assert_called_once()
    assert expected in screen.notify.call_args.args[0]
    if isinstance(error, AccessUnauthorized):
        assert screen.notify.call_args.kwargs["markup"] is False


async def test_mark_all_as_read_only_sends_listed_unread_entries():
    """The A key marks exactly the unread entries that pass the active filters."""
    rows = [(1, "Python news", "unread"), (2, "Python archive", "read"), (3, "Gardening", "unread")]
    entries = [Entry.from_dict({"id": i, "feed_id": 1, "title": title, "status": status}) for i, title, status in rows]
    screen = EntryListScreen(entries=entries)
    screen.search_active = True
    screen.search_term = "python"
    screen.sorted_entries = screen._get_sorted_entries()

    screen.notify = MagicMock()  # type: ignore[method-assign]
    screen._populate_list = MagicMock()  # type: ignore[method-assign]
    app = SimpleNamespace(client=MagicMock(spec=MinifluxClient))
    with patch.object(EntryListScreen, "app", app):
        await screen._do_mark_all_as_read()

    app.client.mark_all_as_read.assert_awaited_once_with([1])
    assert [entry.status for entry in entries] == ["read", "read", "unread"]


async def test_delete_category_warns_about_feeds():
    """The server deletes the feeds too, so the dialog must say so."""
    category = Category(id=3, title="News")
    screen = CategoryManagementScreen(categories=[category])
    feeds = [Feed(id=i, title="f", site_url="", feed_url="", category_id=c) for i, c in ((1, 3), (2, 3), (3, 4))]
    app = SimpleNamespace(feeds=feeds, push_screen=MagicMock())
    with patch.object(CategoryManagementScreen, "app", app), patch.object(screen, "_get_selected_category", return_value=category):
        await screen.action_delete_category()
    message = app.push_screen.call_args.args[0].dialog_message
    assert "permanently deletes its 2 feed(s)" in message


def test_self_signed_flag_uses_api_name():
    """Miniflux calls the field allow_self_signed_certificates."""
    assert Feed.from_dict({"id": 1, "allow_self_signed_certificates": True}).allow_self_signed_certificates is True


class FeedbackApp(App):
    """Minimal app that hosts the category screen with a real client wrapper."""

    def __init__(self, client: MagicMock) -> None:
        super().__init__()
        self.client = client
        self.feeds = [Feed(id=1, title="f", site_url="", feed_url="", category_id=3)]

    def on_mount(self) -> None:
        self.push_screen(CategoryManagementScreen(categories=[Category(id=3, title="News [/x]"), Category(id=4, title="Other")]))


async def test_delete_category_with_real_key_presses():
    """The dialog opens, shows the whole warning, and confirming deletes."""
    client = MagicMock(spec=MinifluxClient)
    app = FeedbackApp(client)
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("d")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmDialog)
        shown = "\n".join(strip.text for strip in app.screen._compositor.render_strips())
        assert "News [/x]" in shown
        assert "cannot be undone" in shown
        await pilot.press("y")
        await app.workers.wait_for_complete()
        await pilot.pause()
        client.delete_category.assert_awaited_once_with(3)
        assert isinstance(app.screen, CategoryManagementScreen)
        assert [category.id for category in app.screen.categories] == [4]


class EntryApp(App):
    """Minimal app that hosts the entry list."""

    def __init__(self, client: MagicMock, entries: list[Entry]) -> None:
        super().__init__()
        self.client = client
        self.entries = entries

    def on_mount(self) -> None:
        self.push_screen(EntryListScreen(entries=self.entries))


async def test_mark_all_as_read_with_real_key_presses():
    """Pressing A and confirming reaches the API with the unread IDs."""
    client = MagicMock(spec=MinifluxClient)
    entries = [Entry.from_dict({"id": i, "feed_id": 1, "title": f"t{i}", "status": "unread"}) for i in (1, 2)]
    app = EntryApp(client, entries)
    async with app.run_test() as pilot:
        await pilot.pause()
        await pilot.press("A")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmDialog)
        await pilot.press("y")
        await app.workers.wait_for_complete()
        await pilot.pause()
    client.mark_all_as_read.assert_awaited_once()
    assert sorted(client.mark_all_as_read.await_args.args[0]) == [1, 2]
    assert all(entry.is_read for entry in entries)


async def test_rules_helper_opens():
    """Invalid CSS used to crash the app when this screen was pushed."""
    app: App[None] = App()
    async with app.run_test() as pilot:
        with patch.object(RulesHelperScreen, "on_mount", lambda _self: None):
            await app.push_screen(RulesHelperScreen("scraper_rules"))
            await pilot.pause()
        assert isinstance(app.screen, RulesHelperScreen)
