"""Integration tests for the Transactions pane."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from hledger_textual.app import HledgerTuiApp
from hledger_textual.screens.move_confirm import MoveConfirmModal
from hledger_textual.screens.transaction_form import TransactionFormScreen
from hledger_textual.widgets.transactions_table import TransactionsTable
from tests.conftest import has_hledger, select_first_transaction, wait_until

pytestmark = pytest.mark.skipif(not has_hledger(), reason="hledger not installed")


async def _wait_until(pilot, condition) -> None:
    """Poll ``condition`` with a generous budget (see :func:`tests.conftest.wait_until`)."""
    await wait_until(pilot, condition)


@pytest.fixture
def txn_pane_journal(tmp_path: Path) -> Path:
    """A minimal journal with current-month transactions."""
    today = date.today()
    d1 = today.replace(day=1)
    d2 = today.replace(day=2)
    content = (
        f"{d1.isoformat()} * Grocery shopping\n"
        "    expenses:food              €40.80\n"
        "    assets:bank:checking\n"
        "\n"
        f"{d2.isoformat()} Salary\n"
        "    assets:bank:checking     €3000.00\n"
        "    income:salary\n"
    )
    journal = tmp_path / "test.journal"
    journal.write_text(content)
    return journal


@pytest.fixture
def txn_app(txn_pane_journal: Path) -> HledgerTuiApp:
    """Create an app instance for transactions pane testing."""
    return HledgerTuiApp(journal_file=txn_pane_journal)


class TestTodayMonth:
    """Tests for resetting the transactions pane to the current month."""

    async def test_today_resets_to_current_month(self, txn_app: HledgerTuiApp):
        """Resetting to today after navigating away returns to the current month."""
        async with txn_app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")  # switch to transactions tab
            await pilot.pause(delay=1.0)

            txn_table = txn_app.screen.query_one(TransactionsTable)
            original_month = txn_table.current_month

            # Navigate to previous month
            await pilot.press("left")
            await pilot.pause(delay=1.0)
            assert txn_table.current_month < original_month

            # Exercise the action directly to avoid a flaky key-dispatch path.
            txn_table.today_month()
            await pilot.pause(delay=1.0)
            assert txn_table.current_month == date.today().replace(day=1)

    async def test_today_updates_period_label(self, txn_app: HledgerTuiApp):
        """Resetting to today updates the period label to the current month name."""
        from textual.widgets import Static

        async with txn_app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=1.0)

            # Navigate away
            await pilot.press("left")
            await pilot.pause(delay=1.0)

            txn_table = txn_app.screen.query_one(TransactionsTable)

            # Exercise the action directly to avoid a flaky key-dispatch path.
            txn_table.today_month()
            await pilot.pause(delay=1.0)

            label = txn_table.query_one(".period-label", Static)
            expected = date.today().replace(day=1).strftime("%B %Y")
            assert str(label.content) == expected


_TODAY = date.today()
_D1 = _TODAY.replace(day=1)
_D2 = _TODAY.replace(day=2)
_D3 = _TODAY.replace(day=3)


@pytest.fixture
def txn3_journal(tmp_path: Path) -> Path:
    """Three current-month transactions for clone/move tests."""
    content = (
        f"{_D1.isoformat()} Salary\n"
        "    assets:bank:checking               €3000.00\n"
        "    income:salary\n"
        "\n"
        f"{_D2.isoformat()} Grocery shopping\n"
        "    expenses:food:groceries              €40.00\n"
        "    assets:bank:checking\n"
        "\n"
        f"{_D3.isoformat()} Office supplies\n"
        "    expenses:office                      €25.00\n"
        "    assets:bank:checking\n"
    )
    path = tmp_path / "test3.journal"
    path.write_text(content, encoding="utf-8")
    return path


@pytest.fixture
def empty_journal(tmp_path: Path) -> Path:
    path = tmp_path / "empty.journal"
    path.write_text("", encoding="utf-8")
    return path


@pytest.fixture
def app3(txn3_journal: Path) -> HledgerTuiApp:
    return HledgerTuiApp(journal_file=txn3_journal)


@pytest.fixture
def empty_app(empty_journal: Path) -> HledgerTuiApp:
    return HledgerTuiApp(journal_file=empty_journal)


class TestTransactionsPaneRender:
    """Pane mounts its TransactionsTable and shows correct month label."""

    async def test_pane_has_table(self, app3: HledgerTuiApp) -> None:
        async with app3.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            table = app3.query_one(TransactionsTable)
            assert table is not None

    async def test_period_label_is_current_month(self, app3: HledgerTuiApp) -> None:
        async with app3.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            table = app3.query_one(TransactionsTable)
            assert table._period_label() == _TODAY.strftime("%B %Y")


class TestTransactionsPaneMonthNav:
    """Left/right arrows navigate months."""

    async def test_prev_month_decrements(self, app3: HledgerTuiApp) -> None:
        async with app3.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            table = app3.query_one(TransactionsTable)
            initial = table.current_month
            await pilot.press("left")
            await pilot.pause(delay=0.3)
            assert table.current_month < initial

    async def test_next_month_increments(self, app3: HledgerTuiApp) -> None:
        async with app3.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            table = app3.query_one(TransactionsTable)
            initial = table.current_month
            await pilot.press("right")
            await pilot.pause(delay=0.3)
            assert table.current_month > initial

    async def test_navigation_keeps_working_after_empty_month(
        self, app3: HledgerTuiApp
    ) -> None:
        """Arrow keys still work after landing on a month with no transactions."""
        from hledger_textual.period import shift_months

        async with app3.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            initial = app3.period_selection

            await pilot.press("left")
            await pilot.pause(delay=0.5)
            assert app3.period_selection == shift_months(initial, -1)
            assert app3.focused is not None
            await pilot.press("right")
            await pilot.pause(delay=0.5)
            assert app3.period_selection == initial

            await pilot.press("right")
            await pilot.pause(delay=0.5)
            assert app3.period_selection == shift_months(initial, 1)
            assert app3.focused is not None
            await pilot.press("left")
            await pilot.pause(delay=0.5)
            assert app3.period_selection == initial


class TestTransactionsPaneClone:
    """'c' clones selected transaction or notifies when nothing selected."""

    async def test_clone_no_selection_stays_on_main(
        self, empty_app: HledgerTuiApp
    ) -> None:
        async with empty_app.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            await pilot.press("c")
            await pilot.pause(delay=0.5)
            assert not isinstance(empty_app.screen, TransactionFormScreen)

    async def test_clone_with_selection_opens_form(
        self, app3: HledgerTuiApp
    ) -> None:
        async with app3.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            await select_first_transaction(pilot, app3)
            await pilot.press("c")
            await _wait_until(
                pilot, lambda: isinstance(app3.screen, TransactionFormScreen)
            )
            assert isinstance(app3.screen, TransactionFormScreen)


class TestTransactionsPaneMove:
    """'m' opens MoveConfirmModal or notifies when nothing selected."""

    async def test_move_no_selection_stays_on_main(
        self, empty_app: HledgerTuiApp
    ) -> None:
        async with empty_app.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            await pilot.press("m")
            await pilot.pause(delay=0.5)
            assert not isinstance(empty_app.screen, MoveConfirmModal)

    async def test_move_with_selection_opens_modal(
        self, app3: HledgerTuiApp
    ) -> None:
        async with app3.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            await select_first_transaction(pilot, app3)
            await pilot.press("m")
            await _wait_until(pilot, lambda: isinstance(app3.screen, MoveConfirmModal))
            assert isinstance(app3.screen, MoveConfirmModal)

    async def test_move_cancel_dismisses_modal(self, app3: HledgerTuiApp) -> None:
        async with app3.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            await select_first_transaction(pilot, app3)
            await pilot.press("m")
            await _wait_until(pilot, lambda: isinstance(app3.screen, MoveConfirmModal))
            assert isinstance(app3.screen, MoveConfirmModal)
            await pilot.press("escape")
            await pilot.pause(delay=0.3)
            assert not isinstance(app3.screen, MoveConfirmModal)


class TestTransactionsPaneFilter:
    """'/' enables the search input; escape disables it."""

    async def test_slash_enables_search_input(self, app3: HledgerTuiApp) -> None:
        from textual.widgets import Input

        async with app3.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            search = app3.query_one("#txn-search-input", Input)
            assert search.disabled
            await pilot.press("/")
            await pilot.pause(delay=0.3)
            assert not search.disabled

    async def test_escape_disables_search_input(self, app3: HledgerTuiApp) -> None:
        from textual.widgets import Input

        async with app3.run_test(size=(120, 60)) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await pilot.pause(delay=0.5)
            await pilot.press("/")
            await pilot.pause(delay=0.3)
            search = app3.query_one("#txn-search-input", Input)
            assert not search.disabled
            await pilot.press("escape")
            await pilot.pause(delay=0.3)
            assert search.disabled


class TestTransactionsSummaryCommodity:
    """The summary cards must use the same resolved commodity as the other panes."""

    async def test_summary_uses_resolved_commodity(
        self, txn_app: HledgerTuiApp, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """resolve_default_commodity's value reaches load_period_summary."""
        from decimal import Decimal

        from hledger_textual.models import PeriodSummary

        monkeypatch.setattr(
            "hledger_textual.widgets.transactions_pane.resolve_default_commodity",
            lambda _file: "€",
        )
        seen: list[dict] = []

        def spy(*args, **kwargs):
            seen.append({"args": args, "kwargs": kwargs})
            return PeriodSummary(
                income=Decimal("0"),
                expenses=Decimal("0"),
                commodity="€",
            )

        monkeypatch.setattr(
            "hledger_textual.widgets.transactions_pane.load_period_summary", spy
        )

        async with txn_app.run_test() as pilot:
            await pilot.pause()
            await pilot.press("3")
            await _wait_until(pilot, lambda: len(seen) >= 1)

        assert seen, "load_period_summary was not called"
        assert seen[-1]["kwargs"].get("commodity") == "€"


