import datetime as dt
from pathlib import Path

import pandas as pd
import pytest
from conftest import make_bond

from bond_management.core.dates import next_business_day
from bond_management.scripts.yield_table import build_table, diff_stats

FIXTURES = Path(__file__).parent / "fixtures"
SETTLE = next_business_day(dt.date(2026, 10, 9))  # the fixtures' Friday close, T+1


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


class TestBuildTable:
    def test_skips_a_gilt_missing_from_the_inventory(self, capsys):
        prices = pd.DataFrame(
            [
                {
                    "name": "Missing Gilt",
                    "tidm": "TMISS",
                    "isin": "GBMISS000001",
                    "coupon_pct": 4.0,
                    "matures": "2030-01-01",
                    "clean_price": 100.0,
                    "dmo_yield_pct": 4.0,
                }
            ]
        )
        df = build_table(prices, [], SETTLE)
        assert df.empty
        out = capsys.readouterr().out
        assert "skipping GBMISS000001 (Missing Gilt): missing from DMO inventory" in out

    def test_columns_sorted_by_maturity(self, prices, inventory):
        df = build_table(prices, inventory, SETTLE)
        assert list(df.columns) == [
            "name",
            "tidm",
            "matures",
            "coupon_%",
            "clean_price",
            "dmo_yld_%",
            "recalc_yld_%",
            "diff_bp",
        ]
        assert df["matures"].is_monotonic_increasing
        assert len(df) == len(prices)  # every fixture gilt is in the inventory
        assert df["diff_bp"].abs().max() < 5  # engine vs the feed's DMO yield

    def test_the_recalc_yield_reprices_the_clean_price(self, prices, inventory):
        df = build_table(prices, inventory, SETTLE)
        # diff_bp = engine yield minus the feed's DMO yield, in bp
        assert (
            df["diff_bp"] - (df["recalc_yld_%"] - df["dmo_yld_%"]) * 100
        ).abs().max() < 1e-9


class TestDiffStats:
    def test_median_max_counts_and_worst(self):
        df = pd.DataFrame(
            {
                "name": ["A", "B", "C", "D", "E"],
                "matures": ["2030-01-01"] * 5,
                "diff_bp": [0.1, -0.2, 0.3, -4.0, 10.0],
            }
        )
        stats = diff_stats(df)
        assert stats["median"] == pytest.approx(0.3)
        assert stats["max"] == pytest.approx(10.0)
        assert stats["within_0_5"] == 3
        assert stats["within_2"] == 3
        assert [w[0] for w in stats["worst"]] == ["E", "D", "C", "B"]
