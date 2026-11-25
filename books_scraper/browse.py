"""A small local web interface for browsing the scraped books.

Runs a standard-library HTTP server on 127.0.0.1 and renders one HTML page with
search, category / rating / stock filters and sorting. Books are read either from
Supabase (server-side, so the key never reaches the browser) or from a JSON file
written by `dry-run --output`, which lets anyone try the interface without credentials.
"""

from __future__ import annotations

import json
import logging
from decimal import Decimal, InvalidOperation
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

log = logging.getLogger(__name__)

COLUMNS = ("upc,title,category,price_incl_tax,currency,rating,in_stock,stock_quantity,"
           "description,image_url,source_url")
SORTS = {
    "title": ("Title (A–Z)", lambda b: (b.get("title") or "").casefold(), False),
    "price_asc": ("Price (low → high)", lambda b: _price(b), False),
    "price_desc": ("Price (high → low)", lambda b: _price(b), True),
    "rating": ("Rating (best first)", lambda b: b.get("rating") or 0, True),
}
PAGE_SIZE = 50


def _price(book: dict[str, Any]) -> Decimal:
    try:
        return Decimal(str(book.get("price_incl_tax")))
    except (InvalidOperation, TypeError):
        return Decimal(0)


def load_from_json(path: Path) -> list[dict[str, Any]]:
    """Accept either the dry-run output ({"rows": [...]}) or a plain list of rows."""
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = data.get("rows", []) if isinstance(data, dict) else data
    if not isinstance(rows, list):
        raise ValueError(f"{path} does not contain a list of book rows")
    return rows


def filter_books(books: list[dict[str, Any]], params: dict[str, str]) -> list[dict[str, Any]]:
    query = params.get("q", "").strip().casefold()
    category = params.get("category", "")
    try:
        min_rating = int(params.get("min_rating") or 0)
    except ValueError:
        min_rating = 0
    in_stock_only = params.get("in_stock") == "1"

    result = [
        b for b in books
        if (not query or query in (b.get("title") or "").casefold())
        and (not category or b.get("category") == category)
        and (b.get("rating") or 0) >= min_rating
        and (not in_stock_only or b.get("in_stock"))
    ]
    _, key, reverse = SORTS.get(params.get("sort", ""), SORTS["title"])
    return sorted(result, key=key, reverse=reverse)


def _stars(rating: Any) -> str:
    n = rating if isinstance(rating, int) and 0 <= rating <= 5 else 0
    return f'<span class="stars" aria-label="{n} out of 5">{"★" * n}{"☆" * (5 - n)}</span>'


def _safe_url(url: Any) -> str:
    text = str(url or "")
    return escape(text) if text.startswith(("https://", "http://")) else ""


