"""Crawl listing pages, fetch book pages, and write batches to the database."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from books_scraper.checkpoint import Checkpoint, utc_now
from books_scraper.db import BookWriter
from books_scraper.http import Fetcher, FetchError
from books_scraper.parse import Book, ParseError, parse_book, parse_listing

log = logging.getLogger(__name__)


@dataclass
class RunStats:
    mode: str
    started_at: str = field(default_factory=utc_now)
    finished_at: str | None = None
    listing_pages_visited: int = 0
    new_urls_discovered: int = 0
    books_attempted: int = 0
    books_parsed: int = 0
    rows_written: int = 0  # rows the database confirmed in this invocation
    batches_failed: int = 0
    failed_urls: list[str] = field(default_factory=list)
    interrupted: bool = False

    def to_json(self) -> dict[str, Any]:
        return asdict(self)


def chunks(items: list[str], size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


async def crawl_listing(fetcher: Fetcher, cp: Checkpoint, stats: RunStats, save: Callable[[], None]) -> None:
    """Follow the real "next" links from wherever the checkpoint left off."""
    visited = set(cp.listing_pages_visited)
    while cp.listing_next_url and not cp.listing_complete:
        url = cp.listing_next_url
        if url in visited:
            log.error("Pagination loop detected at %s; stopping listing crawl", url)
            cp.listing_next_url = None
            cp.listing_complete = True
            break
        try:
            page = await fetcher.get(url)
            listing = parse_listing(page.content, page.url, page.content_type)
        except (FetchError, ParseError) as exc:
            log.error("Listing page failed: %s", exc)
            cp.mark_failed(url, "listing", str(exc))
            stats.failed_urls.append(url)
            save()
            return  # cannot continue without this page's "next" link; resume/retry picks up here
        cp.failed.pop(url, None)
        visited.add(url)
        cp.listing_pages_visited.append(url)
        stats.listing_pages_visited += 1
        if listing.catalogue_count is not None and cp.catalogue_count is None:
            cp.catalogue_count = listing.catalogue_count
        added = cp.add_discovered(listing.book_urls)
        stats.new_urls_discovered += added
        cp.listing_next_url = listing.next_url
        cp.listing_complete = listing.next_url is None
        log.info("Listing %d: %s (+%d books, %d total)",
                 len(cp.listing_pages_visited), url, added, len(cp.discovered))
        save()


async def fetch_book(fetcher: Fetcher, url: str) -> Book:
    page = await fetcher.get(url)
    return parse_book(page.content, page.url, page.content_type)


async def process_books(
    urls: list[str],
    fetcher: Fetcher,
    writer: BookWriter,
    cp: Checkpoint,
    stats: RunStats,
    save: Callable[[], None],
    batch_size: int,
    failed_batch_dir: Path,
) -> None:
    for batch_no, batch in enumerate(chunks(urls, batch_size), start=1):
        results = await asyncio.gather(*(fetch_book(fetcher, u) for u in batch), return_exceptions=True)
        stats.books_attempted += len(batch)

        books: dict[str, Book] = {}  # keyed by UPC: one row per UPC per upsert statement
        urls_by_upc: dict[str, list[str]] = {}
        for url, result in zip(batch, results, strict=True):
            if isinstance(result, BaseException):
                if not isinstance(result, (FetchError, ParseError)):
                    log.exception("Unexpected error for %s", url, exc_info=result)
                stage = "parse" if isinstance(result, ParseError) else "fetch"
                cp.mark_failed(url, stage, str(result))
                stats.failed_urls.append(url)
                log.warning("Book failed (%s): %s", stage, result)
                continue
            stats.books_parsed += 1
            if result.upc in books:
                log.warning("Duplicate UPC %s at %s and %s", result.upc, books[result.upc].source_url, url)
            books.setdefault(result.upc, result)
            urls_by_upc.setdefault(result.upc, []).append(url)

        rows = [b.to_row() for b in books.values()]
        if rows:
            try:
                confirmed = await asyncio.to_thread(writer.upsert, rows)
            except Exception as exc:  # keep the records and report; resume/retry will redo them
                stats.batches_failed += 1
                failed_batch_dir.mkdir(parents=True, exist_ok=True)
                dump = failed_batch_dir / f"{cp.run_id}-{stats.mode}-batch{batch_no:03d}.json"
                dump.write_text(json.dumps({"error": str(exc)[:1000], "rows": rows},
                                           ensure_ascii=False, indent=1), encoding="utf-8")
                log.error("Batch %d write failed (%d rows saved to %s): %s",
                          batch_no, len(rows), dump, str(exc)[:300])
                for url_list in urls_by_upc.values():
                    for url in url_list:
                        cp.mark_failed(url, "write", str(exc))
                        stats.failed_urls.append(url)
            else:
                stats.rows_written += confirmed
                cp.mark_completed([u for url_list in urls_by_upc.values() for u in url_list])
                log.info("Batch %d: %d rows confirmed (%d/%d complete)",
                         batch_no, confirmed, len(cp.completed), len(cp.discovered))
        save()


def summarize(cp: Checkpoint, stats: RunStats) -> dict[str, Any]:
    advertised = cp.catalogue_count
    discovered = len(cp.discovered)
    completed = len(cp.completed)
    complete = (
        cp.listing_complete
        and not cp.failed
        and advertised is not None
        and discovered == advertised
        and completed == discovered
    )
    return {
        "this_invocation": stats.to_json(),
        "run_totals": {
            "run_id": cp.run_id,
            "advertised_catalogue_count": advertised,
            "listing_pages_visited": len(cp.listing_pages_visited),
            "listing_complete": cp.listing_complete,
            "unique_book_urls_discovered": discovered,
            "discovered_matches_advertised": advertised is not None and discovered == advertised,
            "confirmed_database_writes": completed,
            "not_yet_written": discovered - completed,
            "failed_urls": len(cp.failed),
            "failed_by_stage": _count_by_stage(cp.failed),
        },
        "complete": complete,
    }


def _count_by_stage(failed: dict[str, dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for info in failed.values():
        counts[info["stage"]] = counts.get(info["stage"], 0) + 1
    return counts
