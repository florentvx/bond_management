import datetime as dt
from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import pytest
from conftest import make_bond

from bond_management.scripts import historical_report, zspread_history

FIXTURES = Path(__file__).parent / "fixtures"
TENOR_COLS = ["0.5y", "1y", "3y", "5y", "10y", "20y", "30y", "50y"]
ANALYSIS_START = historical_report.ANALYSIS_START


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


def write_history(path, dates, feed):
    """A history CSV built from the committed feed: one block of rows per date."""
    base = feed[["isin", "tidm", "name", "clean_price", "dmo_yield_pct"]].rename(
        columns={"tidm": "ticker", "dmo_yield_pct": "yield_pct"}
    )
    frames = []
    for d in dates:
        day = base.copy()
        day["date"] = d
        frames.append(day)
    path.parent.mkdir(parents=True, exist_ok=True)
    pd.concat(frames, ignore_index=True).to_csv(path, index=False)
    return path


@pytest.fixture
def history_path(tmp_path):
    return tmp_path / "history" / "all_gilts_history.csv"


def patch_paths(monkeypatch, tmp_path, history_path):
    """Repoint every screens/ constant at tmp_path (they are absolute)."""
    monkeypatch.setattr(historical_report, "SCREENS_DIR", tmp_path)
    monkeypatch.setattr(historical_report, "HISTORY_PATH", history_path)
    monkeypatch.setattr(historical_report, "ZSPREAD_OUT", tmp_path / "zspread_history.csv")
    monkeypatch.setattr(
        historical_report, "EVOLUTION_PNG", tmp_path / "yield_curve_evolution.png"
    )


def patch_calibration(monkeypatch, feed, inventory):
    """Offline z-spread calibration: the committed fixtures, no process pool."""
    monkeypatch.setattr(zspread_history, "load_data", lambda: (feed, inventory))
    monkeypatch.setattr(zspread_history, "ProcessPoolExecutor", SerialPool)


class TestEnsureHistory:
    @pytest.fixture(autouse=True)
    def _point_at_tmp(self, monkeypatch, history_path):
        monkeypatch.setattr(historical_report, "HISTORY_PATH", history_path)

    def test_absent_file_fetches_everything(self, monkeypatch, tmp_path, history_path, feed):
        calls = []

        def fetch(ticker, start_date="2026-01-01", end_date=None, test=False, out_dir=None):
            calls.append((ticker, start_date, out_dir))
            write_history(out_dir / "all_gilts_history.csv", ["2026-10-09"], feed)
            return pd.DataFrame()

        monkeypatch.setattr(historical_report, "fetch_all_historical_prices", fetch)
        monkeypatch.setattr(historical_report, "feed_date", lambda: dt.date(2026, 10, 12))

        assert historical_report.ensure_history() == history_path
        assert calls == [("all", "2026-01-01", history_path.parent)]
        assert history_path.exists()

    def test_stale_file_fetches_from_the_day_after(self, monkeypatch, tmp_path, history_path, feed):
        write_history(history_path, ["2026-10-08", "2026-10-09"], feed)
        monkeypatch.setattr(historical_report, "feed_date", lambda: dt.date(2026, 10, 12))
        calls = []
        monkeypatch.setattr(
            historical_report,
            "fetch_all_historical_prices",
            lambda **kw: calls.append(kw),
        )

        assert historical_report.ensure_history() == history_path
        assert calls[0]["start_date"] == "2026-10-10"
        assert calls[0]["ticker"] == "all"
        assert calls[0]["out_dir"] == history_path.parent

    def test_fresh_file_never_fetches(self, monkeypatch, tmp_path, history_path, feed):
        write_history(history_path, ["2026-10-09"], feed)
        monkeypatch.setattr(historical_report, "feed_date", lambda: dt.date(2026, 10, 9))
        monkeypatch.setattr(
            historical_report,
            "fetch_all_historical_prices",
            lambda **kw: pytest.fail("a fresh history must not be fetched"),
        )

        assert historical_report.ensure_history() == history_path

    def test_no_fetch_never_touches_the_network(self, monkeypatch, history_path):
        monkeypatch.setattr(
            historical_report,
            "fetch_all_historical_prices",
            lambda **kw: pytest.fail("--no-fetch must not fetch"),
        )
        assert historical_report.ensure_history(no_fetch=True) == history_path
        assert not history_path.exists()

    def test_fetch_failure_with_a_file_warns_and_keeps_it(
        self, monkeypatch, tmp_path, history_path, feed, capsys
    ):
        write_history(history_path, ["2026-10-09"], feed)
        monkeypatch.setattr(historical_report, "feed_date", lambda: dt.date(2026, 10, 12))

        def boom(**kwargs):
            raise RuntimeError("network down")

        monkeypatch.setattr(historical_report, "fetch_all_historical_prices", boom)

        assert historical_report.ensure_history() == history_path
        assert "history refresh failed (network down)" in capsys.readouterr().out

    def test_fetch_failure_without_a_file_raises(self, monkeypatch, history_path):
        monkeypatch.setattr(historical_report, "feed_date", lambda: dt.date(2026, 10, 12))

        def boom(**kwargs):
            raise RuntimeError("network down")

        monkeypatch.setattr(historical_report, "fetch_all_historical_prices", boom)
        with pytest.raises(RuntimeError, match="network down"):
            historical_report.ensure_history()


class TestSampleDates:
    def test_is_evenly_spaced_and_keeps_the_ends(self):
        dates = [f"2026-03-{d:02d}" for d in range(1, 29)]
        sample = historical_report.sample_dates(dates, n=6)
        assert len(sample) == 6
        assert sample[0] == dates[0]
        assert sample[-1] == dates[-1]
        assert sample == sorted(sample)
        assert len(set(sample)) == 6

    def test_keeps_everything_when_there_are_few(self):
        dates = ["2026-03-02", "2026-03-03", "2026-03-04"]
        assert historical_report.sample_dates(dates, n=6) == dates


