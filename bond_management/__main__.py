"""`python -m bond_management` from the repo root — the report scripts.

    python -m bond_management          load both sources and print their heads
    python -m bond_management live-report  yield table + par-curve chart
                                       -> screens/live_report_YYYYMMDD.html
    python -m bond_management zhistory pillar z-spreads replayed over screens/history
                                       -> screens/zspread_history.csv
    python -m bond_management history  fetch daily price/yield history for live conventional gilts
    python -m bond_management ibkr     IBKR Flex statement -> screens/ibkr_positions_*.csv
                                       + HTML positions report

The live-report/zhistory/history/ibkr subcommands import the scripts in
`bond_management.scripts`.
"""

import argparse
import sys

from . import load_data
from .core.bond import Bond


def heads():
    prices, bonds = load_data()
    print(prices.head())
    print(Bond.frame(bonds).head())


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m bond_management",
        description="bond_management report scripts",
    )
    sub = parser.add_subparsers(dest="script")
    sub.add_parser(
        "live-report",
        help="yield table + par-curve chart -> screens/live_report_YYYYMMDD.html",
    )
    sub.add_parser(
        "zhistory",
        help="pillar z-spreads replayed over screens/history (screens/zspread_history.csv)",
    )
    parser_hist = sub.add_parser(
        "history",
        help="fetch historical prices for live conventional gilts (screens/history/*.csv)",
    )
    parser_hist.add_argument(
        "--start-date", "-s", default="2026-01-01", help="Start date e.g. 1Jan2026 or 2026-01-01"
    )
    parser_hist.add_argument("--end-date", "-e", default=None, help="End date e.g. 2026-11-01")
    parser_hist.add_argument(
        "--ticker",
        "-t",
        required=True,
        help="Gilt ticker symbol (e.g. T27A) or 'all' for all live conventional gilts",
    )
    parser_hist.add_argument(
        "--test", action="store_true", help="Run on 1 example gilt before full run"
    )
    parser_hist.add_argument(
        "--out-dir", "-o", default="screens/history", help="Output directory"
    )
    sub.add_parser(
        "ibkr",
        help="IBKR Flex statement -> screens/ibkr_positions_*.csv + HTML positions report",
    )

    args = parser.parse_args(argv)
    if args.script == "live-report":
        from .scripts import live_report

        live_report.main()
    elif args.script == "zhistory":
        from .scripts import zspread_history

        zspread_history.main()
    elif args.script == "history":
        from .scripts import fetch_history

        sub_args = sys.argv[2:] if argv is None else argv[1:]
        fetch_history.main(sub_args)
    elif args.script == "ibkr":
        from .scripts import ibkr_api

        ibkr_api.main()
    else:
        heads()


if __name__ == "__main__":
    main()
