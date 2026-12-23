"""Shared clickable month navigation bar (Prev / label / Next)."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.message import Message
from textual.widgets import Static


class PeriodNav(Horizontal):
    """Horizontal period navigation with clickable Prev/Next arrows.

    Clicking an arrow posts :class:`PrevMonth` or :class:`NextMonth` to the
    owning widget, which decides how to step the shared period. The label is
    updated with :meth:`update_label`.
    """

    class PrevMonth(Message):
        """Posted when the user clicks the previous-period arrow."""

    class NextMonth(Message):
        """Posted when the user clicks the next-period arrow."""

    def __init__(self, label: str = "", **kwargs) -> None:
        """Initialise the bar with its initial period label.

        Args:
            label: Human-readable label for the current period.
            **kwargs: Forwarded to :class:`~textual.containers.Horizontal`.
        """
        kwargs.setdefault("classes", "period-nav")
        super().__init__(**kwargs)
        self._label = label

    def compose(self) -> ComposeResult:
        """Yield the previous arrow, period label and next arrow."""
        yield Static("\u25c4 Prev", classes="period-btn prev-month")
        yield Static(self._label, classes="period-label")
        yield Static("Next \u25ba", classes="period-btn next-month")

    def update_label(self, label: str) -> None:
        """Update the displayed period label.

        Args:
            label: New human-readable period label.
        """
        self._label = label
        if self.is_mounted:
            self.query_one(".period-label", Static).update(label)

    def on_click(self, event) -> None:
        """Post a step message when an arrow is clicked."""
        classes = event.widget.classes if event.widget is not None else set()
        if "prev-month" in classes:
            self.post_message(self.PrevMonth())
        elif "next-month" in classes:
            self.post_message(self.NextMonth())
