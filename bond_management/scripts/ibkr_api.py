"""Fetch an IBKR Flex Query statement and maintain the trade history screen.

    python -m bond_management ibkr

Credentials come from the environment (`IBKR_TOKEN`, `IBKR_QUERY_ID`), falling back
to the gitignored `secrets/ibkr.env` key=value file at the repo root.

Every run looks for today's raw positions cache first — screens/ibkr_positions_
YYYYMMDD.csv. If it is there, no request is sent to IBKR and there is no
statement to reconcile from; delete the file to force a refetch. Otherwise the
statement is fetched and:

- its trades are reconciled into screens/ibkr_trades.csv: rows already in the
  file are matched on the trade's identity fields (account, date-time, symbol,
  side, quantity, price), disagreeing values are reported and refreshed from the
  broker, trades the statement no longer carries (short query window) are kept,
  and unseen trades are appended;
- its CashTransaction rows are merged into screens/ibkr_cash.csv the same way,
  so coupons collected accumulate across statement windows;
- its OpenPosition rows are dumped raw — every attribute exactly as downloaded,
  nothing pre-derived — to today's positions cache, written last so a crashed
  run never leaves a positions file without its ledger merges.

Every run — cached or fetched — then rebuilds screens/ibkr_positions_report_
YYYYMMDD.html against the fresh price feed: one row per held bond (notional,
cost, clean price, accrued, coupons collected, total PnL =
(clean + accrued) x notional/100 - cost + coupons), the trade ledger
enriched by trades_report (trade date, total cost, coupons received,
current value, PnL — its TOTAL row is the open portfolio if sold), the cash
ledger as downloaded, plus footnotes for what could not be priced or
costed. Nothing goes to the clipboard.

The zero-coupon portfolio table is parked for now: `zero_coupon_table` and
`show` stay in this module with their tests, but `main()` no longer calls them.
"""

import datetime as dt
import os
import time
import xml.etree.ElementTree as ET
from fractions import Fraction
from pathlib import Path

import numpy as np
import pandas as pd
from curl_cffi import requests as cr

from bond_management import SCREENS_DIR, load_data
from bond_management.core.dates import as_naive, next_business_day
from bond_management.core.pricing import BRACKET, TOL, YEAR, accrued, cashflows
from bond_management.core.zspread import DEFAULT_TENORS, fit, residual_zspread, z_at
from bond_management.scripts import report_html

BASE = "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService"
SECRETS_FILE = Path(__file__).resolve().parents[2] / "secrets" / "ibkr.env"
SCREENS = SCREENS_DIR
OUT_FILE = SCREENS / "ibkr_trades.csv"
CASH_FILE = SCREENS / "ibkr_cash.csv"
KEY_FIELDS = ["accountId", "dateTime", "symbol", "buySell", "quantity", "tradePrice"]
CASH_KEY_FIELDS = ["accountId", "dateTime", "symbol", "type", "amount"]
REPORT_COLUMNS = [
    "symbol",
    "isin",
    "notional",
    "cost",
    "clean_price",
    "accrued",
    "market_value",
    "coupons_collected",
    "pnl",
]
# what the report shows of the trade ledger: tradeDate alone identifies a
# trade (dateTime's time dropped), accruedInt is dropped, netCash becomes
# total_cost, and trades_report appends the position-level coupons_collected,
# current_value and pnl. Also dropped as per-row noise: accountId, currency,
# assetCategory, plus tradeDate, cost and proceeds as duplicates of dateTime,
# netCash and each other.
TRADE_REPORT_COLUMNS = [
    "tradeDate",
    "symbol",
    "buySell",
    "quantity",
    "tradePrice",
    "fifoPnlRealized",
    "total_cost",
    "coupons_collected",
    "current_value",
    "pnl",
]
CASH_REPORT_COLUMNS = ["dateTime", "symbol", "type", "amount", "settleDate", "description"]
TABLE_COLUMNS = ["payment_date", "amount", "curve_pv", "pv", "zspread_bp"]
POLL_ATTEMPTS = 10
POLL_SECONDS = 5
# IBKR answers GetStatement with a FlexStatementResponse envelope while the
# report is still generating (1019) or while the 10-requests/min budget is
# spent (1018); those keep polling. Anything else is a real failure.
RETRYABLE_CODES = {"1018", "1019"}


