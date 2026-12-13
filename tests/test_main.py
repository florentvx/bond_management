import pandas as pd
import pytest

from bond_management import __main__ as cli


class TestDispatch:
    def test_live_report_runs_live_report(self, monkeypatch):
        from bond_management.scripts import live_report

        called = []
        monkeypatch.setattr(live_report, "main", lambda: called.append("live-report"))
        cli.main(["live-report"])
        assert called == ["live-report"]

    def test_zhistory_runs_zspread_history(self, monkeypatch):
        from bond_management.scripts import zspread_history

        called = []
        monkeypatch.setattr(zspread_history, "main", lambda: called.append("zhistory"))
        cli.main(["zhistory"])
        assert called == ["zhistory"]

    def test_alt_history_is_rejected(self):
        with pytest.raises(SystemExit) as exc:
            cli.main(["alt-history"])
        assert exc.value.code == 2

    def test_ibkr_runs_ibkr_api(self, monkeypatch):
        from bond_management.scripts import ibkr_api

        called = []
        monkeypatch.setattr(ibkr_api, "main", lambda: called.append("ibkr"))
        cli.main(["ibkr"])
        assert called == ["ibkr"]

    def test_no_subcommand_prints_the_heads(self, monkeypatch, capsys):
        monkeypatch.setattr(
            cli, "load_data", lambda: (pd.DataFrame({"tidm": ["T26A"]}), [])
        )
        cli.main([])
        assert "T26A" in capsys.readouterr().out

    def test_unknown_subcommand_exits(self):
        with pytest.raises(SystemExit) as exc:
            cli.main(["nope"])
        assert exc.value.code == 2
