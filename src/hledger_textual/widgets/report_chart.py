"""Chart widget for the Reports pane using textual-plotext."""

from __future__ import annotations

from textual.color import Color
from textual.theme import Theme
from textual_plotext import PlotextPlot

from hledger_textual.hledger import _parse_budget_amount
from hledger_textual.models import ReportData


#: Palette used when the active theme cannot be resolved (e.g. an
#: unregistered theme name).  Plotext accepts RGB tuples, so theme colors
#: are passed through exactly instead of being approximated by names.
_FALLBACK_COLORS: dict[str, tuple[int, int, int]] = {
    "income": (0, 128, 0),
    "expenses": (220, 20, 60),
    "balance": (30, 90, 200),
}


def theme_plot_color(hex_color: str) -> tuple[int, int, int]:
    """Convert a theme color to the RGB tuple plotext accepts.

    Args:
        hex_color: A color string understood by Textual (e.g. ``"#F5C2E7"``).

    Returns:
        The ``(r, g, b)`` components.
    """
    color = Color.parse(hex_color)
    return (color.r, color.g, color.b)


def chart_colors(theme: Theme) -> dict[str, tuple[int, int, int]]:
    """Map a Textual theme onto the chart palette.

    Args:
        theme: The active Textual theme.

    Returns:
        RGB colors for ``income`` (success), ``expenses`` (error) and
        ``balance`` (accent).
    """
    return {
        "income": theme_plot_color(theme.success),
        "expenses": theme_plot_color(theme.error),
        "balance": theme_plot_color(theme.accent),
    }


def parse_report_amount(s: str) -> float:
    """Parse a report amount string like ``-€40.80`` into a float.

    Handles the sign-before-commodity format produced by hledger IS/BS/CF
    CSV output.  Delegates to :func:`_parse_budget_amount` for the core
    parsing after stripping any leading minus sign.

    Args:
        s: The amount string from hledger CSV output.

    Returns:
        The parsed amount as a float.  Returns ``0.0`` for empty or
        unparseable values.
    """
    s = s.strip()
    if not s:
        return 0.0

    negate = False
    if s.startswith("-"):
        negate = True
        s = s[1:]

    qty, _ = _parse_budget_amount(s)
    result = float(qty)
    return -result if negate else result


def extract_chart_data(data: ReportData, report_type: str) -> dict:
    """Extract numeric chart data from a :class:`ReportData`.

    Args:
        data: The parsed report data.
        report_type: One of ``"is"``, ``"bs"``, or ``"cf"``.

    Returns:
        A dict with chart-specific keys:

        - **IS**: ``labels``, ``income``, ``expenses``, ``net``
        - **BS**: ``labels``, ``totals``
        - **CF**: ``labels``, ``net``

        Returns an empty dict if the data is insufficient.
    """
    if not data or not data.period_headers or not data.rows:
        return {}

    labels = list(data.period_headers)
    n_periods = len(labels)

    if report_type == "is":
        income = [0.0] * n_periods
        expenses = [0.0] * n_periods
        net = [0.0] * n_periods

        current_section = ""
        for row in data.rows:
            if row.is_section_header:
                current_section = row.account.lower()
                continue

            if row.is_total and row.account.lower().startswith("net:"):
                for i, amt in enumerate(row.amounts[:n_periods]):
                    net[i] = parse_report_amount(amt)
                continue

            # Skip other totals
            if row.is_total:
                continue

            # Accumulate into the right section
            for i, amt in enumerate(row.amounts[:n_periods]):
                val = parse_report_amount(amt)
                if "revenue" in current_section or "income" in current_section:
                    income[i] += val
                elif "expense" in current_section:
                    expenses[i] += val

        return {"labels": labels, "income": income, "expenses": expenses, "net": net}

    if report_type == "bs":
        totals = [0.0] * n_periods
        for row in data.rows:
            if row.is_total and row.account.lower().startswith("total:"):
                for i, amt in enumerate(row.amounts[:n_periods]):
                    totals[i] = parse_report_amount(amt)
                break
        return {"labels": labels, "totals": totals}

    if report_type == "cf":
        net = [0.0] * n_periods
        for row in data.rows:
            label = row.account.lower()
            if row.is_total and (
                label.startswith("net:") or label.startswith("total:")
            ):
                for i, amt in enumerate(row.amounts[:n_periods]):
                    net[i] = parse_report_amount(amt)
                break
        return {"labels": labels, "net": net}

    return {}


class ReportChart(PlotextPlot):
    """Chart widget that renders bar charts for financial reports."""

    def colors(self) -> dict[str, tuple[int, int, int]]:
        """Return the chart palette derived from the active app theme.

        Falls back to a fixed palette if the active theme name is not
        registered with the app.
        """
        try:
            theme = self.app.get_theme(self.app.theme)
        except KeyError:
            return dict(_FALLBACK_COLORS)
        return chart_colors(theme)

    def replot(self, chart_data: dict, report_type: str) -> None:
        """Clear and redraw the chart with new data.

        Args:
            chart_data: Data dict from :func:`extract_chart_data`.
            report_type: One of ``"is"``, ``"bs"``, or ``"cf"``.
        """
        plt = self.plt
        plt.clear_figure()
        plt.theme("clear")

        if not chart_data or "labels" not in chart_data:
            return

        labels = chart_data["labels"]
        colors = self.colors()

        if report_type == "is":
            income = chart_data.get("income", [])
            expenses = chart_data.get("expenses", [])
            plt.multiple_bar(
                labels,
                [income, expenses],
                labels=["Income", "Expenses"],
                color=[colors["income"], colors["expenses"]],
            )
            plt.title("Income vs Expenses")

        elif report_type == "bs":
            totals = chart_data.get("totals", [])
            plt.bar(labels, totals, color=colors["balance"])
            plt.title("Total Balance")

        elif report_type == "cf":
            net = chart_data.get("net", [])
            bar_colors = [
                colors["income"] if v >= 0 else colors["expenses"] for v in net
            ]
            plt.bar(labels, net, color=bar_colors)
            plt.title("Net Cash Flow")

        self.refresh()
