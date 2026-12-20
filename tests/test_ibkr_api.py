import datetime as dt
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import pandas as pd
import pytest
from conftest import FakeResponse, make_bond

from bond_management.core.dates import as_naive, next_business_day
from bond_management.core.pricing import YEAR, accrued
from bond_management.core.zspread import DEFAULT_TENORS, fit, z_at
from bond_management.scripts import ibkr_api
from bond_management.scripts.ibkr_api import (
    KEY_FIELDS,
    TABLE_COLUMNS,
    cash_records,
    net_positions,
    parse_symbol,
    positions_report,
    show,
    trade_records,
    update_cash_history,
    update_history,
    write_positions_report,
    zero_coupon_table,
)

FIXTURES = Path(__file__).parent / "fixtures"
SETTLE = dt.date(2026, 11, 9)  # the synthetic market's T+1


def trade(**overrides):
    row = {
        "accountId": "U1",
        "dateTime": "2026-10-23;034123",
        "symbol": "UKT 1 1/4 07/31/51",
        "buySell": "BUY",
        "quantity": "3000",
        "tradePrice": "40.911",
        "tradeDate": "2026-10-23",
        "proceeds": "-1227.33",
        "fifoPnlRealized": "0",
    }
    row.update(overrides)
    return row


class TestUpdateHistory:
    def test_first_run_writes_every_trade_oldest_first(self, tmp_path):
        path = tmp_path / "screens" / "ibkr_trades.csv"
        checked, refreshed, added = update_history(
            [trade(dateTime="2026-11-01;090000"), trade()], path
        )
        assert (checked, refreshed, added) == (0, 0, 2)
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        assert list(df["dateTime"]) == ["2026-10-23;034123", "2026-11-01;090000"]
        assert set(KEY_FIELDS) <= set(df.columns)

    def test_rerun_of_the_same_statement_changes_nothing(self, tmp_path, capsys):
        path = tmp_path / "ibkr_trades.csv"
        update_history([trade()], path)
        before = path.read_text()
        checked, refreshed, added = update_history([trade()], path)
        assert (checked, refreshed, added) == (1, 0, 0)
        assert path.read_text() == before
        assert capsys.readouterr().out == ""

    def test_broker_corrections_are_reported_and_stored(self, tmp_path, capsys):
        path = tmp_path / "ibkr_trades.csv"
        update_history([trade()], path)
        checked, refreshed, added = update_history(
            [trade(fifoPnlRealized="12.5", proceeds="-1228.00")], path
        )
        assert (checked, refreshed, added) == (1, 1, 0)
        out = capsys.readouterr().out
        assert "fifoPnlRealized '0' -> '12.5'" in out
        assert "proceeds '-1227.33' -> '-1228.00'" in out
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        assert df["fifoPnlRealized"].iloc[0] == "12.5"

    def test_trades_the_statement_no_longer_carries_are_kept(self, tmp_path):
        path = tmp_path / "ibkr_trades.csv"
        update_history([trade(), trade(dateTime="2026-11-01;090000")], path)
        checked, refreshed, added = update_history([trade()], path)
        assert (checked, refreshed, added) == (1, 0, 0)
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        assert len(df) == 2

    def test_new_statement_column_leaves_old_rows_blank_silent(self, tmp_path, capsys):
        path = tmp_path / "ibkr_trades.csv"
        update_history([trade()], path)
        checked, refreshed, added = update_history([trade(tradeID="99")], path)
        assert (checked, refreshed, added) == (1, 0, 0)
        assert capsys.readouterr().out == ""
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        assert df["tradeID"].iloc[0] == ""

    def test_missing_identity_field_raises(self):
        with pytest.raises(RuntimeError, match="identity fields"):
            trade_records(_FakeRoot(trade={"symbol": "X"}))


class TestReadTradeLedger:
    def test_missing_file_is_an_empty_frame(self, monkeypatch, tmp_path):
        monkeypatch.setattr(ibkr_api, "OUT_FILE", tmp_path / "absent.csv")
        assert ibkr_api.read_trade_ledger().empty

    def test_reads_back_the_persisted_ledger(self, monkeypatch, tmp_path):
        path = tmp_path / "ibkr_trades.csv"
        update_history([trade()], path)
        monkeypatch.setattr(ibkr_api, "OUT_FILE", path)
        df = ibkr_api.read_trade_ledger()
        assert list(df["symbol"]) == ["UKT 1 1/4 07/31/51"]


def dirty_2030_4pct(bonds, settle):
    """The synthetic 4% 2030 gilt's dirty price at settle."""
    bond = next(b for b in bonds if b.isin == "GB00SYNTH002")
    ex = bond.ex_dividend_date
    ex = dt.date.fromisoformat(str(ex)) if ex else None
    return 110.0 + accrued(4.0, bond.schedule(settle), settle, ex)