def pillar_frame(dates):
    """A pillar frame with tenors drifting up a little per date."""
    rows = []
    for i, date in enumerate(dates):
        row = {"feed": date, "settle": date}
        for j, col in enumerate(TENOR_COLS):
            row[col] = 4.0 + 0.01 * i + 0.001 * j
        rows.append(row)
    return pd.DataFrame(rows)


class TestBuildAnalytics:
    def test_shapes(self):
        vol, corr = historical_report.build_analytics(
            pillar_frame(["2026-03-02", "2026-03-03", "2026-03-04", "2026-03-05"])
        )
        assert list(vol.index) == TENOR_COLS
        assert list(vol.columns) == ["Daily Vol (bp/day)", "Ann. Vol (bp/yr)", "Ann. Vol (%/yr)"]
        assert list(corr.index) == TENOR_COLS
        assert list(corr.columns) == TENOR_COLS
        assert (corr.index == corr.columns).all()
        assert (corr.round(10).to_numpy() == corr.round(10).to_numpy().T).all()

    def test_a_single_day_has_no_returns(self):
        vol, corr = historical_report.build_analytics(pillar_frame(["2026-03-02"]))
        assert vol.isna().all().all()
        assert corr.isna().all().all()


class TestPlotEvolution:
    def test_saves_the_chart_and_titles_it_from_the_frame(self, monkeypatch, tmp_path):
        df = pillar_frame(["2026-03-02", "2026-03-03", "2026-03-04"])
        titles = []
        real_subplots = plt.subplots

        def spy(*args, **kwargs):
            fig, ax = real_subplots(*args, **kwargs)
            set_title = ax.set_title

            def record(text, *a, **kw):
                titles.append(text)
                return set_title(text, *a, **kw)

            ax.set_title = record
            return fig, ax

        monkeypatch.setattr(plt, "subplots", spy)
        out = tmp_path / "evolution.png"

        historical_report.plot_evolution(
            df, ["2026-03-02", "2026-03-04"], out=out
        )

        assert out.exists()
        assert titles == [
            "Evolution of the UK Government Zero Yield Curve (2026-03-02 \u2013 2026-03-04)"
        ]


class TestMain:
    def patch_all(self, monkeypatch, tmp_path, history_path, feed, inventory, dates, fetch):
        patch_paths(monkeypatch, tmp_path, history_path)
        patch_calibration(monkeypatch, feed, inventory)
        write_history(history_path, dates, feed)
        # Oct-2026 history is on disk but stale against this feed date
        monkeypatch.setattr(historical_report, "feed_date", lambda: dt.date(2026, 10, 12))
        monkeypatch.setattr(historical_report, "fetch_all_historical_prices", fetch)
        monkeypatch.setattr(
            pd.DataFrame, "to_clipboard", lambda self, **kw: pytest.fail("clipboard used")
        )

    def test_writes_the_page_and_the_calibration(
        self, monkeypatch, tmp_path, history_path, feed, inventory, capsys
    ):
        calls = []

        def fetch(**kwargs):
            calls.append(kwargs)

        self.patch_all(
            monkeypatch, tmp_path, history_path, feed, inventory,
            ["2026-10-08", "2026-10-09"], fetch,
        )
        before = history_path.read_bytes()

        path = historical_report.main()

        assert calls and calls[0]["start_date"] == "2026-10-10"
        assert path == tmp_path / f"historical_report_{dt.date.today():%Y%m%d}.html"
        html = path.read_text(encoding="utf-8")
        assert "<h1>UK gilts - historical report</h1>" in html
        assert "2 trading days analysed from 2026-03-01" in html
        assert "pillar z-spreads" in html
        assert ">0.5y<" in html  # the pillar table carries the calibrated tenors
        assert "data:image/png;base64," in html
        assert "volatility of daily pillar changes" in html
        assert "correlation of daily pillar changes" in html
        assert (tmp_path / "zspread_history.csv").exists()
        assert (tmp_path / "yield_curve_evolution.png").exists()
        assert history_path.read_bytes() == before  # recalibration never rewrites it
        assert "analysing 2 trading days" in capsys.readouterr().out

    def test_no_fetch_skips_the_fetcher(
        self, monkeypatch, tmp_path, history_path, feed, inventory
    ):
        self.patch_all(
            monkeypatch, tmp_path, history_path, feed, inventory,
            ["2026-10-08", "2026-10-09"],
            lambda **kw: pytest.fail("--no-fetch must not fetch"),
        )

        path = historical_report.main(no_fetch=True)

        assert path.exists()

    def test_network_failure_still_writes_the_page(
        self, monkeypatch, tmp_path, history_path, feed, inventory, capsys
    ):
        def boom(**kwargs):
            raise RuntimeError("network down")

        self.patch_all(
            monkeypatch, tmp_path, history_path, feed, inventory,
            ["2026-10-08", "2026-10-09"], boom,
        )

        path = historical_report.main()

        assert path.exists()
        assert "history refresh failed (network down)" in capsys.readouterr().out

    def test_history_before_the_analysis_window_is_an_error(
        self, monkeypatch, tmp_path, history_path, feed, inventory
    ):
        self.patch_all(
            monkeypatch, tmp_path, history_path, feed, inventory,
            ["2026-01-05", "2026-01-06"],
            lambda **kwargs: None,
        )

        with pytest.raises(ValueError, match=f"no z-spread history on or after {ANALYSIS_START}"):
            historical_report.main()
