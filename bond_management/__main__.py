"""`python -m bond_management` from the repo root — the report scripts.

    python -m bond_management          print this help
    python -m bond_management live-report  yield table + par-curve chart
                                       -> screens/live_report_YYYYMMDD.html
    python -m bond_management zhistory pillar z-spreads replayed over screens/history
                                       -> screens/zspread_history.csv
    python -m bond_management historical-report [--no-fetch]
                                       history fetch + recalibration + evolution
                                       analytics -> screens/historical_report_YYYYMMDD.html
    python -m bond_management ibkr     IBKR Flex statement -> screens/ibkr_positions_*.csv
                                       + HTML positions report

The subcommands import the scripts in `bond_management.scripts`.
"""

import argparse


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
        "historical-report",
        help="history fetch + recalibration + evolution analytics "
        "-> screens/historical_report_YYYYMMDD.html",
    )
    parser_hist.add_argument(
        "--no-fetch",
        action="store_true",
        help="never touch the network: analyse whatever history is on disk",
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
    elif args.script == "historical-report":
        from .scripts import historical_report

        historical_report.main(no_fetch=args.no_fetch)
    elif args.script == "ibkr":
        from .scripts import ibkr_api

        ibkr_api.main()
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