def load_secrets():
    """Return (token, query_id) from the environment, else from SECRETS_FILE."""
    values = {}
    if SECRETS_FILE.exists():
        for line in SECRETS_FILE.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, val = line.partition("=")
                values[key.strip()] = val.strip()
    token = os.environ.get("IBKR_TOKEN") or values.get("IBKR_TOKEN")
    query_id = os.environ.get("IBKR_QUERY_ID") or values.get("IBKR_QUERY_ID")
    if not token or not query_id:
        raise RuntimeError(f"IBKR_TOKEN / IBKR_QUERY_ID not set (env or {SECRETS_FILE})")
    return token, query_id


def fetch_statement(token, query_id):
    """Request a Flex report by query id and poll until it is ready; return the XML.

    Needs curl_cffi: plain requests is blocked by IBKR's Akamai layer with a
    403 Access Denied page (same bot protection as DMO), an impersonated
    Chrome session is not.
    """
    r = cr.get(
        f"{BASE}/SendRequest",
        params={"t": token, "q": query_id, "v": 3},
        impersonate="chrome",
        timeout=30,
    )
    r.raise_for_status()
    root = ET.fromstring(r.text)
    if root.findtext("Status") != "Success":
        raise RuntimeError(f"SendRequest failed: {r.text.strip()}")
    ref_code = root.findtext("ReferenceCode")

    # The report takes a few seconds to generate
    for _ in range(POLL_ATTEMPTS):
        time.sleep(POLL_SECONDS)
        r = cr.get(
            f"{BASE}/GetStatement",
            params={"t": token, "q": ref_code, "v": 3},
            impersonate="chrome",
            timeout=30,
        )
        r.raise_for_status()
        if "<FlexStatements" in r.text:
            return r.text
        if "<FlexStatementResponse" in r.text:
            envelope = ET.fromstring(r.text)
            status = envelope.findtext("Status")
            code = envelope.findtext("ErrorCode") or ""
            if status == "Warn" or code in RETRYABLE_CODES:
                continue
            raise RuntimeError(f"GetStatement failed: {r.text.strip()}")
        # anything else (plain-text "still processing" replies) keeps polling
    raise RuntimeError(f"statement not ready after {POLL_ATTEMPTS} tries: {r.text.strip()}")


def trade_records(root):
    """The statement's Trade elements as dicts, checked for the identity fields."""
    records = [dict(t.attrib) for t in root.iter("Trade")]
    if not records:
        raise RuntimeError("statement contains no Trade elements")
    for r in records:
        missing = [f for f in KEY_FIELDS if f not in r]
        if missing:
            raise RuntimeError(f"trade {r.get('symbol', '?')} lacks identity fields {missing}")
    return records


def cash_records(root):
    """The statement's CashTransaction elements as dicts, checked like trades.

    A statement with no Cash Transactions (the Flex query's checkbox off) is
    an empty list, not an error: the report then footnotes that coupons
    collected cannot be known.
    """
    records = [dict(c.attrib) for c in root.iter("CashTransaction")]
    for r in records:
        missing = [f for f in CASH_KEY_FIELDS if f not in r]
        if missing:
            raise RuntimeError(f"cash {r.get('symbol', '?')} lacks fields {missing}")
    return records


