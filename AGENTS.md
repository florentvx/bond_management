# AGENTS.md

## Project goal

Load UK **gilt** (government bond) market data, modelize the market from it, and use that
to manage a gilt bond portfolio.

Concretely, the project today covers the data layer (joining a live price feed with the
official DMO inventory on ISIN, cached on disk) plus the first modeling pieces: a gilt
cashflow/pricing engine (`pricing.py`, validated against the feed's own columns) and a
z-spread curve calibrated on the priced population, weighted toward par so the
tax-skewed low-coupon gilts don't drag it (`zspread.py`).
Still to come: the rest of the portfolio layer (position tracking, P&L, trade decisions).

## `ibkr` rework plan (executed; plan file deleted)

The approved plan for the `ibkr` command rework (raw positions cache +
HTML positions report, cash ledger, parked zero-coupon table) is fully
implemented and documented above; its plan file
(`~\.local\share\opencode\plans\sniffy-honking-squid.md`) has been deleted
after execution. This AGENTS.md section is the reference for the `ibkr`
surface: consult it before touching `bond_management/scripts/ibkr_api.py`,
`__main__.py`, `AGENTS.md` docs, or `tests/test_ibkr_api.py`.

## Remediation plan (completed)

Every item of the former `FULL_REVIEW.md` has been fixed per an earlier plan
(historically also named `sniffy-honking-squid.md` in
`~/.local/share/opencode/plans/`, since overwritten by the active ibkr plan),
each with a regression test, and `FULL_REVIEW.md` has been deleted.
Both gates are green: `.venv/Scripts/python -m pytest -q` + `ruff check .`.

- [x] 1. `indexation_lag` field on `Bond` (3/8-month groups no longer conflated)
- [x] 2. Cache validation: refuse to cache empty/partial/corrupt scrapes, return last good file
- [x] 3. Import fallback: `if __package__` instead of `try/except ImportError` (no masked errors)
  — later superseded: executables moved to the repo root, package imports are plain relative
- [x] 4. Accurate post-fetch "close" message + no sleep before the final retry raise
- [x] 5. `num()` handles vulgar fractions (`4¼`, `1 1/8%`)
- [x] 6. Footer/blank D1A rows no longer corrupt `section`
- [x] 7. Graceful degradation when a DMO inventory refresh fails (use cached workbook)
- [x] 8. Remove dead `[tool.hatch]` config from `pyproject.toml`
- [x] 9. Remaining test gaps (`raise_for_status`, unresolvable ISINs)
- [x] 10. AGENTS.md accuracy pass (API name, dependency roles, cache-validation note)
- [x] 11. Delete `FULL_REVIEW.md` once everything is green

## Command consolidation plan (executed; plan file deleted)

The approved plan for the command consolidation (phases 1-6) is fully
implemented; its plan file (`~/.local/share/opencode/plans/command-consolidation.md`)
has been deleted after execution, like the ibkr plan. This section is the
reference for the command surface: consult it before touching
`bond_management/__main__.py`, the report scripts, or the report tests.

**Report commands** are self-contained HTML (or CSV) written to `screens/`, no
clipboard, no auto-open; `__main__.py` dispatches to `bond_management.scripts`:

```bash
python -m bond_management                      # prints help (heads() gone)
python -m bond_management live-report          # yield table + par-curve chart -> screens/live_report_YYYYMMDD.html
python -m bond_management zhistory             # pillar z-spreads over screens/history -> screens/zspread_history.csv
python -m bond_management historical-report [--no-fetch]
                                               # history fetch + recalibration + evolution analytics
                                               # -> screens/historical_report_YYYYMMDD.html
python -m bond_management ibkr                 # positions cache + HTML positions report (no clipboard)
```

Superseded and deleted along the way: `table` and `graph` (merged into
`live-report`), `alt-history` (renamed to `zhistory`), `zhistory`'s old
cached-snapshot replay (replaced by the history replay), `history` (absorbed
by `historical-report`), the bare-run `heads()`,
`core/plot_yield_curve_evolution.py` (folded into `historical_report.py`) and
`fetch_history.py`'s argparse CLI (it is library code now). The `gilts_*.csv`
snapshot batch keeps running unchanged but is **secondary** - its concept is
an *intraday snapshot*, not a daily close (wording only, behaviour untouched).
(Note: the replay reads giltsyield.com history in
`screens/history/all_gilts_history.csv` - same source as the live feed, not an
exchange/LSE feed.)

What the pieces do:

- `scripts/live_report.py` — `load_data()` → `zspread.fit` → yield table +
  fit summary + par-curve chart → one HTML (via `yield_table.build_table` /
  `diff_stats` and `generate_graph.build`).
- `scripts/zspread_history.py` — `calibrate_history()` replays `zspread.fit`
  over `screens/history/*.csv` (ProcessPool) → `screens/zspread_history.csv`.
- `scripts/historical_report.py` — `ensure_history()` (absent → full fetch,
  stale vs `feed_date()` → incremental from `max(date)+1`, `--no-fetch`
  offline, network failure with a file on disk warns and carries on)→
  `zspread_history.calibrate_history()` → in-memory filter at
  `ANALYSIS_START` = 2026-03-01 → `sample_dates()` / `build_analytics()`
  (vol vector + correlation matrix) / `plot_evolution()` (title spans the
  frame's dates, PNG at `screens/yield_curve_evolution.png`)→
  `screens/historical_report_YYYYMMDD.html`. The history CSV is never
  rewritten by the analysis.
- `scripts/fetch_history.py` — merge/fetch library for the above (no CLI).
- `scripts/report_html.py` — shared page shell, DataFrame table, PNG→base64.
- `SCREENS_DIR` — one absolute `Path(__file__).resolve().parents[1] / "screens"`
  in `bond_management/__init__.py`; every command resolves `screens/` from the
  repo root and works from any cwd. `ibkr_api` keeps module-level `SCREENS` /
  `OUT_FILE` / `CASH_FILE` and resolves `update_history` /
  `update_cash_history`'s `path` at call time, so tests can repoint them
  (`patch_screens` instead of `monkeypatch.chdir`).

Tests: `test_main.py` (four-command dispatch, help on a bare run, exit 2 for
unknown / `alt-history` / `history`), `test_live_report.py`,
`test_historical_report.py` (offline fetch + calibration, byte-identical
history CSV, analytics), `test_zspread_history.py`; `test_generate_graph.py`,
`test_fetch_history.py` and `test_ibkr_api.py` — kept, except for the `patch_screens` change above.

Not touched by this plan: `dmo.py` CLI, `fetch_gilt_history.py` CLI,
pricing/zspread core behaviour, `screens/` cache contents. (`ibkr` was
reworked separately under the ibkr plan above.)

## Layout

Standard installable package layout (repo root ≠ package):

- `pyproject.toml` — package metadata (`bond-management`), runtime dependencies,
  setuptools package discovery, pytest `testpaths`. Install with `pip install -e .`
  (already done in `.venv`; a fresh clone needs it once).
- `bond_management/` — the importable package:
  - `__init__.py` — entry point and data-loading orchestration. Public API
    (`__all__`): `load_data(out_dir="screens") -> (prices_df, list[Bond])`,
    `load_gilt_prices`, `scrape_gilts`, `cached_prices`, `feed_date`, `num`,
    `Bond`, `SCREENS_DIR` (the absolute `screens/` path every command uses).
  - `__main__.py` — CLI entry point: argparse subcommands dispatching to
    `bond_management.scripts`; `python -m bond_management` on its own prints
    the help (exit 0), an unknown subcommand exits 2. The subcommands:
    `live-report` writes the self-contained live report
    (`screens/live_report_YYYYMMDD.html`; it replaced `table` and `graph`),
    `zhistory` the pillar z-spread history replayed over `screens/history/*.csv`
    (`screens/zspread_history.csv`; it replaced `alt-history` and the old
    cached-snapshot replay), `historical-report [--no-fetch]` the full history
    pipeline (`screens/historical_report_YYYYMMDD.html`; it replaced
    `history`), `ibkr` the IBKR positions screen (raw positions cache + HTML
    positions report).
  - `core/` — domain models, pricing analytics, curve calibration, date logic, and utilities:
    - `bond.py` — `Bond` class: every D1A field per gilt (isin, market, indexation_lag, section, dates, amounts, base RPI, ...).
    - `pricing.py` — gilt cashflows and analytics (conventional gilts): coupon schedule, ICMA accrued, price/yield, duration, convexity.
    - `zspread.py` — z-spread curve over benchmark tenors, Gauss-Newton par-weighted calibration.
    - `dates.py` — date utilities, bank holidays, close times, business day arithmetic.
    - `dmo.py` — UK DMO "Gilts in Issue" (report **D1A**) downloader + `.xls` parser (`python bond_management/core/dmo.py`).
    - `fetch_gilt_history.py` (library + its own `--ticker` CLI).
  - `scripts/` — report scripts run by `__main__.py`, plus their shared renderer:
    - `yield_table.py` — library: `build_table()` recalculates feed yields against the
      pricing engine, `diff_stats()` summarises the diff-bp column (no CLI of its own).
    - `generate_graph.py` — library: `build()` calibrates the z-spread curve, draws the
      par-yield vs market chart and writes `screens/par_yield_curve_YYYYMMDD.png`
      (no CLI of its own; called by `live_report.py`).
    - `report_html.py` — shared HTML renderer: `page()` shell with inline CSS,
      `table()` DataFrame wrapper, `png_data_uri()` base64 embed (stdlib only).
    - `live_report.py` — the live report: yield table + fit summary + par-curve chart
      -> `screens/live_report_YYYYMMDD.html` (`python -m bond_management live-report`).
    - `zspread_history.py` — replays calibration over `screens/history/*.csv`
      (`python -m bond_management zhistory`).
    - `fetch_history.py` — merge/fetch library for the above (no CLI).
    - `historical_report.py` — the history pipeline: `ensure_history()` tops up
      `screens/history/all_gilts_history.csv` (or skips it with `--no-fetch`),
      recalibrates the pillar z-spreads, then writes the evolution chart
      (`screens/yield_curve_evolution.png`) and the analytics page
      -> `screens/historical_report_YYYYMMDD.html`
      (`python -m bond_management historical-report`).
    - `ibkr_api.py` — IBKR Flex statement (credentials from env or the gitignored
      `secrets/ibkr.env`). Today's raw `OpenPosition` dump
      (`screens/ibkr_positions_YYYYMMDD.csv`) short-circuits the IBKR request;
      a fetching run reconciles trades into `screens/ibkr_trades.csv` and cash
      transactions into `screens/ibkr_cash.csv` first (write order: trades,
      cash, positions last, so a crash never leaves a positions file without
      its ledger merges). Every run — cached or fetched — rebuilds
      `screens/ibkr_positions_report_YYYYMMDD.html` against the fresh feed:
      one row per held bond (notional, cost, clean price, accrued, coupons
      collected, PnL = (clean + accrued) × notional/100 − cost + coupons),
      the trade ledger enriched by `trades_report` (trade date, total cost,
      coupons received, current value, PnL — its TOTAL row is the open
      portfolio if sold), the cash ledger as downloaded (sections only while
      they hold rows), footnotes for what could not be priced or costed, no
      clipboard. The
      zero-coupon table (`zero_coupon_table`, `show`) is parked — kept with
      its tests, not called.
- `screens/` — **gitignored** local data cache: `gilts_YYYYMMDD.csv` (intraday
  snapshots), `gilts_in_issue_YYYYMMDD.xls` (inventory), `history/*.csv`
  (giltsyield daily history), the IBKR ledgers (`ibkr_trades.csv`,
  `ibkr_cash.csv`), the daily raw-positions cache (`ibkr_positions_YYYYMMDD.csv`),
  plus generated output
  (`par_yield_curve_YYYYMMDD.png`, `live_report_YYYYMMDD.html`,
  `historical_report_YYYYMMDD.html`, `yield_curve_evolution.png`,
  `ibkr_positions_report_YYYYMMDD.html`, `zspread_history.csv`). A fresh clone starts
  empty and downloads on first run. Do not delete casually; `load_data()` makes live
  network calls and writes here (path is absolute — every command resolves it
  from the repo root, so any cwd works).
- `tests/` — offline pytest suite (network monkeypatched, temp dirs for caches). Run with
  `.venv/Scripts/python -m pytest -q` from the repo root. `tests/fixtures/` holds committed
  snapshots (a Friday-close feed CSV + the inventory fields extracted from a D1A workbook)
  that the pricing and z-spread calibration tests replay.
- `.venv/` — Python 3.12 virtualenv (gitignored).

There is no `README`, no CI. Lint: `ruff` (installed in `.venv`, default rules — no
config file); `ruff format` would rewrap most files, but is not enforced.

## Data sources

1. **giltsyield.com** (`https://giltsyield.com/bond/`) — scraped HTML table of
   conventional gilt prices: clean/dirty price, accrued interest, modified duration,
   gross yield, DMO yield, coupon, maturity, TIDM, ISIN, and a "Market data as of"
   timestamp (treated as UTC). Feed carries conventional gilts only (71 rows currently).
2. **DMO** (`dmo.gov.uk`, report `D1A`) — official inventory, all gilts in issue
   (conventional + index-linked, ~105): amount in issue, redemption/ex-dividend dates,
   base RPI, maturity buckets (Ultra-Short / Short / Medium / Long), indexation lag.
   Downloaded as legacy OLE2 `.xls`.

The join key between the two is **ISIN** (`GB[0-9A-Z]{10}`); TIDM is kept alongside for
the price feed.

## Running

```bash
# activate venv (Windows)
.venv/Scripts/activate

# once after a fresh clone (editable install makes `import bond_management` resolve)
pip install -e .

# prints the help (a bare run no longer loads data)
python -m bond_management

# DMO inventory only (today's COB, or latest published)
python bond_management/core/dmo.py
python bond_management/core/dmo.py --date 02/10/2026 --out screens
python bond_management/core/dmo.py --force   # ignore the cache, hit DMO again

# self-contained live report: yield table + fit summary + par-curve chart
python -m bond_management live-report   # -> screens/live_report_YYYYMMDD.html

# pillar z-spreads replayed over screens/history/*.csv -> screens/zspread_history.csv
python -m bond_management zhistory   # or: python bond_management/scripts/zspread_history.py

# full history pipeline: top up screens/history/*.csv from giltsyield.com
# (absent -> full fetch, stale -> incremental; --no-fetch never touches the
# network), recalibrate the pillar z-spreads, then write the evolution chart
# and the analytics page -> screens/historical_report_YYYYMMDD.html
python -m bond_management historical-report
python -m bond_management historical-report --no-fetch

# IBKR Flex statement: reconcile screens/ibkr_trades.csv + screens/ibkr_cash.csv
# and cache today's raw positions (delete screens/ibkr_positions_YYYYMMDD.csv to
# refetch); every run rebuilds the positions report from the fresh feed
# -> screens/ibkr_positions_report_YYYYMMDD.html (no clipboard)
python -m bond_management ibkr

# tests (offline)
python -m pytest -q

# lint
python -m ruff check .
```

Debug via VS Code "Python Debugger: Current File" (`.vscode/launch.json`).

## Conventions

- **Cache freshness:** the `gilts_*.csv` **intraday snapshot** is reused only once its
  `as_of` reaches that day's
  **17:00 UTC close** (`CLOSE`); weekends *and England & Wales bank holidays* (computed
  in `bank_holidays()`, one-off extras excluded) fall back via `feed_date`. Empty, corrupt
  or missing-still-live-gilt scrapes are never cached — the newest good `gilts_*.csv` is
  kept and returned instead (a gilt that matured out of the feed since that snapshot is
  expected, checked per ISIN in `scrape_problems`, not a partial scrape). The newest
  `gilts_in_issue_*.xls` by filename is reused, re-downloaded when
  older than `dmo.MAX_AGE_DAYS` (31) or when a priced ISIN is missing; `force=True` /
  `--force` skips both caches. The snapshot batch is secondary now — the z-spread
  history comes from `zhistory` over `screens/history/*.csv`.
- **Bot protection:** DMO and IBKR Flex both require `curl_cffi` Chrome impersonation —
  plain `requests` gets a ShieldSquare CAPTCHA (DMO) or an Akamai 403 Access Denied
  page (IBKR). DMO retries with linear backoff (`15 * attempt` s) on 403/429
  or captcha pages; fresh session per retry.
- **Errors:** expected conditions (COB not yet published, weekend, missing ISIN) print a
  message and degrade gracefully — a failed DMO refresh falls back to the newest cached
  workbook; `RuntimeError` / `ValueError` only for real failures (blocked network, date
  out of DMO's range).
- **Style:** module docstring = user documentation; `UPPER_CASE` module constants;
  small helper functions with one-line docstrings; `print()` for user-facing messages
  (no logging); plain stdlib + pandas, no type hints, no dataclasses/config files.
- **Todos:** keep the todo list updated as you progress — call `todowrite` after each
  step (mark completed, next in_progress) so the sidebar doesn't go stale.
- **Clipboard:** no current command copies to the clipboard; reports write
  self-contained HTML to `screens/` instead (no `plt.show()`, no auto-open).
  The parked `ibkr.show()` would still copy if it were called.
- **Pricing conventions:** yields are decimals, prices per £100 nominal. `compound="semi"`
  (the default) is ICMA actual/actual semi-annual — the UK market/DMO standard, matches the
  feed's `dmo_yield_pct` (median ~0.4bp on the calibrated snapshot); `compound="annual"`
  (annual, actual/365.25) matches the feed's `gross_yield_pct` (its own convention, median
  ~0.3bp). Settlement is the caller's choice — the feed's `as_of` implies T+1 (business day).
  from a gilt's D1A `ex_dividend_date`, settling inside `[ex_date, the coupon that ex-date
  detaches)` drops that coupon and zeroes accrued (the redemption amount is still received,
  at its own date when the dropped coupon is the final one); once that coupon is paid the
  gilt trades cum again — the D1A field is point-in-time as of the inventory, so an ex-date
  already in the past does not on its own mean ex-dividend. A gilt issued after the last
  scheduled coupon — e.g. T30K, first
  issued 11/09/2026 — is anchored at its D1A `first_issue_date` via `Bond.schedule`: accrual
  and the current-period fraction run from the issue date and the first coupon is the full
  coupon (DMO's convention, matched within ~2bp on every calibrated feed row). The feed's
  accrued/dirty/duration for such new issues follow a pro-rated-stub model its DMO-yield
  column does not, so calibration solves engine yields from clean + the engine's accrued
  rather than from the feed's dirty.
- **Z-spread curve:** eight benchmark nodes (`DEFAULT_TENORS` = 0.5/1/3/5/10/20/30/50y),
  interpolated linearly and flat outside them; cashflows are discounted continuously,
  `exp(-z(T) * (T - settlement))` over `(date - settlement).days / 365.25` years, so
  z-spreads and residuals are decimals (the `fit` report quotes residuals in bp) while
  prices stay per £100 nominal. `fit()` rolls the feed's `as_of` to T+1 (`next_business_day`)
  and targets clean + the engine's accrued — the pricing tests' `dirty_of` convention —
  minimising Σ (weight · residual)² with z-units throughout (a bp weighs the same for
  a 1y and a 45y gilt), each gilt's contribution scaled by `price_weight`: a normal
  law (σ = `WEIGHT_SIGMA` = 20 price points) around par, so deep-discount low-coupon
  gilts — TG61 at 22.7, TR73 at 28.3, rich on UK tax treatment rather than yield —
   carry weight ≈ 0 and cannot drift the curve (the report has the weight per gilt,
   `generate_graph.build()` prints the lightest). Gilts maturing within `MIN_LIFE_DAYS`
  (30) of settlement are left out with a printed note — a bond days from redemption
  says nothing about the curve (T26A on both snapshots) — leaving residuals within
  ~30bp for everything the fit counts (median ~3bp); the ignored deep discounts sit
  up to ~30bp away by construction, which is the point.
- **Par curve (`generate_graph.py`):** one synthetic gilt per grid point — semi-annual
  coupon, settlement mid-period (a coupon `SETTLE_LAG` = 91 days back, so accrued is a
  quarter's coupon), redemption 0.25y…50.25y in six-month steps — and its coupon is the
  one pricing at clean 100 under the curve; clean price is affine in the coupon, so two
  `curve_price` evaluations (0% and 1%) solve it exactly. Gilts plot at their own
  semi-annual YTM (T+1 settlement, engine accrued), the sub-month ones left out as in
  the fit, colour = `fit`'s `residual_bp`
  (positive = cheap) — a price residual against the fitted curve on the gilt's own
  cashflows, so for low-coupon gilts it can read opposite to the point's side of the
  par line (par yield is coupon-weighted, their YTM is redemption-weighted); grid
  points outside 0.5–50y are drawn dashed over the flat part.
- Imports: the package's modules use plain relative imports (`from . import dmo`) and
  are library code — `bond_management/__main__.py` dispatches to scripts in
  `bond_management.scripts` via relative imports (`from .scripts import live_report`).
  The scripts import the package absolutely (`from bond_management import ...`),
  resolved by the editable install or by the root being on `sys.path` when run from
  there, so a missing third-party dependency surfaces with its own ImportError instead
  of a masked one.

## Dependencies (declared in `pyproject.toml`)

Runtime: `pandas`, `requests` (price feed + gilt history), `beautifulsoup4` (price feed only),
`curl_cffi` (DMO + IBKR Flex — required for the package to import at all; both gate
bot protection, plain `requests` gets a CAPTCHA/403), `xlrd` (DMO only,
legacy `.xls`), `numpy` (z-spread calibration + `ibkr_api`), `matplotlib`
(`generate_graph.py`, `live_report.py` and `historical_report.py` only).
Optional extras: `test` = `pytest`,
`lint` = `ruff`.

Installed in `.venv` but not declared — likely intended for the portfolio layer:
`yfinance`, `peewee` (SQLite ORM), `websockets`.

## Gotchas

- `screens/` is gitignored — only `.gitignore`, `AGENTS.md`, `LICENSE`, `pyproject.toml`,
  `bond_management/`, `tests/` are tracked.
- Running `load_data()` hits the network and writes to `screens/`.
- Date-stamped filenames are the cache keys; freshness rules are filename- and
  clock-based, not content-based.
- Index-linked gilts exist in the DMO inventory but not in the price feed — expect
  unmatched ISINs on that side of the join.
