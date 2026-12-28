# SPDX-License-Identifier: MIT
"""Documentation fetcher for Miniflux rule documentation."""

from __future__ import annotations

import asyncio
import re

import requests

from miniflux_tui.utils import strip_control_chars

# Mapping of rule types to the heading that documents them
RULE_TYPES = {
    "scraper_rules": "Scraper Rules",
    "rewrite_rules": "Content Rewrite Rules",
    "url_rewrite_rules": "URL Rewrite Rules",
    "blocklist_rules": "Feed Filtering Rules",
    "keeplist_rules": "Feed Filtering Rules",
    "entry_blocking_rules": "Entry Filtering Rules",
    "entry_allow_rules": "Entry Filtering Rules",
}

# miniflux.app/docs/rules.html only redirects to this file on GitHub
DOCS_URL = "https://raw.githubusercontent.com/miniflux/v2/main/docs/rules.md"
MAX_DOCS_SIZE = 2 * 1024 * 1024  # 2MB is far more than the rules page needs


class DocsFetcher:
    """Fetch Miniflux's rule documentation and extract the section for a rule type."""

    def __init__(self, timeout: float = 10.0) -> None:
        """Initialize the documentation fetcher.

        Args:
            timeout: HTTP request timeout in seconds
        """
        self.timeout = timeout

    async def fetch_snippet(self, rule_type: str) -> str:
        """Fetch documentation snippet for a rule type.

        Args:
            rule_type: Type of rule (must be a key in RULE_TYPES)

        Returns:
            Markdown section, to be displayed as plain text

        Raises:
            ValueError: If rule_type is not recognized or its section is missing
            Exception: Any network errors
        """
        if rule_type not in RULE_TYPES:
            valid_types = ", ".join(RULE_TYPES.keys())
            msg = f"Unknown rule type: {rule_type}. Valid types: {valid_types}"
            raise ValueError(msg)

        loop = asyncio.get_running_loop()
        document = await loop.run_in_executor(None, self._fetch_document)
        return self._extract_section(strip_control_chars(document), RULE_TYPES[rule_type])

    def _fetch_document(self) -> str:
        """Blocking fetch of the documentation page."""
        response = requests.get(DOCS_URL, timeout=self.timeout, headers={"User-Agent": "MinifluxTUI"})
        response.raise_for_status()
        if len(response.content) > MAX_DOCS_SIZE:
            msg = "Documentation page is unexpectedly large"
            raise ValueError(msg)
        return response.content.decode("utf-8", errors="replace")

    @staticmethod
    def _extract_section(document: str, heading: str) -> str:
        """Return the level 2 section with the given heading, including its subsections."""
        match = re.search(rf"^## {re.escape(heading)}[ \t]*$.*?(?=^## |\Z)", document, re.MULTILINE | re.DOTALL)
        if not match:
            msg = f"Section {heading!r} not found in the documentation"
            raise ValueError(msg)
        return match.group().strip()