class TestDoImportPartialFailure:
    """_do_import partial failure: count-notify + JournalChanged only-on-success."""

    def _txns(self):
        from decimal import Decimal

        from hledger_textual.models import Amount, Posting, Transaction

        def _txn(desc: str) -> Transaction:
            return Transaction(
                index=0,
                date=date.today().isoformat(),
                description=desc,
                postings=[
                    Posting(
                        account="expenses:test",
                        amounts=[Amount(commodity="€", quantity=Decimal("1.00"))],
                    ),
                    Posting(account="assets:bank:checking", amounts=[]),
                ],
            )

        return _txn("import one"), _txn("import two")

    async def test_partial_failure_notifies_count_and_stops(
        self, txn_app: HledgerTuiApp
    ) -> None:
        """First import ok, second fails: 'Imported 1' + failure toast."""
        from unittest.mock import patch

        from hledger_textual.journal import JournalError
        from hledger_textual.widgets.transactions_pane import TransactionsPane

        from tests.conftest import wait_until as _wait

        txn1, txn2 = self._txns()
        calls = []

        def _append(_file, txn):
            calls.append(txn.description)
            if txn.description == "import two":
                raise JournalError("boom")

        async with txn_app.run_test(notifications=True) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await _wait_until(pilot, lambda: bool(txn_app.query(TransactionsPane)))
            pane = txn_app.query_one(TransactionsPane)
            with patch(
                "hledger_textual.journal.append_transaction", side_effect=_append
            ):
                pane._do_import([txn1, txn2])
                await _wait(
                    pilot,
                    lambda: any(
                        "Import failed at transaction 2" in str(n.message)
                        for n in txn_app._notifications
                    ),
                    timeout=15.0,
                )
            messages = [str(n.message) for n in txn_app._notifications]
            assert any("Imported 1 transaction" in m for m in messages), messages
            assert calls == ["import one", "import two"]

    async def test_total_failure_has_no_success_toast(
        self, txn_app: HledgerTuiApp
    ) -> None:
        """Failure on the first transaction: error toast, no 'Imported' toast."""
        from unittest.mock import patch

        from hledger_textual.journal import JournalError
        from hledger_textual.widgets.transactions_pane import TransactionsPane

        from tests.conftest import wait_until as _wait

        txn1, txn2 = self._txns()

        async with txn_app.run_test(notifications=True) as pilot:
            await pilot.pause()
            await pilot.press("3")
            await _wait_until(pilot, lambda: bool(txn_app.query(TransactionsPane)))
            pane = txn_app.query_one(TransactionsPane)
            with patch(
                "hledger_textual.journal.append_transaction",
                side_effect=JournalError("boom"),
            ):
                pane._do_import([txn1, txn2])
                await _wait(
                    pilot,
                    lambda: any(
                        "Import failed at transaction 1" in str(n.message)
                        for n in txn_app._notifications
                    ),
                    timeout=15.0,
                )
            messages = [str(n.message) for n in txn_app._notifications]
            assert not any(m.startswith("Imported") for m in messages), messages