def render_page(books: list[dict[str, Any]], params: dict[str, str], source_label: str) -> str:
    categories = sorted({b.get("category") for b in books if b.get("category")})
    shown = filter_books(books, params)
    try:
        page = max(1, int(params.get("page") or 1))
    except ValueError:
        page = 1
    pages = max(1, (len(shown) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(page, pages)
    visible = shown[(page - 1) * PAGE_SIZE : page * PAGE_SIZE]

    def option(value: str, label: str, current: str) -> str:
        sel = " selected" if value == current else ""
        return f'<option value="{escape(value)}"{sel}>{escape(label)}</option>'

    cat_opts = option("", "All categories", params.get("category", "")) + "".join(
        option(c, c, params.get("category", "")) for c in categories)
    rating_opts = "".join(option(str(n), "Any rating" if n == 0 else f"{n}★ and up",
                                 params.get("min_rating", "0")) for n in range(0, 6))
    sort_opts = "".join(option(k, label, params.get("sort", "title")) for k, (label, _, _) in SORTS.items())
    checked = " checked" if params.get("in_stock") == "1" else ""

    cards = []
    for b in visible:
        img = _safe_url(b.get("image_url"))
        link = _safe_url(b.get("source_url"))
        desc = escape((b.get("description") or "No description.")[:220])
        stock = (f'In stock ({b.get("stock_quantity")})' if b.get("in_stock") else "Out of stock")
        title = escape(b.get("title") or "Untitled")
        if link:
            title = f'<a href="{link}" rel="noopener" target="_blank">{title}</a>'
        cards.append(
            '<article class="card">'
            + (f'<img src="{img}" alt="" loading="lazy">' if img else '<div class="noimg"></div>')
            + f'<div class="body"><h2>{title}</h2>'
            + f'<p class="meta">{escape(b.get("category") or "")} · {_stars(b.get("rating"))}'
            + f' · {escape(stock)}</p>'
            + f'<p class="price">{escape(str(b.get("price_incl_tax") or ""))}'
            + f' {escape(b.get("currency") or "")}</p>'
            + f'<p class="desc">{desc}</p></div></article>'
        )

    def page_link(n: int, label: str) -> str:
        qs = urlencode({**params, "page": n})
        return f'<a href="?{escape(qs)}">{escape(label)}</a>'

    pager = ""
    if pages > 1:
        pager = ('<nav class="pager">'
                 + (page_link(page - 1, "← Previous") if page > 1 else "")
                 + f"<span>Page {page} of {pages}</span>"
                 + (page_link(page + 1, "Next →") if page < pages else "")
                 + "</nav>")

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Books to Scrape – browser</title>
<style>
 body{{font:15px/1.45 system-ui,sans-serif;margin:0;background:#f6f5f2;color:#1d1d1b}}
 header{{background:#24364b;color:#fff;padding:18px 24px}} header h1{{margin:0;font-size:22px}}
 header p{{margin:4px 0 0;opacity:.8;font-size:13px}}
 form{{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:14px 24px;background:#fff;
   border-bottom:1px solid #ddd}}
 input[type=search]{{flex:1 1 220px;padding:7px 10px;border:1px solid #bbb;border-radius:6px}}
 select,button{{padding:7px 10px;border:1px solid #bbb;border-radius:6px;background:#fff}}
 button{{background:#24364b;color:#fff;border-color:#24364b;cursor:pointer}}
 .count{{padding:10px 24px;color:#555;font-size:13px}}
 main{{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px;padding:0 24px 24px}}
 .card{{display:flex;gap:12px;background:#fff;border:1px solid #e2e0da;border-radius:8px;padding:12px}}
 .card img,.noimg{{width:72px;height:104px;object-fit:cover;border-radius:4px;background:#e7e4dc;flex:none}}
 .card h2{{font-size:15px;margin:0 0 4px}} .card a{{color:#1f4f82;text-decoration:none}}
 .meta{{margin:0;color:#666;font-size:12.5px}} .stars{{color:#c58a00;letter-spacing:1px}}
 .price{{margin:4px 0;font-weight:600}} .desc{{margin:0;color:#444;font-size:12.5px}}
 .pager{{display:flex;gap:16px;justify-content:center;padding:0 0 28px}}
 :focus-visible{{outline:3px solid #f0a500;outline-offset:2px}}
</style></head><body>
<header><h1>Books to Scrape – browser</h1>
<p>Source: {escape(source_label)} · {len(books)} books loaded</p></header>
<form method="get" role="search">
 <input type="search" name="q" aria-label="Search titles" placeholder="Search titles…"
  value="{escape(params.get("q", ""))}">
 <select name="category" aria-label="Category">{cat_opts}</select>
 <select name="min_rating" aria-label="Minimum rating">{rating_opts}</select>
 <select name="sort" aria-label="Sort by">{sort_opts}</select>
 <label><input type="checkbox" name="in_stock" value="1"{checked}> In stock only</label>
 <button type="submit">Apply</button>
</form>
<p class="count" role="status">{len(shown)} matching book{"" if len(shown) == 1 else "s"}</p>
<main>{"".join(cards) or "<p>No books match these filters.</p>"}</main>
{pager}
</body></html>"""


def make_handler(books: list[dict[str, Any]], source_label: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 (stdlib naming)
            url = urlparse(self.path)
            if url.path not in ("/", "/index.html"):
                self.send_error(404)
                return
            params = {k: v[-1] for k, v in parse_qs(url.query).items()}
            body = render_page(books, params, source_label).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt: str, *args: Any) -> None:
            log.debug("browse: " + fmt, *args)

    return Handler


def serve(books: list[dict[str, Any]], source_label: str, port: int) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(books, source_label))
    print(f"Browsing {len(books)} books at http://127.0.0.1:{port}/  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