def merge_ledger(fresh, path, key_fields):
    """Merge the record dicts `fresh` into the CSV ledger at `path`, oldest first.

    Rows already there are matched on `key_fields`: values that disagree with
    the broker are printed and replaced, rows missing from the statement are
    kept (it only covers its configured query window), unseen rows are
    appended. Columns absent from an existing file are left blank on its old
    rows. The file is written atomically, and only when something changed.
    Returns (checked, refreshed, added).
    """
    path = Path(path)
    fresh = pd.DataFrame(fresh).fillna("").astype(str)
    old = (
        pd.read_csv(path, dtype=str, keep_default_na=False)
        if path.exists()
        else pd.DataFrame(columns=key_fields)
    )
    file_cols = list(old.columns)
    cols = key_fields + sorted((set(fresh.columns) | set(old.columns)) - set(key_fields))
    fresh = fresh.reindex(columns=cols).fillna("")
    old = old.reindex(columns=cols).fillna("")

    rows = old.to_dict("records")
    index = {tuple(r[f] for f in key_fields): i for i, r in enumerate(rows)}
    comparable = [c for c in file_cols if c not in key_fields]
    checked = refreshed = added = 0
    changed = set(cols) != set(file_cols)  # a new statement column is a change too
    for rec in fresh.to_dict("records"):
        key = tuple(rec[f] for f in key_fields)
        if key not in index:
            rows.append(rec)
            index[key] = len(rows) - 1
            added += 1
            changed = True
            continue
        checked += 1
        stored = rows[index[key]]
        diffs = [(c, stored[c], rec[c]) for c in comparable if stored[c] != rec[c]]
        if not diffs:
            continue
        label = f"{rec.get('symbol', '?')} {rec.get('dateTime', '?')}"
        print(f"  {label}: " + ", ".join(f"{c} {a!r} -> {b!r}" for c, a, b in diffs))
        rows[index[key]] = rec
        refreshed += 1
        changed = True

    if changed or not path.exists():
        df = pd.DataFrame(rows, columns=cols)
        sort_on = [c for c in ("tradeDate", "dateTime") if c in cols]
        if sort_on:
            df = df.sort_values(sort_on, kind="stable")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        df.to_csv(tmp, index=False)
        os.replace(tmp, path)
    return checked, refreshed, added


def update_history(trades, path=None):
    """Merge `trades` into the trade ledger at `path` (see merge_ledger).

    `path` defaults to OUT_FILE at call time so tests can repoint the ledger.
    """
    return merge_ledger(trades, path or OUT_FILE, KEY_FIELDS)


def update_cash_history(cash, path=None):
    """Merge `cash` into the cash ledger at `path` (see merge_ledger).

    The cash ledger is what coupons-collected in the report accumulate from:
    it persists across statement windows, so a short window never loses the
    interest already received. `path` defaults to CASH_FILE at call time so
    tests can repoint the ledger.
    """
    return merge_ledger(cash, path or CASH_FILE, CASH_KEY_FIELDS)


def positions_file(date):
    """The raw-positions cache for `date`: SCREENS / ibkr_positions_YYYYMMDD.csv."""
    return SCREENS / f"ibkr_positions_{date:%Y%m%d}.csv"


def write_positions(root, path):
    """Dump every OpenPosition attribute as downloaded to `path`, atomically.

    The raw rows are both cache and trigger: their presence for a date
    short-circuits the next IBKR request. No OpenPosition rows (a flat
    account) still writes a header-only file (`["symbol"]`) so the cache
    exists and read_csv works. Returns the written frame.
    """
    df = pd.DataFrame([p.attrib for p in root.iter("OpenPosition")])
    if df.empty:
        print("no OpenPosition elements in the statement; caching a flat account")
        df = pd.DataFrame(columns=["symbol"])
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)
    return df


def read_cash_ledger():
    """The persistent cash ledger as raw strings; an empty frame when missing."""
    if not CASH_FILE.exists():
        return pd.DataFrame(columns=CASH_KEY_FIELDS)
    return pd.read_csv(CASH_FILE, dtype=str, keep_default_na=False)


def read_trade_ledger():
    """The persistent trade ledger as raw strings; an empty frame when missing."""
    if not OUT_FILE.exists():
        return pd.DataFrame(columns=KEY_FIELDS)
    return pd.read_csv(OUT_FILE, dtype=str, keep_default_na=False)


def net_positions(root):
    """{symbol: nominal} the statement's trades leave net long: buys in, sells out."""
    nets = {}
    for t in root.iter("Trade"):
        symbol = t.attrib.get("symbol", "")
        side = -1 if t.attrib.get("buySell", "").upper().startswith("S") else 1
        nets[symbol] = nets.get(symbol, 0.0) + side * float(t.attrib.get("quantity", 0))
    return nets