class TestTradesReport:
    def test_a_buy_row_gets_cost_coupons_value_and_pnl(self):
        prices, bonds = synthetic_market()
        frame = pd.DataFrame(
            [
                trade(
                    symbol="UKT 4 06/07/30",
                    quantity="500",
                    tradePrice="110.0",
                    netCash="-550.0",
                )
            ]
        )
        received = pd.DataFrame([cash(amount="10.0")])
        df, notes = ibkr_api.trades_report(frame, received, prices, bonds, SETTLE)
        assert list(df.columns) == ibkr_api.TRADE_REPORT_COLUMNS
        assert notes == []
        row = df.iloc[0]
        assert row["tradeDate"] == "2026-10-23"  # date, not the time
        assert "dateTime" not in df.columns and "accruedInt" not in df.columns
        assert "netCash" not in df.columns
        assert row["total_cost"] == 550.0  # netCash, positive
        assert row["coupons_collected"] == 10.0  # received only
        value = dirty_2030_4pct(bonds, SETTLE) * 500 / 100
        assert row["current_value"] == pytest.approx(value)
        assert row["pnl"] == pytest.approx(value - 550.0)

    def test_the_total_row_is_the_open_portfolio_if_sold(self):
        prices, bonds = synthetic_market()
        frame = pd.DataFrame(
            [
                trade(
                    symbol="UKT 4 06/07/30",
                    quantity="500",
                    tradePrice="110.0",
                    netCash="-550.0",
                    tradeDate="2026-10-23",
                ),
                trade(
                    symbol="UKT 4 06/07/30",
                    quantity="200",
                    tradePrice="111.0",
                    netCash="-222.0",
                    tradeDate="2026-11-03",
                    dateTime="2026-11-03;090000",
                ),
            ]
        )
        received = pd.DataFrame([cash(amount="10.0")])
        df, _ = ibkr_api.trades_report(frame, received, prices, bonds, SETTLE)
        total = df.iloc[-1]
        assert total["symbol"] == "TOTAL"
        assert total["total_cost"] == 772.0
        assert total["quantity"] == 700.0
        # value and coupons counted once per bond, not once per row
        value = dirty_2030_4pct(bonds, SETTLE) * 700 / 100
        assert total["current_value"] == pytest.approx(value)
        assert total["coupons_collected"] == 10.0
        assert total["pnl"] == pytest.approx(value - 772.0)

    def test_a_sell_keeps_only_fifo_and_a_closed_bond_is_worth_nothing(self):
        prices, bonds = synthetic_market()
        frame = pd.DataFrame(
            [
                trade(symbol="UKT 4 06/07/30", quantity="500", netCash="-550.0"),
                trade(
                    symbol="UKT 4 06/07/30",
                    quantity="500",
                    netCash="570.0",
                    buySell="SELL",
                    fifoPnlRealized="18.5",
                    tradeDate="2026-11-20",
                ),
            ]
        )
        df, _ = ibkr_api.trades_report(frame, empty_cash(), prices, bonds, SETTLE)
        bought, sold, total = df.iloc[0], df.iloc[1], df.iloc[2]
        assert bought["current_value"] == 0.0  # net zero: nothing left to sell
        assert pd.isna(bought["pnl"])  # closed: no open PnL, fifo is the answer
        assert pd.isna(sold["total_cost"]) and pd.isna(sold["pnl"])
        assert sold["fifoPnlRealized"] == 18.5
        # the closed bond drops out of the open-portfolio TOTAL
        assert total["total_cost"] == 0.0 and total["current_value"] == 0.0
        assert total["pnl"] == 0.0
        assert total["fifoPnlRealized"] == 18.5

    def test_an_unmatched_symbol_keeps_value_blank_and_is_footnoted(self):
        prices, bonds = synthetic_market()
        frame = pd.DataFrame([trade(symbol="UKT 9 01/01/99", netCash="-100.0")])
        df, notes = ibkr_api.trades_report(frame, empty_cash(), prices, bonds, SETTLE)
        row = df.iloc[0]
        assert row["total_cost"] == 100.0  # cost needs no feed
        assert pd.isna(row["current_value"]) and pd.isna(row["pnl"])
        assert any("no match in the feed" in note for note in notes)

    def test_an_empty_ledger_is_an_empty_frame(self):
        prices, bonds = synthetic_market()
        df, notes = ibkr_api.trades_report(
            pd.DataFrame(columns=ibkr_api.KEY_FIELDS), empty_cash(), prices, bonds, SETTLE
        )
        assert df.empty
        assert notes == []


class _FakeTrade:
    def __init__(self, attrib):
        self.attrib = attrib


class _FakeRoot:
    def __init__(self, **trades):
        self._trades = [_FakeTrade(a) for a in trades.values()]

    def iter(self, tag):
        return iter(self._trades if tag == "Trade" else [])


class TestLoadSecrets:
    def test_environment_wins_over_the_file(self, monkeypatch, tmp_path):
        monkeypatch.setattr(ibkr_api, "SECRETS_FILE", tmp_path / "missing.env")
        monkeypatch.setenv("IBKR_TOKEN", "env-token")
        monkeypatch.setenv("IBKR_QUERY_ID", "env-query")
        assert ibkr_api.load_secrets() == ("env-token", "env-query")

    def test_falls_back_to_the_gitignored_file(self, monkeypatch, tmp_path):
        secrets = tmp_path / "ibkr.env"
        secrets.write_text("IBKR_TOKEN=file-token\nIBKR_QUERY_ID=file-query\n")
        monkeypatch.setattr(ibkr_api, "SECRETS_FILE", secrets)
        monkeypatch.delenv("IBKR_TOKEN", raising=False)
        monkeypatch.delenv("IBKR_QUERY_ID", raising=False)
        assert ibkr_api.load_secrets() == ("file-token", "file-query")

    def test_absent_everywhere_is_an_error(self, monkeypatch, tmp_path):
        monkeypatch.setattr(ibkr_api, "SECRETS_FILE", tmp_path / "missing.env")
        monkeypatch.delenv("IBKR_TOKEN", raising=False)
        monkeypatch.delenv("IBKR_QUERY_ID", raising=False)
        with pytest.raises(RuntimeError, match="IBKR_TOKEN"):
            ibkr_api.load_secrets()


