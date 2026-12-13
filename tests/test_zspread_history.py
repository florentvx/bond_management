import datetime as dt
from pathlib import Path

import pandas as pd
import pytest
from conftest import make_bond

from bond_management.scripts import zspread_history

FIXTURES = Path(__file__).parent / "fixtures"
TENOR_COLS = ["0.5y", "1y", "3y", "5y", "10y", "20y", "30y", "50y"]


class SerialPool:
    """Stand-in for ProcessPoolExecutor: runs map() in-process (offline tests)."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def map(self, fn, iterable):
        return map(fn, iterable)


@pytest.fixture
def feed():
    """The committed Friday-close feed."""
    return pd.read_csv(FIXTURES / "gilts_20261009.csv")


@pytest.fixture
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


@pytest.fixture
def history_file(tmp_path, feed):
    """Two trading days of synthetic history built from the committed feed."""
    base = feed[["isin", "tidm", "name", "clean_price", "dmo_yield_pct"]].rename(
        columns={"tidm": "ticker", "dmo_yield_pct": "yield_pct"}
    )
    frames = []
    for d in ("2026-10-08", "2026-10-09"):
        day = base.copy()
        day["date"] = d
        frames.append(day)
    path = tmp_path / "all_gilts_history.csv"
    pd.concat(frames, ignore_index=True).to_csv(path, index=False)
    return path


class TestCalibrateHistory:
    def test_writes_one_row_per_date(self, tmp_path, history_file, feed, inventory, monkeypatch):
        monkeypatch.setattr(zspread_history, "load_data", lambda: (feed, inventory))
        monkeypatch.setattr(zspread_history, "ProcessPoolExecutor", SerialPool)
        out = tmp_path / "zspread_history.csv"

        df = zspread_history.calibrate_history(history_path=history_file, out_file=out)

        assert out.exists()
        written = pd.read_csv(out)
        assert list(written["feed"]) == ["2026-10-08", "2026-10-09"]
        # Thursday close -> Friday settle; Friday close -> Monday settle
        assert list(written["settle"]) == ["2026-10-09", "2026-10-12"]
        assert list(df.columns) == ["feed", "settle", *TENOR_COLS]
        assert written[TENOR_COLS].notna().all().all()
        assert len(written) == 2

    def test_missing_history_file_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError, match="history --ticker all"):
            zspread_history.calibrate_history(
                history_path=tmp_path / "absent.csv",
                out_file=tmp_path / "out.csv",
            )

    def test_unfittable_date_is_skipped(self):
        args = ("2026-10-09", {"isin": ["GB00B3KJDS62"], "ticker": ["T39"]}, [])
        assert zspread_history.process_single_date(args) is None
