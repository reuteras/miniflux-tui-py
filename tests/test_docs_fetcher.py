# SPDX-License-Identifier: MIT
"""Tests for the documentation fetcher module."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from miniflux_tui.docs_fetcher import DOCS_URL, MAX_DOCS_SIZE, RULE_TYPES, DocsFetcher


@pytest.fixture
def fetcher():
    """Create a DocsFetcher instance for testing."""
    return DocsFetcher(timeout=10.0)


DOCUMENT = """# Rules

- [Scraper Rules](#scraper-rules)

## Feed Filtering Rules

One regex.

## Entry Filtering Rules

Two fields.

### Format

`Field=Regex`

## Content Rewrite Rules

Rewrite.

## URL Rewrite Rules

URLs.

## Scraper Rules

Last \x1b[31msection.
"""


class TestDocsFetcherInitialization:
    """Test DocsFetcher initialization."""

    def test_init_with_default_timeout(self):
        """Test initialization with default timeout."""
        fetcher = DocsFetcher()
        assert fetcher.timeout == 10.0

    def test_init_with_custom_timeout(self):
        """Test initialization with custom timeout."""
        fetcher = DocsFetcher(timeout=20.0)
        assert fetcher.timeout == 20.0

    def test_init_stores_timeout(self):
        """Test that timeout is stored correctly."""
        timeout = 15.5
        fetcher = DocsFetcher(timeout=timeout)
        assert fetcher.timeout == timeout


class TestDocsFetcherValidation:
    """Test DocsFetcher input validation."""

    @pytest.mark.asyncio
    async def test_fetch_snippet_invalid_rule_type_raises_error(self, fetcher):
        """Test that invalid rule_type raises ValueError."""
        with pytest.raises(ValueError, match="Unknown rule type"):
            await fetcher.fetch_snippet("invalid_rule_type")

    @pytest.mark.asyncio
    async def test_fetch_snippet_empty_rule_type_raises_error(self, fetcher):
        """Test that empty rule_type raises ValueError."""
        with pytest.raises(ValueError, match="Unknown rule type"):
            await fetcher.fetch_snippet("")

    def test_rule_types_mapping_complete(self):
        """Test that all expected rule types are in the mapping."""
        expected_types = {
            "scraper_rules",
            "rewrite_rules",
            "url_rewrite_rules",
            "blocklist_rules",
            "keeplist_rules",
            "entry_blocking_rules",
            "entry_allow_rules",
        }
        assert set(RULE_TYPES.keys()) == expected_types

    def test_rule_types_have_valid_anchors(self):
        """Test that all rule types have non-empty heading values."""
        for _rule_type, anchor in RULE_TYPES.items():
            assert isinstance(anchor, str)
            assert len(anchor) > 0


class TestDocsFetcherExtraction:
    """Test fetching and extracting sections."""

    @pytest.mark.parametrize("rule_type", RULE_TYPES)
    async def test_every_rule_type_has_a_section(self, fetcher, rule_type):
        """Each rule type maps to a heading in the document."""
        with patch.object(fetcher, "_fetch_document", return_value=DOCUMENT):
            snippet = await fetcher.fetch_snippet(rule_type)
        assert snippet.startswith(f"## {RULE_TYPES[rule_type]}")
        assert snippet.count("\n## ") == 0

    async def test_subsections_are_included(self, fetcher):
        """Level 3 headings belong to the section."""
        with patch.object(fetcher, "_fetch_document", return_value=DOCUMENT):
            assert "`Field=Regex`" in await fetcher.fetch_snippet("entry_allow_rules")

    async def test_control_characters_are_removed(self, fetcher):
        """Fetched text must not inject terminal escape sequences."""
        with patch.object(fetcher, "_fetch_document", return_value=DOCUMENT):
            assert "\x1b" not in await fetcher.fetch_snippet("scraper_rules")

    async def test_missing_section_raises(self, fetcher):
        """A reorganised page is reported instead of shown as help."""
        with patch.object(fetcher, "_fetch_document", return_value="# Moved"), pytest.raises(ValueError, match="not found"):
            await fetcher.fetch_snippet("scraper_rules")

    def test_oversized_document_is_rejected(self, fetcher):
        """Very large responses are refused."""
        response = MagicMock(content=b"x" * (MAX_DOCS_SIZE + 1))
        with patch("miniflux_tui.docs_fetcher.requests.get", return_value=response), pytest.raises(ValueError, match="large"):
            fetcher._fetch_document()


class TestDocsFetcherIntegration:
    """Integration tests for DocsFetcher."""

    @pytest.mark.asyncio
    async def test_all_rule_types_are_valid(self) -> None:
        """Test that all rule types can be queried without validation error."""
        for rule_type in RULE_TYPES:
            # Verify the rule type exists in the mapping
            assert rule_type in RULE_TYPES, f"Rule type {rule_type} should be valid"
            # Verify it has a valid anchor
            assert RULE_TYPES[rule_type], f"Rule type {rule_type} should have a valid anchor"

    def test_fetcher_timeout_is_positive(self, fetcher):
        """Test that fetcher has positive timeout."""
        assert fetcher.timeout > 0

    def test_docs_url_is_valid(self):
        """Test that DOCS_URL is a valid HTTPS URL."""
        assert DOCS_URL.startswith("https://")
        assert "/miniflux/v2/" in DOCS_URL

    def test_rule_types_dict_not_empty(self):
        """Test that RULE_TYPES dictionary is populated."""
        assert len(RULE_TYPES) > 0
        assert len(RULE_TYPES) == 7  # Should have 7 rule types