def parse_symbol(symbol):
    """('UKT 4 1/2 06/07/28') -> (coupon_pct 4.5, date(2028, 6, 7)).

    IBKR writes the coupon as whole words and fractions between 'UKT' and the
    US MM/DD/YY redemption date ('4 1/2' is 4.5%); raises ValueError on
    anything else.
    """
    parts = symbol.split()
    month, day, year = (int(x) for x in parts[-1].split("/"))
    coupon = sum((Fraction(p) for p in parts[1:-1]), Fraction(0))
    return float(coupon), dt.date(2000 + year, month, day)


def build_feed(prices, bonds):
    """The priced feed for conventional gilts, two ways round.

    Returns ({(redemption date, coupon %): (row, bond)}, {isin: (row, bond)}):
    the first is what an IBKR symbol parsed by parse_symbol looks up, the
    second the report's preferred match (the position's own isin attribute).
    """
    inventory = {b.isin: b for b in bonds if b.market == "conventional"}
    by_key, by_isin = {}, {}
    for _, r in prices.iterrows():
        bond = inventory.get(r["isin"])
        if bond is None:
            continue
        redeem = dt.date.fromisoformat(str(bond.redemption_date))
        by_key[(redeem, round(float(r["coupon_pct"]), 6))] = (r, bond)
        by_isin[str(r["isin"])] = (r, bond)
    return by_key, by_isin


def merged_zspread(face, pv, payment_date, settle, tenors, values):
    """The flat shift z with `face` discounted at the curve for payment_date == pv.

    Same bisection as residual_zspread: the discount falls as z rises, so the
    root sits within [-BRACKET, BRACKET] of the curve.
    """
    t = (payment_date - settle).days / YEAR

    def model(z):
        return face * np.exp(-(z_at(tenors, values, t) + z) * t)

    lo, hi = -BRACKET, BRACKET
    if not model(hi) <= pv <= model(lo):
        raise ValueError(f"pv {pv} is outside the price range of {face} face")
    while hi - lo > TOL:
        mid = (lo + hi) / 2
        if model(mid) > pv:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def zero_coupon_table(root, prices, bonds, settle):
    """The portfolio decomposed into zero-coupon bonds, one row per payment date.

    Net-long holdings are matched to the priced feed on (redemption date,
    coupon) parsed from the IBKR symbol, then split into their cashflows —
    every coupon and the redemption, pricing.cashflows' ex-dividend handling
    included. Each flow is a zero coupon of `amount` GBP due on its date: it
    is worth `curve_pv` on the fitted curve alone (z-spread 0) and `pv` today
    — the gilt's residual z-spread against that curve applied to the flow.
    Flows sharing a payment date — coupons of different bonds, or a coupon on
    another bond's redemption — are merged: amounts, curve pvs and market pvs
    summed, then one z-spread bisected so the merged amount discounted at the
    curve reproduces the summed pv. Unmatched or unparsable symbols are
    printed and skipped.
    """
    values, _ = fit(prices, bonds)
    tenors = DEFAULT_TENORS
    feed, _ = build_feed(prices, bonds)

    nets = net_positions(root)
    flat = sorted(s for s, q in nets.items() if q <= 0)
    if flat:
        print("not net long, skipped: " + ", ".join(flat))

    grouped, skipped = {}, []
    for symbol, face in sorted(nets.items()):
        if face <= 0:
            continue
        try:
            coupon, redeem = parse_symbol(symbol)
        except (ValueError, IndexError, ZeroDivisionError):
            skipped.append(f"{symbol} (unparsable symbol)")
            continue
        hit = feed.get((redeem, round(coupon, 6)))
        if hit is None:
            skipped.append(f"{symbol} (no match in the price feed)")
            continue
        row, bond = hit
        if redeem <= settle:
            skipped.append(f"{symbol} (redeemed on or before {settle:%d/%m/%Y})")
            continue
        schedule = bond.schedule(settle)
        ex = (
            dt.date.fromisoformat(str(bond.ex_dividend_date))
            if bond.ex_dividend_date
            else None
        )
        dirty = row["clean_price"] + accrued(coupon, schedule, settle, ex)
        try:
            z = residual_zspread(coupon, schedule, settle, dirty, tenors, values, ex)
        except ValueError as e:
            skipped.append(f"{symbol} ({e})")
            continue
        for date, per_100 in cashflows(coupon, schedule, settle, ex):
            t = (date - settle).days / YEAR
            due = face * per_100 / 100
            curve = due * float(np.exp(-z_at(tenors, values, t) * t))
            pv = curve * float(np.exp(-z * t))
            amount, curve_total, pv_total = grouped.get(date, (0.0, 0.0, 0.0))
            grouped[date] = (amount + due, curve_total + curve, pv_total + pv)
    if skipped:
        print("skipped: " + "; ".join(skipped))

    rows = []
    for date in sorted(grouped):
        amount, curve_pv, pv = grouped[date]
        try:
            z = merged_zspread(amount, pv, date, settle, tenors, values)
        except ValueError as e:
            print(f"{date:%d/%m/%Y} payment skipped: {e}")
            continue
        rows.append(
            {
                "payment_date": date,
                "amount": amount,
                "curve_pv": curve_pv,
                "pv": pv,
                "zspread_bp": z * 10_000,
            }
        )
    return pd.DataFrame(rows, columns=TABLE_COLUMNS)


