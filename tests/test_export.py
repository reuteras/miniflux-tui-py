# SPDX-License-Identifier: MIT
"""Tests for exporting entries as Markdown files."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from textual.app import App

from miniflux_tui.api.models import Entry
from miniflux_tui.config import Config, create_default_config, validate_config
from miniflux_tui.export import DEFAULT_EXPORT_DIRECTORY, entry_to_markdown, export_directory, export_filename, write_export
from miniflux_tui.ui.screens.confirm_dialog import ConfirmDialog
from miniflux_tui.ui.screens.entry_reader import EntryReaderScreen


def _entry(title: str = "My Article", content: str = "<p>Hello <b>world</b></p>") -> Entry:
    return Entry.from_dict(
        {
            "id": 12345,
            "feed_id": 7,
            "title": title,
            "url": "https://example.com/a",
            "content": content,
            "status": "unread",
            "published_at": "2026-12-28T10:15:00Z",
            "feed": {"id": 7, "title": "The Feed"},
        }
    )


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("My Article", "2026-12-28-my-article-12345.md"),
        ("../../etc/passwd", "2026-12-28-etc-passwd-12345.md"),
        ('a\\b:c*?"<>|\x1b\n', "2026-12-28-a-b-c-12345.md"),
        ("Älgar på väg", "2026-12-28-älgar-på-väg-12345.md"),
        ("", "2026-12-28-12345.md"),
        ("...", "2026-12-28-12345.md"),
    ],
)
def test_filename_is_safe(title, expected):
    """Titles come from feeds and must not choose the location."""
    assert export_filename(_entry(title)) == expected


def test_long_filename_fits_the_filesystem():
    """Names are limited in bytes, not characters."""
    assert len(export_filename(_entry("\U00020000" * 500)).encode()) < 255


def test_markdown_document():
    """The details come first, then the title and the text."""
    assert entry_to_markdown(_entry(), "<h2>Part</h2><p>Hello <b>world</b></p>") == (
        "---\n"
        'title: "My Article"\n'
        'url: "https://example.com/a"\n'
        'feed: "The Feed"\n'
        "published: 2026-12-28T10:15:00+00:00\n"
        "---\n\n"
        "# My Article\n\n"
        "## Part\n\nHello **world**\n"
    )


def test_title_cannot_add_front_matter():
    """Quotes and line breaks stay inside the title."""
    title = 'a "b"\n---\nadmin: true'
    lines = entry_to_markdown(_entry(title), "").splitlines()
    assert json.loads(lines[1].removeprefix("title: ")) == 'a "b" --- admin: true'
    assert lines[5] == "---"
    assert lines.count("---") == 2


def test_text_cannot_become_html():
    """Escaped tags in the article stay text in other Markdown programs."""
    text = entry_to_markdown(_entry("<script>t</script>"), "<p>&lt;script&gt;x \\&lt;img&gt;</p>")
    assert "# \\<script>t\\</script>" in text
    assert "\\<script>x \\\\\\<img>" in text


def test_code_cannot_end_its_block():
    """The fence is longer than any inside the code, and code is not escaped."""
    text = entry_to_markdown(_entry(), "<pre>a &lt; b\n```\n&lt;script&gt;</pre>")
    assert "````\na < b\n```\n<script>\n````" in text


def test_write_keeps_existing_file(tmp_path):
    """Existing files are only replaced on request."""
    path = tmp_path / "new" / "a.md"
    write_export(path, "one\n")
    with pytest.raises(FileExistsError):
        write_export(path, "two\n")
    assert path.read_bytes() == b"one\n"
    write_export(path, "two\n", overwrite=True)
    assert path.read_bytes() == b"two\n"
    assert list(path.parent.iterdir()) == [path]


def test_directory_is_a_file(tmp_path):
    """This is an error, not an existing export."""
    (tmp_path / "file").write_text("")
    with pytest.raises(NotADirectoryError):
        write_export(tmp_path / "file" / "a.md", "x")


def test_config(tmp_path):
    """The directory is optional and checked when the app starts."""
    base = {"server_url": "http://localhost", "password": ["x"]}
    assert validate_config({**base, "export": {"directory": "~/notes"}})[0]
    assert validate_config(base)[0]
    for export in ({"directory": "notes"}, {"directory": ""}, {"directory": 5}, "notes"):
        valid, message = validate_config({**base, "export": export})
        assert not valid
        assert "export" in message
    assert export_directory("~/notes") == Path.home() / "notes"

    file = tmp_path / "config.toml"
    file.write_text('server_url = "http://localhost"\npassword = ["x"]\n')
    assert Config.from_file(file).export_directory == DEFAULT_EXPORT_DIRECTORY
    file.write_text('server_url = "http://localhost"\npassword = ["x"]\n[export]\ndirectory = "~/notes"\n')
    assert Config.from_file(file).export_directory == "~/notes"


class ReaderApp(App):
    """Hosts the reader and records notifications."""

    def __init__(self, directory: Path, entry: Entry) -> None:
        super().__init__()
        self.client = None
        self.config = SimpleNamespace(export_directory=str(directory))
        self.entry = entry
        self.messages: list[str] = []

    def on_mount(self) -> None:
        self.push_screen(EntryReaderScreen(entry=self.entry, entry_list=[self.entry]))

    def notify(self, message: str, **_kwargs: object) -> None:  # type: ignore[override]
        self.messages.append(message)


async def test_export_with_key_press(tmp_path):
    """W writes the sanitized entry and shows where it is."""
    app = ReaderApp(tmp_path, _entry(content="<p>Hi</p><a href='javascript:x'>link</a>"))
    async with app.run_test() as pilot:
        await pilot.press("w")
        await pilot.pause()
    path = tmp_path / "2026-12-28-my-article-12345.md"
    assert app.messages == [f"Exported to {path}"]
    assert "Hi" in path.read_text(encoding="utf-8")
    assert "javascript" not in path.read_text(encoding="utf-8")


@pytest.mark.parametrize(("answer", "replaced"), [("y", True), ("n", False)])
async def test_existing_file_needs_confirmation(tmp_path, answer, replaced):
    """Notes added to an exported file are not lost by accident."""
    path = tmp_path / "2026-12-28-my-article-12345.md"
    path.write_text("my notes")
    app = ReaderApp(tmp_path, _entry())
    async with app.run_test() as pilot:
        await pilot.press("w")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmDialog)
        await pilot.press(answer)
        await app.workers.wait_for_complete()
        await pilot.pause()
    assert (path.read_text(encoding="utf-8") != "my notes") is replaced


async def test_write_error_is_shown(tmp_path):
    """A directory that cannot be used is reported."""
    (tmp_path / "file").write_text("")
    app = ReaderApp(tmp_path / "file", _entry())
    async with app.run_test() as pilot:
        await pilot.press("w")
        await pilot.pause()
    assert app.messages[0].startswith("Failed to export entry:")


def test_default_config_is_valid(tmp_path, monkeypatch):
    """The generated config, with its new section, can be loaded."""
    monkeypatch.setattr("miniflux_tui.config.get_config_dir", lambda: tmp_path)
    file = create_default_config()
    assert file.parent == tmp_path
    assert "[export]" in file.read_text(encoding="utf-8")
    assert Config.from_file(file).export_directory == DEFAULT_EXPORT_DIRECTORY
