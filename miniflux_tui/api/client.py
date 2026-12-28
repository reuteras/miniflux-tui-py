# SPDX-License-Identifier: MIT
"""Miniflux API client wrapper using official miniflux package."""

import asyncio
import logging
import re
import warnings
from collections.abc import Callable
from datetime import date, datetime, timedelta
from functools import partial
from types import TracebackType
from typing import Any, Self, TypeVar
from urllib.parse import quote

import requests
from miniflux import BadRequest, ResourceNotFound, UnexpectedRedirect  # type: ignore[import-untyped]
from miniflux import Client as MinifluxClientBase

from miniflux_tui.constants import BACKOFF_FACTOR, MAX_RETRIES

from .models import Category, Entry, EntrySearch, Feed

T = TypeVar("T")

logger = logging.getLogger(__name__)

# requests exceptions inherit from OSError, so without this list a TLS
# verification failure or malformed URL would be retried like a flaky socket.
_NON_RETRYABLE_ERRORS: tuple[type[Exception], ...] = (
    requests.exceptions.SSLError,
    requests.exceptions.HTTPError,
    requests.exceptions.InvalidURL,
    requests.exceptions.MissingSchema,
    requests.exceptions.InvalidSchema,
    requests.exceptions.TooManyRedirects,
)

_PAGE_SIZE = 100

# The unread list, without hidden categories and feeds like in the web interface.
# Servers older than Miniflux 2.2.0 ignore the second filter.
_UNREAD_FILTERS: dict[str, Any] = {"status": ["unread"], "globally_visible": True}

# Largest page the server allows for the entry ID endpoint
_ID_PAGE_SIZE = 10_000

# Entries older than the newest known one are fetched one by one up to this many
_MAX_SINGLE_FETCHES = 10


class ServerRedirectError(Exception):
    """The server answered with a redirect, which the client refuses to follow.

    Following it could send the API key to another host.
    """

    def __init__(self, reason: object) -> None:
        super().__init__(f"Server redirected the request. Set server_url in your config to the final address (often https://): {reason}")


class SharingUnavailableError(Exception):
    """The server does not know the entry, or is too old to share entries through the API."""

    def __init__(self) -> None:
        super().__init__("Entry not found, or the server is older than Miniflux 2.3.6")


class HidingUnavailableError(Exception):
    """The server is too old to hide categories through the API."""

    def __init__(self) -> None:
        super().__init__("Hiding categories needs Miniflux 2.2.8 or newer")


class SavingUnavailableError(Exception):
    """The server is too old to store downloaded content."""

    def __init__(self) -> None:
        super().__init__("Saving articles needs Miniflux 2.2.8 or newer")


def _local_midnight(day: date) -> int:
    """Return the Unix timestamp at which a day starts in local time."""
    return int(datetime(day.year, day.month, day.day).astimezone().timestamp())


def _parse_entries(raw_entries: object) -> list[Entry]:
    """Convert raw API entry records to models, skipping malformed ones.

    One broken record from a misbehaving feed must not abort the whole list.
    """
    if not isinstance(raw_entries, list):
        return []
    entries: list[Entry] = []
    for raw in raw_entries:
        try:
            entries.append(Entry.from_dict(raw))
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            logger.warning("Skipping malformed entry from server: %s: %s", type(exc).__name__, exc)
    return entries


