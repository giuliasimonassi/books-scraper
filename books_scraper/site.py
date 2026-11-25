"""Build a static, self-contained web page of the books (for GitHub Pages).

`browse` needs a running Python server. This module writes the same kind of
interface as one `index.html` file: the book data is embedded as JSON, and
search, filters, sorting and paging run in the browser. Every value is inserted
with `textContent` / DOM properties, never as HTML, so book data cannot inject markup.
"""

from __future__ import annotations

import json
from html import escape
from pathlib import Path
from typing import Any

FIELDS = ("title", "category", "price_incl_tax", "currency", "rating", "in_stock",
          "stock_quantity", "description", "image_url", "source_url")


def _embed_json(rows: list[dict[str, Any]]) -> str:
    data = [{k: r.get(k) for k in FIELDS} for r in rows]
    text = json.dumps(data, ensure_ascii=False, default=str, separators=(",", ":"))
    # Inside <script>, "</" could end the element early; escape "<" so it can't.
    return text.replace("<", "\\u003c")


def build_site(rows: list[dict[str, Any]], out_dir: Path, generated_at: str, source_label: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "index.html"
    path.write_text(PAGE.replace("__DATA__", _embed_json(rows))
                        .replace("__SOURCE__", escape(source_label))
                        .replace("__GENERATED__", escape(generated_at))
                        .replace("__COUNT__", str(len(rows))), encoding="utf-8")
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    return path


PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Books to Scrape – browser</title>
<style>
 body{font:15px/1.45 system-ui,sans-serif;margin:0;background:#f6f5f2;color:#1d1d1b}
 header{background:#24364b;color:#fff;padding:18px 24px} header h1{margin:0;font-size:22px}
 header p{margin:4px 0 0;opacity:.8;font-size:13px}
 form{display:flex;flex-wrap:wrap;gap:10px;align-items:center;padding:14px 24px;background:#fff;
   border-bottom:1px solid #ddd}
 input[type=search]{flex:1 1 220px;padding:7px 10px;border:1px solid #bbb;border-radius:6px}
 select{padding:7px 10px;border:1px solid #bbb;border-radius:6px;background:#fff}
 .count{padding:10px 24px;color:#555;font-size:13px}
 main{display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:14px;padding:0 24px 24px}
 .card{display:flex;gap:12px;background:#fff;border:1px solid #e2e0da;border-radius:8px;padding:12px}
 .card img,.noimg{width:72px;height:104px;object-fit:cover;border-radius:4px;background:#e7e4dc;flex:none}
 .card h2{font-size:15px;margin:0 0 4px} .card a{color:#1f4f82;text-decoration:none}
 .meta{margin:0;color:#666;font-size:12.5px} .stars{color:#c58a00;letter-spacing:1px}
 .price{margin:4px 0;font-weight:600} .desc{margin:0;color:#444;font-size:12.5px}
 .pager{display:flex;gap:16px;justify-content:center;align-items:center;padding:0 0 28px}
 .pager button{padding:6px 12px;border:1px solid #bbb;border-radius:6px;background:#fff;cursor:pointer}
 footer{padding:0 24px 24px;color:#777;font-size:12px}
 :focus-visible{outline:3px solid #f0a500;outline-offset:2px}
</style></head><body>
<header><h1>Books to Scrape – browser</h1>
<p>Source: __SOURCE__ · __COUNT__ books · generated __GENERATED__</p></header>
<form id="filters" role="search" onsubmit="return false">
 <input type="search" id="q" aria-label="Search titles" placeholder="Search titles…">
 <select id="category" aria-label="Category"><option value="">All categories</option></select>
 <select id="rating" aria-label="Minimum rating">
  <option value="0">Any rating</option><option value="1">1★ and up</option>
  <option value="2">2★ and up</option><option value="3">3★ and up</option>
  <option value="4">4★ and up</option><option value="5">5★ only</option>
 </select>
 <select id="sort" aria-label="Sort by">
  <option value="title">Title (A–Z)</option><option value="price_asc">Price (low → high)</option>
  <option value="price_desc">Price (high → low)</option><option value="rating">Rating (best first)</option>
 </select>
 <label><input type="checkbox" id="stock"> In stock only</label>
</form>
<p class="count" id="count" role="status"></p>
<main id="list"></main>
<nav class="pager" id="pager"></nav>
<footer>Data scraped from books.toscrape.com, a sandbox site made for scraping practice.</footer>
<script id="books" type="application/json">__DATA__</script>
<script>
const BOOKS = JSON.parse(document.getElementById('books').textContent);
const PAGE_SIZE = 48;
const $ = id => document.getElementById(id);
let page = 1;

[...new Set(BOOKS.map(b => b.category).filter(Boolean))].sort().forEach(c => {
  const o = document.createElement('option'); o.value = c; o.textContent = c; $('category').append(o);
});

const safeUrl = u => (typeof u === 'string' && /^https?:\\/\\//.test(u)) ? u : '';
const price = b => Number(b.price_incl_tax) || 0;
const sorters = {
  title: (a, b) => (a.title || '').localeCompare(b.title || ''),
  price_asc: (a, b) => price(a) - price(b),
  price_desc: (a, b) => price(b) - price(a),
  rating: (a, b) => (b.rating || 0) - (a.rating || 0),
};

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}

function card(b) {
  const art = el('article', 'card');
  const img = safeUrl(b.image_url);
  if (img) { const i = el('img'); i.src = img; i.alt = ''; i.loading = 'lazy'; art.append(i); }
  else art.append(el('div', 'noimg'));
  const body = el('div', 'body');
  const h = el('h2'); const link = safeUrl(b.source_url);
  if (link) {
    const a = el('a', '', b.title || 'Untitled');
    a.href = link; a.target = '_blank'; a.rel = 'noopener'; h.append(a);
  }
  else h.textContent = b.title || 'Untitled';
  const r = Math.max(0, Math.min(5, b.rating || 0));
  const meta = el('p', 'meta', (b.category || '') + ' · ');
  const stars = el('span', 'stars', '★'.repeat(r) + '☆'.repeat(5 - r));
  stars.setAttribute('aria-label', r + ' out of 5');
  meta.append(stars, ' · ' + (b.in_stock ? 'In stock (' + b.stock_quantity + ')' : 'Out of stock'));
  body.append(h, meta, el('p', 'price', (b.price_incl_tax ?? '') + ' ' + (b.currency || '')),
              el('p', 'desc', (b.description || 'No description.').slice(0, 220)));
  art.append(body);
  return art;
}

function render() {
  const q = $('q').value.trim().toLowerCase(), cat = $('category').value;
  const min = Number($('rating').value), stock = $('stock').checked;
  const shown = BOOKS.filter(b => (!q || (b.title || '').toLowerCase().includes(q))
    && (!cat || b.category === cat) && (b.rating || 0) >= min && (!stock || b.in_stock))
    .sort(sorters[$('sort').value]);
  const pages = Math.max(1, Math.ceil(shown.length / PAGE_SIZE));
  page = Math.min(page, pages);
  $('count').textContent = shown.length + ' matching book' + (shown.length === 1 ? '' : 's');
  $('list').replaceChildren(...shown.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE).map(card));
  if (!shown.length) $('list').append(el('p', '', 'No books match these filters.'));
  const pager = $('pager'); pager.replaceChildren();
  if (pages > 1) {
    const btn = (label, to) => { const x = el('button', '', label); x.type = 'button';
      x.onclick = () => { page = to; render(); window.scrollTo(0, 0); }; return x; };
    if (page > 1) pager.append(btn('← Previous', page - 1));
    pager.append(el('span', '', 'Page ' + page + ' of ' + pages));
    if (page < pages) pager.append(btn('Next →', page + 1));
  }
}

$('filters').addEventListener('input', () => { page = 1; render(); });
render();
</script>
</body></html>
"""