def show(table, feed_day, settle):
    """Print the zero-coupon table and copy it to the clipboard (never to screens/)."""
    if table.empty:
        print("\nno net-long holding matched the price feed")
        return
    print(
        f"\nportfolio as zero-coupon bonds (coupons + redemption) — "
        f"feed {feed_day:%d/%m/%Y} intraday snapshot, settlement {settle:%d/%m/%Y}:"
    )
    print(table.to_string(index=False, float_format=lambda x: f"{x:,.2f}"))
    table.to_clipboard(index=False, float_format=lambda x: f"{x:,.2f}")
    print("copied to the clipboard")


def positions_report_file(date):
    """The HTML positions report for `date`: SCREENS / ibkr_positions_report_*.html."""
    return SCREENS / f"ibkr_positions_report_{date:%Y%m%d}.html"


def _text(record, name):
    """The raw statement field as a stripped string, or '' when absent."""
    value = record.get(name)
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return ""
    return str(value).strip()


def _field(record, name):
    """The raw statement field as a float, or None when absent or unparsable."""
    text = _text(record, name)
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def hold_by_symbol(positions):
    """The raw rows aggregated per symbol: ({symbol: held}, {short symbols}).

    held carries isin, notional, cost and the cost flags: lots are summed (a
    lot-level statement repeats the totals per lot), a Short side negates the
    notional, and cost is costBasisMoney falling back to costBasisPrice x
    position — a holding with neither keeps cost_known False.
    """
    held, shorts = {}, set()
    for record in positions.to_dict("records"):
        symbol = _text(record, "symbol")
        if not symbol:
            continue
        entry = held.setdefault(
            symbol,
            {
                "isin": "",
                "notional": 0.0,
                "cost": 0.0,
                "cost_known": False,
                "missing_cost": False,
            },
        )
        side = _text(record, "side") or "Long"
        quantity = _field(record, "position") or 0.0
        if side.lower().startswith("short"):
            quantity = -abs(quantity)
            shorts.add(symbol)
        entry["notional"] += quantity
        entry["isin"] = entry["isin"] or _text(record, "isin")
        cost = _field(record, "costBasisMoney")
        if cost is None:
            price = _field(record, "costBasisPrice")
            if price is None:
                entry["missing_cost"] = True
            else:
                cost = price * quantity
        if cost is not None:
            entry["cost"] += cost
            entry["cost_known"] = True
    return held, shorts


def coupons_by_symbol(cash):
    """{symbol: total cash received} for the ledger's Bond Interest rows."""
    totals = {}
    if cash is None or cash.empty or not {"symbol", "type", "amount"} <= set(cash.columns):
        return totals
    for record in cash.to_dict("records"):
        if not _text(record, "type").startswith("Bond Interest"):
            continue
        amount = _field(record, "amount")
        symbol = _text(record, "symbol")
        if amount is not None and symbol:
            totals[symbol] = totals.get(symbol, 0.0) + amount
    return totals


