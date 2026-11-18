"""A tiny offline mirror of the books.toscrape.com page structure for tests.

Markup mirrors the live site's structure (classes, ids, relative links, a charset-less
Content-Type with a <meta http-equiv> UTF-8 declaration). Book titles and descriptions
are invented placeholders, not copied from the site.
"""

from __future__ import annotations

from dataclasses import dataclass

RATING_WORDS = ["One", "Two", "Three", "Four", "Five"]


@dataclass
class FakeBook:
    slug: str
    title: str
    upc: str
    price: str
    stock: int
    rating: int
    category: str
    category_path: str
    description: str | None
    reviews: int = 0


BOOKS = [
    FakeBook("garden-of-small-hours_7", "The Garden of Small Hours", "aa11bb22cc33dd44", "51.77", 22, 3,
             "Poetry", "poetry_23", "Short invented verses about clocks & kettles.\nSecond line…"),
    FakeBook("cafe-nandu_6", "Café Ñandú: Ελληνικά & 日本語 — a Test (Series #2)", "bb22cc33dd44ee55",
             "1,053.60", 3, 5, "Travel", "travel_2",
             "Unicode check: naïve façade, “curly quotes”, €5 and £3 inside text. ...more"),
    FakeBook("no-description-here_5", "No Description Here", "cc33dd44ee55ff66", "9.00", 1, 1,
             "Default", "default_15", None),
    FakeBook("fourth-book_4", "Fourth Book", "dd44ee55ff660011", "20.10", 19, 4,
             "Mystery", "mystery_3", "Invented mystery blurb."),
    FakeBook("fifth-book_3", "Fifth Book", "ee55ff6600112233", "33.33", 7, 2,
             "Poetry", "poetry_23", "Invented blurb five."),
]
PER_PAGE = 2


def _head() -> str:
    return ('<!DOCTYPE html><html lang="en-us"><head>'
            '<meta http-equiv="content-type" content="text/html; charset=UTF-8" />'
            '<title>Mirror</title></head><body>')


def listing_page(page_no: int, home: bool) -> str:
    pages = (len(BOOKS) + PER_PAGE - 1) // PER_PAGE
    books = BOOKS[(page_no - 1) * PER_PAGE : page_no * PER_PAGE]
    prefix = "catalogue/" if home else ""
    pods = "".join(
        f'<li><article class="product_pod"><div class="image_container">'
        f'<a href="{prefix}{b.slug}/index.html"><img src="{"" if home else "../"}media/cache/t/{b.upc}.jpg" '
        f'class="thumbnail"></a></div><p class="star-rating {RATING_WORDS[b.rating - 1]}"></p>'
        f'<h3><a href="{prefix}{b.slug}/index.html" title="{b.title}">{b.title[:20]}...</a></h3>'
        f'<div class="product_price"><p class="price_color">£{b.price}</p></div></article></li>'
        for b in books
    )
    pager = '<ul class="pager">'
    if page_no > 1:
        pager += f'<li class="previous"><a href="{prefix}page-{page_no - 1}.html">previous</a></li>'
    pager += f'<li class="current">Page {page_no} of {pages}</li>'
    if page_no < pages:
        pager += f'<li class="next"><a href="{prefix}page-{page_no + 1}.html">next</a></li>'
    pager += "</ul>"
    form = (f'<form method="get" class="form-horizontal"><strong>{len(BOOKS)}</strong> results - '
            f'showing <strong>{(page_no - 1) * PER_PAGE + 1}</strong> to '
            f'<strong>{min(page_no * PER_PAGE, len(BOOKS))}</strong>.</form>')
    return f'{_head()}{form}<section><ol class="row">{pods}</ol><div>{pager}</div></section></body></html>'


def detail_page(b: FakeBook) -> str:
    desc = ""
    if b.description is not None:
        desc = ('<div id="product_description" class="sub-header"><h2>Product Description</h2></div>'
                f"<p>{b.description}</p>")
    return (
        f'{_head()}<ul class="breadcrumb"><li><a href="../../index.html">Home</a></li>'
        f'<li><a href="../category/books_1/index.html">Books</a></li>'
        f'<li><a href="../category/books/{b.category_path}/index.html">{b.category}</a></li>'
        f'<li class="active">{b.title}</li></ul>'
        f'<article class="product_page"><div class="row"><div class="col-sm-6">'
        f'<div id="product_gallery" class="carousel"><div class="thumbnail"><div class="carousel-inner">'
        f'<div class="item active"><img src="../../media/cache/fe/72/{b.upc}.jpg" alt="{b.title}" />'
        f'</div></div></div></div></div>'
        f'<div class="col-sm-6 product_main"><h1>{b.title}</h1><p class="price_color">£{b.price}</p>'
        f'<p class="instock availability">\n    <i class="icon-ok"></i>\n    \n'
        f'        In stock ({b.stock} available)\n    \n</p>'
        f'<p class="star-rating {RATING_WORDS[b.rating - 1]}"><i class="icon-star"></i></p></div></div>'
        f"{desc}"
        f'<div class="sub-header"><h2>Product Information</h2></div>'
        f'<table class="table table-striped">'
        f"<tr><th>UPC</th><td>{b.upc}</td></tr><tr><th>Product Type</th><td>Books</td></tr>"
        f"<tr><th>Price (excl. tax)</th><td>£{b.price}</td></tr>"
        f"<tr><th>Price (incl. tax)</th><td>£{b.price}</td></tr><tr><th>Tax</th><td>£0.00</td></tr>"
        f"<tr><th>Availability</th><td>In stock ({b.stock} available)</td></tr>"
        f"<tr><th>Number of reviews</th><td>{b.reviews}</td></tr></table></article></body></html>"
    )


def site() -> dict[str, bytes]:
    """Map of URL path -> UTF-8 bytes."""
    pages = (len(BOOKS) + PER_PAGE - 1) // PER_PAGE
    out = {"/": listing_page(1, home=True), "/index.html": listing_page(1, home=True)}
    for n in range(1, pages + 1):
        out[f"/catalogue/page-{n}.html"] = listing_page(n, home=False)
    for b in BOOKS:
        out[f"/catalogue/{b.slug}/index.html"] = detail_page(b)
    return {k: v.encode("utf-8") for k, v in out.items()}
