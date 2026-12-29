# SPDX-License-Identifier: MIT
"""Category management screen for viewing and managing categories."""

# pylint: disable=no-value-for-parameter
from typing import Any, ClassVar

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Container
from textual.content import Content
from textual.screen import Screen
from textual.widgets import Footer, Header, Label, ListItem, ListView

from miniflux_tui.api.models import Category, EntrySearch
from miniflux_tui.security import sanitize_error_message
from miniflux_tui.ui.screens.confirm_dialog import ConfirmDialog
from miniflux_tui.ui.screens.input_dialog import InputDialog
from miniflux_tui.utils import api_call, strip_control_chars


class CategoryListItem(ListItem):
    """List item showing a category with its counts and visibility."""

    def __init__(self, category: Category) -> None:
        """Initialize the item.

        Args:
            category: Category to display
        """
        self.category = category
        super().__init__(Label(self._format(category)))

    @staticmethod
    def _format(category: Category) -> Content:
        """Format as: 📁 Name (3 unread, 2 feeds) - hidden."""
        text = f"📁 {strip_control_chars(category.title)}"
        if category.total_unread is not None and category.feed_count is not None:
            feeds = "feed" if category.feed_count == 1 else "feeds"
            text += f" ({category.total_unread} unread, {category.feed_count} {feeds})"
        if category.hide_globally:
            text += " - hidden"
        # Plain Content: the category title is user data and must not be parsed as markup
        return Content(text)

    def refresh_label(self) -> None:
        """Show changes made to the category."""
        self.query_one(Label).update(self._format(self.category))


