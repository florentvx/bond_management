"""Historical report: history fetch, z-spread recalibration and evolution analytics on one page.

    python -m bond_management historical-report
    python -m bond_management historical-report --no-fetch

Absorbs the old `history` command: screens/history/all_gilts_history.csv is
fetched (absent) or topped up (stale) from giltsyield.com unless --no-fetch,
then the pillar z-spreads are recalibrated over it (zspread_history.
calibrate_history, writing screens/zspread_history.csv), the days on or after
ANALYSIS_START are analysed in memory only, and the page
screens/historical_report_YYYYMMDD.html carries the pillar history table, the
zero-curve evolution chart (also saved as screens/yield_curve_evolution.png)
and the volatility vector + correlation matrix of the daily pillar changes.

A failed fetch with a history file already on disk warns and carries on with
what is there; --no-fetch never touches the network at all. Nothing goes to
the clipboard.
"""

import datetime as dt

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from bond_management import SCREENS_DIR, feed_date
from bond_management.core.zspread import DEFAULT_TENORS
from bond_management.scripts import report_html, zspread_history
from bond_management.scripts.fetch_history import fetch_all_historical_prices

ANALYSIS_START = "2026-03-01"
TENORS = DEFAULT_TENORS
TENOR_COLS = [f"{t:g}y" for t in DEFAULT_TENORS]
HISTORY_PATH = SCREENS_DIR / "history" / "all_gilts_history.csv"
ZSPREAD_OUT = zspread_history.OUT_FILE
EVOLUTION_PNG = SCREENS_DIR / "yield_curve_evolution.png"
TITLE = "UK gilts - historical report"


def report_path(day=None):
    """The report page for `day`: SCREENS_DIR / historical_report_YYYYMMDD.html."""
    day = day or dt.date.today()
    return SCREENS_DIR / f"historical_report_{day:%Y%m%d}.html"


def ensure_history(path=None, no_fetch=False):
    """The history CSV on disk, fetching or topping it up first unless no_fetch.

    Absent: a full fetch from the default start. Stale (its last date is before
    feed_date()): an incremental fetch from the day after. Fresh: no request.
    A fetch failure with a file already on disk warns and returns it anyway;
    without one the error propagates.
    """
    path = path or HISTORY_PATH
    if no_fetch:
        return path

    start = None
    if path.exists():
        try:
            last = pd.read_csv(path, usecols=["date"])["date"].max()
        except (OSError, ValueError, KeyError):  # unreadable / no date column
            last = None
        if last is not None and not pd.isna(last):
            if str(last) >= feed_date().isoformat():
                return path
            start = (
                dt.date.fromisoformat(str(last)) + dt.timedelta(days=1)
            ).isoformat()

    try:
        fetch_all_historical_prices(
            ticker="all", start_date=start or "2026-01-01", out_dir=path.parent
        )
    except Exception as exc:  # any network/parse failure: disk wins if there is one
        if path.exists():
            print(f"warning: history refresh failed ({exc}); using {path}")
            return path
        raise
    return path


def sample_dates(dates, n=6):
    """`n` evenly spaced picks from `dates`, always including the first and last."""
    dates = list(dates)
    if len(dates) <= n:
        return dates
    return [dates[i] for i in np.linspace(0, len(dates) - 1, n, dtype=int)]


def build_analytics(df):
    """(volatility vector, correlation matrix) of the daily pillar changes.

    Normal returns are the absolute daily yield changes, so the vector carries
    the daily and the 252-day annualised spread in bp and in percent, and the
    matrix is their Pearson correlation.
    """
    normal_returns_bp = df[TENOR_COLS].diff().dropna()
    normal_returns_pct = (df[TENOR_COLS] / 100.0).diff().dropna()

    daily_vol_bp = normal_returns_bp.std()
    vol = pd.DataFrame(
        {
            "Daily Vol (bp/day)": daily_vol_bp.round(2),
            "Ann. Vol (bp/yr)": (daily_vol_bp * np.sqrt(252)).round(2),
            "Ann. Vol (%/yr)": (normal_returns_pct.std() * np.sqrt(252)).round(3),
        }
    )
    return vol, normal_returns_bp.corr()


def plot_evolution(df, sample, out=None):
    """Draw the zero-curve evolution over `sample` and save it to `out`."""
    out = out or EVOLUTION_PNG
    fig, ax = plt.subplots(figsize=(12, 6.5))
    colors = plt.cm.viridis(np.linspace(0.15, 0.9, len(sample)))

    for d, color in zip(sample, colors):
        row = df[df["feed"] == d].iloc[0]
        ax.plot(
            TENORS,
            [row[col] / 100.0 for col in TENOR_COLS],
            marker="o",
            linewidth=2.0,
            markersize=5,
            color=color,
            label=f"Feed: {d}",
        )

    ax.set_xscale("log")
    ax.set_xticks(TENORS)
    ax.get_xaxis().set_major_formatter(plt.ScalarFormatter())
    ax.set_xlabel("Tenor / Maturity (Years, Log Scale)", fontsize=11)
    ax.set_ylabel("Zero Yield (%)", fontsize=11)
    ax.set_title(
        f"Evolution of the UK Government Zero Yield Curve "
        f"({df['feed'].min()} \u2013 {df['feed'].max()})",
        fontsize=13,
        fontweight="bold",
        pad=12,
    )
    ax.grid(True, which="both", linestyle="--", alpha=0.5)
    ax.legend(title="Snapshot Dates", loc="best", fontsize=9)

    fig.tight_layout()
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=150)
    plt.close(fig)
    return out


def main(no_fetch=False):
    """Fetch/top up the history, recalibrate, analyse and write the report page."""
    history = ensure_history(no_fetch=no_fetch)
    pillars = zspread_history.calibrate_history(
        history_path=history, out_file=ZSPREAD_OUT
    )

    df = pillars[pillars["feed"] >= ANALYSIS_START].reset_index(drop=True)
    if df.empty:
        raise ValueError(
            f"no z-spread history on or after {ANALYSIS_START} in {history}"
        )
    print(f"analysing {len(df)} trading days from {df['feed'].min()} to {df['feed'].max()}")

    vol, corr = build_analytics(df)
    png = plot_evolution(df, sample_dates(df["feed"]))

    body = "\n".join(
        [
            f"<h1>{TITLE}</h1>",
            (
                f'<p class="meta">history {df["feed"].min()} &ndash; {df["feed"].max()} '
                f"&middot; {len(df)} trading days analysed from {ANALYSIS_START} "
                f"&middot; recalibrated into {ZSPREAD_OUT.name}</p>"
            ),
            "<h2>pillar z-spreads</h2>",
            report_html.table(df, float_format=lambda x: f"{x:8.2f}"),
            "<h2>zero curve evolution</h2>",
            (
                f'<img class="chart" src="{report_html.png_data_uri(png)}" '
                'alt="UK government zero yield curve over time">'
            ),
            "<h2>volatility of daily pillar changes</h2>",
            report_html.table(vol, index=True),
            "<h2>correlation of daily pillar changes</h2>",
            report_html.table(corr, float_format=lambda x: f"{x:6.3f}", index=True),
        ]
    )
    path = report_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report_html.page(TITLE, body), encoding="utf-8")
    print(f"wrote {path}")
    return path


if __name__ == "__main__":
    main()
