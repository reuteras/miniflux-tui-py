# SPDX-License-Identifier: MIT
"""Export entries as Markdown files."""

from __future__ import annotations

import json
import re
import tempfile
import unicodedata
from pathlib import Path
from typing import TYPE_CHECKING, Any

from markdownify import ATX, MarkdownConverter

from miniflux_tui.utils import strip_control_chars

if TYPE_CHECKING:
    from miniflux_tui.api.models import Entry

DEFAULT_EXPORT_DIRECTORY = "~/Documents/miniflux"

# At most 4 bytes per character, so names stay below the usual limit of 255 bytes
_MAX_SLUG_LENGTH = 50


def _escape_html(text: str) -> str:
    """Keep text that looks like an HTML tag from becoming one in a Markdown viewer."""
    return text.replace("\\", "\\\\").replace("<", "\\<")


class _ExportConverter(MarkdownConverter):
    """Converts sanitized HTML to Markdown that is safe to open in other programs."""

    # markdownify passes the arguments by name, so they cannot be renamed

    def escape(self, text: str, parent_tags: set[str]) -> str:  # noqa: ARG002
        return _escape_html(text or "").replace("*", "\\*").replace("_", "\\_")

    def convert_pre(self, el: Any, text: str, parent_tags: set[str]) -> str:  # noqa: ARG002
        # A fence longer than any in the text, so that the code cannot end it
        longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
        fence = "`" * max(3, longest + 1)
        code = text.strip("\n")
        return f"\n\n{fence}\n{code}\n{fence}\n\n" if code.strip() else ""


def export_directory(configured: str) -> Path:
    """Return the export directory with ``~`` expanded.

    Raises:
        ValueError: If the result is not an absolute path
    """
    try:
        path = Path(configured).expanduser()
    except RuntimeError as error:
        msg = f"Cannot find the home directory for {configured}"
        raise ValueError(msg) from error
    if not path.is_absolute():
        msg = "The export directory must be an absolute path or start with ~"
        raise ValueError(msg)
    return path


def export_filename(entry: Entry) -> str:
    """Return a name such as ``2026-12-28-article-title-12345.md``.

    The title comes from the feed, so only its letters and digits are used.
    """
    title = unicodedata.normalize("NFC", entry.title).lower()
    slug = re.sub(r"[\W_]+", "-", title)[:_MAX_SLUG_LENGTH].strip("-")
    parts = [entry.published_at.strftime("%Y-%m-%d"), slug, str(entry.id)]
    return "-".join(part for part in parts if part) + ".md"


def entry_to_markdown(entry: Entry, sanitized_html: str) -> str:
    """Render an entry as Markdown with its details as YAML front matter.

    Args:
        entry: Entry to export
        sanitized_html: The entry's content, already sanitized
    """

    def quoted(text: str) -> str:
        # A JSON string is also a valid YAML string
        return json.dumps(" ".join(strip_control_chars(text).split()), ensure_ascii=False)

    title = " ".join(strip_control_chars(entry.title).split())
    body = strip_control_chars(_ExportConverter(heading_style=ATX, autolinks=False).convert(sanitized_html)).strip()
    return (
        "---\n"
        f"title: {quoted(entry.title)}\n"
        f"url: {quoted(entry.url)}\n"
        f"feed: {quoted(entry.feed.title)}\n"
        f"published: {entry.published_at.isoformat()}\n"
        "---\n\n"
        f"# {_escape_html(title)}\n\n"
        f"{body}\n"
    )


def write_export(path: Path, text: str, overwrite: bool = False) -> None:
    """Write an exported entry, creating its directory if needed.

    Args:
        path: File to write
        text: Content of the file
        overwrite: Replace an existing file

    Raises:
        FileExistsError: If the file exists and ``overwrite`` is not set
        OSError: If the file cannot be written
    """
    if path.parent.exists() and not path.parent.is_dir():
        # mkdir would report this as FileExistsError, which has another meaning here
        msg = f"{path.parent} is not a directory"
        raise NotADirectoryError(msg)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not overwrite:
        with path.open("x", encoding="utf-8", newline="\n") as file:
            file.write(text)
        return
    # Replace in one step, so that a failed write leaves the old file intact
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".export-") as directory:
        temporary = Path(directory) / path.name
        temporary.write_text(text, encoding="utf-8", newline="\n")
        temporary.replace(path)
