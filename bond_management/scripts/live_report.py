"""Self-contained live report: yield table and par-curve chart on one HTML page.

    python -m bond_management live-report

Loads the feed and the DMO inventory (load_data), rebuilds the yield table
against the pricing engine (yield_table.build_table) and calibrates the
z-spread curve (generate_graph.build, which also draws and saves the
par-curve chart), then writes screens/live_report_YYYYMMDD.html: the feed and
T+1 dates, the fit summary (pillars, residual median/max, lightest weights),
the chart embedded as base64, and the yield table with its diff-bp stats.
Nothing goes to the clipboard.
"""

from pathlib import Path

import matplotlib.pyplot as plt

from bond_management import load_data
from bond_management.core.dates import as_naive, next_business_day
from bond_management.scripts import generate_graph, report_html
from bond_management.scripts.yield_table import build_table, diff_stats

OUT_DIR = Path("screens")

TITLE = "UK gilts - live report"


def render(prices, bonds, out_dir=OUT_DIR):
    """Fit + chart + table -> the report page's path, written under out_dir."""
    feed_day = as_naive(prices["as_of"].iloc[0]).date()
    settle = next_business_day(feed_day)
    fig, summary = generate_graph.build(prices, bonds, feed_day, settle, out_dir)
    plt.close(fig)  # the page embeds the saved PNG, the figure itself is done
    df = build_table(prices, bonds, settle)
    stats = diff_stats(df)

    pillars = ", ".join(f"{t:g}y {v * 100:.2f}%" for t, v in summary["pillars"])
    lightest = ", ".join(f"{tidm} {w:.3g}" for tidm, w in summary["lightest"])
    worst = ", ".join(
        f"{name} {matures} ({d:+.1f}bp)" for name, matures, d in stats["worst"]
    )
    body = "\n".join(
        [
            "<h1>UK gilts - live report</h1>",
            (
                f'<p class="meta">feed {feed_day:%d/%m/%Y} intraday snapshot &middot; settlement T+1 = '
                f"{settle:%d/%m/%Y} ({settle:%A})</p>"
            ),
            "<h2>z-spread fit</h2>",
            '<ul class="summary">',
            f"<li>pillars: {pillars}</li>",
            (
                f"<li>residuals: median {summary['residual_median']:.1f}bp, "
                f"max {summary['residual_max']:.0f}bp "
                f"({summary['fitted']} gilts fitted)</li>"
            ),
            f"<li>lightest weights: {lightest}</li>",
            "</ul>",
            "<h2>par yield curve</h2>",
            (
                f'<img class="chart" src="{report_html.png_data_uri(summary["png"])}" '
                'alt="synthetic par yield curve vs the gilt market">'
            ),
            "<h2>yield table</h2>",
            report_html.table(df, float_format=lambda x: f"{x:7.3f}"),
            (
                f'<p class="stats">{len(df)} conventional gilts |diff| median '
                f'{stats["median"]:.2f}bp, max {stats["max"]:.2f}bp, '
                f'within 0.5bp {stats["within_0_5"]}, within 2bp {stats["within_2"]}'
                f"<br>worst: {worst}</p>"
            ),
        ]
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"live_report_{feed_day:%Y%m%d}.html"
    path.write_text(report_html.page(TITLE, body), encoding="utf-8")
    print(f"wrote {path}")
    return path


def main():
    prices, bonds = load_data()
    return render(prices, bonds, OUT_DIR)


if __name__ == "__main__":
    main()