SEND_OK = (
    "<FlexQueryResponse><Status>Success</Status>"
    "<ReferenceCode>REF1</ReferenceCode></FlexQueryResponse>"
)
SEND_FAIL = (
    "<FlexQueryResponse><Status>Fail</Status>"
    "<ErrorCode>1014</ErrorCode><ErrorMessage>Query is invalid.</ErrorMessage>"
    "</FlexQueryResponse>"
)
# IBKR's in-progress envelope: a comma-bearing timestamp (the old
# `"," in text[:200]` heuristic returned this as if it were the statement)
# and ErrorCode 1019 = "try again later".
BUSY = (
    "<FlexStatementResponse timestamp='19 December, 2026 01:58 PM EST'>"
    "<Status>Warn</Status><ErrorCode>1019</ErrorCode>"
    "<ErrorMessage>Statement generation in progress.</ErrorMessage>"
    "</FlexStatementResponse>"
)
FATAL = (
    "<FlexStatementResponse timestamp='19 December, 2026 01:58 PM EST'>"
    "<Status>Fail</Status><ErrorCode>1017</ErrorCode>"
    "<ErrorMessage>Reference code is invalid.</ErrorMessage>"
    "</FlexStatementResponse>"
)
READY = (
    '<FlexQueryResponse><FlexStatements count="1">'
    "<FlexStatement accountId=\"U1\"/></FlexStatements></FlexQueryResponse>"
)
PLAIN = "Your request is being processed, please try again later."


class TestFetchStatement:
    def _run(self, monkeypatch, responses):
        """fetch_statement against a scripted queue of response bodies."""
        queue = list(responses)
        monkeypatch.setattr(ibkr_api, "POLL_SECONDS", 0)
        monkeypatch.setattr(
            ibkr_api.cr, "get", lambda *a, **k: FakeResponse(queue.pop(0))
        )
        return ibkr_api.fetch_statement("tok", "qid")

    def test_polls_past_the_in_progress_envelope(self, monkeypatch):
        out = self._run(monkeypatch, [SEND_OK, BUSY, READY])
        assert "<FlexStatements" in out

    def test_plain_text_replies_keep_polling(self, monkeypatch):
        out = self._run(monkeypatch, [SEND_OK, PLAIN, READY])
        assert "<FlexStatements" in out

    def test_a_definitive_error_raises_without_further_polls(self, monkeypatch):
        with pytest.raises(RuntimeError, match="1017"):
            self._run(monkeypatch, [SEND_OK, FATAL])

    def test_gives_up_after_the_poll_budget(self, monkeypatch):
        with pytest.raises(RuntimeError, match="statement not ready"):
            self._run(monkeypatch, [SEND_OK] + [BUSY] * ibkr_api.POLL_ATTEMPTS)

    def test_send_request_failure_raises(self, monkeypatch):
        with pytest.raises(RuntimeError, match="SendRequest failed"):
            self._run(monkeypatch, [SEND_FAIL])


def synthetic_market():
    """(prices, bonds): three gilts, two of them redeeming on the same date."""
    prices = pd.DataFrame(
        [
            {
                "name": "0% Treasury Gilt 2030",
                "tidm": "ZC30",
                "isin": "GB00SYNTH001",
                "coupon_pct": 0.0,
                "matures": "2030-06-07 2-5Y",
                "clean_price": 80.0,
                "dmo_yield_pct": 4.0,
                "as_of": "2026-11-06 17:00",
            },
            {
                "name": "4% Treasury Gilt 2030",
                "tidm": "CB30",
                "isin": "GB00SYNTH002",
                "coupon_pct": 4.0,
                "matures": "2030-06-07 2-5Y",
                "clean_price": 110.0,
                "dmo_yield_pct": 4.0,
                "as_of": "2026-11-06 17:00",
            },
            {
                "name": "4% Treasury Gilt 2031",
                "tidm": "CB31",
                "isin": "GB00SYNTH003",
                "coupon_pct": 4.0,
                "matures": "2031-12-07 2-5Y",
                "clean_price": 105.0,
                "dmo_yield_pct": 4.0,
                "as_of": "2026-11-06 17:00",
            },
        ]
    )
    bonds = [
        make_bond(
            isin="GB00SYNTH001",
            name="0% Treasury Gilt 2030",
            dividend_dates="7 Jun/Dec",
            redemption_date=dt.date(2030, 6, 7),
        ),
        make_bond(
            isin="GB00SYNTH002",
            name="4% Treasury Gilt 2030",
            dividend_dates="7 Jun/Dec",
            redemption_date=dt.date(2030, 6, 7),
        ),
        make_bond(
            isin="GB00SYNTH003",
            name="4% Treasury Gilt 2031",
            dividend_dates="7 Jun/Dec",
            redemption_date=dt.date(2031, 12, 7),
        ),
    ]
    return prices, bonds


def buys(holdings):
    """A statement root of BUY trades: {symbol: face}."""
    return _FakeRoot(
        **{
            f"t{i}": {"symbol": s, "buySell": "BUY", "quantity": str(face)}
            for i, (s, face) in enumerate(holdings.items())
        }
    )


