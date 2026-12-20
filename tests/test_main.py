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

    def test_historical_report_fetches_by_default(self, monkeypatch):
        from bond_management.scripts import historical_report

        called = []
        monkeypatch.setattr(
            historical_report, "main", lambda no_fetch=False: called.append(no_fetch)
        )
        cli.main(["historical-report"])
        assert called == [False]

    def test_historical_report_no_fetch_flag(self, monkeypatch):
        from bond_management.scripts import historical_report

        called = []
        monkeypatch.setattr(
            historical_report, "main", lambda no_fetch=False: called.append(no_fetch)
        )
        cli.main(["historical-report", "--no-fetch"])
        assert called == [True]

    def test_ibkr_runs_ibkr_api(self, monkeypatch):
        from bond_management.scripts import ibkr_api

        called = []
        monkeypatch.setattr(ibkr_api, "main", lambda: called.append("ibkr"))
        cli.main(["ibkr"])
        assert called == ["ibkr"]

    def test_no_subcommand_prints_the_help(self, capsys):
        cli.main([])
        out = capsys.readouterr().out
        assert "usage: python -m bond_management" in out
        for command in ("live-report", "zhistory", "historical-report", "ibkr"):
            assert command in out

    def test_unknown_subcommand_exits(self):
        with pytest.raises(SystemExit) as exc:
            cli.main(["nope"])
        assert exc.value.code == 2

    def test_alt_history_is_rejected(self):
        with pytest.raises(SystemExit) as exc:
            cli.main(["alt-history"])
        assert exc.value.code == 2

    def test_history_is_absorbed_by_historical_report(self):
        with pytest.raises(SystemExit) as exc:
            cli.main(["history"])
        assert exc.value.code == 2
