import base64

import pandas as pd

from bond_management.scripts import report_html


def test_page_wraps_body_with_title_and_inline_css():
    doc = report_html.page("My report", "<h1>hi</h1>")
    assert doc.startswith("<!DOCTYPE html>")
    assert "<title>My report</title>" in doc
    assert "<style>" in doc  # CSS is inline, no sidecar stylesheet
    assert "<h1>hi</h1>" in doc
    assert doc.endswith("</html>\n")


def test_table_drops_the_index_by_default():
    df = pd.DataFrame({"a": [1.5], "b": ["x"]})
    html = report_html.table(df, float_format=lambda x: f"{x:.1f}")
    assert 'class="dataframe dataframe"' in html
    assert "<td>1.5</td>" in html
    assert "Index" not in html


def test_png_data_uri_round_trips(tmp_path):
    png = tmp_path / "chart.png"
    png.write_bytes(b"\x89PNG fake bytes")
    uri = report_html.png_data_uri(png)
    assert uri.startswith("data:image/png;base64,")
    assert base64.b64decode(uri.partition(",")[2]) == b"\x89PNG fake bytes"