class MinifluxClient:
    """Wrapper around official Miniflux client for our app."""

    def __init__(
        self,
        base_url: str,
        api_key: str,
        allow_invalid_certs: bool = False,
        timeout: float = 30.0,
    ):
        """
        Initialize the Miniflux API client.

        Args:
            base_url: Base URL of the Miniflux server
            api_key: API key for authentication
            allow_invalid_certs: Whether to allow invalid SSL certificates (e.g. self-signed certs).
                When True a custom requests.Session with verify=False is passed to the client.
            timeout: Request timeout in seconds, passed to the official client
        """

        self.base_url = base_url.rstrip("/")

        # Create official Miniflux client (synchronous).
        # When the user opts in to allow_invalid_certs (e.g. self-signed cert
        # behind Tailscale), pass a custom Session with verify=False.
        # We suppress urllib3's InsecureRequestWarning because the user made
        # an explicit, informed configuration choice.
        if allow_invalid_certs:
            session = requests.Session()
            session.verify = False
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                import urllib3  # noqa: PLC0415

                urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
            self.client = MinifluxClientBase(base_url, api_key=api_key, timeout=timeout, session=session)
        else:
            self.client = MinifluxClientBase(base_url, api_key=api_key, timeout=timeout)

        self.allow_invalid_certs: bool = allow_invalid_certs

        # Timeout for network calls
        self.timeout: float = timeout

    async def close(self) -> None:
        """Close the HTTP client (no-op for official client)."""

    async def __aenter__(self) -> Self:
        """Async context manager entry."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Async context manager exit."""
        await self.close()

    @staticmethod
    async def _run_sync(func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
        """Run a synchronous function in an executor."""
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, partial(func, *args, **kwargs))

    async def _call_with_retry(
        self,
        func: Callable[..., T],
        *args: Any,
        max_retries: int = MAX_RETRIES,
        backoff_factor: float = BACKOFF_FACTOR,
        **kwargs: Any,
    ) -> T:
        """Call function with exponential backoff retry logic.

        Automatically retries on network errors (ConnectionError, TimeoutError, OSError)
        with exponential backoff. Other exceptions are raised immediately.

        Backoff calculation:
        - Attempt 0: Immediate retry
        - Attempt 1: Wait backoff_factor^1 = 1 second
        - Attempt 2: Wait backoff_factor^2 = 1 second (with factor=1.0)

        Example with backoff_factor=2.0:
        - Attempt 1: Wait 2 seconds
        - Attempt 2: Wait 4 seconds
        - Attempt 3: Wait 8 seconds

        Args:
            func: Synchronous function to call
            *args: Positional arguments for func
            max_retries: Maximum number of retry attempts (default 3)
            backoff_factor: Multiplier for exponential backoff (default 1.0)
            **kwargs: Keyword arguments for func

        Returns:
            Result from func call

        Raises:
            ConnectionError/TimeoutError/OSError: Last network error if all retries fail
            Exception: Other exceptions are raised immediately without retry
        """
        last_exception = None

        for attempt in range(max_retries):
            try:
                # Try the function call
                return await self._run_sync(func, *args, **kwargs)
            except _NON_RETRYABLE_ERRORS:
                # Certificate failures, bad URLs and HTTP errors will not fix themselves
                raise
            except UnexpectedRedirect as e:
                raise ServerRedirectError(e) from e
            except (ConnectionError, TimeoutError, OSError, BrokenPipeError) as e:
                # Transient network errors - retry with backoff
                # OSError covers socket-level errors including stale connections
                # BrokenPipeError occurs when connection is closed unexpectedly
                last_exception = e

                if attempt < max_retries - 1:
                    # Calculate exponential backoff delay
                    wait_time = backoff_factor**attempt
                    await asyncio.sleep(wait_time)
            except Exception:
                # Non-network errors - don't retry, raise immediately
                raise

        # All retries exhausted - raise last exception
        raise last_exception or Exception("Unknown error in retry logic")

    async def _get_entries_paged(self, limit: int | None, offset: int, **filters: Any) -> list[Entry]:
        """Fetch entries, paging through everything when ``limit`` is ``None``."""
        if limit is not None:
            response = await self._call_with_retry(
                self.client.get_entries, limit=limit, offset=offset, order="published_at", direction="desc", **filters
            )
            return _parse_entries(response.get("entries", []))

        all_entries: list[Entry] = []
        current_offset = offset
        while True:
            response = await self._call_with_retry(
                self.client.get_entries, limit=_PAGE_SIZE, offset=current_offset, order="published_at", direction="desc", **filters
            )
            raw_entries = response.get("entries", [])
            if not raw_entries:
                break
            all_entries.extend(_parse_entries(raw_entries))
            # Fewer records than a full page means we have reached the end
            if len(raw_entries) < _PAGE_SIZE:
                break
            current_offset += _PAGE_SIZE
        return all_entries

    async def get_unread_entries(self, limit: int | None = None, offset: int = 0) -> list[Entry]:
        """
        Get unread feed entries with retry logic and automatic pagination.

        Entries in hidden categories and feeds are left out.

        Args:
            limit: Maximum number of entries to retrieve in a single request,
                or ``None`` (default) to page through all unread entries
            offset: Offset for pagination

        Returns:
            List of unread Entry objects
        """
        return await self._get_entries_paged(limit, offset, **_UNREAD_FILTERS)

    async def get_starred_entries(self, limit: int | None = None, offset: int = 0) -> list[Entry]:
        """
        Get starred feed entries with retry logic and automatic pagination.

        Args:
            limit: Maximum number of entries to retrieve in a single request,
                or ``None`` (default) to page through all starred entries
            offset: Offset for pagination

        Returns:
            List of starred Entry objects
        """
        return await self._get_entries_paged(limit, offset, starred=True)

    async def _get_entry_ids(self, **filters: Any) -> set[int] | None:
        """Fetch only the IDs of matching entries.

        Returns:
            The IDs, or ``None`` if the server is older than Miniflux 2.3.2
        """
        entry_ids: set[int] = set()
        offset = 0
        while True:
            try:
                response = await self._call_with_retry(self.client.get_entry_ids, limit=_ID_PAGE_SIZE, offset=offset, **filters)
            except (BadRequest, ResourceNotFound):
                # Older servers read "ids" as an (invalid) entry ID
                return None
            page = response.get("entry_ids") or []
            entry_ids.update(page)
            if len(page) < _ID_PAGE_SIZE:
                return entry_ids
            offset += _ID_PAGE_SIZE

    async def _get_missing_entries(self, missing_ids: set[int], known_ids: set[int], **filters: Any) -> list[Entry]:
        """Fetch the entries in ``missing_ids`` with as little extra data as possible."""
        after_id = max(known_ids, default=0)
        older_ids = {entry_id for entry_id in missing_ids if entry_id < after_id}
        if len(older_ids) > _MAX_SINGLE_FETCHES:
            after_id = min(older_ids) - 1
            older_ids = set()

        entries: list[Entry] = []
        if missing_ids - older_ids:
            entries = await self._get_entries_paged(None, 0, after_entry_id=after_id, **filters)
        for entry_id in sorted(older_ids):
            try:
                raw_entry = await self._call_with_retry(self.client.get_entry, entry_id)
            except ResourceNotFound:
                continue  # Removed since the IDs were listed
            entries.extend(_parse_entries([raw_entry]))
        return [entry for entry in entries if entry.id in missing_ids]

    async def sync_entries(self, known_ids: set[int], starred: bool = False) -> tuple[list[Entry], set[int]]:
        """Compare known entries with the server and fetch only the new ones.

        All entries are fetched if the server cannot list their IDs (before
        Miniflux 2.3.2) or lists hidden ones too (before 2.3.6).

        Args:
            known_ids: IDs of the entries already loaded
            starred: Sync starred entries instead of unread ones

        Returns:
            Tuple of (entries to add, IDs to remove)
        """
        filters: dict[str, Any] = {"starred": True} if starred else _UNREAD_FILTERS
        server_ids = await self._get_entry_ids(**filters)
        # Before Miniflux 2.3.6 the ID list includes hidden entries. They look
        # like new ones, so this only needs checking when something is new.
        if server_ids is not None and not starred and server_ids - known_ids:
            response = await self._call_with_retry(self.client.get_entries, limit=1, **filters)
            if response.get("total") != len(server_ids):
                server_ids = None
        if server_ids is None:
            entries = await self._get_entries_paged(None, 0, **filters)
            server_ids = {entry.id for entry in entries}
            return [entry for entry in entries if entry.id not in known_ids], known_ids - server_ids

        missing_ids = server_ids - known_ids
        added = await self._get_missing_entries(missing_ids, known_ids, **filters) if missing_ids else []
        return added, known_ids - server_ids

    async def get_read_entries(self, limit: int = 100, offset: int = 0) -> list[Entry]:
        """
        Get read feed entries (history) with retry logic.

        Args:
            limit: Maximum number of entries to retrieve
            offset: Offset for pagination

        Returns:
            List of read Entry objects ordered by most recently read first (changed_at)
        """
        response = await self._call_with_retry(
            self.client.get_entries, status=["read"], limit=limit, offset=offset, order="changed_at", direction="desc"
        )

        return _parse_entries(response.get("entries", []))

    async def search_entries(self, search: EntrySearch, limit: int) -> tuple[list[Entry], int]:
        """Search all entries on the server, newest first.

        Args:
            search: What to search for
            limit: Maximum number of entries to return

        Returns:
            Tuple of (entries, total number of matches)
        """
        filters: dict[str, Any] = {"status": [search.status] if search.status else ["read", "unread"]}
        if search.query:
            filters["search"] = search.query
        if search.category_id is not None:
            filters["category_id"] = search.category_id
        if search.feed_id is not None:
            filters["feed_id"] = search.feed_id
        if search.starred:
            filters["starred"] = True
        # Both limits are exclusive on the server
        if search.published_from:
            filters["published_after"] = _local_midnight(search.published_from) - 1
        if search.published_to:
            filters["published_before"] = _local_midnight(search.published_to + timedelta(days=1))

        response = await self._call_with_retry(
            self.client.get_entries, limit=limit, offset=0, order="published_at", direction="desc", **filters
        )
        entries = _parse_entries(response.get("entries") or [])
        return entries, response.get("total", len(entries))

    async def change_entry_status(self, entry_id: int, status: str) -> None:
        """
        Change the read status of an entry with retry logic.

        Args:
            entry_id: ID of the entry
            status: New status ("read" or "unread")
        """
        await self._call_with_retry(self.client.update_entries, entry_ids=[entry_id], status=status)

    async def mark_as_read(self, entry_id: int) -> None:
        """Mark an entry as read with retry logic."""
        await self.change_entry_status(entry_id, "read")

    async def mark_as_unread(self, entry_id: int) -> None:
        """Mark an entry as unread with retry logic."""
        await self.change_entry_status(entry_id, "unread")

    async def set_starred(self, entry_id: int, starred: bool) -> None:
        """
        Set the starred status of an entry.

        Setting an explicit state is safe to retry. Miniflux servers older than
        2.3.2 only offer a toggle and reject the request with HTTP 400; for those
        the toggle is sent once, since retrying it could undo the change.

        Args:
            entry_id: ID of the entry
            starred: Whether the entry should be starred
        """
        try:
            await self._call_with_retry(self.client.update_entries, entry_ids=[entry_id], starred=starred)
        except BadRequest:
            await self._call_with_retry(self.client.toggle_bookmark, entry_id, max_retries=1)

    async def save_entry(self, entry_id: int) -> None:
        """
        Save an entry to third-party service (e.g., Wallabag, Shiori, Shaarli) with retry logic.

        Args:
            entry_id: ID of the entry
        """
        await self._call_with_retry(self.client.save_entry, entry_id)

    async def share_entry(self, entry_id: int) -> tuple[str, str]:
        """Create a public link to an entry, or return the existing one.

        Args:
            entry_id: ID of the entry

        Returns:
            Tuple of (share code, public URL)

        Raises:
            SharingUnavailableError: If the entry or the endpoint does not exist
        """
        try:
            share_code = await self._call_with_retry(self.client.share_entry, entry_id)
        except ResourceNotFound as e:
            raise SharingUnavailableError from e
        return share_code, self.get_share_url(share_code)

    def get_share_url(self, share_code: str) -> str:
        """Return the public URL for a share code."""
        return f"{self.base_url}/share/{quote(share_code, safe='')}"

    async def unshare_entry(self, entry_id: int) -> None:
        """Remove the public link to an entry.

        Args:
            entry_id: ID of the entry

        Raises:
            SharingUnavailableError: If the entry or the endpoint does not exist
        """
        try:
            await self._call_with_retry(self.client.unshare_entry, entry_id)
        except ResourceNotFound as e:
            raise SharingUnavailableError from e

    async def mark_all_as_read(self, entry_ids: list[int]) -> None:
        """
        Mark multiple entries as read with retry logic.

        Args:
            entry_ids: List of entry IDs to mark as read
        """
        await self._call_with_retry(self.client.update_entries, entry_ids=entry_ids, status="read")

    async def refresh_all_feeds(self) -> None:
        """Trigger a refresh of all feeds with retry logic."""
        await self._call_with_retry(self.client.refresh_all_feeds)

    async def refresh_feed(self, feed_id: int) -> None:
        """Refresh a specific feed with retry logic.

        Args:
            feed_id: ID of the feed to refresh
        """
        await self._call_with_retry(self.client.refresh_feed, feed_id)

    async def get_categories(self, counts: bool = False) -> list[Category]:
        """Get all categories with retry logic.

        Args:
            counts: Include the number of feeds and unread entries

        Returns:
            List of Category objects
        """
        response = await self._call_with_retry(self.client.get_categories, counts=counts)
        # The official client returns a list directly, not wrapped in a dict
        if isinstance(response, list):
            return [Category.from_dict(cat) for cat in response]
        # Fallback for dict response with 'categories' key
        categories_data = response.get("categories", []) if isinstance(response, dict) else []
        return [Category.from_dict(cat) for cat in categories_data]

    async def create_category(self, title: str) -> Category:
        """Create a new category with retry logic.

        Args:
            title: Title of the new category

        Returns:
            The created Category object
        """
        response = await self._call_with_retry(self.client.create_category, title)
        return Category.from_dict(response)

    async def update_category(self, category_id: int, title: str) -> Category:
        """Update a category with retry logic.

        Args:
            category_id: ID of the category to update
            title: New title for the category

        Returns:
            The updated Category object
        """
        response = await self._call_with_retry(self.client.update_category, category_id, title)
        return Category.from_dict(response)

    async def set_category_hidden(self, category_id: int, hidden: bool) -> None:
        """Hide a category from the unread list, or show it again.

        Args:
            category_id: ID of the category
            hidden: Whether to hide it

        Raises:
            HidingUnavailableError: If the server is older than Miniflux 2.2.8
        """
        try:
            await self._call_with_retry(self.client.update_category, category_id, hide_globally=hidden)
        except BadRequest as e:
            # Older servers refuse an update without a title
            raise HidingUnavailableError from e

    async def delete_category(self, category_id: int) -> None:
        """Delete a category with retry logic.

        Args:
            category_id: ID of the category to delete
        """
        await self._call_with_retry(self.client.delete_category, category_id)

    async def create_feed(
        self,
        feed_url: str,
        category_id: int | None = None,
    ) -> Feed:
        """Create a new feed with retry logic (Issue #58 - Feed Management).

        Args:
            feed_url: URL of the feed to add
            category_id: Optional category ID to assign feed to

        Returns:
            The created Feed object
        """
        # Build kwargs for create_feed
        kwargs: dict = {}
        if category_id is not None:
            kwargs["category_id"] = category_id

        # The API returns only the new feed's ID, so fetch the full feed
        feed_id = await self._call_with_retry(
            self.client.create_feed,
            feed_url,
            **kwargs,
        )
        return await self.get_feed(feed_id)

    async def update_feed(
        self,
        feed_id: int,
        **kwargs: Any,
    ) -> Feed:
        """Update feed settings with retry logic (Issue #58 - Feed Management).

        Args:
            feed_id: ID of the feed to update
            **kwargs: Feed attributes to update (title, category_id, etc.)

        Returns:
            The updated Feed object
        """
        response = await self._call_with_retry(
            self.client.update_feed,
            feed_id,
            **kwargs,
        )
        return Feed.from_dict(response)  # type: ignore[arg-type]

    async def get_feed(self, feed_id: int) -> Feed:
        """Get feed details with retry logic (Issue #58 - Feed Management).

        Args:
            feed_id: ID of the feed to retrieve

        Returns:
            The Feed object
        """
        response = await self._call_with_retry(
            self.client.get_feed,
            feed_id,
        )
        return Feed.from_dict(response)  # type: ignore[arg-type]

    async def delete_feed(self, feed_id: int) -> None:
        """Delete a feed with retry logic (Issue #58 - Feed Management).

        Args:
            feed_id: ID of the feed to delete
        """
        await self._call_with_retry(self.client.delete_feed, feed_id)

    async def fetch_original_content(self, entry_id: int) -> str:
        """
        Fetch the original content of an entry with retry logic.

        Args:
            entry_id: ID of the entry

        Returns:
            Original content HTML
        """
        response = await self._call_with_retry(self.client.fetch_entry_content, entry_id)
        return response.get("content", "")

    async def save_original_content(self, entry_id: int) -> str:
        """Download the original content and store it in the entry on the server.

        Args:
            entry_id: ID of the entry

        Returns:
            Original content HTML

        Raises:
            SavingUnavailableError: If the server is older than Miniflux 2.2.8
        """
        # Older servers answer normally without storing anything.
        # Development versions such as "2.3.x-dev" do not match and are accepted.
        version = re.match(r"(\d+)\.(\d+)\.(\d+)", str((await self.get_version()).get("version", "")))
        if version and tuple(map(int, version.groups())) < (2, 2, 8):
            raise SavingUnavailableError
        response = await self._call_with_retry(self.client.fetch_entry_content, entry_id, update_content=True)
        return response.get("content", "")

    async def get_version(self) -> dict:
        """Get Miniflux server version information.

        Returns:
            Dictionary with version information from the server
        """
        return await self._call_with_retry(self.client.get_version)

    async def get_user_info(self) -> dict:
        """Get current user information.

        Returns:
            Dictionary with current user details (username, timezone, language, etc.)
        """
        return await self._call_with_retry(self.client.me)

    async def get_integrations_status(self) -> bool:
        """Get integrations status from the server.

        Returns:
            bool: True if at least one third-party integration is enabled
        """
        return await self._call_with_retry(self.client.get_integrations_status)

    async def update_user_settings(self, user_id: int, **settings: Any) -> dict:
        """Update user settings.

        Args:
            user_id: User ID to update
            **settings: Settings to update (language, timezone, theme, entries_per_page, etc.)

        Returns:
            Dictionary with updated user information
        """
        return await self._call_with_retry(self.client.update_user, user_id, **settings)

    async def get_feeds(self) -> list[Feed]:
        """Get all feeds with retry logic.

        Returns:
            List of Feed objects with error/status information
        """
        response = await self._call_with_retry(self.client.get_feeds)
        # The official client returns a list directly
        if isinstance(response, list):
            return [Feed.from_dict(feed) for feed in response]
        # Fallback for dict response with 'feeds' key
        feeds_data = response.get("feeds", []) if isinstance(response, dict) else []
        return [Feed.from_dict(feed) for feed in feeds_data]

    async def get_category_entries(self, category_id: int, **kwargs: Any) -> list[Entry]:
        """Get all entries for a specific category with retry logic.

        This is useful for building a category_id → entry mapping when the
        feeds endpoint doesn't include category_id information.

        Args:
            category_id: ID of the category to fetch entries for
            **kwargs: Additional parameters (limit, offset, status, etc.)

        Returns:
            List of Entry objects in the category
        """
        response = await self._call_with_retry(self.client.get_category_entries, category_id, **kwargs)
        # Handle both dict and list responses
        if isinstance(response, list):
            return _parse_entries(response)
        entries_data = response.get("entries", []) if isinstance(response, dict) else []
        return _parse_entries(entries_data)
