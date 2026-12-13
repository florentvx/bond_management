"""Shared rendering for the self-contained HTML report pages.

Stdlib + pandas only: page() wraps sections in a document with inline CSS,
table() is a thin DataFrame.to_html wrapper, and png_data_uri() embeds a
chart file as a base64 data URI so the page needs no sidecar assets.
"""

import base64

STYLE = """
body { font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 72rem;
       padding: 0 1rem; color: #1a1a1a; }
h1 { font-size: 1.5rem; margin-bottom: 0.2rem; }
h2 { font-size: 1.1rem; margin-top: 2rem; border-bottom: 1px solid #ddd;
     padding-bottom: 0.2rem; }
p.meta { color: #555; margin-top: 0; }
ul.summary { line-height: 1.7; }
img.chart { width: 100%; height: auto; border: 1px solid #ddd; }
table.dataframe { border-collapse: collapse; font-size: 0.85rem; white-space: nowrap; }
table.dataframe th, table.dataframe td { border: 1px solid #ccc; padding: 0.25rem 0.5rem;
     text-align: right; }
table.dataframe th { background: #f2f2f2; }
table.dataframe tbody tr:nth-child(even) { background: #fafafa; }
p.stats { color: #333; }
"""


def page(title, body):
    """A complete HTML document: title, inline CSS and the given body markup."""
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f"<title>{title}</title>\n"
        f"<style>{STYLE}</style>\n"
        "</head>\n"
        "<body>\n"
        f"{body}\n"
        "</body>\n"
        "</html>\n"
    )


def table(df, **kwargs):
    """df.to_html without the index, unless the caller asks otherwise."""
    kwargs.setdefault("index", False)
    kwargs.setdefault("classes", "dataframe")
    return df.to_html(**kwargs)


def png_data_uri(path):
    """data:image/png;base64 URI of the file at `path`."""
    return "data:image/png;base64," + base64.b64encode(path.read_bytes()).decode("ascii")