def z_reproduces_pv(row, prices, bonds, settle):
    """amount discounted at the fitted curve at the row's z-spread, vs its pv."""
    values, _ = fit(prices, bonds)
    t = (row["payment_date"] - settle).days / YEAR
    z = row["zspread_bp"] / 10_000
    return row["amount"] * math.exp(-(z_at(DEFAULT_TENORS, values, t) + z) * t)


def curve_reproduces_pv(row, prices, bonds, settle):
    """amount discounted at the fitted curve at a zero z-spread, vs curve_pv."""
    values, _ = fit(prices, bonds)
    t = (row["payment_date"] - settle).days / YEAR
    return row["amount"] * math.exp(-z_at(DEFAULT_TENORS, values, t) * t)


class TestParseSymbol:
    def test_mixed_fraction_and_us_date(self):
        assert parse_symbol("UKT 1 1/4 07/31/51") == (1.25, dt.date(2051, 7, 31))
        assert parse_symbol("UKT 4 1/2 06/07/28") == (4.5, dt.date(2028, 6, 7))

    def test_whole_and_zero_coupon(self):
        assert parse_symbol("UKT 4 06/07/30") == (4.0, dt.date(2030, 6, 7))
        assert parse_symbol("UKT 0 06/07/30") == (0.0, dt.date(2030, 6, 7))

    def test_not_a_gilt_symbol(self):
        with pytest.raises(ValueError):
            parse_symbol("CASH")


class TestNetPositions:
    def test_buys_net_against_sells(self):
        root = _FakeRoot(
            a={"symbol": "UKT 4 1/2 06/07/28", "buySell": "BUY", "quantity": "3000"},
            b={"symbol": "UKT 4 1/2 06/07/28", "buySell": "SELL", "quantity": "1000"},
            c={"symbol": "UKT 1 1/4 07/31/51", "buySell": "SELL", "quantity": "500"},
        )
        assert net_positions(root) == {
            "UKT 4 1/2 06/07/28": 2000.0,
            "UKT 1 1/4 07/31/51": -500.0,
        }


