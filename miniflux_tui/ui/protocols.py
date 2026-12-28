# SPDX-License-Identifier: MIT
"""Type protocols shared across UI components."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Protocol, runtime_checkable

if TYPE_CHECKING:
    from textual.geometry import Size
    from textual.screen import Screen

    from miniflux_tui.api.models import Feed


class EntryApiClientProtocol(Protocol):
    """Subset of Miniflux API client operations used by UI screens."""

    async def mark_as_read(self, entry_id: int) -> None:
        """Mark the entry as read in Miniflux."""
        raise NotImplementedError

    async def mark_as_unread(self, entry_id: int) -> None:
        """Re-open the entry in Miniflux."""
        raise NotImplementedError

    async def set_starred(self, entry_id: int, starred: bool) -> None:
        """Set the starred state of the entry."""
        raise NotImplementedError

    async def save_entry(self, entry_id: int) -> None:
        """Save the entry as a bookmark."""
        raise NotImplementedError

    async def share_entry(self, entry_id: int) -> tuple[str, str]:
        """Create a public link; returns the share code and URL."""
        raise NotImplementedError

    async def unshare_entry(self, entry_id: int) -> None:
        """Remove the public link to the entry."""
        raise NotImplementedError

    async def fetch_original_content(self, entry_id: int) -> str:
        """Fetch the original HTML content for the entry."""
        raise NotImplementedError

    async def save_original_content(self, entry_id: int) -> str:
        """Fetch the original HTML content and store it on the server."""
        raise NotImplementedError

    async def get_feed(self, feed_id: int) -> Feed:
        """Fetch a feed with its current settings."""
        raise NotImplementedError

    async def update_feed(self, feed_id: int, **kwargs: Any) -> Feed:
        """Update the feed's settings."""
        raise NotImplementedError


@runtime_checkable
class EntryReaderAppProtocol(Protocol):
    """Capabilities required from the TUI application by entry reader screens."""

    client: EntryApiClientProtocol | None
    size: Size

    def pop_screen(self) -> None:
        """Close the active screen."""
        raise NotImplementedError

    def push_screen(self, screen: Screen[Any] | str) -> None:
        """Open a new screen, or a registered one by name."""
        raise NotImplementedError

    def exit(self) -> None:
        """Exit the application."""
        raise NotImplementedError