def trades_report(trades, cash, prices, bonds, settle):
    """The trade ledger shaped for the report: cost, coupons, value, PnL.

    One row per trade: tradeDate (the date alone identifies it) replaces
    dateTime, accruedInt is dropped, netCash becomes total_cost (positive
    on a buy), and every row carries its bond's coupons received and its
    current value — the net position marked at the feed's dirty price, what
    it would fetch if sold — with pnl = current_value - total_cost. A SELL
    keeps only its realised fifoPnlRealized; a closed bond is worth 0 with
    no open PnL. The TOTAL row is the open portfolio if sold: cost summed,
    coupons and value counted once per bond (bonds since closed drop out),
    pnl = current value - total cost. Symbols the feed cannot price keep
    blank value and are footnoted. Returns (df, notes) in
    TRADE_REPORT_COLUMNS order.
    """
    if trades is None or trades.empty:
        return pd.DataFrame(columns=TRADE_REPORT_COLUMNS), []
    by_key, _ = build_feed(prices, bonds)

    coupons = {}
    for rec in cash.to_dict("records") if cash is not None else []:
        symbol = _text(rec, "symbol")
        if symbol and _text(rec, "type") == "Bond Interest Received":
            amount = _field(rec, "amount")
            if amount is not None:
                coupons[symbol] = coupons.get(symbol, 0.0) + amount

    net = {}
    for rec in trades.to_dict("records"):
        symbol = _text(rec, "symbol")
        qty = _field(rec, "quantity")
        if symbol and qty is not None:
            side = -1 if _text(rec, "buySell").upper().startswith("S") else 1
            net[symbol] = net.get(symbol, 0.0) + side * qty

    notes, rows, value_of, noted = [], [], {}, set()
    for rec in trades.to_dict("records"):
        symbol = _text(rec, "symbol")
        buy = not _text(rec, "buySell").upper().startswith("S")
        netcash = _field(rec, "netCash")
        row = {
            "tradeDate": _text(rec, "tradeDate") or _text(rec, "dateTime").split(";")[0],
            "symbol": symbol,
            "buySell": _text(rec, "buySell"),
            "quantity": _field(rec, "quantity"),
            "tradePrice": _field(rec, "tradePrice"),
            "fifoPnlRealized": _field(rec, "fifoPnlRealized"),
            "total_cost": -netcash if buy and netcash is not None else None,
            "coupons_collected": coupons.get(symbol, 0.0),
            "current_value": None,
            "pnl": None,
        }

        hit = None
        if symbol:
            try:
                coupon, redeem = parse_symbol(symbol)
            except (ValueError, IndexError, ZeroDivisionError):
                coupon = redeem = None
            if coupon is not None:
                hit = by_key.get((redeem, round(coupon, 6)))
        if hit is None:
            if symbol and symbol not in noted:
                noted.add(symbol)
                notes.append(
                    f"trades: {symbol}: no match in the feed — current value and PnL left blank"
                )
            rows.append(row)
            continue

        if symbol not in value_of:
            price_row, bond = hit
            clean = float(price_row["clean_price"])
            schedule = bond.schedule(settle)
            ex = bond.ex_dividend_date
            ex = dt.date.fromisoformat(str(ex)) if ex else None
            per_100 = clean + accrued(float(price_row["coupon_pct"]), schedule, settle, ex)
            value_of[symbol] = per_100 * net.get(symbol, 0.0) / 100
        row["current_value"] = value_of[symbol]
        if buy and row["total_cost"] is not None and net.get(symbol, 0.0):
            row["pnl"] = value_of[symbol] - row["total_cost"]
        rows.append(row)

    if rows:
        symbols = {r["symbol"] for r in rows}
        open_symbols = {s for s in symbols if net.get(s, 0.0)}
        total_cost = sum(
            r["total_cost"]
            for r in rows
            if r["total_cost"] is not None and r["symbol"] in open_symbols
        )
        value = sum(value_of.get(s, 0.0) for s in open_symbols)
        rows.append(
            {
                "tradeDate": "",
                "symbol": "TOTAL",
                "buySell": "",
                "quantity": sum(net.get(s, 0.0) for s in open_symbols),
                "tradePrice": None,
                "fifoPnlRealized": sum(
                    r["fifoPnlRealized"] for r in rows if r["fifoPnlRealized"] is not None
                ),
                "total_cost": total_cost,
                "coupons_collected": sum(coupons.get(s, 0.0) for s in open_symbols),
                "current_value": value,
                "pnl": value - total_cost,
            }
        )
    return pd.DataFrame(rows, columns=TRADE_REPORT_COLUMNS), notes


