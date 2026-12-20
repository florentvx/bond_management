# REVIEW — command consolidation (phases 2–6)

Date: 19/12/2026
Plan: `~/.local/share/opencode/plans/command-consolidation.md` (deleted after
execution, like the ibkr plan). Reference for the resulting surface lives in
`AGENTS.md` → "Command consolidation plan (executed; plan file deleted)".

Gates: `.venv/Scripts/python -m pytest -q` → **275 passed**;
`.venv/Scripts/python -m ruff check .` → **clean**.

## Resulting CLI

```bash
python -m bond_management                      # prints help (heads() gone, exit 0)
python -m bond_management live-report          # unchanged
python -m bond_management zhistory             # unchanged (calibration replay)
python -m bond_management historical-report [--no-fetch]
python -m bond_management ibkr                 # unchanged
```

Unknown subcommand → argparse exit 2; `alt-history` and `history` are gone.

## Step 1 — absolute `SCREENS_DIR`

- `bond_management/__init__.py`: `SCREENS_DIR = Path(__file__).resolve().parents[1] / "screens"`,
  assigned **before** `from .core import dmo` (dmo imports it back); `OUT_DIR = SCREENS_DIR`
  (public name kept for `load_data(out_dir=...)`); `SCREENS_DIR` exported in `__all__`.
  The planned `# noqa: E402` was dropped — ruff's default rules don't enable E402, so the
  directive itself tripped RUF100.
- Consumers now take the shared constant (module-level, monkeypatchable):
  `core/dmo.py` (`from .. import SCREENS_DIR` / script-mode fallback, `OUT_DIR = SCREENS_DIR`),
  `scripts/ibkr_api.py` (`SCREENS = SCREENS_DIR`), `scripts/fetch_history.py`,
  `scripts/live_report.py`, `scripts/generate_graph.py`, `scripts/zspread_history.py`.
- `ibkr_api.update_history(..., path=None)` / `update_cash_history(..., path=None)` resolve
  `path or OUT_FILE` / `CASH_FILE` **inside the body** — a def-time default would bind the
  absolute constant and defeat patching.
- `tests/test_ibkr_api.py`: new `patch_screens(monkeypatch, tmp_path)` helper patches
  `SCREENS`, `OUT_FILE`, `CASH_FILE`; the five `monkeypatch.chdir(tmp_path)` usages are
  replaced. With absolute paths, `chdir` alone would have read/written the real repo
  `screens/`. All other tests already pass explicit tmp paths.
- `tests/test_init.py`: asserts `SCREENS_DIR == repo_root/"screens"` and `OUT_DIR == SCREENS_DIR`.

## Step 2 — new `scripts/historical_report.py`

Module docstring = user docs (command, outputs, `--no-fetch`, fetch rules).

Constants: `ANALYSIS_START = "2026-03-01"`, `TENORS = DEFAULT_TENORS`,
`TENOR_COLS = [f"{t:g}y" for t in DEFAULT_TENORS]` (imported, not duplicated),
`HISTORY_PATH`, `ZSPREAD_OUT`, `EVOLUTION_PNG`, `report_path()`.

Functions (analytics ported from `core/plot_yield_curve_evolution.py`; inputs are
DataFrames — never re-read/re-write files):

1. `ensure_history(path=None, no_fetch=False)` — `path=None` resolves the module global at
   call time (def-time default would defeat patching). Absent → full fetch
   `fetch_all_historical_prices(ticker="all", out_dir=path.parent)`; stale
   (`max(date) < feed_date()`) → incremental from `max(date)+1`; fresh → no-op;
   `--no-fetch` → no-op. Fetch failure **with** a file on disk warns and returns it,
   **without** one propagates (broad `except Exception`, one-line comment — the fetcher
   raises `RuntimeError`/`ValueError`/`PyDataError` plus requests HTTP errors).
2. `sample_dates(dates, n=6)` — `np.linspace` over positions, no hardcoded list, always
   includes first and last; returns everything when there are `<= n`.
3. `build_analytics(df)` → `(vol, corr)` — daily/annualised vol (bp + %) and correlation
   matrix over `TENOR_COLS`, ported as-is; the big console-table prints are gone.
4. `plot_evolution(df, sample, out=None)` — ported chart, **dynamic title** from the
   frame's min/max span (no "March – October 2026" hardcode), in-memory filter only.
5. `main(no_fetch=False)` — `ensure_history` → `zspread_history.calibrate_history(
   history_path=..., out_file=ZSPREAD_OUT)` → filter `feed >= ANALYSIS_START` (empty →
   `ValueError`) → `sample_dates` → `build_analytics` → `plot_evolution` → HTML via
   `report_html` (`page`/`table`/`png_data_uri`): title, meta line (span + N days),
   pillar history table, base64 `<img>`, vol table, correlation matrix →
   `SCREENS_DIR / f"historical_report_{today:%Y%m%d}.html"`. Prints the written path.
   No clipboard, no `plt.show()`.
