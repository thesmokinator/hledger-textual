"""Budget pane widget with CRUD, period navigation, and color-coded table."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path

from textual import on, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.widget import Widget
from rich.text import Text
from textual.widgets import Button, DataTable, Input

from hledger_textual.period import current_month_selection, shift_months
from hledger_textual.budget import (
    BUDGET_FILENAME,
    BudgetError,
    add_budget_rule,
    delete_budget_rule,
    parse_budget_rules,
    update_budget_rule,
)
from hledger_textual.cache import HledgerCache
from hledger_textual.config import load_budget_alert_threshold
from hledger_textual.hledger import HledgerError, load_budget_report
from hledger_textual.models import BudgetRow, BudgetRule
from hledger_textual.widgets.empty_state import EmptyState
from hledger_textual.widgets.formatting import fmt_amount, fmt_amount_pretty
from hledger_textual.widgets.loading import hide_loading_overlay
from hledger_textual.widgets.pane_mixin import (
    DataTablePaneMixin,
    get_global_query,
    get_period,
    request_initial_load,
    run_pane_load,
    set_empty_state_visible,
    set_period,
)
from hledger_textual.widgets.pane_toolbar import PaneToolbar
from hledger_textual.widgets.period_nav import PeriodNav


class BudgetPane(DataTablePaneMixin, Widget):
    """Widget showing budget rules with actual vs budget comparison."""

    _main_table_id = "budget-table"
    _fixed_column_widths = {1: 14, 2: 14, 3: 14, 4: 10}

    BINDINGS = [
        Binding("a", "add", "Add", show=True, priority=True),
        Binding("e", "edit", "Edit", show=True, priority=True),
        Binding("enter", "edit", "Edit", show=False),
        Binding("d", "delete", "Delete", show=True, priority=True),
        Binding("slash", "filter", "Filter", show=True, priority=True),
        Binding("r", "refresh", "Refresh", show=True, priority=True),
        Binding("x", "export", "Export", show=False, priority=True),
        Binding("o", "overview", "Overview", show=True, priority=True),
        Binding("escape", "dismiss_filter", "Dismiss filter", show=False),
        Binding("left,h", "prev_month", "Prev month", show=False, priority=True),
        Binding("right,l", "next_month", "Next month", show=False, priority=True),
        Binding("t", "today_month", "Today", show=False, priority=True),
        Binding("g", "go_to_period", "Go to period", show=True, priority=True),
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
    ]

    def __init__(self, journal_file: Path, cache: HledgerCache | None = None, **kwargs) -> None:
        """Initialize the pane.

        Args:
            journal_file: Path to the hledger journal file.
            cache: Optional cache instance to avoid repeated subprocess calls.
        """
        super().__init__(**kwargs)
        self.journal_file = journal_file
        self._cache = cache
        self._budget_path: Path | None = None
        self._rules: list[BudgetRule] = []
        self._budget_rows: list[BudgetRow] = []
        self.filter_text: str = ""
        self._alerted_accounts: set[str] = set()

    def compose(self) -> ComposeResult:
        """Create the pane layout."""
        with PaneToolbar():
            yield PeriodNav(self._period_label(), id="period-nav")

            yield Button("Overview", id="btn-budget-overview", variant="default")

            with Horizontal(classes="filter-bar"):
                yield Input(
                    placeholder="Filter by account name...",
                    id="budget-filter-input",
                    disabled=True,
                )

        yield EmptyState(
            "No budgets configured",
            "Press `a` to create one.",
            icon="📭",
            id="budget-empty-state",
        )
        yield DataTable(id="budget-table")

    def on_mount(self) -> None:
        """Set up the DataTable and load budget data."""
        table = self._get_main_table()
        table.cursor_type = "row"
        table.add_column("Account", width=20)
        table.add_column("Budget", width=self._fixed_column_widths[1])
        table.add_column("Actual", width=self._fixed_column_widths[2])
        table.add_column("Remaining", width=self._fixed_column_widths[3])
        table.add_column("% Used", width=self._fixed_column_widths[4])
        set_empty_state_visible(self, "budget-empty-state", "budget-table", False)
        request_initial_load(self, "budget", self._load_budget_data)
        table.focus()

    @property
    def _current_month(self) -> date:
        """Return the anchor month of the app's shared period selection.

        The budget pane keeps its monthly cadence but follows the same
        anchor as every other pane (issue #263).
        """
        period = get_period(self)
        if period.begin is not None:
            return period.begin.replace(day=1)
        return date.today().replace(day=1)

    def _period_label(self) -> str:
        """Return the formatted period label for the current month."""
        return self._current_month.strftime("%B %Y")

    def _period_string(self) -> str:
        """Return the period string for hledger (YYYY-MM)."""
        return self._current_month.strftime("%Y-%m")

    @work(thread=True, exclusive=True)
    def _load_budget_data(self) -> None:
        """Load budget rules and actual spending data."""

        def _load() -> None:
            # The budget file is only created by the first "add rule"
            # action; looking at the pane never writes (issue #270).
            self._budget_path = self.journal_file.parent / BUDGET_FILENAME
            self._rules = sorted(
                parse_budget_rules(self._budget_path),
                key=lambda r: r.account.lower(),
            )
            self._load_budget_rows()

        def _on_error(_exc: Exception) -> None:
            self._rules = []
            self._load_budget_rows()

        run_pane_load(
            self,
            _load,
            lambda _result: self._update_table(),
            loading_message="Loading budget…",
            on_error=_on_error,
        )

    def _load_budget_rows(self) -> None:
        """Load actual spending rows, falling back to empty on failure."""
        try:
            self._budget_rows = load_budget_report(
                self.journal_file, self._period_string(), cache=self._cache,
                query=get_global_query(self),
            )
        except HledgerError:
            self._budget_rows = []

    def _update_table(self) -> None:
        """Refresh the DataTable with current budget data, grouped by category."""
        hide_loading_overlay(self)
        if not self.is_attached or not self.query("#budget-table"):
            return
        table = self.query_one("#budget-table", DataTable)
        table.clear()

        self.query_one(PeriodNav).update_label(self._period_label())

        if not self._rules:
            set_empty_state_visible(self, "budget-empty-state", "budget-table", True)
            return
        set_empty_state_visible(self, "budget-empty-state", "budget-table", False)

        # Build lookup from budget report
        actuals: dict[str, BudgetRow] = {
            row.account: row for row in self._budget_rows
        }

        # Apply filter and group rules by category
        visible = [
            r for r in self._rules
            if not self.filter_text or self.filter_text.lower() in r.account.lower()
        ]

        categorized: dict[str, list[BudgetRule]] = {}
        uncategorized: list[BudgetRule] = []
        for rule in visible:
            if rule.category:
                categorized.setdefault(rule.category, []).append(rule)
            else:
                uncategorized.append(rule)

        has_categories = bool(categorized)
        alert_threshold = load_budget_alert_threshold()

        def _render_rule(rule: BudgetRule) -> None:
            budget_amount = rule.amount.quantity
            commodity = rule.amount.commodity
            report_row = actuals.get(rule.account)

            actual_amount = report_row.actual if report_row else Decimal("0")
            remaining = budget_amount - actual_amount
            usage = float(actual_amount / budget_amount * 100) if budget_amount else 0.0

            budget_str = fmt_amount_pretty(budget_amount, commodity)
            actual_str = fmt_amount_pretty(actual_amount, commodity)

            if usage > 100:
                remaining_str = f"[red]{fmt_amount(remaining, commodity)}[/red]"
                usage_str = f"[red]{usage:.0f}%[/red]"
            elif usage >= 75:
                remaining_str = f"[yellow]{fmt_amount(remaining, commodity)}[/yellow]"
                usage_str = f"[yellow]{usage:.0f}%[/yellow]"
            else:
                remaining_str = f"[green]{fmt_amount(remaining, commodity)}[/green]"
                usage_str = f"[green]{usage:.0f}%[/green]"

            table.add_row(
                Text(rule.account),
                budget_str,
                actual_str,
                remaining_str,
                usage_str,
                key=rule.account,
            )

            # Budget alerts
            if (
                alert_threshold is not None
                and usage >= alert_threshold
                and rule.account not in self._alerted_accounts
            ):
                self._alerted_accounts.add(rule.account)
                self.notify(
                    f"{rule.account}: {usage:.0f}% of budget used",
                    severity="warning",
                    timeout=6,
                )

        # Render categorized groups first (sorted by category name)
        for cat in sorted(categorized):
            table.add_row(
                Text(f"\u2500\u2500 {cat} \u2500\u2500", style="dim bold"),
                "", "", "", "",
                key=f"__cat__{cat}",
            )
            for rule in categorized[cat]:
                _render_rule(rule)

        # Render uncategorized rules (no header when everything is uncategorized)
        if uncategorized and has_categories:
            table.add_row(
                Text("\u2500\u2500 Other \u2500\u2500", style="dim bold"),
                "", "", "", "",
                key="__cat__other__",
            )
        for rule in uncategorized:
            _render_rule(rule)

    def _get_selected_rule(self) -> BudgetRule | None:
        """Return the BudgetRule for the currently highlighted row.

        Returns ``None`` if the cursor is on a category header row.
        """
        table = self.query_one("#budget-table", DataTable)
        if table.row_count == 0:
            return None

        row_key, _ = table.coordinate_to_cell_key(table.cursor_coordinate)
        account = row_key.value if row_key else None
        if not account or account.startswith("__cat__"):
            return None

        for rule in self._rules:
            if rule.account == account:
                return rule
        return None

    # --- Actions ---

    def action_add(self) -> None:
        """Open the form to add a new budget rule."""
        from hledger_textual.budget import include_insert_plans
        from hledger_textual.screens.budget_form import BudgetFormScreen
        from hledger_textual.screens.directive_confirm import (
            confirm_directive_writes,
        )

        def on_save(result: BudgetRule | None) -> None:
            if result is None:
                return
            # The first rule creates budget.journal and inserts the include
            # line; preview those directive writes before touching anything.
            plans = include_insert_plans(self.journal_file)
            confirm_directive_writes(
                self,
                plans,
                "Budget rules live in budget.journal; hledger needs the "
                "include directive to see them.",
                on_ok=lambda: self._do_add(result),
            )

        self.app.push_screen(
            BudgetFormScreen(journal_file=self.journal_file),
            callback=on_save,
        )

    def action_edit(self) -> None:
        """Open the form to edit the selected budget rule."""
        rule = self._get_selected_rule()
        if not rule:
            return

        from hledger_textual.screens.budget_form import BudgetFormScreen

        old_account = rule.account

        def on_save(result: BudgetRule | None) -> None:
            if result is not None:
                self._do_update(old_account, result)

        self.app.push_screen(
            BudgetFormScreen(journal_file=self.journal_file, rule=rule),
            callback=on_save,
        )

    def action_delete(self) -> None:
        """Delete the selected budget rule (with confirmation)."""
        rule = self._get_selected_rule()
        if not rule:
            return

        from hledger_textual.screens.budget_delete_confirm import BudgetDeleteConfirmModal

        def on_confirm(confirmed: bool) -> None:
            if confirmed:
                self._do_delete(rule.account)

        self.app.push_screen(
            BudgetDeleteConfirmModal(rule),
            callback=on_confirm,
        )

    def action_refresh(self) -> None:
        """Reload budget data."""
        self._load_budget_data()
        self.notify("Refreshed", timeout=2)

    def action_filter(self) -> None:
        """Show/focus the filter input and hide period nav."""
        self.query_one("#period-nav").add_class("hidden")
        filter_bar = self.query_one(".filter-bar")
        filter_bar.add_class("visible")
        filter_input = self.query_one("#budget-filter-input", Input)
        filter_input.disabled = False
        filter_input.focus()

    def action_dismiss_filter(self) -> None:
        """Hide the filter input, restore period nav, and clear the filter."""
        filter_bar = self.query_one(".filter-bar")
        if filter_bar.has_class("visible"):
            filter_bar.remove_class("visible")
            filter_input = self.query_one("#budget-filter-input", Input)
            filter_input.value = ""
            filter_input.disabled = True
            self.filter_text = ""
            self.query_one("#period-nav").remove_class("hidden")
            self._update_table()
            self.query_one("#budget-table", DataTable).focus()

    def action_prev_month(self) -> None:
        """Navigate to the previous month."""
        self._shift_anchor(-1)

    def action_next_month(self) -> None:
        """Navigate to the next month."""
        self._shift_anchor(1)

    def action_today_month(self) -> None:
        """Jump to the current month."""
        self._alerted_accounts.clear()
        set_period(self, current_month_selection())
        self._load_budget_data()

    def action_go_to_period(self) -> None:
        """Open the period picker and jump to the chosen selection."""
        from hledger_textual.screens.period_picker import PeriodPickerModal

        stats = getattr(self.app, "journal_stats", None)

        def on_result(selection) -> None:
            if selection is not None:
                self._alerted_accounts.clear()
                set_period(self, selection)
                self._load_budget_data()

        self.app.push_screen(
            PeriodPickerModal(journal_stats=stats, current=get_period(self)),
            callback=on_result,
        )

    def _shift_anchor(self, months: int) -> None:
        """Move the shared period anchor by *months* and reload.

        Args:
            months: Number of months to shift (negative = backwards).
        """
        self._alerted_accounts.clear()
        set_period(self, shift_months(get_period(self), months))
        self._load_budget_data()

    def action_overview(self) -> None:
        """Open the multi-period budget overview screen."""
        from hledger_textual.screens.budget_overview import BudgetOverviewScreen

        self.app.push_screen(BudgetOverviewScreen(self.journal_file, self._rules))

    # --- Event handlers ---

    @on(PeriodNav.PrevMonth)
    def _on_period_nav_prev(self) -> None:
        """Step back when the previous arrow is clicked."""
        self.action_prev_month()

    @on(PeriodNav.NextMonth)
    def _on_period_nav_next(self) -> None:
        """Step forward when the next arrow is clicked."""
        self.action_next_month()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        """Handle toolbar button presses."""
        if event.button.id == "btn-budget-overview":
            self.action_overview()

    @on(Input.Changed, "#budget-filter-input")
    def on_filter_changed(self, event: Input.Changed) -> None:
        """Filter budget rules as the user types."""
        self.filter_text = event.value
        self._update_table()

    # --- Mutation helpers ---

    @work(thread=True)
    def _do_add(self, rule: BudgetRule) -> None:
        """Add a budget rule and reload."""
        self._run_mutation(
            lambda: add_budget_rule(self._budget_path, rule, self.journal_file),
            success_message="Budget rule added",
            error_cls=BudgetError,
            guard=self._budget_path,
            after=self._reload,
        )

    @work(thread=True)
    def _do_update(self, old_account: str, new_rule: BudgetRule) -> None:
        """Update a budget rule and reload."""
        self._run_mutation(
            lambda: update_budget_rule(
                self._budget_path, old_account, new_rule, self.journal_file
            ),
            success_message="Budget rule updated",
            error_cls=BudgetError,
            guard=self._budget_path,
            after=self._reload,
        )

    @work(thread=True)
    def _do_delete(self, account: str) -> None:
        """Delete a budget rule and reload."""
        self._run_mutation(
            lambda: delete_budget_rule(self._budget_path, account, self.journal_file),
            success_message="Budget rule deleted",
            error_cls=BudgetError,
            guard=self._budget_path,
            after=self._reload,
        )

    def get_export_data(self):
        """Return an ExportData with budget rows for export.

        Returns:
            An ExportData instance with Account, Budget, Actual, Remaining,
            and % Used columns.
        """
        from hledger_textual.export import ExportData

        actuals: dict[str, BudgetRow] = {
            row.account: row for row in self._budget_rows
        }

        def _row(rule):
            if self.filter_text and self.filter_text.lower() not in rule.account.lower():
                return None

            budget_amount = rule.amount.quantity
            commodity = rule.amount.commodity
            report_row = actuals.get(rule.account)

            actual_amount = report_row.actual if report_row else 0
            remaining = budget_amount - actual_amount
            usage = float(actual_amount / budget_amount * 100) if budget_amount else 0.0

            return [
                rule.account,
                fmt_amount(budget_amount, commodity),
                fmt_amount(actual_amount, commodity),
                fmt_amount(remaining, commodity),
                f"{usage:.0f}%",
            ]

        return ExportData.from_rows(
            f"Budget {self._period_label()}",
            ["Account", "Budget", "Actual", "Remaining", "% Used"],
            (row for rule in self._rules if (row := _row(rule)) is not None),
            "budget",
        )

    def _reload(self) -> None:
        """Reload budget data after a mutation."""
        self._load_budget_data()
