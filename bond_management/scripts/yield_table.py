"""Recalculated yield table: the feed's yields against the pricing engine.

Library half of the old `table` command, folded into the live report
(live_report.py): build_table() rebuilds the engine yield and the diff vs the
DMO yield for every feed gilt at the given settlement, and diff_stats()
summarises those diffs for the report page.
"""

import datetime as dt

import pandas as pd

from bond_management.core.pricing import accrued, yield_from_price

COLUMNS = [
    "name",
    "tidm",
    "matures",
    "coupon_%",
    "clean_price",
    "dmo_yld_%",
    "recalc_yld_%",
    "diff_bp",
]


def build_table(prices, bonds, settle):
    """Feed rows at `settle` with the engine's yield and the diff vs the DMO yield.

    Sorted by maturity; a gilt missing from the conventional DMO inventory is
    skipped with a printed note.
    """
    inv = {b.isin: b for b in bonds if b.market == "conventional"}
    rows = []
    for _, r in prices.iterrows():
        b = inv.get(r["isin"])
        if b is None:
            print(f"skipping {r['isin']} ({r['name']}): missing from DMO inventory")
            continue
        sched = b.schedule(settle)
        ex = dt.date.fromisoformat(str(b.ex_dividend_date)) if b.ex_dividend_date else None
        dirty = r["clean_price"] + accrued(r["coupon_pct"], sched, settle, ex)
        y = yield_from_price(r["coupon_pct"], sched, settle, dirty, ex)
        rows.append(
            (
                r["name"],
                r["tidm"],
                r["matures"],
                r["coupon_pct"],
                r["clean_price"],
                r["dmo_yield_pct"],
                y * 100,
                (y - r["dmo_yield_pct"] / 100) * 10_000,
            )
        )
    return pd.DataFrame(rows, columns=COLUMNS).sort_values("matures").reset_index(drop=True)


def diff_stats(df):
    """The diff_bp column's summary: median/max abs, counts, four worst rows."""
    d = df["diff_bp"].abs()
    worst = df.sort_values("diff_bp", key=abs, ascending=False).head(4)
    return {
        "median": float(d.median()),
        "max": float(d.max()),
        "within_0_5": int((d <= 0.5).sum()),
        "within_2": int((d <= 2).sum()),
        "worst": [(r.name, r.matures, r.diff_bp) for r in worst.itertuples()],
    }