def positions_report(positions, cash, prices, bonds, settle):
    """One row per held bond: notional, cost, market value, coupons, PnL.

    PnL = (clean price + accrued) x notional/100 - cost + coupons collected,
    cost being IBKR's costBasisMoney (accrued paid and fees included). Each
    holding is matched to the feed on its isin first, then on the (redemption,
    coupon) pair parsed from the symbol; a bond that cannot be priced or
    costed is kept with blanks and a footnote rather than dropped. Returns
    (df, notes), the notes being the report's footnotes.
    """
    held, shorts = hold_by_symbol(positions)
    coupons = coupons_by_symbol(cash)
    by_key, by_isin = build_feed(prices, bonds)
    notes = []
    rows = []

    if not held:
        notes.append("no open positions in the statement")

    for symbol in sorted(held):
        entry = held[symbol]
        notional = entry["notional"]
        cost = entry["cost"] if entry["cost_known"] else None
        collected = coupons.get(symbol, 0.0)
        if entry["missing_cost"]:
            if entry["cost_known"]:
                notes.append(f"{symbol}: a lot carries no cost field — PnL misses it")
            else:
                notes.append(f"{symbol}: no costBasisMoney/costBasisPrice — PnL left blank")
        if symbol in shorts:
            notes.append(f"{symbol}: short position — notional shown negative")

        hit = by_isin.get(entry["isin"]) if entry["isin"] else None
        if hit is None:
            try:
                coupon, redeem = parse_symbol(symbol)
            except (ValueError, IndexError, ZeroDivisionError):
                coupon = redeem = None
            hit = by_key.get((redeem, round(coupon, 6))) if coupon is not None else None
        if hit is None:
            notes.append(f"{symbol}: no match in the price feed — price, accrued and PnL left blank")
            rows.append(
                {
                    "symbol": symbol,
                    "isin": entry["isin"],
                    "notional": notional,
                    "cost": cost,
                    "clean_price": None,
                    "accrued": None,
                    "market_value": None,
                    "coupons_collected": collected,
                    "pnl": None,
                }
            )
            continue

        row, bond = hit
        clean = float(row["clean_price"])
        schedule = bond.schedule(settle)
        ex = bond.ex_dividend_date
        ex = dt.date.fromisoformat(str(ex)) if ex else None
        accrued_per_100 = accrued(float(row["coupon_pct"]), schedule, settle, ex)
        accrued_gbp = accrued_per_100 * notional / 100
        market_value = (clean + accrued_per_100) * notional / 100
        rows.append(
            {
                "symbol": symbol,
                "isin": entry["isin"] or str(row["isin"]),
                "notional": notional,
                "cost": cost,
                "clean_price": clean,
                "accrued": accrued_gbp,
                "market_value": market_value,
                "coupons_collected": collected,
                "pnl": market_value - cost + collected if cost is not None else None,
            }
        )

    if cash is None or cash.empty:
        notes.append(
            "no Bond Interest cash rows — tick them in the Flex query's Cash Transactions"
        )
    elif not coupons:
        notes.append("the cash ledger carries no Bond Interest rows yet")
    else:
        notes.append(
            "coupons collected cover only the statement windows in the cash ledger"
        )

    df = pd.DataFrame(rows, columns=REPORT_COLUMNS)
    if len(df):
        total = {"symbol": "TOTAL", "isin": ""}
        for column in (
            "notional",
            "cost",
            "accrued",
            "market_value",
            "coupons_collected",
            "pnl",
        ):
            total[column] = df[column].sum(min_count=1)
        df = pd.concat([df, pd.DataFrame([total])], ignore_index=True)
    return df, notes


