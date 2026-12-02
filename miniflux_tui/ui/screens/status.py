# SPDX-License-Identifier: MIT
"""Status screen showing server information and problematic feeds."""

from typing import Any, ClassVar

from textual.app import App, ComposeResult
from textual.binding import Binding, BindingType
from textual.containers import VerticalScroll
from textual.content import Content
from textual.screen import Screen
from textual.widgets import Footer, Header, Static

from miniflux_tui.api.models import Feed
from miniflux_tui.utils import strip_control_chars


class StatusScreen(Screen):
    """Screen displaying server status and feed health information."""

    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("escape", "close", "Close"),
        Binding("q", "close", "Close"),
        Binding("r", "refresh", "Refresh Status"),
        Binding("R", "refresh_failed_feeds", "Refresh Failed Feeds"),
    ]

    def __init__(self, **kwargs: Any) -> None:
        """Initialize status screen."""
        super().__init__(**kwargs)
        self.server_version: str = "Loading..."
        self.server_url: str = "Loading..."
        self.username: str = "Loading..."
        self.feeds: list[Feed] = []
        self.error_feeds: list[Feed] = []
        self._header_widget: Header | None = None
        self._scroll_container: VerticalScroll | None = None
        self._footer_widget: Footer | None = None

    app: App

    def compose(self) -> ComposeResult:
        """Create child widgets."""
        header = Header()
        scroll = VerticalScroll()
        footer = Footer()

        self._header_widget = header
        self._scroll_container = scroll
        self._footer_widget = footer

        yield header

        with scroll:
            yield Static("[bold cyan]System Status[/bold cyan]\n", id="title")

            yield Static("[bold yellow]Server Information[/bold yellow]")
            yield Static(id="server-info")
            yield Static()

            yield Static("[bold yellow]Feed Health[/bold yellow]")
            yield Static(id="feed-health-summary")
            yield Static()

            yield Static("[bold yellow]Problematic Feeds[/bold yellow]")
            yield Static(id="error-feeds-list")
            yield Static()

            yield Static("[dim]Press r to refresh status, Shift+r to refresh failed feeds, Esc or q to close[/dim]")

        yield footer

    async def on_mount(self) -> None:
        """Called when screen is mounted - load status information."""
        await self._load_status()

    async def _load_status(self) -> None:
        """Load server and feed status from API."""
        client = getattr(self.app, "client", None)
        if not client:
            self._update_error_state("API client not available")
            return

        try:
            # Get server version
            version_info = await client.get_version()
            self.server_version = version_info.get("version", "unknown")

            # Get user info
            user_info = await client.get_user_info()
            self.username = user_info.get("username", "unknown")

            # Get server URL from client
            self.server_url = client.base_url

            # Get all feeds
            self.feeds = await client.get_feeds()

            # Filter feeds with errors
            self.error_feeds = [feed for feed in self.feeds if feed.has_errors or feed.disabled]

            # Keep the app-level feed cache in sync so the header's failed-feed
            # count reflects what this screen just fetched.
            if hasattr(self.app, "feeds"):
                self.app.feeds = self.feeds  # type: ignore[attr-defined]  # ty: ignore[invalid-assignment]

            # Update the display
            self._update_display()

        except Exception as e:
            self.app.log(f"Error loading status: {e}")
            self._update_error_state(f"Error: {type(e).__name__}: {e}")

    def _update_error_state(self, error_message: str) -> None:
        """Update display when an error occurs."""
        try:
            server_info = self.query_one("#server-info", Static)
            server_info.update(Content.from_markup("[red]$msg[/red]", msg=strip_control_chars(error_message)))

            feed_health = self.query_one("#feed-health-summary", Static)
            feed_health.update("[dim]Unable to load feed health information[/dim]")

            error_feeds = self.query_one("#error-feeds-list", Static)
            error_feeds.update("[dim]Unable to load feed list[/dim]")
        except Exception as e:
            self.app.log(f"Could not update error state: {e}")

    def _update_display(self) -> None:
        """Update all status displays."""
        self._update_server_info()
        self._update_feed_health()
        self._update_error_feeds()

    def _update_server_info(self) -> None:
        """Update the server information display."""
        try:
            widget = self.query_one("#server-info", Static)
            widget.update(
                Content.from_markup(
                    "  Server URL:      $url\n  Server Version:  $version\n  Username:        $user",
                    url=strip_control_chars(str(self.server_url)),
                    version=strip_control_chars(str(self.server_version)),
                    user=strip_control_chars(str(self.username)),
                )
            )

        except Exception as e:
            self.app.log(f"Could not update server info: {e}")

    def _update_feed_health(self) -> None:
        """Update the feed health summary."""
        try:
            widget = self.query_one("#feed-health-summary", Static)

            total_feeds = len(self.feeds)
            error_count = len(self.error_feeds)
            disabled_count = len([f for f in self.feeds if f.disabled])
            healthy_count = total_feeds - error_count

            if error_count == 0:
                status_text = "[green]All feeds are healthy ✓[/green]"
            else:
                status_text = f"[yellow]{error_count} feed(s) have issues[/yellow]"

            text = (
                f"  Total Feeds:     {total_feeds}\n"
                f"  Healthy:         {healthy_count}\n"
                f"  With Errors:     {error_count}\n"
                f"  Disabled:        {disabled_count}\n\n"
                f"  {status_text}"
            )
            widget.update(text)
        except Exception as e:
            self.app.log(f"Could not update feed health: {e}")

    def _update_error_feeds(self) -> None:
        """Update the list of problematic feeds."""
        try:
            widget = self.query_one("#error-feeds-list", Static)

            if not self.error_feeds:
                widget.update("  [green]No problematic feeds found ✓[/green]")
                return

            # Feed titles, URLs and error messages come from the server and the
            # feeds themselves. Pass them as Content variables so they render
            # verbatim and can never be parsed as markup.
            template_lines: list[str] = []
            variables: dict[str, str] = {}
            for index, feed in enumerate(self.error_feeds):
                status_parts = []
                if feed.disabled:
                    status_parts.append("[red]DISABLED[/red]")
                if feed.parsing_error_count > 0:
                    status_parts.append(f"[yellow]{feed.parsing_error_count} error(s)[/yellow]")
                status = " ".join(status_parts)

                variables[f"title{index}"] = strip_control_chars(feed.title)
                variables[f"url{index}"] = strip_control_chars(feed.feed_url)
                template_lines.append(f"\n  [bold]$title{index}[/bold] - {status}")
                template_lines.append(f"    URL: $url{index}")

                if feed.parsing_error_message:
                    # Truncate long error messages
                    error_msg = feed.parsing_error_message[:200]
                    if len(feed.parsing_error_message) > 200:
                        error_msg += "..."
                    variables[f"error{index}"] = strip_control_chars(error_msg)
                    template_lines.append(f"    Error: [red]$error{index}[/red]")

                if feed.checked_at:
                    variables[f"checked{index}"] = strip_control_chars(feed.checked_at)
                    template_lines.append(f"    Last checked: $checked{index}")

            widget.update(Content.from_markup("\n".join(template_lines), **variables))

        except Exception as e:
            self.app.log(f"Could not update error feeds list: {e}")

    def action_close(self) -> None:
        """Close the status screen."""
        self.app.pop_screen()

    async def action_refresh(self) -> None:
        """Refresh the status information."""
        # Show loading message
        try:
            server_info = self.query_one("#server-info", Static)
            server_info.update("[dim]Refreshing...[/dim]")
        except Exception as e:
            # Widget might not be mounted yet, silently continue
            self.app.log(f"Could not update refresh message: {e}")

        # Reload status
        await self._load_status()

        # Notify user
        self.app.notify("Status refreshed")

    async def action_refresh_failed_feeds(self) -> None:
        """Refresh all failed feeds shown on the status screen.

        Iterates through all feeds with errors and triggers a refresh for each.
        The Miniflux server's refresh endpoint is synchronous: even when the
        feed fails again (HTTP 500), the server updates checked_at and error
        info in the database before returning. After triggering all refreshes,
        reloads the status display to show updated information.
        """
        client = getattr(self.app, "client", None)
        if not client:
            self.app.notify("API client not available", severity="error")
            return

        if not self.error_feeds:
            self.app.notify("No failed feeds to refresh", severity="warning")
            return

        feed_count = len(self.error_feeds)

        # Show progress message
        try:
            error_feeds_widget = self.query_one("#error-feeds-list", Static)
            error_feeds_widget.update(f"[dim]Refreshing {feed_count} failed feed(s)...[/dim]")
        except Exception as e:
            self.app.log(f"Could not update refresh message: {e}")

        # Refresh each failed feed.
        # The server may return 500 if the feed still fails, but it updates
        # checked_at in the database before returning the error, so the
        # subsequent _load_status() will pick up the new timestamp.
        success_count = 0
        failed_count = 0

        for feed in self.error_feeds:
            try:
                await client.refresh_feed(feed.id)
                success_count += 1
                self.app.log(f"Successfully refreshed feed: {feed.title}")
            except Exception as e:
                failed_count += 1
                self.app.log(f"Refresh failed for feed {feed.title}: {type(e).__name__}: {e}")

        # Reload status to show updated information
        await self._load_status()

        # Notify user of results
        if failed_count == 0:
            self.app.notify(f"Successfully refreshed {success_count} feed(s)", severity="information")
        else:
            self.app.notify(
                f"Refreshed {success_count} feed(s), {failed_count} still failing",
                severity="warning",
            )
