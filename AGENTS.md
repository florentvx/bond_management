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

## Active plan (executed)

**`~\.local\share\opencode\plans\sniffy-honking-squid.md`** (i.e.
`C:\Users\flore\.local\share\opencode\plans\sniffy-honking-squid.md`) — the
approved plan for the `ibkr` command rework (raw positions cache +
HTML positions report, cash ledger, parked zero-coupon table), now fully
implemented and documented above. It stays the reference for the `ibkr`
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

## Command consolidation plan (phase 1 done)

Approved plan. Phase 1 (`live-report`) is executed; phases 2–6 are pending,
partly superseded by the `alt-history` → `zhistory` rename below.

**Executed after phase 1 — `alt-history` renamed to `zhistory`:** the history
replay *is* `zhistory` now (`scripts/zspread_history.py`, cut-pasted from
`core/zspread_history_alt.py`, which is deleted). The old cached-snapshot
replay (`scripts/zspread_history.py` over `gilts_*.csv` + its tests) is gone;
the output is `screens/zspread_history.csv` (the `_alt` suffix and the
alt-vs-original comparison are gone); `alt-history` is no longer a subcommand.
The `gilts_*.csv` snapshot batch keeps running unchanged but is now
**secondary** — its concept is an *intraday snapshot*, not a daily close
(wording only, behaviour untouched).

Target CLI surface — reports are self-contained HTML written to `screens/`,
no clipboard, no auto-open:

```bash
python -m bond_management                      # prints help (heads() gone)
python -m bond_management live-report          # yield table + par-curve chart -> screens/live_report_YYYYMMDD.html
python -m bond_management zhistory             # pillar z-spreads over screens/history -> screens/zspread_history.csv
python -m bond_management historical-report [--no-fetch]
                                               # evolution analytics + history fetch absorption
                                               # -> screens/historical_report_YYYYMMDD.html
python -m bond_management ibkr                 # positions cache + HTML positions report (no clipboard)
```

Deleted so far: `table`, `graph` (merged into `live-report`), `alt-history`
(renamed to `zhistory`), and `zhistory`'s cached-snapshot replay (replaced by
the history replay). Still to delete: `history` (absorbed by
`historical-report`) and the bare-run `heads()`. (Note: the replay reads
giltsyield.com history in `screens/history/all_gilts_history.csv` — same
source as the live feed, not an exchange/LSE feed.)

### Phase 1 — `live-report` (merges table + graph) — done