6. `zspread_history.calibrate_history`'s `FileNotFoundError` now says
   `historical-report` (was `history --ticker all`); `tests/test_zspread_history.py`
   `match=` updated.

## Step 3 — deletions

- Deleted `bond_management/core/plot_yield_curve_evolution.py` and
  `tests/test_plot_yield_curve_evolution.py` (assertions ported into the new test file
  first).
- Rewrote `bond_management/__main__.py`: subparsers `live-report`, `zhistory`,
  `historical-report` (`--no-fetch` → `historical_report.main(no_fetch=...)`), `ibkr`;
  `history` parser + dispatch, `heads()`, `load_data`, `Bond`, `sys` imports all removed;
  no subcommand → `parser.print_help()` (exit 0); module docstring = new surface.
- `scripts/fetch_history.py`: argparse `main()`, `if __name__` block and CLI docstring
  lines removed; `merge_with_existing` / `fetch_all_historical_prices` stay as the library
  `historical_report` calls. `tests/test_fetch_history.py` never tested `main` → untouched.

## Step 4 — tests

- **New `tests/test_historical_report.py`** (offline):
  - `TestEnsureHistory` (autouse fixture repoints `HISTORY_PATH`): absent → full fetch with
    `start_date="2026-01-01"` and `out_dir == path.parent`; stale → `start_date == "2026-10-10"`
    (= `max(date)+1`); fresh → no fetch; `--no-fetch` → never fetches; failure with a file
    warns and keeps it; failure without one raises.
  - `TestSampleDates`, `TestBuildAnalytics` (vol/corr shapes, single-day no-returns),
    `TestPlotEvolution` (PNG written + `ax.set_title` spy proves the title spans the frame).
  - `TestMain`: monkeypatches the four path constants, `fetch_all_historical_prices`,
    `feed_date`, `zspread_history.load_data` + `SerialPool`, fixture
    `FIXTURES/"gilts_20261009.csv"` → HTML with table rows + base64 `<img>`,
    `zspread_history.csv` written, **history CSV byte-identical** after the run,
    `to_clipboard` fails the test; `--no-fetch` skips the fetcher; network failure with an
    existing file still writes the page; history before `ANALYSIS_START` → `ValueError`.
- Rewrote `tests/test_main.py`: dispatch for all four commands (historical-report with and
  without `--no-fetch`), bare run → help text (exit 0), unknown/`alt-history`/`history` →
  exit 2. (The skip-missing-bond assertion was already in `test_yield_table.py` — plan item
  12 needed no move.)
- Kept `test_generate_graph.py`, `test_fetch_history.py`, `test_zspread_history.py`
  (one `match=` change), `test_ibkr_api.py` (only `patch_screens`).

## Step 5 — remaining findings

- `core/dmo.py:7` docstring: "The CLI is the repo-root `dmo.py` executable" →
  "`python bond_management/core/dmo.py`".
- Absolute `screens/` (phase-5 item 17) pulled forward into Step 1 — `historical_report`
  needs `SCREENS_DIR`.

## Step 6 — AGENTS.md + gates

AGENTS.md accuracy pass:

- **Command consolidation section** rewritten as an executed record: plan file deleted,
  final CLI block, what was superseded/deleted, what each script does, the `SCREENS_DIR`
  convention, the test list, and what was not touched.
- **Running**: bare run = help; `history` line dropped; `historical-report [--no-fetch]`
  added with its fetch rules and outputs.
- **Layout**: `__main__.py` (four subcommands, help on bare run, exit 2 unknown);
  `__init__.py` public API + `SCREENS_DIR`; `core/` − `plot_yield_curve_evolution.py`;
  `scripts/` + `historical_report.py`, `fetch_history.py` marked library-only;
  `screens/` + `historical_report_*.html`, `yield_curve_evolution.png`.
- **Gotchas / screens bullet**: path is absolute — every command resolves `screens/` from
  the repo root, so any cwd works (was "relative to the cwd, run from the repo root").
- **Dependencies**: matplotlib now `generate_graph.py`, `live_report.py` and
  `historical_report.py` only.

## Not touched

`dmo.py` CLI, `fetch_gilt_history.py` CLI, pricing/zspread core behaviour, `screens/`
cache contents, `live-report`/`zhistory` behaviour (beyond the `FileNotFoundError`
wording).

## Files changed

```
 M AGENTS.md
 M bond_management/__init__.py
 M bond_management/__main__.py
 M bond_management/core/dmo.py
 D bond_management/core/plot_yield_curve_evolution.py
 M bond_management/scripts/fetch_history.py
 M bond_management/scripts/generate_graph.py
 M bond_management/scripts/ibkr_api.py
 M bond_management/scripts/live_report.py
 M bond_management/scripts/zspread_history.py
 M tests/test_ibkr_api.py
 M tests/test_init.py
 M tests/test_main.py
 D tests/test_plot_yield_curve_evolution.py
 M tests/test_zspread_history.py
?? bond_management/scripts/historical_report.py
?? tests/test_historical_report.py
```
