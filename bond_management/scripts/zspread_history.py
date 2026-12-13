"""Historical pillar z-spreads calculated from historical daily price feed (screens/history/all_gilts_history.csv).

Replays z-spread calibration (zspread.fit) across all daily closes from 1Jan2026 to today.
Saves results to screens/zspread_history.csv.

Usage as CLI via package:
    python -m bond_management zhistory

Usage as CLI via script:
    python bond_management/scripts/zspread_history.py
"""

import datetime as dt
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd

from bond_management import load_data
from bond_management.core.dates import next_business_day
from bond_management.core.zspread import DEFAULT_TENORS, fit

SCREENS_DIR = Path("screens")
HISTORY_FILE = SCREENS_DIR / "history" / "all_gilts_history.csv"
OUT_FILE = SCREENS_DIR / "zspread_history.csv"


def process_single_date(args):
    """Calibrate a single date."""
    d_str, sub_dict, bonds_data = args
    sub = pd.DataFrame(sub_dict)

    feed_date_obj = dt.date.fromisoformat(d_str)
    settle_date_obj = next_business_day(feed_date_obj)

    sub["as_of"] = pd.to_datetime(d_str + " 17:00:00")
    sub["tidm"] = sub["ticker"]

    try:
        values, _ = fit(sub, bonds_data)
    except ValueError as e:
        print(f"Skipping {d_str}: calibration error {e}")
        return None

    row = {"feed": d_str, "settle": settle_date_obj.isoformat()}
    for t, v in zip(DEFAULT_TENORS, values):
        row[f"{t:g}y"] = v * 10_000
    return row


def calibrate_history(
    history_path: Path = HISTORY_FILE,
    out_file: Path = OUT_FILE,
) -> pd.DataFrame:
    """Calibrate pillar z-spreads for every date in history_path using parallel processing."""
    if not history_path.exists():
        raise FileNotFoundError(
            f"{history_path} not found. Please run 'python -m bond_management history --ticker all' first."
        )

    history_df = pd.read_csv(history_path)
    prices_ref, bonds = load_data()

    isin_to_coupon = dict(zip(prices_ref["isin"].dropna(), prices_ref["coupon_pct"].dropna()))
    history_df["coupon_pct"] = history_df["isin"].map(isin_to_coupon)
    history_df["dmo_yield_pct"] = history_df["yield_pct"]

    dates = sorted(history_df["date"].unique())
    print(f"Calibrating z-spreads over {len(dates)} trading days ({dates[0]} to {dates[-1]})...")

    tasks = []
    for d_str in dates:
        sub = history_df[history_df["date"] == d_str].to_dict(orient="list")
        tasks.append((d_str, sub, bonds))

    rows = []
    with ProcessPoolExecutor() as executor:
        results = executor.map(process_single_date, tasks)
        for r in results:
            if r is not None:
                rows.append(r)

    rows.sort(key=lambda x: x["feed"])
    res_df = pd.DataFrame(rows)

    out_file.parent.mkdir(parents=True, exist_ok=True)
    res_df.to_csv(out_file, index=False, float_format="%.2f")
    print(f"Wrote full history calibration ({len(res_df)} dates) to {out_file}")

    return res_df


def main():
    calibrate_history()


if __name__ == "__main__":
    main()