class CategoryManagementScreen(Screen):
    """Screen for managing categories (create, edit, delete, view).

    Features:
    - List all categories with their unread and feed counts
    - Open the unread entries of a category
    - Hide categories from the unread list
    - Create new categories
    - Edit category names
    - Delete categories with confirmation
    """

    BINDINGS: ClassVar = [
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
        Binding("down", "cursor_down", "Down", show=False),
        Binding("up", "cursor_up", "Up", show=False),
        Binding("enter", "open_category", "Open Unread"),
        Binding("v", "toggle_hidden", "Hide/Show"),
        Binding("n", "create_category", "New Category"),
        Binding("e", "edit_category", "Edit"),
        Binding("d", "delete_category", "Delete"),
        Binding("b", "back", "Back"),
        Binding("escape", "back", "Back", show=False),
    ]

    CSS = """
    CategoryManagementScreen {
        layout: vertical;
    }

    CategoryManagementScreen > Header {
        dock: top;
    }

    CategoryManagementScreen > Footer {
        dock: bottom;
    }

    CategoryManagementScreen #category-list {
        border: solid $accent;
        height: 1fr;
    }

    CategoryManagementScreen ListItem {
        padding: 0 1;
        height: 1;
    }

    CategoryManagementScreen ListItem Label {
        width: 1fr;
    }
    """

    def __init__(self, categories: list[Category] | None = None, **kwargs: Any) -> None:
        """Initialize category management screen.

        Args:
            categories: List of categories to display. It is changed in place,
                so that the rest of the app sees the changes
        """
        super().__init__(**kwargs)
        self.categories = categories if categories is not None else []
        self.list_view: ListView | None = None

    def compose(self) -> ComposeResult:
        """Create child widgets."""
        yield Header()
        list_view = ListView(id="category-list")
        self.list_view = list_view
        with Container():
            yield list_view
        yield Footer()

    def on_mount(self) -> None:
        """Initialize list view with categories."""
        self._populate_list()

    def _populate_list(self) -> None:
        """Populate the list view with category items."""
        if self.list_view is None:
            return

        self.list_view.clear()
        for category in self.categories:
            self.list_view.append(CategoryListItem(category))

        # Focus the list view
        if self.list_view.children:
            self.set_focus(self.list_view)
        self.call_after_refresh(self._select_first)

    def _select_first(self) -> None:
        """Select the first item, so that keys work without moving the cursor first."""
        if self.list_view is not None and self.list_view.index is None and self.list_view.children:
            self.list_view.index = 0

    def _get_selected_category(self) -> Category | None:
        """Get the currently selected category.

        Returns:
            The selected Category or None if nothing is selected
        """
        if self.list_view is None or self.list_view.index is None:
            return None

        try:
            highlighted_child = self.list_view.children[self.list_view.index]
            if isinstance(highlighted_child, CategoryListItem):
                return highlighted_child.category
        except (IndexError, AttributeError):
            # If the list is empty or the child cannot be accessed, return None
            pass

        return None

    def _refresh_item(self, category: Category) -> None:
        """Update one category in the list, keeping the cursor where it is."""
        for item in self.query(CategoryListItem):
            if item.category is category:
                item.refresh_label()

    def on_list_view_selected(self, _event: ListView.Selected) -> None:
        """Open the category when the list handles Enter or a click."""
        self.action_open_category()

    def action_open_category(self) -> None:
        """Show the unread entries of the selected category, also if it is hidden."""
        selected = self._get_selected_category()
        if selected is None:
            self.app.notify("No category selected", severity="warning")
            return
        push_search_screen = getattr(self.app, "push_search_screen", None)
        if push_search_screen:
            push_search_screen(EntrySearch(category_id=selected.id, status="unread"))

    def action_toggle_hidden(self) -> None:
        """Hide the selected category from the unread list, or show it again."""
        selected = self._get_selected_category()
        if selected is None:
            self.app.notify("No category selected", severity="warning")
            return
        self.run_worker(self._do_set_hidden(selected, not selected.hide_globally), exclusive=True)

    async def _do_set_hidden(self, category: Category, hidden: bool) -> None:
        """Change the visibility of a category via API."""
        with api_call(self, "changing category visibility") as client:
            if client is None:
                return
            await client.set_category_hidden(category.id, hidden)
            category.hide_globally = hidden
            self._refresh_item(category)
            state = "hidden from" if hidden else "shown in"
            self.app.notify(f"{category.title} is now {state} the unread list. Press , in the list to update it.")

    async def action_create_category(self) -> None:
        """Show dialog to create a new category."""

        def on_submit(title: str) -> None:
            """Handle category creation."""
            if not title or not title.strip():
                self.app.notify("Category name cannot be empty", severity="error")
                return

            self.run_worker(self._do_create_category(title.strip()), exclusive=True)

        dialog = InputDialog(
            title="Create Category",
            label="Category name:",
            on_submit=on_submit,
        )
        self.app.push_screen(dialog)

    async def _do_create_category(self, title: str) -> None:
        """Create a new category via API.

        Args:
            title: The name of the new category
        """
        with api_call(self, "creating category") as client:
            if client is None:
                return

            try:
                new_category = await client.create_category(title)
                self.categories.append(new_category)
                self._populate_list()
                self.app.notify(f"Created category: {title}")
            except Exception as e:
                error_msg = sanitize_error_message(e, "creating category")
                self.app.notify(f"Failed to create category: {error_msg}", severity="error")

    async def action_edit_category(self) -> None:
        """Show dialog to edit the selected category."""
        selected = self._get_selected_category()
        if selected is None:
            self.app.notify("No category selected", severity="warning")
            return

        def on_submit(new_title: str) -> None:
            """Handle category edit."""
            if not new_title or not new_title.strip():
                self.app.notify("Category name cannot be empty", severity="error")
                return

            self.run_worker(self._do_edit_category(selected.id, new_title.strip()), exclusive=True)

        dialog = InputDialog(
            title="Edit Category",
            label="New name:",
            value=selected.title,
            on_submit=on_submit,
        )
        self.app.push_screen(dialog)

    async def _do_edit_category(self, category_id: int, new_title: str) -> None:
        """Update a category via API.

        Args:
            category_id: ID of the category to update
            new_title: New name for the category
        """
        with api_call(self, "updating category") as client:
            if client is None:
                return

            try:
                updated_category = await client.update_category(category_id, new_title)
                for category in self.categories:
                    if category.id == category_id:
                        category.title = updated_category.title
                        self._refresh_item(category)
                self.app.notify(f"Updated category to: {new_title}")
            except Exception as e:
                error_msg = sanitize_error_message(e, "updating category")
                self.app.notify(f"Failed to update category: {error_msg}", severity="error")

    async def action_delete_category(self) -> None:
        """Show confirmation dialog to delete selected category."""
        selected = self._get_selected_category()
        if selected is None:
            self.app.notify("No category selected", severity="warning")
            return

        def on_confirm() -> None:
            """Handle deletion confirmation."""
            self.run_worker(self._do_delete_category(selected.id, selected.title), exclusive=True)

        # The server cascades the delete to the feeds and their entries
        feed_count = sum(1 for feed in getattr(self.app, "feeds", []) if feed.category_id == selected.id)
        feeds_text = f"its {feed_count} feed(s)" if feed_count else "any feeds in it"
        dialog = ConfirmDialog(
            title="Delete Category?",
            message=(
                f"Delete category: {selected.title}?\n\n"
                f"This also permanently deletes {feeds_text}, including all their entries. This cannot be undone."
            ),
            confirm_label="Delete",
            cancel_label="Cancel",
            on_confirm=on_confirm,
        )
        self.app.push_screen(dialog)

    async def _do_delete_category(self, category_id: int, category_title: str) -> None:
        """Delete a category via API.

        Args:
            category_id: ID of the category to delete
            category_title: Title of the category (for notifications)
        """
        with api_call(self, "deleting category") as client:
            if client is None:
                return

            try:
                await client.delete_category(category_id)
                self.categories[:] = [c for c in self.categories if c.id != category_id]
                self._populate_list()
                self.app.notify(f"Deleted category: {category_title}")
            except Exception as e:
                error_msg = sanitize_error_message(e, "deleting category")
                self.app.notify(f"Failed to delete category: {error_msg}", severity="error")

    def action_cursor_down(self) -> None:
        """Move cursor down in the list."""
        if self.list_view is not None:
            self.list_view.action_cursor_down()

    def action_cursor_up(self) -> None:
        """Move cursor up in the list."""
        if self.list_view is not None:
            self.list_view.action_cursor_up()

    def action_back(self) -> None:
        """Go back to previous screen."""
        self.app.pop_screen()
