"""Shared transactions table widget with month navigation and search."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from textual import on, work
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.message import Message
from textual.widget import Widget
from rich.text import Text
from textual.widgets import DataTable, Input

from hledger_textual.cache import HledgerCache
from hledger_textual.config import load_all_time_threshold
from hledger_textual.hledger import expand_search_query, load_transactions
from hledger_textual.models import Transaction, TransactionStatus
from hledger_textual.period import (
    PeriodSelection,
    current_month_selection,
    shift_months,
)
from hledger_textual.widgets import distribute_column_widths
from hledger_textual.widgets.pane_mixin import (
    get_global_query,
    get_period,
    request_initial_load,
    run_mutation,
    run_pane_load,
    set_empty_state_visible,
    set_period,
)
from hledger_textual.widgets.empty_state import EmptyState
from hledger_textual.widgets.formatting import fmt_amount_str
from hledger_textual.widgets.loading import hide_loading_overlay
from hledger_textual.widgets.pane_toolbar import PaneToolbar
from hledger_textual.widgets.period_nav import PeriodNav


class TransactionsTable(Widget):
    """Transactions DataTable with month navigation and an hledger-query search bar.

    Month navigation (◄/►) lets the user browse one calendar month at a time.
    The search bar (toggled with ``/``) accepts raw hledger query syntax
    (``desc:grocery``, ``acct:food``, ``amt:>100``) and searches the entire
    journal.

    Args:
        journal_file: Path to the hledger journal file.
        fixed_query: An hledger query fragment that is **always** appended to
            every load request and is never cleared by the filter reset.  Use
            this to pin the widget to a specific account, e.g.
            ``'acct:^assets:bank$'``.
    """

    #: Park keyboard focus here while the table is hidden on an empty month,
    #: so the arrow bindings on the parent pane keep working.
    can_focus = True

    class MonthChanged(Message):
        """Posted when the displayed month changes (prev/next/reset)."""

        def __init__(self, month: date) -> None:
            """Initialize with the new month.

            Args:
                month: First day of the new month.
            """
            super().__init__()
            self.month = month

    class JournalChanged(Message):
        """Posted when a transaction is created, edited, or deleted."""

    class AllTimeThreshold(Message):
        """Posted when an all-time load exceeds the warning threshold.

        The pane offers single years instead of loading everything.
        """

        def __init__(self, count: int, years: list[int]) -> None:
            """Initialise the message.

            Args:
                count: Total transaction count shown in the warning.
                years: Journal years newest-first offered as single views.
            """
            super().__init__()
            self.count = count
            self.years = years

    @property
    def current_month(self) -> date:
        """Return the first day of the currently displayed month.

        For a month selection this is the month itself; range and "all"
        selections fall back to their begin bound (or today when unbounded).
        """
        period = self._period
        if period.begin is not None:
            return period.begin.replace(day=1)
        return date.today().replace(day=1)

    @property
    def _period(self) -> PeriodSelection:
        """Return the shared period selection this table displays."""
        return get_period(self)

    def __init__(
        self,
        journal_file: Path,
        fixed_query: str | None = None,
        cache: HledgerCache | None = None,
        **kwargs,
    ) -> None:
        """Initialise the widget."""
        super().__init__(**kwargs)
        self.journal_file = journal_file
        self._fixed_query = fixed_query
        self._cache = cache
        self._search_query: str = ""
        self._all_transactions: list[Transaction] = []
        #: Generation counter invalidating stale all-time fills (issue #280).
        self._all_time_generation: int = 0
        #: Journal transaction count the all-time warning was accepted for.
        self._all_time_confirmed_count: int | None = None

    # ------------------------------------------------------------------
    # Period helpers
    # ------------------------------------------------------------------

    def _period_label(self) -> str:
        """Return a human-readable label for the selected period.

        When a search query is active (the filter searches the whole
        journal), the label says so instead of showing the period.  An
        active global query is shown alongside the period.
        """
        if self._search_query:
            return f"Filter: {self._search_query}"
        label = self._period.label
        if get_global_query(self):
            return f"{label} + {get_global_query(self)}"
        return label

    def _update_period_label(self) -> None:
        """Refresh the period label widget."""
        self.query_one(PeriodNav).update_label(self._period_label())

    def _navigate(self, selection: PeriodSelection) -> None:
        """Apply a new period selection and refresh the display.

        When the app owns the shared period state its watcher refreshes the
        pane; otherwise (standalone widget) this widget reloads itself.

        Args:
            selection: The period selection to apply.
        """
        applied = set_period(self, selection)
        if not applied:
            self._update_period_label()
            self._load_transactions()
            self.post_message(self.MonthChanged(self.current_month))

    def prev_month(self) -> None:
        """Navigate to the previous month and reload."""
        self._navigate(shift_months(self._period, -1))

    def next_month(self) -> None:
        """Navigate to the next month and reload."""
        self._navigate(shift_months(self._period, 1))

    def today_month(self) -> None:
        """Jump to the current calendar month and reload."""
        self._navigate(current_month_selection())

    def prev_year(self) -> None:
        """Navigate to the same month one year back."""
        self._navigate(shift_months(self._period, -12))

    def next_year(self) -> None:
        """Navigate to the same month one year forward."""
        self._navigate(shift_months(self._period, 12))

    def goto_period(self, selection: PeriodSelection) -> None:
        """Jump to an arbitrary period selection and reload.

        Args:
            selection: The validated selection from the period picker.
        """
        self._navigate(selection)

    # ------------------------------------------------------------------
    # Composition
    # ------------------------------------------------------------------

    def compose(self) -> ComposeResult:
        """Create the month nav, search bar, and table layout."""
        with PaneToolbar():
            if not self._fixed_query:
                yield PeriodNav(self._period_label(), id="txn-period-nav")
            with Vertical(classes="filter-bar"):
                yield Input(
                    placeholder=(
                        "Search... (date:2024, desc:grocery, acct:food, "
                        "amt:>100, tag:x, status:*)"
                    ),
                    id="txn-search-input",
                    disabled=True,
                )
        yield EmptyState(
            "No transactions",
            "Press `a` to add one, `/` to search, or `g` to jump to a period.",
            icon="📭",
            id="transactions-empty-state",
        )
        yield DataTable(id="transactions-table")

    # Date, Type, Status, Amount fixed; Description and Accounts flex
    _TXN_FIXED = {0: 12, 1: 6, 2: 8, 5: 22}
    _TXN_FLEX = {3: 2, 4: 3}  # Accounts gets more space than Description

    def on_mount(self) -> None:
        """Set up the DataTable columns and start loading."""
        table = self.query_one(DataTable)
        table.cursor_type = "row"
        table.show_row_labels = False
        table.add_column("Date", width=self._TXN_FIXED[0])
        table.add_column("Type", width=self._TXN_FIXED[1])
        table.add_column("Status", width=self._TXN_FIXED[2])
        table.add_column("Description", width=20)
        table.add_column("Accounts", width=20)
        table.add_column("Amount", width=self._TXN_FIXED[5])
        set_empty_state_visible(self, "transactions-empty-state", "transactions-table", False)
        request_initial_load(self, "transactions", self._load_transactions)
        table.focus()

    def on_show(self) -> None:
        """Re-focus the table whenever this widget becomes visible."""
        self.query_one(DataTable).focus()

    def on_resize(self) -> None:
        """Recalculate column widths when the widget is resized."""
        table = self.query_one(DataTable)
        distribute_column_widths(table, self._TXN_FIXED, self._TXN_FLEX)

    # ------------------------------------------------------------------
    # Public interface (for parent widgets / screens)
    # ------------------------------------------------------------------

    def reload(self) -> None:
        """Trigger a full reload from the journal (call after mutations)."""
        self._update_period_label()
        self._load_transactions()

    def show_filter(self) -> None:
        """Show the search bar and hide the month navigation."""
        nav = self.query("#txn-period-nav")
        if nav:
            nav.first().add_class("hidden")
        toolbar = self.query_one(PaneToolbar)
        toolbar.add_class("visible")
        filter_bar = self.query_one(".filter-bar")
        filter_bar.add_class("visible")
        search_input = self.query_one("#txn-search-input", Input)
        search_input.disabled = False
        search_input.focus()

    def dismiss_filter(self) -> bool:
        """Hide the search bar and restore month navigation.

        Returns:
            ``True`` if the panel was open and has been closed,
            ``False`` if it was already hidden.
        """
        filter_bar = self.query_one(".filter-bar")
        if not filter_bar.has_class("visible"):
            return False
        filter_bar.remove_class("visible")
        toolbar = self.query_one(PaneToolbar)
        toolbar.remove_class("visible")
        search_input = self.query_one("#txn-search-input", Input)
        search_input.value = ""
        search_input.disabled = True
        self._search_query = ""
        # Restore the period-scoped view (search looked at the whole journal)
        nav = self.query("#txn-period-nav")
        if nav:
            nav.first().remove_class("hidden")
        self._update_period_label()
        self._load_transactions()
        self.post_message(self.MonthChanged(self.current_month))
        self.query_one(DataTable).focus()
        return True

    @property
    def current_search_query(self) -> str:
        """Return the currently active search query string."""
        return self._search_query

    def apply_saved_filter(self, query: str) -> None:
        """Apply a saved filter query, bypassing period navigation.

        Shows the search bar pre-filled with *query* and loads matching
        transactions from the entire journal.

        Args:
            query: The hledger query string to apply.
        """
        self._search_query = query
        nav = self.query("#txn-period-nav")
        if nav:
            nav.first().add_class("hidden")
        toolbar = self.query_one(PaneToolbar)
        toolbar.add_class("visible")
        filter_bar = self.query_one(".filter-bar")
        filter_bar.add_class("visible")
        search_input = self.query_one("#txn-search-input", Input)
        search_input.disabled = False
        search_input.value = query
        self._load_transactions()
        self.query_one(DataTable).focus()

    def get_selected_transaction(self) -> Transaction | None:
        """Return the transaction corresponding to the currently highlighted row."""
        table = self.query_one(DataTable)
        if table.row_count == 0:
            return None
        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        key_str = row_key.value if row_key else None
        if key_str is None:
            return None
        try:
            index = int(key_str)
        except ValueError:
            return None
        for txn in self._all_transactions:
            if txn.index == index:
                return txn
        return None

    # ------------------------------------------------------------------
    # CRUD actions (reusable by any parent widget / screen)
    # ------------------------------------------------------------------

    def do_refresh(self) -> None:
        """Reload transactions from the journal and notify the user."""
        self.reload()
        self.notify("Refreshed", timeout=2)

    def do_edit(self) -> None:
        """Open the form to edit the currently selected transaction."""
        txn = self.get_selected_transaction()
        if txn is None:
            self.notify("No transaction selected", severity="warning", timeout=3)
            return

        from hledger_textual.screens.transaction_form import TransactionFormScreen

        def on_save(result: Transaction | None) -> None:
            if result is not None:
                self._do_replace(txn, result)

        self.app.push_screen(
            TransactionFormScreen(
                journal_file=self.journal_file,
                transaction=txn,
            ),
            callback=on_save,
        )

    def do_delete(self) -> None:
        """Delete the selected transaction (with confirmation)."""
        txn = self.get_selected_transaction()
        if txn is None:
            self.notify("No transaction selected", severity="warning", timeout=3)
            return

        from hledger_textual.screens.delete_confirm import DeleteConfirmModal

        def on_confirm(confirmed: bool) -> None:
            if confirmed:
                self._do_delete(txn)

        self.app.push_screen(DeleteConfirmModal(txn), callback=on_confirm)

    @work(thread=True)
    def _do_replace(self, original: Transaction, updated: Transaction) -> None:
        """Replace a transaction in the journal and emit JournalChanged."""
        from hledger_textual.journal import JournalError, replace_transaction

        run_mutation(self, 
            lambda: replace_transaction(self.journal_file, original, updated),
            success_message="Transaction updated",
            error_cls=JournalError,
            after=lambda: self.post_message(self.JournalChanged()),
            humanize_errors=True,
        )

    def do_toggle_status(self, target: TransactionStatus) -> None:
        """Toggle the status of the selected transaction.

        If the current status matches *target*, revert to UNMARKED;
        otherwise set it to *target*.
        """
        import dataclasses

        txn = self.get_selected_transaction()
        if txn is None:
            self.notify("No transaction selected", severity="warning", timeout=3)
            return

        new_status = (
            TransactionStatus.UNMARKED if txn.status == target else target
        )
        updated = dataclasses.replace(txn, status=new_status)
        self._do_toggle_status(txn, updated)

    def do_move_to_date(self, txn: Transaction, new_date: str) -> None:
        """Move a transaction to a new date.

        Args:
            txn: The transaction to move.
            new_date: The target date string (ISO format).
        """
        import dataclasses

        updated = dataclasses.replace(txn, date=new_date)
        self._do_move(txn, updated)

    @work(thread=True)
    def _do_move(self, original: Transaction, updated: Transaction) -> None:
        """Persist a date move and emit JournalChanged."""
        from hledger_textual.journal import JournalError, replace_transaction

        run_mutation(self, 
            lambda: replace_transaction(self.journal_file, original, updated),
            success_message=lambda: f"Moved to {updated.date}",
            error_cls=JournalError,
            after=lambda: self.post_message(self.JournalChanged()),
            humanize_errors=True,
        )

    @work(thread=True)
    def _do_toggle_status(
        self, original: Transaction, updated: Transaction
    ) -> None:
        """Persist a status change and emit JournalChanged."""
        from hledger_textual.journal import JournalError, replace_transaction

        run_mutation(self, 
            lambda: replace_transaction(self.journal_file, original, updated),
            success_message=lambda: f"Status set to {updated.status.value.lower()}",
            error_cls=JournalError,
            after=lambda: self.post_message(self.JournalChanged()),
            humanize_errors=True,
        )

    @work(thread=True)
    def _do_delete(self, transaction: Transaction) -> None:
        """Delete a transaction from the journal and emit JournalChanged."""
        from hledger_textual.journal import JournalError, delete_transaction

        run_mutation(self, 
            lambda: delete_transaction(self.journal_file, transaction),
            success_message="Transaction deleted",
            error_cls=JournalError,
            after=lambda: self.post_message(self.JournalChanged()),
            humanize_errors=True,
        )

    # ------------------------------------------------------------------
    # Internal loading / filtering
    # ------------------------------------------------------------------

    def _all_time_years(self) -> list[int] | None:
        """Return journal years newest-first for bucketed all-time loads.

        Returns ``None`` when the journal span is unknown, in which case
        the loader falls back to a single full-journal query.
        """
        try:
            stats = self.app.journal_stats
        except Exception:
            return None
        if stats is None or stats.first_date is None or stats.last_date is None:
            return None
        return list(range(stats.last_date.year, stats.first_date.year - 1, -1))

    @work(thread=True, exclusive=True)
    def _load_all_time_buckets(self, gen: int) -> None:
        """Load the whole journal one year at a time, newest first.

        Each bucket is a bounded ``date:YEAR`` query (parsed and discarded
        independently, so the full-journal JSON is never held), painted
        incrementally without rebuilding the table.  A superseded fill
        (period changed mid-flight) stops at the next year boundary.

        Args:
            gen: The generation this fill belongs to; stale fills drop out.
        """
        years = self._all_time_years()
        if not years:
            query = " ".join(
                q for q in [self._fixed_query, self._search_query] if q
            ) or None
            run_pane_load(
                self,
                lambda: load_transactions(
                    self.journal_file, query=query, reverse=True,
                    cache=self._cache,
                ),
                self._set_transactions,
                loading_message="Loading transactions…",
                on_error=lambda _exc: [],
            )
            return
        first = True
        for year in years:
            if gen != self._all_time_generation:
                return
            if (
                self._period.kind != "all"
                or self._fixed_query
                or self._search_query
            ):
                return
            try:
                year_txns = load_transactions(
                    self.journal_file,
                    query=f"date:{year}",
                    reverse=True,
                    cache=self._cache,
                )
            except Exception:
                return  # keep what already painted
            try:
                self.app.call_from_thread(
                    self._append_all_time_year, year_txns, gen, first
                )
            except Exception:
                return  # app shutting down
            first = False

    def _append_all_time_year(
        self, year_txns: list[Transaction], gen: int, first: bool
    ) -> None:
        """Append one year bucket to the table (app thread).

        Drops stale fills and scope changes instead of interleaving rows
        from two different loads.
        """
        if gen != self._all_time_generation:
            return
        if not self.is_mounted or not self.query(DataTable):
            return
        if (
            self._period.kind != "all"
            or self._fixed_query
            or self._search_query
        ):
            return
        if first:
            self._all_transactions = list(year_txns)
            self._update_table(year_txns)
            return
        table = self.query_one(DataTable)
        self._all_transactions.extend(year_txns)
        for txn in year_txns:
            table.add_row(*self._plain_cells(txn), key=str(txn.index))

    def _needs_all_time_confirm(self) -> bool:
        """Return True when an all-time load must ask first (issue #280).

        Uses the startup journal statistics (no extra subprocess) and the
        confirmed count, so an accepted journal is not re-asked.
        """
        try:
            stats = self.app.journal_stats
        except Exception:
            return False
        if stats is None:
            return False
        if stats.transaction_count <= load_all_time_threshold():
            return False
        return self._all_time_confirmed_count != stats.transaction_count

    def _request_all_time_confirm(self) -> None:
        """Post the threshold warning (app thread) or load when yearless."""
        try:
            stats = self.app.journal_stats
        except Exception:
            return
        if (
            stats is None
            or stats.first_date is None
            or stats.last_date is None
        ):
            self._all_time_confirmed_count = (
                stats.transaction_count if stats is not None else 0
            )
            self._load_transactions()
            return
        years = list(range(stats.last_date.year, stats.first_date.year - 1, -1))
        self.post_message(
            self.AllTimeThreshold(stats.transaction_count, years)
        )

    @work(thread=True, exclusive=True)
    def _load_transactions(self) -> None:
        """Load transactions from hledger in a background thread."""
        self._all_time_generation += 1
        gen = self._all_time_generation
        period = self._period
        if (
            period.kind == "all"
            and not self._fixed_query
            and not self._search_query
        ):
            # Unbounded view: year buckets painted progressively (issue #280).
            if self._needs_all_time_confirm():
                try:
                    self.app.call_from_thread(self._request_all_time_confirm)
                except Exception:
                    pass
                return
            self._load_all_time_buckets(gen)
            return

        def _load() -> list[Transaction]:
            # The date scope is resolved at load time from the shared period
            # selection, so period changes made anywhere in the app apply on
            # the next reload.  Search and fixed queries bypass it; the
            # global query always composes with the rest (issue #281).
            date_query = (
                ""
                if (self._fixed_query or self._search_query)
                else self._period.query()
            )
            parts = [
                q
                for q in [
                    self._fixed_query,
                    date_query,
                    self._search_query,
                    get_global_query(self),
                ]
                if q
            ]
            query = " ".join(parts) or None
            return load_transactions(
                self.journal_file, query=query, reverse=True, cache=self._cache
            )

        run_pane_load(
            self,
            _load,
            self._set_transactions,
            loading_message="Loading transactions…",
            on_error=lambda _exc: [],
        )

    def _set_transactions(self, txns: list[Transaction]) -> None:
        """Store loaded transactions and refresh the table.

        The loader runs on a worker thread and may finish after the widget has
        been unmounted (app teardown, fast view switch), in which case the
        DataTable child is gone and refreshing would raise ``NoMatches``.
        """
        hide_loading_overlay(self)
        self._all_transactions = txns
        if not self.is_mounted or not self.query(DataTable):
            return
        self._update_table(txns)

    @staticmethod
    def _plain_cells(txn: Transaction) -> tuple:
        """Return the DataTable cells for one transaction row."""
        accounts = " \u00b7 ".join(p.account for p in txn.postings)
        return (
            txn.date,
            txn.type_indicator,
            txn.status.symbol,
            txn.description,
            Text(accounts),
            fmt_amount_str(txn.total_amount, accounting=True),
        )

    def _update_table(self, transactions: list[Transaction]) -> None:
        """Repopulate the DataTable with *transactions*.

        When viewing the current month (not in search mode), transactions with
        a date after today are rendered dimmed and separated from the rest by a
        visual divider row labelled "Scheduled".
        """
        table = self.query_one(DataTable)
        had_table_focus = table.has_focus or self.has_focus
        table.clear()
        empty = not self._all_transactions
        set_empty_state_visible(self, "transactions-empty-state", "transactions-table", empty)
        # Hiding the focused table would drop focus to the screen and disable
        # the parent pane's month-navigation bindings. Park focus on this
        # focusable widget instead, and restore it when data comes back.
        if empty and had_table_focus:
            self.focus()
        elif not empty and self.has_focus:
            table.focus()

        today = date.today()
        today_iso = today.isoformat()
        period = self._period
        # The Scheduled split is only honest when the view is exactly the
        # current month; other periods have no "future within this period"
        # meaning.
        is_current_month = (
            not self._fixed_query
            and not self._search_query
            and period.kind == "month"
            and period.contains(today)
        )

        if is_current_month:
            future = [t for t in transactions if t.date > today_iso]
            past = [t for t in transactions if t.date <= today_iso]

            for txn in future:
                accounts = " \u00b7 ".join(p.account for p in txn.postings)
                table.add_row(
                    Text(txn.date, style="dim"),
                    Text(txn.type_indicator, style="dim"),
                    Text(txn.status.symbol, style="dim"),
                    Text(txn.description, style="dim"),
                    Text(accounts, style="dim"),
                    Text(fmt_amount_str(txn.total_amount, accounting=True), style="dim"),
                    key=str(txn.index),
                )

            if future and past:
                table.add_row(
                    Text(""),
                    Text(""),
                    Text(""),
                    Text("── Scheduled ──", style="dim italic"),
                    Text(""),
                    Text(""),
                    key="__separator__",
                )

            for txn in past:
                table.add_row(*self._plain_cells(txn), key=str(txn.index))
        else:
            for txn in transactions:
                table.add_row(*self._plain_cells(txn), key=str(txn.index))

        distribute_column_widths(table, self._TXN_FIXED, self._TXN_FLEX)

    # ------------------------------------------------------------------
    # Event handlers
    # ------------------------------------------------------------------

    @on(Input.Submitted, "#txn-search-input")
    def on_search_submitted(self, event: Input.Submitted) -> None:
        """Execute the search query when the user presses Enter."""
        self._search_query = expand_search_query(event.value)
        self._load_transactions()  # search mode scopes the whole journal

    @on(PeriodNav.PrevMonth)
    def _on_period_nav_prev(self) -> None:
        """Step back when the previous arrow is clicked."""
        self.prev_month()

    @on(PeriodNav.NextMonth)
    def _on_period_nav_next(self) -> None:
        """Step forward when the next arrow is clicked."""
        self.next_month()
