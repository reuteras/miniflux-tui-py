# SPDX-License-Identifier: MIT
"""Documentation cache for Miniflux rules documentation."""

from __future__ import annotations

from miniflux_tui.docs_fetcher import DocsFetcher


class DocsCache:
    """Session-based documentation cache for Miniflux rule documentation.

    Fetches documentation snippets on-demand (via DocsFetcher) and caches
    them in memory for the duration of the session to avoid repeated
    network requests.

    Attributes:
        cache: Dictionary storing cached documentation snippets by rule type
    """

    def __init__(self) -> None:
        """Initialize the documentation cache."""
        self.cache: dict[str, str] = {}
        self._fetcher = DocsFetcher()

    async def get_documentation(self, rule_type: str) -> str:
        """Fetch documentation snippet, cache it for session duration.

        Args:
            rule_type: Type of rule (e.g., 'scraper_rules', 'rewrite_rules')

        Returns:
            Documentation snippet as a string, or empty string if fetch fails

        Raises:
            ValueError: If rule_type is not recognized
        """
        if not rule_type:
            msg = "rule_type cannot be empty"
            raise ValueError(msg)

        # Return cached version if available
        if rule_type in self.cache:
            return self.cache[rule_type]

        # Fetch from web and cache
        snippet = await self._fetch_from_web(rule_type)
        if snippet:  # An empty snippet means the fetch failed; try again next time
            self.cache[rule_type] = snippet
        return snippet

    async def _fetch_from_web(self, rule_type: str) -> str:
        """Fetch documentation snippet from miniflux.app.

        Args:
            rule_type: Type of rule documentation to fetch

        Returns:
            Documentation snippet, or empty string if fetch fails
        """
        try:
            return await self._fetcher.fetch_snippet(rule_type)
        except Exception:
            # Return empty string on any error - don't crash the app
            return ""

    def clear(self) -> None:
        """Clear all cached documentation."""
        self.cache.clear()

    def get_cached_keys(self) -> list[str]:
        """Get list of currently cached documentation keys.

        Returns:
            List of rule types that have been cached
        """
        return list(self.cache.keys())
