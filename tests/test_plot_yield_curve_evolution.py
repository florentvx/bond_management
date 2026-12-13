import pandas as pd
import pytest

from bond_management.core import plot_yield_curve_evolution as evolution

TENOR_COLS = ["0.5y", "1y", "3y", "5y", "10y", "20y", "30y", "50y"]


def history_csv(path, dates):
    """A tiny zspread_history.csv: one row per date, tenors drifting up."""
    rows = []
    for i, date in enumerate(dates):
        row = {"feed": date}
        for j, col in enumerate(TENOR_COLS):
            row[col] = 4.0 + 0.01 * i + 0.001 * j
        rows.append(row)
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


class TestGenerateAnalytics:
    def test_analyses_in_memory_and_never_rewrites_the_history(self, tmp_path, monkeypatch, capsys):
        path = history_csv(
            tmp_path / "zspread_history.csv",
            ["2026-02-02", "2026-03-02", "2026-03-03", "2026-03-04"],
        )
        before = path.read_bytes()
        plot = tmp_path / "yield_curve_evolution.png"
        monkeypatch.setattr(evolution, "ZSPREAD_FILE", path)
        monkeypatch.setattr(evolution, "OUT_PLOT_FILE", plot)

        evolution.generate_analytics()

        assert path.read_bytes() == before  # zhistory's output stays whole
        assert plot.exists()
        out = capsys.readouterr().out
        assert "analysing 3 trading days from 2026-03-02 to 2026-03-04" in out
        assert "Updated" not in out

    def test_no_history_file_is_an_error(self, tmp_path, monkeypatch):
        monkeypatch.setattr(evolution, "ZSPREAD_FILE", tmp_path / "absent.csv")
        with pytest.raises(FileNotFoundError, match="absent"):
            evolution.generate_analytics()
