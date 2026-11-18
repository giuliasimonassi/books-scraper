"""Check what is in Supabase against the website."""

from __future__ import annotations

import json
import logging
import random
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from books_scraper.checkpoint import utc_now
from books_scraper.db import SupabaseBookStore
from books_scraper.http import Fetcher, FetchError
from books_scraper.parse import ParseError, parse_book, parse_listing

log = logging.getLogger(__name__)

COMPARED_FIELDS = ("upc", "title", "price_excl_tax", "price_incl_tax", "tax", "currency",
                   "category", "rating", "description", "image_url", "stock_quantity",
                   "number_of_reviews")
REQUIRED_FIELDS = ("upc", "title", "source_url", "price_incl_tax", "currency", "rating",
                   "category", "image_url", "scraped_at", "created_at")


def source_prefix(start_url: str) -> str:
    parts = urlsplit(start_url)
    return f"{parts.scheme}://{parts.netloc}/"


def _normalize(name: str, value: Any) -> Any:
    if value is None:
        return None
    if name in ("price_excl_tax", "price_incl_tax", "tax"):
        return Decimal(str(value)).quantize(Decimal("0.01"))
    return value


async def verify(store: SupabaseBookStore, fetcher: Fetcher, start_url: str,
                 sample_size: int, snapshot_path: Path) -> dict[str, Any]:
    prefix = source_prefix(start_url)
    report: dict[str, Any] = {"source_prefix": prefix}

    home = await fetcher.get(start_url)
    advertised = parse_listing(home.content, home.url, home.content_type).catalogue_count
    report["advertised_catalogue_count"] = advertised

    rows = store.fetch_for_source(prefix)
    report["rows_for_source"] = len(rows)
    report["exact_count_query"] = store.count_for_source(prefix)
    upcs = {r["upc"] for r in rows}
    urls = {r["source_url"] for r in rows}
    report["duplicate_upcs"] = len(rows) - len(upcs)
    report["duplicate_source_urls"] = len(rows) - len(urls)
    report["matches_advertised"] = advertised is not None and len(rows) == advertised
    report["rows_missing_required_fields"] = {
        name: sum(1 for r in rows if r.get(name) in (None, "")) for name in REQUIRED_FIELDS
    }
    report["rows_without_description"] = sum(1 for r in rows if not r.get("description"))

    # Re-run comparison: ids and created_at must be stable for the same UPC.
    current = {r["upc"]: {"id": r["id"], "created_at": r["created_at"], "scraped_at": r["scraped_at"]}
               for r in rows}
    if snapshot_path.is_file():
        previous = json.loads(snapshot_path.read_text(encoding="utf-8"))
        prev_rows = previous["rows"]
        common = set(prev_rows) & set(current)
        report["since_previous_verify"] = {
            "previous_verified_at": previous["verified_at"],
            "previous_row_count": len(prev_rows),
            "current_row_count": len(current),
            "new_upcs": len(set(current) - set(prev_rows)),
            "missing_upcs": len(set(prev_rows) - set(current)),
            "id_changed": sum(1 for u in common if prev_rows[u]["id"] != current[u]["id"]),
            "created_at_changed": sum(1 for u in common
                                      if prev_rows[u]["created_at"] != current[u]["created_at"]),
            "rows_rescraped": sum(1 for u in common
                                  if prev_rows[u]["scraped_at"] != current[u]["scraped_at"]),
        }

    # Field-by-field comparison of a random sample against the live pages.
    sample = random.sample(rows, min(sample_size, len(rows)))
    checked, mismatches = [], []
    for row in sample:
        try:
            page = await fetcher.get(row["source_url"])
            live = parse_book(page.content, page.url, page.content_type)
        except (FetchError, ParseError) as exc:
            mismatches.append({"source_url": row["source_url"], "error": str(exc)})
            continue
        diffs = {}
        for name in COMPARED_FIELDS:
            db_value, live_value = _normalize(name, row.get(name)), _normalize(name, getattr(live, name))
            if db_value != live_value:
                diffs[name] = {"database": str(db_value)[:120], "website": str(live_value)[:120]}
        checked.append(row["source_url"])
        if diffs:
            mismatches.append({"source_url": row["source_url"], "differences": diffs})
    report["sample_checked"] = len(checked)
    report["sample_mismatches"] = mismatches

    report["ok"] = (
        report["matches_advertised"]
        and report["duplicate_upcs"] == 0
        and report["duplicate_source_urls"] == 0
        and not mismatches
        and all(v == 0 for k, v in report["rows_missing_required_fields"].items())
    )

    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot_path.write_text(json.dumps({"verified_at": utc_now(), "rows": current}), encoding="utf-8")
    return report