1. `scripts/yield_table.py` → library only: extract
   `build_table(prices, bonds, settle) -> DataFrame`; delete `main()`, the
   `to_clipboard()` call, and `__main__`. (Also gained `diff_stats()` for the
   report's diff-bp summary.)
2. `scripts/generate_graph.py` keeps its plotting functions (`par_curve`,
   `gilt_yields`, `plot`, ...); split `main()` into a `build()` returning the
   figure + fit summary; drop `plt.show()` and `__main__`. Still writes
   `screens/par_yield_curve_YYYYMMDD.png`, also embedded in the HTML as base64.
3. New `scripts/report_html.py` — shared renderer: page shell (inline CSS),
   `DataFrame.to_html` wrapper, PNG→base64 helper. Stdlib only (it never
   imports pandas itself; it wraps whatever DataFrame it is handed).
4. New `scripts/live_report.py` — `load_data()` → `zspread.fit` → table →
   chart → one self-contained HTML: header (feed/T+1 dates), fit summary
   (8 pillars, residual median/max, lightest weights), par-curve image, yield
   table + diff-bp stats (median/max/within-0.5bp/worst-4). No clipboard,
   no `plt.show()`.

Pulled forward from later phases (needed for a coherent CLI/tests): the
`live-report` subcommand is already wired into `__main__.py` (replacing the
`table`/`graph` dispatches — phase 3 item 11's `__main__.py` rewrite is partly
done: `heads()` and the other subcommands are untouched), and the `test_main.py`
dispatch rewrite plus the skip-missing-bond move to a `build_table` test and
the new `test_live_report.py` are in (phase 4 items 12–13, except the
no-subcommand→help change; `test_report_html.py` added too).

### Phase 2 — `historical-report` (renamed alt-history)

Superseded in part by the `alt-history` → `zhistory` rename above: item 5's
move already happened (module at `scripts/zspread_history.py`, output
`screens/zspread_history.csv`), the alt-vs-original diff of item 8 is gone,
and `zhistory` covers the plain replay. What remains if `historical-report`
still goes ahead: items 6–7 and 9 (evolution analytics, fetch absorption,
HTML shell).

5. Move `core/zspread_history_alt.py` → `scripts/historical_report.py`
   (calibration, ProcessPool, `zspread_history_alt.csv` output kept); delete
   the core module.
6. Fold in `core/plot_yield_curve_evolution.py`, then delete it — filter dates
   **in memory only** (never rewrite `zspread_history_alt.csv`), sample dates
   and plot title dynamic instead of hardcoded "March – October 2026".
7. Absorb the `history` fetcher: absent
   `screens/history/all_gilts_history.csv` → full fetch from the default
   start; stale (`max(date) < feed_date()`) → incremental fetch from
   `max(date)+1` via `fetch_all_historical_prices(ticker="all", ...)` merge
   logic; `--no-fetch` for offline. Network failure with existing data warns
   and uses what's on disk.
8. HTML: z-spread pillar history table, evolution chart (base64), vol vector +
   correlation matrix, alt-vs-original diff only if legacy
   `screens/zspread_history.csv` exists (it stops being regenerated but stays
   valid for its common dates).
9. `scripts/fetch_history.py` keeps merge/fetch functions (library for step 7)
   but loses argparse `main()` and `__main__`.

### Phase 3 — deletions

Item 11 is partly done already (the `live-report` subparser and docstring are
in; `heads()` and the other subcommands are not yet touched).

10. `scripts/zspread_history.py` + `tests/test_zspread_history.py`
    (zhistory's cached-snapshot replay is redundant) — **done**: both deleted
    and `scripts/zspread_history.py` recreated as the history replay; the new
    `tests/test_zspread_history.py` covers that replay.
11. `__main__.py`: subparsers `live-report`, `historical-report`
    (`--no-fetch`), `ibkr`; remove `heads()`/`load_data`; no-subcommand →
    `parser.print_help()`; update the module docstring.

### Phase 4 — tests

Items 12–13 are largely done already (see the Phase 1 note); 14–15 remain.

12. Rewrite `tests/test_main.py` dispatch tests for the three commands;
    no-subcommand → help; unknown → exit 2; move the skip-missing-bond
    assertion to a `build_table` test.
13. New `tests/test_live_report.py`: monkeypatched `load_data` + fixtures →
    HTML written, contains table rows + base64 `<img>`, never calls
    `to_clipboard`.
14. New `tests/test_historical_report.py`: fixture history CSV, monkeypatched
    fetch (offline) → HTML + `zspread_history_alt.csv` written; regression:
    input history CSV byte-identical after the run; `--no-fetch` skips the
    fetcher.
15. Keep `test_generate_graph.py`, `test_fetch_history.py`,
    `test_ibkr_api.py` as-is.

### Phase 5 — remaining findings

16. Stale docstring: `core/dmo.py:7` "repo-root `dmo.py` executable" →
    `python bond_management/core/dmo.py`.
17. cwd-dependent `screens/`: one absolute
    `SCREENS_DIR = Path(__file__).resolve().parents[1] / "screens"` in
    `bond_management/__init__.py`, used as the default in `__init__`,
    `dmo.py`, `ibkr_api.py`, `fetch_history.py` and both report scripts —
    commands work from any cwd; tests keep passing explicit tmp paths.

### Phase 6 — docs + gates

18. AGENTS.md accuracy pass for the new command surface (Running, Layout,
    Conventions: no current command copies to the clipboard) — done alongside
    phase 1 for the `live-report` surface; re-check once phases 2–5 land.
19. Gates green: `.venv/Scripts/python -m pytest -q` + `ruff check .`.

Not touched by this plan: `dmo.py` CLI, `fetch_gilt_history.py` CLI,
pricing/zspread core, `screens/` cache contents. (`ibkr` was reworked
separately under the active ibkr plan above.)

## Layout

Standard installable package layout (repo root ≠ package):

- `pyproject.toml` — package metadata (`bond-management`), runtime dependencies,
  setuptools package discovery, pytest `testpaths`. Install with `pip install -e .`
  (already done in `.venv`; a fresh clone needs it once).
- `bond_management/` — the importable package:
  - `__init__.py` — entry point and data-loading orchestration. Public API
    (`__all__`): `load_data(out_dir="screens") -> (prices_df, list[Bond])`,
    `load_gilt_prices`, `scrape_gilts`, `cached_prices`, `feed_date`, `num`, `Bond`.
  - `__main__.py` — CLI entry point: `python -m bond_management` prints the heads of
    both sources, `python -m bond_management live-report` writes the self-contained
    live report (`screens/live_report_YYYYMMDD.html`; it replaced the `table` and
    `graph` subcommands), `python -m bond_management zhistory` the pillar z-spread
    history replayed over `screens/history/*.csv` (`screens/zspread_history.csv`;
    it replaced `alt-history` and the old cached-snapshot replay),
    `python -m bond_management history` the historical price fetch,
    `python -m bond_management ibkr` the IBKR positions screen (raw positions
    cache + HTML positions report; argparse subcommands dispatching to
    `bond_management.scripts`; heads works anywhere).
  - `core/` — domain models, pricing analytics, curve calibration, date logic, and utilities:
    - `bond.py` — `Bond` class: every D1A field per gilt (isin, market, indexation_lag, section, dates, amounts, base RPI, ...).
    - `pricing.py` — gilt cashflows and analytics (conventional gilts): coupon schedule, ICMA accrued, price/yield, duration, convexity.
    - `zspread.py` — z-spread curve over benchmark tenors, Gauss-Newton par-weighted calibration.
    - `dates.py` — date utilities, bank holidays, close times, business day arithmetic.
    - `dmo.py` — UK DMO "Gilts in Issue" (report **D1A**) downloader + `.xls` parser (`python bond_management/core/dmo.py`).
    - `fetch_gilt_history.py`, `plot_yield_curve_evolution.py`.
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
    - `fetch_history.py` — fetches historical prices for live conventional gilts.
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
      footnotes for what could not be priced or costed, no clipboard. The
      zero-coupon table (`zero_coupon_table`, `show`) is parked — kept with
      its tests, not called.
- `screens/` — **gitignored** local data cache: `gilts_YYYYMMDD.csv` (intraday
  snapshots), `gilts_in_issue_YYYYMMDD.xls` (inventory), `history/*.csv`
  (giltsyield daily history), the IBKR ledgers (`ibkr_trades.csv`,
  `ibkr_cash.csv`), the daily raw-positions cache (`ibkr_positions_YYYYMMDD.csv`),
  plus generated output
  (`par_yield_curve_YYYYMMDD.png`, `live_report_YYYYMMDD.html`,
  `ibkr_positions_report_YYYYMMDD.html`, `zspread_history.csv`). A fresh clone starts
  empty and downloads on first run. Do not delete casually; `load_data()` makes live
  network calls and writes here (path is relative to the current working directory —
  run from the repo root).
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

# load both sources (cached; refreshes stale data) and print heads
python -m bond_management

# DMO inventory only (today's COB, or latest published)
python bond_management/core/dmo.py
python bond_management/core/dmo.py --date 02/10/2026 --out screens
python bond_management/core/dmo.py --force   # ignore the cache, hit DMO again

# self-contained live report: yield table + fit summary + par-curve chart
python -m bond_management live-report   # -> screens/live_report_YYYYMMDD.html

# refresh screens/history/*.csv from giltsyield.com (merges with existing rows)
python -m bond_management history --ticker all --start-date 1Jan2026

# pillar z-spreads replayed over screens/history/*.csv -> screens/zspread_history.csv
python -m bond_management zhistory   # or: python bond_management/scripts/zspread_history.py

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
- **Bot protection:** DMO requires `curl_cffi` Chrome impersonation — plain `requests`
  gets a ShieldSquare CAPTCHA. Retries with linear backoff (`15 * attempt` s) on 403/429
  or captcha pages; fresh session per retry.
- **Errors:** expected conditions (COB not yet published, weekend, missing ISIN) print a
  message and degrade gracefully — a failed DMO refresh falls back to the newest cached
  workbook; `RuntimeError` / `ValueError` only for real failures (blocked network, date
  out of DMO's range).
- **Style:** module docstring = user documentation; `UPPER_CASE` module constants;
  small helper functions with one-line docstrings; `print()` for user-facing messages
  (no logging); plain stdlib + pandas, no type hints, no dataclasses/config files.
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

Runtime: `pandas`, `requests` (price feed + IBKR), `beautifulsoup4` (price feed only),
`curl_cffi` (DMO only — required for the package to import at all), `xlrd` (DMO only,
legacy `.xls`), `numpy` (z-spread calibration + `ibkr_api`), `matplotlib`
(`generate_graph.py` / `live_report.py` and `plot_yield_curve_evolution.py` only).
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