class TestZeroCouponTable:
    def test_every_coupon_and_redemption_becomes_a_row(self, capsys):
        prices, bonds = synthetic_market()
        root = buys({"UKT 0 06/07/30": 1000, "UKT 4 06/07/30": 500, "UKT 4 12/07/31": 700})
        table = zero_coupon_table(root, prices, bonds, SETTLE)
        amounts = dict(zip(table["payment_date"], table["amount"]))
        # B and C pay twice a year to 2031; A only redeems
        assert len(table) == 11
        assert amounts[dt.date(2026, 12, 7)] == 24.0  # B's and C's coupons together
        assert amounts[dt.date(2029, 12, 7)] == 24.0
        assert amounts[dt.date(2030, 6, 7)] == 1524.0  # A redemption + B final + C coupon
        assert amounts[dt.date(2031, 12, 7)] == 714.0  # C's final redemption
        for _, row in table.iterrows():
            assert z_reproduces_pv(row, prices, bonds, SETTLE) == pytest.approx(
                row["pv"], rel=1e-9
            )
            assert curve_reproduces_pv(row, prices, bonds, SETTLE) == pytest.approx(
                row["curve_pv"], rel=1e-9
            )
        assert "skipped" not in capsys.readouterr().out

    def test_merged_pv_is_the_sum_of_the_flow_pvs(self):
        prices, bonds = synthetic_market()
        date = dt.date(2030, 6, 7)

        def flow(holdings):
            table = zero_coupon_table(buys(holdings), prices, bonds, SETTLE)
            return table[table["payment_date"] == date].iloc[0]

        alone_a = flow({"UKT 0 06/07/30": 1000})
        alone_b = flow({"UKT 4 06/07/30": 500})
        merged = flow({"UKT 0 06/07/30": 1000, "UKT 4 06/07/30": 500})
        assert merged["pv"] == pytest.approx(alone_a["pv"] + alone_b["pv"])
        assert merged["curve_pv"] == pytest.approx(
            alone_a["curve_pv"] + alone_b["curve_pv"]
        )
        assert merged["amount"] == 1510.0  # A's 1000 redemption + B's 500 x 102%

    def test_flat_and_unmatched_symbols_are_skipped(self, capsys):
        prices, bonds = synthetic_market()
        root = _FakeRoot(
            short={"symbol": "UKT 4 06/07/30", "buySell": "SELL", "quantity": "500"},
            odd={"symbol": "UKT 9 1/2 01/01/40", "buySell": "BUY", "quantity": "100"},
        )
        table = zero_coupon_table(root, prices, bonds, SETTLE)
        assert table.empty
        out = capsys.readouterr().out
        assert "not net long, skipped: UKT 4 06/07/30" in out
        assert "UKT 9 1/2 01/01/40 (no match in the price feed)" in out

    def test_no_trades_gives_an_empty_table(self):
        prices, bonds = synthetic_market()
        table = zero_coupon_table(_FakeRoot(), prices, bonds, SETTLE)
        assert list(table.columns) == TABLE_COLUMNS
        assert table.empty

    def test_committed_fixture_market(self, capsys):
        prices = pd.read_csv(FIXTURES / "gilts_20261009.csv")
        rows = pd.read_csv(FIXTURES / "inventory_20261008.csv")
        bonds = [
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
        settle = next_business_day(as_naive(prices["as_of"].iloc[0]).date())
        root = buys({"UKT 4 1/2 06/07/28": 1000})
        table = zero_coupon_table(root, prices, bonds, settle)
        assert list(table["payment_date"]) == [
            dt.date(2026, 12, 7),
            dt.date(2027, 6, 7),
            dt.date(2027, 12, 7),
            dt.date(2028, 6, 7),
        ]
        assert list(table["amount"]) == [22.5, 22.5, 22.5, 1022.5]
        for _, row in table.iterrows():
            assert z_reproduces_pv(row, prices, bonds, settle) == pytest.approx(
                row["pv"], rel=1e-9
            )
            assert curve_reproduces_pv(row, prices, bonds, settle) == pytest.approx(
                row["curve_pv"], rel=1e-9
            )
        assert "skipped" not in capsys.readouterr().out


class TestShow:
    def test_prints_the_table_and_copies_it(self, monkeypatch, capsys):
        prices, bonds = synthetic_market()
        table = zero_coupon_table(buys({"UKT 0 06/07/30": 1000}), prices, bonds, SETTLE)
        copied = {}
        monkeypatch.setattr(
            pd.DataFrame, "to_clipboard", lambda self, **kw: copied.update(df=self)
        )
        show(table, dt.date(2026, 11, 6), SETTLE)
        out = capsys.readouterr().out
        assert "payment_date" in out and "zspread_bp" in out
        assert "copied to the clipboard" in out
        assert copied["df"].iloc[0]["pv"] == table.iloc[0]["pv"]
        assert copied["df"].iloc[0]["curve_pv"] == table.iloc[0]["curve_pv"]
        assert list(copied["df"].columns) == TABLE_COLUMNS

    def test_empty_table_is_printed_but_not_copied(self, monkeypatch, capsys):
        def boom(*args, **kwargs):
            raise AssertionError("empty table must not touch the clipboard")

        monkeypatch.setattr(pd.DataFrame, "to_clipboard", boom)
        show(pd.DataFrame(columns=TABLE_COLUMNS), dt.date(2026, 11, 6), SETTLE)
        assert "no net-long holding matched the price feed" in capsys.readouterr().out


STMT_XML = (
    '<FlexStatements><FlexStatement accountId="U1">'
    '<OpenPosition symbol="UKT 4 06/07/30" isin="GB00SYNTH002" position="500"'
    ' side="Long" costBasisMoney="550.0"/>'
    '<Trade accountId="U1" dateTime="2026-10-23;034123" symbol="UKT 4 06/07/30"'
    ' buySell="BUY" quantity="500" tradePrice="110.0" tradeDate="2026-10-23"/>'
    "</FlexStatement></FlexStatements>"
)

CASH_STMT_XML = (
    '<FlexStatements><FlexStatement accountId="U1" reportDate="2026-11-13">'
    '<OpenPosition symbol="UKT 4 06/07/30" isin="GB00SYNTH002" position="500"'
    ' side="Long" costBasisMoney="550.0"/>'
    '<Trade accountId="U1" dateTime="2026-10-23;034123" symbol="UKT 4 06/07/30"'
    ' buySell="BUY" quantity="500" tradePrice="110.0" tradeDate="2026-10-23"/>'
    '<CashTransaction accountId="U1" dateTime="2026-09-07;080000"'
    ' symbol="UKT 4 06/07/30" type="Bond Interest Received" amount="10.0"/>'
    "</FlexStatement></FlexStatements>"
)


class TestWritePositions:
    def test_dumps_every_openposition_attribute_raw(self, tmp_path):
        path = tmp_path / "screens" / "ibkr_positions_20261126.csv"
        df = ibkr_api.write_positions(ET.fromstring(STMT_XML), path)
        stored = pd.read_csv(path, dtype=str, keep_default_na=False)
        assert list(stored.columns) == list(df.columns)
        assert stored.iloc[0]["position"] == "500"
        assert stored.iloc[0]["costBasisMoney"] == "550.0"
        assert stored.iloc[0]["isin"] == "GB00SYNTH002"
        assert not list(path.parent.glob("*.tmp"))

    def test_flat_account_still_writes_the_cache(self, tmp_path, capsys):
        path = tmp_path / "screens" / "ibkr_positions_20261126.csv"
        df = ibkr_api.write_positions(ET.fromstring("<Statement/>"), path)
        assert path.exists()
        assert list(pd.read_csv(path).columns) == ["symbol"]
        assert df.empty
        assert "flat account" in capsys.readouterr().out


def cash(**overrides):
    row = {
        "accountId": "U1",
        "dateTime": "2026-09-07;080000",
        "symbol": "UKT 4 06/07/30",
        "type": "Bond Interest Received",
        "amount": "10.0",
    }
    row.update(overrides)
    return row


def empty_cash():
    return pd.DataFrame(columns=ibkr_api.CASH_KEY_FIELDS)


class TestCashRecords:
    def test_a_statement_without_cash_transactions_is_not_an_error(self):
        assert cash_records(ET.fromstring(STMT_XML)) == []

    def test_missing_field_raises(self):
        root = ET.fromstring(
            '<FlexStatements><CashTransaction accountId="U1" dateTime="x"'
            ' symbol="UKT 4 06/07/30" amount="1"/></FlexStatements>'
        )
        with pytest.raises(RuntimeError, match="lacks fields"):
            cash_records(root)


class TestUpdateCashHistory:
    def test_first_run_writes_every_row_oldest_first(self, tmp_path):
        path = tmp_path / "screens" / "ibkr_cash.csv"
        checked, refreshed, added = update_cash_history(
            [cash(dateTime="2026-11-07;080000"), cash()], path
        )
        assert (checked, refreshed, added) == (0, 0, 2)
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        assert list(df["dateTime"]) == ["2026-09-07;080000", "2026-11-07;080000"]
        assert set(ibkr_api.CASH_KEY_FIELDS) <= set(df.columns)

    def test_rerun_of_the_same_statement_changes_nothing(self, tmp_path, capsys):
        path = tmp_path / "ibkr_cash.csv"
        update_cash_history([cash()], path)
        before = path.read_text()
        checked, refreshed, added = update_cash_history([cash()], path)
        assert (checked, refreshed, added) == (1, 0, 0)
        assert path.read_text() == before
        assert capsys.readouterr().out == ""

    def test_cash_the_statement_no_longer_carries_is_kept(self, tmp_path):
        path = tmp_path / "ibkr_cash.csv"
        update_cash_history([cash(), cash(dateTime="2026-11-07;080000")], path)
        checked, refreshed, added = update_cash_history([cash()], path)
        assert (checked, refreshed, added) == (1, 0, 0)
        assert len(pd.read_csv(path)) == 2


def fake_feed():
    """The synthetic market, standing in for load_data() — no network."""
    return synthetic_market()


def patch_screens(monkeypatch, tmp_path):
    """Repoint ibkr_api's screens/ constants at tmp_path.

    SCREENS_DIR is absolute, so chdir alone would send the run to the real
    repo screens/; the three module constants have to move instead.
    """
    screens = tmp_path / "screens"
    monkeypatch.setattr(ibkr_api, "SCREENS", screens)
    monkeypatch.setattr(ibkr_api, "OUT_FILE", screens / "ibkr_trades.csv")
    monkeypatch.setattr(ibkr_api, "CASH_FILE", screens / "ibkr_cash.csv")
    return screens


class TestMainPositionsCache:
    def test_cache_hit_never_calls_ibkr(self, monkeypatch, tmp_path, capsys):
        patch_screens(monkeypatch, tmp_path)
        cached = ibkr_api.positions_file(dt.date.today())
        cached.parent.mkdir(parents=True)
        cached.write_text("symbol\n")
        monkeypatch.setattr(ibkr_api, "load_data", fake_feed)
        monkeypatch.setattr(
            pd.DataFrame, "to_clipboard", lambda self, **kw: pytest.fail("clipboard used")
        )

        def boom(*args, **kwargs):
            raise AssertionError("a cache hit must not reach IBKR")

        monkeypatch.setattr(ibkr_api, "load_secrets", boom)
        monkeypatch.setattr(ibkr_api, "fetch_statement", boom)
        ibkr_api.main()
        out = capsys.readouterr().out
        assert "using cached" in out and "no IBKR request" in out
        assert not (tmp_path / "screens" / "ibkr_trades.csv").exists()
        assert not (tmp_path / "screens" / "ibkr_cash.csv").exists()
        report = ibkr_api.positions_report_file(dt.date.today())
        assert report.exists()  # the report still rebuilds against the fresh feed
        assert "no statement to reconcile" in report.read_text(encoding="utf-8")

    def test_fetch_run_caches_positions_and_reconciles_trades(
        self, monkeypatch, tmp_path, capsys
    ):
        patch_screens(monkeypatch, tmp_path)
        monkeypatch.setattr(ibkr_api, "load_data", fake_feed)
        calls = []
        monkeypatch.setattr(ibkr_api, "load_secrets", lambda: ("tok", "qid"))
        monkeypatch.setattr(
            ibkr_api,
            "fetch_statement",
            lambda token, query_id: calls.append(query_id) or STMT_XML,
        )
        ibkr_api.main()
        assert calls == ["qid"]
        positions = ibkr_api.positions_file(dt.date.today())
        stored = pd.read_csv(positions, dtype=str, keep_default_na=False)
        assert stored.iloc[0]["symbol"] == "UKT 4 06/07/30"
        trades = pd.read_csv(
            tmp_path / "screens" / "ibkr_trades.csv", dtype=str, keep_default_na=False
        )
        assert list(trades["dateTime"]) == ["2026-10-23;034123"]
        out = capsys.readouterr().out
        assert "1 new" in out and str(positions) in out
        assert "Tag CashTransaction not found" in out
        report = ibkr_api.positions_report_file(dt.date.today())
        assert report.exists()
        # the reconciled ledger lands in the report even with no cash rows
        assert "<h2>trades</h2>" in report.read_text(encoding="utf-8")

    def test_fetch_run_merges_the_cash_ledger(self, monkeypatch, tmp_path, capsys):
        patch_screens(monkeypatch, tmp_path)
        monkeypatch.setattr(ibkr_api, "load_data", fake_feed)
        monkeypatch.setattr(ibkr_api, "load_secrets", lambda: ("tok", "qid"))
        monkeypatch.setattr(ibkr_api, "fetch_statement", lambda t, q: CASH_STMT_XML)
        ibkr_api.main()
        ledger = pd.read_csv(
            tmp_path / "screens" / "ibkr_cash.csv", dtype=str, keep_default_na=False
        )
        assert list(ledger["type"]) == ["Bond Interest Received"]
        assert list(ledger["amount"]) == ["10.0"]
        out = capsys.readouterr().out
        assert "ibkr_cash.csv: 0 checked, 0 updated, 1 new" in out
        report = ibkr_api.positions_report_file(dt.date.today())
        html = report.read_text(encoding="utf-8")
        assert "fetched statement 2026-11-13" in html
        assert "coupons collected cover only the statement windows" in html
        assert "<h2>trades</h2>" in html
        assert "coupons_collected" in html  # the ledger comes back enriched
        assert "<h2>cash</h2>" in html
        assert "Bond Interest Received" in html

    def test_positions_are_written_only_after_the_trade_merge(
        self, monkeypatch, tmp_path
    ):
        patch_screens(monkeypatch, tmp_path)
        monkeypatch.setattr(ibkr_api, "load_secrets", lambda: ("tok", "qid"))
        monkeypatch.setattr(ibkr_api, "fetch_statement", lambda t, q: STMT_XML)

        def boom(*args, **kwargs):
            raise RuntimeError("ledger merge failed")

        monkeypatch.setattr(ibkr_api, "update_history", boom)
        with pytest.raises(RuntimeError, match="ledger merge failed"):
            ibkr_api.main()
        assert not ibkr_api.positions_file(dt.date.today()).exists()

    def test_positions_are_written_only_after_the_cash_merge(
        self, monkeypatch, tmp_path
    ):
        patch_screens(monkeypatch, tmp_path)
        monkeypatch.setattr(ibkr_api, "load_data", fake_feed)
        monkeypatch.setattr(ibkr_api, "load_secrets", lambda: ("tok", "qid"))
        monkeypatch.setattr(ibkr_api, "fetch_statement", lambda t, q: CASH_STMT_XML)

        def boom(*args, **kwargs):
            raise RuntimeError("cash merge failed")

        monkeypatch.setattr(ibkr_api, "update_cash_history", boom)
        with pytest.raises(RuntimeError, match="cash merge failed"):
            ibkr_api.main()
        assert not ibkr_api.positions_file(dt.date.today()).exists()


class TestPositionsReport:
    def test_pnl_is_market_value_minus_cost_plus_coupons(self):
        prices, bonds = synthetic_market()
        positions = pd.DataFrame(
            [
                {
                    "symbol": "UKT 4 06/07/30",
                    "isin": "GB00SYNTH002",
                    "position": "500",
                    "side": "Long",
                    "costBasisMoney": "550.0",
                }
            ]
        )
        cash = pd.DataFrame(
            [
                {
                    "symbol": "UKT 4 06/07/30",
                    "type": "Bond Interest Received",
                    "amount": "10.0",
                }
            ]
        )
        df, _ = positions_report(positions, cash, prices, bonds, SETTLE)
        row = df[df["symbol"] == "UKT 4 06/07/30"].iloc[0]
        per_100 = accrued(4.0, bonds[1].schedule(SETTLE), SETTLE, None)
        assert row["notional"] == 500
        assert row["cost"] == 550.0
        assert row["clean_price"] == 110.0
        assert row["accrued"] == pytest.approx(per_100 * 500 / 100)
        assert row["market_value"] == pytest.approx((110.0 + per_100) * 500 / 100)
        assert row["coupons_collected"] == 10.0
        assert row["pnl"] == pytest.approx(row["market_value"] - 550.0 + 10.0)
        total = df[df["symbol"] == "TOTAL"].iloc[0]
        assert total["notional"] == 500
        assert total["pnl"] == pytest.approx(row["pnl"])

    def test_the_isin_match_wins_over_the_symbol(self):
        prices, bonds = synthetic_market()
        positions = pd.DataFrame(
            [
                {
                    "symbol": "UKT 4 12/07/31",  # parses to the 105.0 gilt
                    "isin": "GB00SYNTH002",  # but the position says 110.0
                    "position": "100",
                    "side": "Long",
                    "costBasisMoney": "100.0",
                }
            ]
        )
        df, _ = positions_report(positions, empty_cash(), prices, bonds, SETTLE)
        assert df.iloc[0]["clean_price"] == 110.0

    def test_an_unmatched_symbol_is_kept_with_blanks_and_a_note(self):
        prices, bonds = synthetic_market()
        positions = pd.DataFrame(
            [{"symbol": "UKT 9 1/2 01/01/40", "position": "100", "costBasisMoney": "90.0"}]
        )
        df, notes = positions_report(positions, empty_cash(), prices, bonds, SETTLE)
        row = df.iloc[0]
        assert row["notional"] == 100
        assert row["cost"] == 90.0
        assert pd.isna(row["clean_price"]) and pd.isna(row["pnl"])
        assert any("no match in the price feed" in note for note in notes)

    def test_cost_falls_back_to_the_price_and_blanks_without_one(self):
        prices, bonds = synthetic_market()
        positions = pd.DataFrame(
            [
                {"symbol": "UKT 4 06/07/30", "position": "500", "costBasisPrice": "1.1"},
                {"symbol": "UKT 4 12/07/31", "position": "700"},
            ]
        )
        df, notes = positions_report(positions, empty_cash(), prices, bonds, SETTLE)
        held = df.set_index("symbol")
        assert held.loc["UKT 4 06/07/30", "cost"] == pytest.approx(550.0)
        assert pd.isna(held.loc["UKT 4 12/07/31", "cost"])
        assert pd.isna(held.loc["UKT 4 12/07/31", "pnl"])
        assert any("no costBasisMoney/costBasisPrice" in note for note in notes)

    def test_short_positions_are_negated_and_footnoted(self):
        prices, bonds = synthetic_market()
        positions = pd.DataFrame(
            [
                {
                    "symbol": "UKT 4 06/07/30",
                    "isin": "GB00SYNTH002",
                    "position": "500",
                    "side": "Short",
                    "costBasisMoney": "550.0",
                }
            ]
        )
        df, notes = positions_report(positions, empty_cash(), prices, bonds, SETTLE)
        row = df.iloc[0]
        assert row["notional"] == -500
        assert row["market_value"] < 0
        assert any("short position" in note for note in notes)

    def test_a_flat_statement_reports_no_positions(self):
        prices, bonds = synthetic_market()
        df, notes = positions_report(
            pd.DataFrame(columns=["symbol"]), empty_cash(), prices, bonds, SETTLE
        )
        assert df.empty
        assert any("no open positions" in note for note in notes)

    def test_coupons_come_from_the_interest_rows_only(self):
        prices, bonds = synthetic_market()
        positions = pd.DataFrame(
            [{"symbol": "UKT 4 06/07/30", "isin": "GB00SYNTH002", "position": "500",
              "costBasisMoney": "550.0"}]
        )
        cash = pd.DataFrame(
            [
                {"symbol": "UKT 4 06/07/30", "type": "Bond Interest Received",
                 "amount": "10.0"},
                {"symbol": "UKT 4 06/07/30", "type": "Withholding Tax", "amount": "-2.5"},
                {"symbol": "UKT 4 12/07/31", "type": "Bond Interest Received",
                 "amount": "7.0"},
            ]
        )
        df, _ = positions_report(positions, cash, prices, bonds, SETTLE)
        assert df.iloc[0]["coupons_collected"] == 10.0


class TestPositionsReportHtml:
    def test_page_carries_the_table_the_notes_and_the_meta(self, tmp_path):
        prices, bonds = synthetic_market()
        positions = pd.DataFrame(
            [
                {
                    "symbol": "UKT 4 06/07/30",
                    "isin": "GB00SYNTH002",
                    "position": "500",
                    "side": "Long",
                    "costBasisMoney": "550.0",
                }
            ]
        )
        cash = pd.DataFrame(
            [
                {
                    "symbol": "UKT 4 06/07/30",
                    "type": "Bond Interest Received",
                    "amount": "10.0",
                }
            ]
        )
        df, notes = positions_report(positions, cash, prices, bonds, SETTLE)
        path = write_positions_report(
            df,
            notes,
            {
                "run": dt.date(2026, 11, 13),
                "source": "fetched statement 2026-11-13",
                "feed": dt.date(2026, 11, 6),
                "settle": SETTLE,
            },
            tmp_path / "screens" / "ibkr_positions_report_20261113.html",
        )
        html = path.read_text(encoding="utf-8")
        assert "UKT 4 06/07/30" in html
        assert "TOTAL" in html
        assert "fetched statement 2026-11-13" in html
        assert "13/11/2026" in html
        assert "PnL = (clean price + accrued)" in html
        for note in notes:
            assert note in html

    def test_page_carries_the_trades_and_cash_ledgers(self, tmp_path):
        prices, bonds = synthetic_market()
        trades, _ = ibkr_api.trades_report(
            pd.DataFrame(
                [
                    trade(
                        symbol="UKT 4 06/07/30",
                        quantity="500",
                        tradePrice="110.0",
                        netCash="-550.0",
                    )
                ]
            ),
            empty_cash(),
            prices,
            bonds,
            SETTLE,
        )
        cash = pd.DataFrame(
            [
                {
                    "accountId": "U1",
                    "dateTime": "2026-12-07",
                    "symbol": "UKT 4 06/07/30",
                    "type": "Bond Interest Received",
                    "amount": "10.0",
                }
            ]
        )
        df, notes = positions_report(
            pd.DataFrame(columns=["symbol"]), empty_cash(), prices, bonds, SETTLE
        )
        path = write_positions_report(
            df,
            notes,
            {
                "run": dt.date(2026, 12, 19),
                "source": "fetched statement 2026-12-19",
                "feed": dt.date(2026, 12, 18),
                "settle": SETTLE,
            },
            tmp_path / "report.html",
            trades=trades,
            cash=cash,
        )
        html = path.read_text(encoding="utf-8")
        assert "<h2>trades</h2>" in html
        assert "2026-10-23" in html and "BUY" in html
        assert "total_cost" in html and "current_value" in html and "pnl" in html
        assert "<h2>cash</h2>" in html
        assert "Bond Interest Received" in html
        assert "accountId" not in html  # per-row constants stay out

    def test_empty_ledgers_add_no_sections(self, tmp_path):
        path = write_positions_report(
            pd.DataFrame(columns=ibkr_api.REPORT_COLUMNS),
            [],
            {
                "run": dt.date(2026, 12, 19),
                "source": "cached x, no statement to reconcile",
                "feed": dt.date(2026, 12, 18),
                "settle": SETTLE,
            },
            tmp_path / "report.html",
            trades=pd.DataFrame(columns=ibkr_api.KEY_FIELDS),
            cash=pd.DataFrame(columns=ibkr_api.CASH_KEY_FIELDS),
        )
        html = path.read_text(encoding="utf-8")
        assert "<h2>positions</h2>" in html
        assert "<h2>trades</h2>" not in html
        assert "<h2>cash</h2>" not in html
