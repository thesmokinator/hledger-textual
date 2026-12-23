"""Integration tests for the Textual app."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from textual.widgets import DataTable

from hledger_textual.app import HledgerTuiApp
from hledger_textual.hledger import load_transactions
from tests.conftest import has_hledger, select_first_transaction, wait_until

pytestmark = pytest.mark.skipif(not has_hledger(), reason="hledger not installed")


def _txn_rows(app) -> int:
    """Row count of the transactions table, or -1 while it is not mounted yet."""
    try:
        return app.screen.query_one("#transactions-table", DataTable).row_count
    except Exception:
        return -1


@pytest.fixture
def app_journal(tmp_path: Path) -> Path:
    """A temporary journal with current-month dates for app testing.

    Uses dates within the current month so that the default "thismonth"
    period filter always shows all three transactions.
    """
    today = date.today()
    # Use today for all dates so they are always in the past, avoiding the
    # "Scheduled" separator row that _update_table adds for future dates.
    d = today.isoformat()

    content = (
        "; Test journal for app integration tests\n"
        "\n"
        f"{d} * (INV-001) Grocery shopping  ; weekly groceries\n"
        "    expenses:food:groceries              €40.80\n"
        "    assets:bank:checking\n"
        "\n"
        f"{d} Salary\n"
        "    assets:bank:checking               €3000.00\n"
        "    income:salary\n"
        "\n"
        f"{d} ! Office supplies  ; for home office\n"
        "    expenses:office                      €25.00\n"
        "    expenses:shipping                    €10.00\n"
        "    assets:bank:checking\n"
    )
    dest = tmp_path / "app_test.journal"
    dest.write_text(content)
    return dest


@pytest.fixture
def app(app_journal: Path) -> HledgerTuiApp:
    """Create an app instance with the test journal."""
    return HledgerTuiApp(journal_file=app_journal)


class TestAppStartup:
    """Tests for application startup."""

    async def test_app_starts_on_summary(self, app: HledgerTuiApp):
        """The app opens on the Summary tab by default."""
        from textual.widgets import ContentSwitcher

        async with app.run_test() as pilot:
            await pilot.pause()
            switcher = app.screen.query_one("#content-switcher", ContentSwitcher)
            assert switcher.current == "summary"

    async def test_switch_to_transactions_shows_table(self, app: HledgerTuiApp):
        """Switching to Transactions shows the data table with rows."""
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await wait_until(pilot, lambda: _txn_rows(app) == 3)
            table = app.screen.query_one("#transactions-table")
            assert table.row_count == 3

    async def test_navigation_tab_labels_keep_a_content_line(self, app: HledgerTuiApp):
        """Every navigation tab keeps a one-line content box, so its label paints.

        Regression guard for #320/#326: adding a border to ``Tab`` (fixed
        ``height: 1``) collapsed the content box to height 0 and hid the labels.
        """
        from textual.widgets import Tab, Tabs

        async with app.run_test() as pilot:
            await pilot.pause()
            tabs = app.screen.query_one("#nav-tabs", Tabs)
            tab_widgets = list(tabs.query(Tab))
            assert tab_widgets
            for tab in tab_widgets:
                assert tab.size.height >= 1, f"tab {tab.label!r} has no content line"
                assert str(tab.label).strip()

    async def test_navigation_tabs_fill_the_full_width(self, app: HledgerTuiApp):
        """The navigation tabs share the whole bar width evenly."""
        from textual.widgets import Tab, Tabs

        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            tabs = app.screen.query_one("#nav-tabs", Tabs)
            tab_widgets = list(tabs.query(Tab))
            widths = {tab.region.width for tab in tab_widgets}
            assert len(widths) == 1, f"tabs have unequal widths: {widths}"
            assert sum(tab.region.width for tab in tab_widgets) == tabs.region.width

    async def test_quit_key(self, app: HledgerTuiApp):
        """Quitting with 'q' closes the app."""
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("q")


class TestFilter:
    """Tests for the filter functionality."""

    async def test_filter_shows_input(self, app: HledgerTuiApp):
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            await pilot.press("slash")
            from hledger_textual.widgets.transactions_table import TransactionsTable
            txn_table = app.screen.query_one(TransactionsTable)
            filter_bar = txn_table.query_one(".filter-bar")
            assert filter_bar.has_class("visible")

    async def test_search_narrows_results(self, app: HledgerTuiApp):
        """Searching with hledger query narrows results."""
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            await pilot.press("slash")
            search_input = app.screen.query_one("#txn-search-input")
            search_input.value = "desc:Grocery"
            await pilot.press("enter")
            await wait_until(pilot, lambda: _txn_rows(app) == 1)
            table = app.screen.query_one("#transactions-table")
            assert table.row_count == 1

    async def test_escape_clears_search(self, app: HledgerTuiApp):
        """Pressing escape clears the search and restores all results."""
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            await pilot.press("slash")
            search_input = app.screen.query_one("#txn-search-input")
            search_input.value = "desc:Grocery"
            await pilot.press("enter")
            await wait_until(pilot, lambda: _txn_rows(app) == 1)
            await pilot.press("escape")
            await wait_until(pilot, lambda: _txn_rows(app) == 3)
            table = app.screen.query_one("#transactions-table")
            assert table.row_count == 3

    async def test_search_by_account(self, app: HledgerTuiApp):
        """Searching with acct: query filters by account."""
        from textual.widgets import Input

        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            from hledger_textual.widgets.transactions_table import TransactionsTable
            txn_table = app.screen.query_one(TransactionsTable)
            txn_table.show_filter()
            await pilot.pause()
            search_input = txn_table.query_one("#txn-search-input", Input)
            search_input.focus()
            search_input.value = "acct:office"
            await pilot.press("enter")
            await wait_until(pilot, lambda: _txn_rows(app) == 1)
            table = app.screen.query_one("#transactions-table")
            assert table.row_count == 1


class TestRefresh:
    """Tests for the refresh functionality."""

    async def test_refresh_reloads(self, app: HledgerTuiApp):
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await wait_until(pilot, lambda: _txn_rows(app) == 3)
            table = app.screen.query_one("#transactions-table")
            assert table.row_count == 3
            await pilot.press("r")
            await wait_until(pilot, lambda: _txn_rows(app) == 3)
            assert table.row_count == 3


class TestDelete:
    """Tests for the delete flow."""

    async def _wait_for_delete_modal(self, app: HledgerTuiApp, pilot):
        """Wait for the delete confirmation modal to become active."""
        from hledger_textual.screens.delete_confirm import DeleteConfirmModal

        await wait_until(pilot, lambda: isinstance(app.screen, DeleteConfirmModal))
        assert isinstance(app.screen, DeleteConfirmModal)
        return app.screen

    async def test_delete_shows_modal(self, app: HledgerTuiApp):
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await select_first_transaction(pilot, app)
            await pilot.press("d")
            await self._wait_for_delete_modal(app, pilot)

    async def test_delete_cancel(self, app: HledgerTuiApp):
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await select_first_transaction(pilot, app)
            await pilot.press("d")
            await self._wait_for_delete_modal(app, pilot)
            await pilot.press("escape")
            await wait_until(pilot, lambda: _txn_rows(app) == 3)
            table = app.screen.query_one("#transactions-table")
            assert table.row_count == 3

    async def test_delete_confirm(self, app: HledgerTuiApp, app_journal: Path):
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await select_first_transaction(pilot, app)
            await pilot.press("d")
            await self._wait_for_delete_modal(app, pilot)
            delete_btn = app.screen.query_one("#btn-delete")
            await pilot.click(delete_btn)
            await wait_until(
                pilot, lambda: len(load_transactions(app_journal)) == 2
            )
            txns = load_transactions(app_journal)
            assert len(txns) == 2


class TestGitSync:
    """Tests for the git sync action."""

    async def test_git_sync_not_a_repo(self, app: HledgerTuiApp, monkeypatch):
        """Pressing s when not in a git repo shows a warning notification."""
        from hledger_textual.sync import GitSyncBackend

        backend = GitSyncBackend(app.journal_file)
        monkeypatch.setattr(backend, "is_available", lambda: False)
        app._sync_backend = backend
        async with app.run_test(notifications=True) as pilot:
            await pilot.pause()
            await pilot.press("s")
            await wait_until(
                pilot,
                lambda: any(
                    "Git is not available" in str(n.message)
                    for n in app._notifications
                ),
            )
            assert any(
                "Git is not available" in str(n.message)
                for n in app._notifications
            )

    async def test_git_sync_shows_confirm_dialog(
        self, app: HledgerTuiApp, monkeypatch
    ):
        """Pressing s in a git repo opens the confirmation dialog."""
        from hledger_textual.screens.sync_confirm import SyncConfirmModal
        from hledger_textual.sync import GitSyncBackend

        backend = GitSyncBackend(app.journal_file)
        monkeypatch.setattr(backend, "is_available", lambda: True)
        app._sync_backend = backend
        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("s")
            await wait_until(pilot, lambda: isinstance(app.screen, SyncConfirmModal))
            assert isinstance(app.screen, SyncConfirmModal)

    async def test_git_sync_cancel(self, app: HledgerTuiApp, monkeypatch):
        """Cancelling the dialog does not run git_sync."""
        from hledger_textual.sync import GitSyncBackend

        backend = GitSyncBackend(app.journal_file)
        monkeypatch.setattr(backend, "is_available", lambda: True)
        sync_called = False

        def _track(action, journal_file):
            nonlocal sync_called
            sync_called = True
            return "ok"

        monkeypatch.setattr(backend, "run", _track)
        app._sync_backend = backend
        async with app.run_test(notifications=True) as pilot:
            await pilot.pause()
            await pilot.press("s")
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause(delay=0.5)
            assert not sync_called

    async def test_git_sync_confirm_success(
        self, app: HledgerTuiApp, monkeypatch
    ):
        """Confirming sync runs backend and shows success notification."""
        from hledger_textual.sync import GitSyncBackend

        backend = GitSyncBackend(app.journal_file)
        monkeypatch.setattr(backend, "is_available", lambda: True)
        monkeypatch.setattr(
            backend, "run",
            lambda action, jf: "Committed and pushed successfully",
        )
        app._sync_backend = backend
        async with app.run_test(notifications=True) as pilot:
            await pilot.pause()
            await pilot.press("s")
            await pilot.pause()
            sync_btn = app.screen.query_one("#btn-sync-sync")
            await pilot.click(sync_btn)
            await wait_until(
                pilot,
                lambda: any(
                    "Committed and pushed" in str(n.message)
                    for n in app._notifications
                ),
            )
            assert any(
                "Committed and pushed" in str(n.message)
                for n in app._notifications
            )

    async def test_git_sync_confirm_error(
        self, app: HledgerTuiApp, monkeypatch
    ):
        """SyncError during sync shows an error notification."""
        from hledger_textual.sync import GitSyncBackend, SyncError

        backend = GitSyncBackend(app.journal_file)
        monkeypatch.setattr(backend, "is_available", lambda: True)

        def _raise(action, journal_file):
            raise SyncError("push failed")

        monkeypatch.setattr(backend, "run", _raise)
        app._sync_backend = backend
        async with app.run_test(notifications=True) as pilot:
            await pilot.pause()
            await pilot.press("s")
            await pilot.pause()
            sync_btn = app.screen.query_one("#btn-sync-sync")
            await pilot.click(sync_btn)
            await wait_until(
                pilot,
                lambda: any(
                    "push failed" in str(n.message)
                    for n in app._notifications
                ),
            )
            assert any(
                "push failed" in str(n.message)
                for n in app._notifications
            )


class TestTabNavigation:
    """Tests for keyboard number shortcuts that switch sections."""

    async def test_number_keys_switch_sections(self, app: HledgerTuiApp):
        """Pressing 1-6 switches to the corresponding section."""
        from textual.widgets import ContentSwitcher

        async with app.run_test() as pilot:
            await pilot.pause()
            sections = [
                ("1", "summary"),
                ("2", "accounts"),
                ("3", "transactions"),
                ("4", "budget"),
                ("5", "recurring"),
                ("6", "reports"),
            ]
            for key, expected in sections:
                await pilot.press(key)
                await pilot.pause()
                switcher = app.screen.query_one(
                    "#content-switcher", ContentSwitcher
                )
                assert switcher.current == expected

    async def test_tabs_follow_default_order_with_new_labels(
        self, app: HledgerTuiApp
    ):
        """Tabs render positionally numbered with the new labels."""
        from textual.widgets import Tabs

        async with app.run_test() as pilot:
            await pilot.pause()
            tabs = app.screen.query_one("#nav-tabs", Tabs)
            labels = [str(tab.label) for tab in tabs.query("_NavTab")]
            assert labels == [
                "1. Summary",
                "2. Accounts",
                "3. Transactions",
                "4. Budget",
                "5. Recurring Txns",
                "6. Reports",
            ]

    async def test_custom_tab_order_remaps_tabs_and_keys(
        self, app_journal: Path, monkeypatch
    ):
        """tab_order from config reorders tabs and remaps number keys."""
        from textual.widgets import ContentSwitcher, Tabs

        monkeypatch.setattr(
            "hledger_textual.app.load_tab_order",
            lambda: ["reports", "summary"],
        )
        custom = HledgerTuiApp(journal_file=app_journal)
        assert custom._tab_order == [
            "reports",
            "summary",
            "accounts",
            "transactions",
            "budget",
            "recurring",
        ]
        async with custom.run_test() as pilot:
            await pilot.pause()
            tabs = custom.screen.query_one("#nav-tabs", Tabs)
            labels = [str(tab.label) for tab in tabs.query("_NavTab")]
            assert labels[0] == "1. Reports"
            assert labels[1] == "2. Summary"
            await pilot.press("1")
            await pilot.pause()
            switcher = custom.screen.query_one(
                "#content-switcher", ContentSwitcher
            )
            assert switcher.current == "reports"

    async def test_footer_updates_on_switch(self, app: HledgerTuiApp):
        """Footer help text updates when switching sections."""
        from textual.widgets import Static

        async with app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            footer = app.screen.query_one("#footer-bar", Static)
            rendered = str(footer.content)
            assert "Add" in rendered
            assert "Search" in rendered

    async def test_help_in_all_footers(self, app: HledgerTuiApp):
        """[?] Help appears in the footer of every tab."""
        from textual.widgets import Static

        async with app.run_test() as pilot:
            for key in ("1", "2", "3", "4", "5", "6"):
                await pilot.press(key)
                await pilot.pause()
                footer = app.screen.query_one("#footer-bar", Static)
                rendered = str(footer.content)
                assert "Help" in rendered, f"Help missing in tab {key}"


class TestStartupPreloading:
    """Non-visible panes defer their first hledger load (issue #162)."""

    def test_non_visible_loads_are_queued(self, app_journal: Path):
        """Loaders queue until the Summary reports ready."""
        app = HledgerTuiApp(journal_file=app_journal)
        called: list[str] = []

        app.request_initial_load("accounts", lambda: called.append("accounts"))
        app.request_initial_load("budget", lambda: called.append("budget"))
        assert called == []
        assert [section for section, _ in app._deferred_loads] == [
            "accounts",
            "budget",
        ]

        app.request_initial_load("summary", lambda: called.append("summary"))
        assert called == ["summary"]

        app._start_deferred_loads()
        assert called == ["summary", "accounts", "budget"]
        assert app._deferred_loads == []

        # After startup, new loads run immediately.
        app.request_initial_load("reports", lambda: called.append("reports"))
        assert called[-1] == "reports"

    def test_flush_starts_only_the_requested_section(self, app_journal: Path):
        """Switching to a tab early starts just that tab's queued loads."""
        app = HledgerTuiApp(journal_file=app_journal)
        called: list[str] = []

        app.request_initial_load("accounts", lambda: called.append("accounts"))
        app.request_initial_load("reports", lambda: called.append("reports"))
        app._flush_deferred_section("accounts")
        assert called == ["accounts"]
        assert [section for section, _ in app._deferred_loads] == ["reports"]

    async def test_startup_writes_nothing(self, tmp_path: Path):
        """Launching the app never creates budget/recurring files or includes (issue #270)."""
        from tests.conftest import wait_until

        journal = tmp_path / "j.journal"
        journal.write_text("2026-01-01 * x\n    a  €1\n    b\n")
        before = journal.read_bytes()

        app = HledgerTuiApp(journal_file=journal)
        async with app.run_test() as pilot:
            await wait_until(pilot, lambda: app.journal_stats is not None)
            await pilot.pause(delay=0.5)
            assert journal.read_bytes() == before
            assert not (tmp_path / "budget.journal").exists()
            assert not (tmp_path / "recurring.journal").exists()
            assert "include" not in journal.read_text()
