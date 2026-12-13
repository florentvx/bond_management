import datetime as dt
from pathlib import Path

import pandas as pd
import pytest
from conftest import make_bond

from bond_management.scripts import live_report

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def prices():
    """The committed Friday-close feed."""
    return pd.read_csv(FIXTURES / "gilts_20261009.csv")


@pytest.fixture(scope="module")
def inventory():
    """The committed inventory as conventional bonds (as in test_zspread)."""
    rows = pd.read_csv(FIXTURES / "inventory_20261008.csv")
    return [
        make_bond(
            isin=row.isin,
            name=row.name,
            dividend_dates=row.dividend_dates,
            redemption_date=dt.date.fromisoformat(row.redemption_date),
            first_issue_date=dt.date.fromisoformat(row.first_issue_date),
            ex_dividend_date=(
                dt.date.fromisoformat(row.ex_dividend_date)
                if row.ex_dividend_date
                else None
            ),
        )
        for row in rows.itertuples()
    ]


def test_report_is_one_self_contained_html(monkeypatch, tmp_path, prices, inventory):
    monkeypatch.setattr(live_report, "load_data", lambda: (prices, inventory))
    monkeypatch.setattr(live_report, "OUT_DIR", tmp_path)
    monkeypatch.setattr(
        pd.DataFrame, "to_clipboard", lambda self, **kw: pytest.fail("clipboard used")
    )

    path = live_report.main()

    assert path == tmp_path / "live_report_20261009.html"
    html = path.read_text(encoding="utf-8")
    assert "<h1>UK gilts - live report</h1>" in html
    assert "feed 09/10/2026 intraday snapshot" in html
    assert "settlement T+1 = 12/10/2026 (Monday)" in html
    assert "pillars:" in html
    assert "residuals: median" in html
    assert "lightest weights:" in html
    assert "data:image/png;base64," in html
    assert "T26A" in html  # the yield table carries every feed gilt
    assert "|diff| median" in html
    # the chart is written next to the page, ready to be re-embedded
    assert (tmp_path / "par_yield_curve_20261009.png").exists()


def test_render_writes_under_the_given_dir(monkeypatch, tmp_path, prices, inventory):
    path = live_report.render(prices, inventory, tmp_path)
    assert path.exists()
    assert path.parent == tmp_path