def ledger_section(title, frame, columns):
    """[heading, table] for a ledger frame, or [] when it carries no rows."""
    if frame is None or frame.empty:
        return []
    present = [c for c in columns if c in frame.columns]
    return [
        f"<h2>{title}</h2>",
        report_html.table(
            frame[present], float_format=lambda x: f"{x:,.2f}", na_rep=""
        ),
    ]


def write_positions_report(df, notes, meta, path, trades=None, cash=None):
    """Write the positions report page to `path`: title with the run date.

    The page carries the meta line (cached vs fetched, statement report date,
    feed date, settlement), the positions table, the trades and cash ledgers
    (one section each, only while the ledger holds rows), the notes as
    footnotes and the one-line PnL definition. Returns the path.
    """
    source = meta["source"]
    line = (
        f"run {meta['run']:%d/%m/%Y} &middot; {source} &middot; "
        f"feed {meta['feed']:%d/%m/%Y} intraday snapshot &middot; "
        f"settlement T+1 = {meta['settle']:%d/%m/%Y}"
    )
    body = "\n".join(
        [
            f"<h1>IBKR positions {meta['run']:%d/%m/%Y}</h1>",
            f'<p class="meta">{line}</p>',
            "<h2>positions</h2>",
            report_html.table(df, float_format=lambda x: f"{x:,.2f}"),
        ]
        + ledger_section("trades", trades, TRADE_REPORT_COLUMNS)
        + ledger_section("cash", cash, CASH_REPORT_COLUMNS)
        + [
            "<h2>notes</h2>",
            "<ul>" + "".join(f"<li>{note}</li>" for note in notes) + "</ul>",
            (
                '<p class="stats">PnL = (clean price + accrued) &times; notional / 100 '
                "&minus; cost + coupons collected; cost is IBKR's costBasisMoney "
                "(accrued paid and fees included).</p>"
            ),
        ]
    )
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        report_html.page(f"IBKR positions {meta['run']:%d/%m/%Y}", body),
        encoding="utf-8",
    )
    print(f"wrote {path}")
    return path


def main():
    today = dt.date.today()
    path = positions_file(today)
    if path.exists():
        print(f"using cached {path} (no IBKR request, no statement to reconcile)")
        positions = pd.read_csv(path, dtype=str, keep_default_na=False)
        source = f"cached {path.name}, no statement to reconcile"
    else:
        token, query_id = load_secrets()
        root = ET.fromstring(fetch_statement(token, query_id))
        for tag in ["OpenPosition", "Trade", "CashTransaction"]:
            if root.find(f".//{tag}") is None:
                print(f"Tag {tag} not found in XML response")
        statement = root.find(".//FlexStatement")
        report_date = statement.get("reportDate") if statement is not None else None
        source = f"fetched statement {report_date}" if report_date else "fetched statement"

        checked, refreshed, added = update_history(trade_records(root))
        print(
            f"\n{OUT_FILE}: {checked} trades checked, {refreshed} updated, "
            f"{added} new, {checked - refreshed} unchanged"
        )
        cash = cash_records(root)
        if cash:
            c_checked, c_refreshed, c_added = update_cash_history(cash)
            print(
                f"{CASH_FILE}: {c_checked} checked, {c_refreshed} updated, "
                f"{c_added} new, {c_checked - c_refreshed} unchanged"
            )
        positions = write_positions(root, path)

    prices, bonds = load_data()
    feed_day = as_naive(prices["as_of"].iloc[0]).date()
    settle = next_business_day(feed_day)
    cash = read_cash_ledger()
    df, notes = positions_report(positions, cash, prices, bonds, settle)
    trades, trade_notes = trades_report(read_trade_ledger(), cash, prices, bonds, settle)
    notes += trade_notes
    write_positions_report(
        df,
        notes,
        {"run": today, "source": source, "feed": feed_day, "settle": settle},
        positions_report_file(today),
        trades=trades,
        cash=cash,
    )
    print(path)


if __name__ == "__main__":
    main()
