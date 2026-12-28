# SPDX-License-Identifier: MIT
"""Search all entries on the server: form and result list."""

from datetime import date
from typing import Any, ClassVar

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.content import Content
from textual.screen import ModalScreen
from textual.widgets import Button, Checkbox, Input, Select, Static

from miniflux_tui.api.models import Category, EntrySearch, Feed
from miniflux_tui.ui.screens.entry_history import EntryHistoryScreen
from miniflux_tui.ui.screens.entry_results import EntryResultsScreen
from miniflux_tui.utils import strip_control_chars

# Most results fetched for one search
SEARCH_LIMIT = 200

_ALL = "all"


def _parse_date(text: str) -> date | None:
    """Parse a YYYY-MM-DD date; empty text means no limit.

    Raises:
        ValueError: If the text is not a usable date
    """
    text = text.strip()
    if not text:
        return None
    try:
        parsed = date.fromisoformat(text)
    except ValueError:
        parsed = None
    # The server ignores timestamps before 1970, and the end date needs a next day
    if parsed is None or not 1970 < parsed.year < 9999:
        msg = f"Invalid date: {text}. Use YYYY-MM-DD"
        raise ValueError(msg)
    return parsed


class EntrySearchForm(ModalScreen[EntrySearch | None]):
    """Form for a server-side search. Dismisses with the search, or ``None`` on cancel."""

    BINDINGS: ClassVar = [
        Binding("escape", "cancel", "Cancel"),
    ]

    CSS = """
    EntrySearchForm {
        align: center middle;
    }

    EntrySearchForm > VerticalScroll {
        width: 76;
        max-width: 100%;
        height: auto;
        max-height: 100%;
        border: solid $accent;
        background: $panel;
        padding: 0 1;
    }

    EntrySearchForm Horizontal {
        height: auto;
    }

    EntrySearchForm Horizontal > Input, EntrySearchForm Horizontal > Select, EntrySearchForm Checkbox {
        width: 1fr;
    }

    EntrySearchForm #search-error {
        height: auto;
        min-height: 1;
        color: $error;
    }

    EntrySearchForm #search-buttons {
        align: center middle;
    }

    EntrySearchForm Button {
        margin: 0 1;
    }
    """

    def __init__(self, search: EntrySearch, categories: list[Category], feeds: list[Feed], **kwargs: Any) -> None:
        """Initialize the form.

        Args:
            search: Values to start with
            categories: Categories to choose from
            feeds: Feeds to choose from
        """
        super().__init__(**kwargs)
        self.search = search
        # Content keeps brackets in titles from being read as markup
        self.scopes: list[tuple[Content, str]] = [(Content("All feeds"), _ALL)]
        self.scopes += [
            (Content(f"Category: {strip_control_chars(category.title)}"), f"category:{category.id}")
            for category in sorted(categories, key=lambda category: category.title.lower())
        ]
        self.scopes += [
            (Content(f"Feed: {strip_control_chars(feed.title)}"), f"feed:{feed.id}")
            for feed in sorted(feeds, key=lambda feed: feed.title.lower())
        ]

    def compose(self) -> ComposeResult:
        """Create the form."""
        search = self.search
        scope = _ALL
        if search.feed_id is not None:
            scope = f"feed:{search.feed_id}"
        elif search.category_id is not None:
            scope = f"category:{search.category_id}"
        if scope not in {value for _, value in self.scopes}:
            scope = _ALL

        with VerticalScroll(can_focus=False) as form:
            form.border_title = "Search All Entries"
            yield Input(value=search.query, placeholder="Search text", id="search-query")
            yield Select(self.scopes, value=scope, allow_blank=False, id="search-scope")
            with Horizontal():
                yield Select(
                    [("Read and unread", _ALL), ("Unread only", "unread"), ("Read only", "read")],
                    value=search.status or _ALL,
                    allow_blank=False,
                    id="search-status",
                )
                yield Checkbox("Starred only", value=search.starred, id="search-starred")
            with Horizontal():
                yield Input(
                    value=search.published_from.isoformat() if search.published_from else "",
                    placeholder="From (YYYY-MM-DD)",
                    id="search-from",
                )
                yield Input(
                    value=search.published_to.isoformat() if search.published_to else "",
                    placeholder="To (YYYY-MM-DD)",
                    id="search-to",
                )
            yield Static("", id="search-error", markup=False)
            with Horizontal(id="search-buttons"):
                yield Button("Search", id="search-submit", variant="primary")
                yield Button("Cancel", id="search-cancel")

    def on_mount(self) -> None:
        """Start in the text field."""
        self.query_one("#search-query", Input).focus()

    def on_input_submitted(self, _event: Input.Submitted) -> None:
        """Enter in any text field starts the search."""
        self._submit()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle the buttons."""
        if event.button.id == "search-submit":
            self._submit()
        else:
            self.action_cancel()

    def action_cancel(self) -> None:
        """Close without searching."""
        self.dismiss(None)

    def _submit(self) -> None:
        """Validate the form and close it with the search."""
        try:
            search = self._read_form()
        except ValueError as error:
            self.query_one("#search-error", Static).update(str(error))
            return
        self.dismiss(search)

    def _read_form(self) -> EntrySearch:
        """Build the search from the widgets.

        Raises:
            ValueError: If the values do not make a valid search
        """
        kind, _, scope_id = str(self.query_one("#search-scope", Select).value).partition(":")
        status = str(self.query_one("#search-status", Select).value)
        search = EntrySearch(
            query=self.query_one("#search-query", Input).value.strip(),
            category_id=int(scope_id) if kind == "category" else None,
            feed_id=int(scope_id) if kind == "feed" else None,
            status=None if status == _ALL else status,
            starred=self.query_one("#search-starred", Checkbox).value,
            published_from=_parse_date(self.query_one("#search-from", Input).value),
            published_to=_parse_date(self.query_one("#search-to", Input).value),
        )
        if search == EntrySearch():
            msg = "Enter a search text or choose a filter"
            raise ValueError(msg)
        if search.published_from and search.published_to and search.published_from > search.published_to:
            msg = "The from date is after the to date"
            raise ValueError(msg)
        return search


class EntrySearchScreen(EntryResultsScreen):
    """Results of a server-side search."""

    def __init__(self, search: EntrySearch, **kwargs: Any) -> None:
        """Initialize with an empty list; the results are loaded on mount.

        Args:
            search: What to search for
        """
        super().__init__(entries=[], **kwargs)
        self.search = search
        self.total = 0

    def on_mount(self) -> None:
        """Start the search."""
        super().on_mount()
        self.run_worker(self._load_results(), exclusive=True)

    def _update_subtitle(self) -> None:
        """Show the search and how many of the matches are loaded."""
        scope = ""
        if self.search.feed_id is not None:
            scope = next((feed.title for feed in self.app.feeds if feed.id == self.search.feed_id), "")
        elif self.search.category_id is not None:
            scope = self._get_category_title(self.search.category_id)
        name = " in ".join(part for part in (self.search.query, scope) if part)
        name = f"Search: {name}" if name else "Search"
        count = f"{len(self.entries)} of {self.total}" if self.total > len(self.entries) else str(len(self.entries))
        self.sub_title = f"{name} | {count} found | Sort: {self.current_sort.title()}"

    async def _load_results(self) -> None:
        """Run the search and show the results."""
        client = self.app.client
        if not client:
            self.notify("API client not initialized", severity="error")
            return

        self._start_loading_animation("Searching...")
        try:
            entries, total = await client.search_entries(self.search, limit=SEARCH_LIMIT)
        except Exception as error:
            self.app.notify(f"Search failed: {error}", severity="error")
            return
        finally:
            self._stop_loading_animation()

        await self._enrich_entries_with_categories(entries)
        self.entries, self.total = entries, total
        self._populate_list()
        if not entries:
            self.notify("No entries match the search", severity="warning")
        elif total > len(entries):
            self.notify(f"Showing {len(entries)} of {total} matches. Press F to narrow the search.")

    def action_search_server(self) -> None:
        """Change the current search."""
        self._open_search_form(self.search)

    def _run_search(self, search: EntrySearch) -> None:
        """Replace the results with those of another search."""
        self.search = search
        self.entries, self.total = [], 0
        # Filters set on the old results would hide new ones
        self.filter_category_id = None
        self.filter_unread_only = False
        self.filter_starred_only = False
        self.search_active = False
        self.search_term = ""
        self._populate_list()
        self.run_worker(self._load_results(), exclusive=True)

    def action_show_history(self) -> None:
        """Open reading history in place of the search."""
        app = self.app
        app.pop_screen()
        if not isinstance(app.screen, EntryHistoryScreen):
            app.push_screen("history")
