"""HTML parsing for books.toscrape.com listing and detail pages.

Selectors were chosen after inspecting the live HTML (November 2026):

Listing pages
  * catalogue size:   form.form-horizontal > strong (first <strong> = total results)
  * book links:       article.product_pod h3 a[href]   (relative, e.g. "catalogue/x_1/index.html")
  * pagination:       ul.pager li.next a[href]          (absent on the last page)

Detail pages
  * full title:       div.product_main h1
  * rating:           div.product_main p.star-rating.<One|Two|Three|Four|Five>
  * description:      div#product_description + p       (missing for some books)
  * category:         ul.breadcrumb li a  (last link; first two are Home and Books)
  * cover image:      div#product_gallery img[src]       (relative "../../media/...")
  * product table:    table.table-striped tr -> th label / td value

Pages are served as "text/html" without a charset header; the document declares UTF-8 in a
<meta http-equiv> tag. Bytes are therefore handed to BeautifulSoup, which honours that
declaration, so "£" and accented titles decode correctly instead of turning into "Â£".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urldefrag, urljoin

from bs4 import BeautifulSoup

RATING_WORDS = {"One": 1, "Two": 2, "Three": 3, "Four": 4, "Five": 5}
CURRENCY_SYMBOLS = {"£": "GBP", "$": "USD", "€": "EUR"}

# Product-table labels mapped to our column names. Any other label goes to extra_data.
TABLE_FIELDS = {
    "UPC": "upc",
    "Product Type": "product_type",
    "Price (excl. tax)": "price_excl_tax",
    "Price (incl. tax)": "price_incl_tax",
    "Tax": "tax",
    "Availability": "availability_text",
    "Number of reviews": "number_of_reviews",
}
MONEY_FIELDS = ("price_excl_tax", "price_incl_tax", "tax")

_MONEY_RE = re.compile(r"(\d[\d,]*(?:\.\d+)?)")
_AVAILABLE_RE = re.compile(r"\((\d+)\s+available\)", re.IGNORECASE)
_WS_RE = re.compile(r"\s+")


class ParseError(ValueError):
    """A page did not have the structure we expect."""


def soup_from_bytes(content: bytes, content_type: str = "") -> BeautifulSoup:
    match = re.search(r"charset=([\w-]+)", content_type or "", re.IGNORECASE)
    return BeautifulSoup(content, "html.parser", from_encoding=match.group(1) if match else None)


def canonical_url(url: str) -> str:
    return urldefrag(url)[0]


def clean_text(value: str | None) -> str | None:
    if value is None:
        return None
    value = _WS_RE.sub(" ", value).strip()
    return value or None


# ---------------------------------------------------------------- listing pages


@dataclass
class ListingPage:
    url: str
    book_urls: list[str]
    next_url: str | None
    catalogue_count: int | None


def parse_listing(content: bytes, page_url: str, content_type: str = "") -> ListingPage:
    soup = soup_from_bytes(content, content_type)
    links = soup.select("article.product_pod h3 a[href]")
    book_urls = [canonical_url(urljoin(page_url, a["href"])) for a in links]

    next_link = soup.select_one("ul.pager li.next a[href]")
    next_url = canonical_url(urljoin(page_url, next_link["href"])) if next_link else None

    count = None
    strong = soup.select_one("form.form-horizontal strong")
    if strong and strong.get_text(strip=True).isdigit():
        count = int(strong.get_text(strip=True))

    if not book_urls and next_url is None:
        raise ParseError(f"No books or pagination found on listing page {page_url}")
    return ListingPage(page_url, book_urls, next_url, count)


# ---------------------------------------------------------------- detail pages


@dataclass
class Book:
    upc: str
    title: str
    source_url: str
    description: str | None = None
    category: str | None = None
    category_url: str | None = None
    product_type: str | None = None
    price_excl_tax: Decimal | None = None
    price_incl_tax: Decimal | None = None
    tax: Decimal | None = None
    currency: str | None = None
    availability_text: str | None = None
    in_stock: bool | None = None
    stock_quantity: int | None = None
    rating: int | None = None
    number_of_reviews: int | None = None
    image_url: str | None = None
    extra_data: dict[str, Any] = field(default_factory=dict)
    scraped_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_row(self) -> dict[str, Any]:
        """Row for Supabase. Decimals are sent as strings so no precision is lost
        (PostgREST casts them to NUMERIC); id/created_at are left to the database."""
        row: dict[str, Any] = {}
        for name in self.__dataclass_fields__:
            value = getattr(self, name)
            if isinstance(value, Decimal):
                value = format(value, "f")
            elif isinstance(value, datetime):
                value = value.isoformat()
            row[name] = value
        return row


def parse_money(text: str | None) -> tuple[Decimal | None, str | None]:
    """'£51.77' -> (Decimal('51.77'), 'GBP')."""
    if not text:
        return None, None
    currency = next((code for sym, code in CURRENCY_SYMBOLS.items() if sym in text), None)
    match = _MONEY_RE.search(text)
    if not match:
        return None, currency
    try:
        return Decimal(match.group(1).replace(",", "")), currency
    except InvalidOperation:
        return None, currency


def parse_availability(text: str | None) -> tuple[bool | None, int | None]:
    if not text:
        return None, None
    lowered = text.lower()
    if "out of stock" in lowered:
        in_stock: bool | None = False
    elif "in stock" in lowered:
        in_stock = True
    else:
        in_stock = None
    match = _AVAILABLE_RE.search(text)
    quantity = int(match.group(1)) if match else (0 if in_stock is False else None)
    return in_stock, quantity


def parse_rating(soup: BeautifulSoup) -> int | None:
    tag = soup.select_one("div.product_main p.star-rating")
    if tag is None:
        return None
    for css_class in tag.get("class", []):
        if css_class in RATING_WORDS:
            return RATING_WORDS[css_class]
    return None


def parse_book(content: bytes, page_url: str, content_type: str = "") -> Book:
    soup = soup_from_bytes(content, content_type)
    source_url = canonical_url(page_url)

    h1 = soup.select_one("div.product_main h1")
    title = clean_text(h1.get_text()) if h1 else None

    table: dict[str, str] = {}
    for row in soup.select("table.table-striped tr"):
        th, td = row.find("th"), row.find("td")
        if th and td:
            label = clean_text(th.get_text())
            if label:
                table[label] = td.get_text().strip()

    upc = clean_text(table.get("UPC"))
    if not upc or not title:
        raise ParseError(f"Missing UPC or title on {page_url}")

    book = Book(upc=upc, title=title, source_url=source_url)
    currencies: set[str] = set()
    for label, value in table.items():
        column = TABLE_FIELDS.get(label)
        if column is None:
            book.extra_data[label] = value
        elif column in MONEY_FIELDS:
            amount, currency = parse_money(value)
            setattr(book, column, amount)
            if currency:
                currencies.add(currency)
        elif column == "number_of_reviews":
            book.number_of_reviews = int(value) if value.strip().isdigit() else None
        elif column == "upc":
            continue
        else:
            setattr(book, column, clean_text(value))

    if not currencies:  # fall back to the headline price
        price_tag = soup.select_one("div.product_main p.price_color")
        _, currency = parse_money(price_tag.get_text() if price_tag else None)
        if currency:
            currencies.add(currency)
    if len(currencies) > 1:
        raise ParseError(f"Mixed currencies {sorted(currencies)} on {page_url}")
    book.currency = currencies.pop() if currencies else None

    if book.availability_text is None:
        tag = soup.select_one("div.product_main p.availability")
        book.availability_text = clean_text(tag.get_text()) if tag else None
    book.in_stock, book.stock_quantity = parse_availability(book.availability_text)

    book.rating = parse_rating(soup)

    heading = soup.select_one("div#product_description")
    if heading is not None:
        paragraph = heading.find_next_sibling("p")
        if paragraph is not None:
            book.description = paragraph.get_text().strip() or None

    crumbs = soup.select("ul.breadcrumb li a[href]")
    if len(crumbs) >= 3:  # Home > Books > <Category> > title
        book.category = clean_text(crumbs[-1].get_text())
        book.category_url = canonical_url(urljoin(page_url, crumbs[-1]["href"]))

    img = soup.select_one("div#product_gallery img[src]")
    if img is not None:
        book.image_url = urljoin(page_url, img["src"])

    return book
