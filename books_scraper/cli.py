"""Command line interface: dry-run, run, resume, retry-failed, verify, browse, export-site."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
import sys
from pathlib import Path

from books_scraper.checkpoint import Checkpoint, utc_now
from books_scraper.config import (
    DEFAULT_START_URL,
    DEFAULT_STATE_DIR,
    ConfigError,
    HttpSettings,
    load_supabase_settings,
)
from books_scraper.http import Fetcher, FetchError
from books_scraper.parse import ParseError, parse_listing
from books_scraper.pipeline import RunStats, crawl_listing, fetch_book, process_books, summarize

log = logging.getLogger("books_scraper")

EXIT_OK, EXIT_INCOMPLETE, EXIT_CONFIG, EXIT_INTERRUPTED = 0, 1, 2, 130


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--start-url", default=DEFAULT_START_URL, help="catalogue start page")
    common.add_argument("--state-dir", type=Path, default=DEFAULT_STATE_DIR,
                        help="where checkpoints, reports and logs go (default: ./state)")
    common.add_argument("--env-file", default=".env", help="optional dotenv file (default: .env)")
    common.add_argument("--delay", type=float, default=0.3, help="seconds to wait before each request")
    common.add_argument("--concurrency", type=int, default=3, help="max simultaneous requests (1-8)")
    common.add_argument("--timeout", type=float, default=20.0, help="HTTP timeout in seconds")
    common.add_argument("--max-retries", type=int, default=5, help="retries for transient failures")
    common.add_argument("--batch-size", type=int, default=100, help="rows per database upsert")
    common.add_argument("-v", "--verbose", action="store_true", help="debug logging")

    parser = argparse.ArgumentParser(prog="python -m books_scraper", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    dry = sub.add_parser("dry-run", parents=[common], help="fetch a small sample, no database writes")
    dry.add_argument("--limit", type=int, default=5, help="number of books to fetch (default 5)")
    dry.add_argument("--output", type=Path, help="also write the sample rows to this JSON file")

    run = sub.add_parser("run", parents=[common], help="scrape and import the whole catalogue")
    run.add_argument("--restart", action="store_true",
                     help="discard an unfinished checkpoint and start a fresh full run")

    sub.add_parser("resume", parents=[common], help="continue an interrupted run")
    sub.add_parser("retry-failed", parents=[common], help="retry URLs recorded as failed")

    ver = sub.add_parser("verify", parents=[common], help="check imported rows against the website")
    ver.add_argument("--sample", type=int, default=15, help="books to re-check field by field")

    br = sub.add_parser("browse", parents=[common],
                        help="open a local web page to search, filter and sort the books")
    br.add_argument("--from-json", type=Path,
                    help="read books from a dry-run --output file instead of Supabase (no credentials)")
    br.add_argument("--port", type=int, default=8000, help="local port (default 8000)")

    ex = sub.add_parser("export-site", parents=[common],
                        help="write a static web page of the books (e.g. for GitHub Pages)")
    ex.add_argument("--from-json", type=Path,
                    help="read books from a dry-run --output file instead of Supabase")
    ex.add_argument("--out", type=Path, default=Path("site"), help="output folder (default: ./site)")
    return parser


def setup_logging(state_dir: Path, verbose: bool, to_file: bool) -> Path | None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    log_path = None
    if to_file:
        log_dir = state_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{utc_now().replace(':', '')}.log"
        handlers.append(logging.FileHandler(log_path, encoding="utf-8"))
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", handlers=handlers)
    # httpx logs full request lines at INFO; keep them out of normal output.
    for noisy in ("httpx", "httpcore", "hpack", "postgrest", "supabase"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return log_path


def http_settings(args: argparse.Namespace) -> HttpSettings:
    return HttpSettings(timeout=args.timeout, delay=max(0.0, args.delay),
                        concurrency=min(8, max(1, args.concurrency)), max_retries=max(0, args.max_retries))


def _raise_interrupt(signum, frame):  # SIGTERM behaves like Ctrl+C
    raise KeyboardInterrupt


# ------------------------------------------------------------------- commands


async def cmd_dry_run(args: argparse.Namespace) -> int:
    rows, failures = [], []
    async with Fetcher(http_settings(args)) as fetcher:
        url, urls, pages, advertised = args.start_url, [], 0, None
        while url and len(urls) < args.limit:
            page = await fetcher.get(url)
            listing = parse_listing(page.content, page.url, page.content_type)
            advertised = advertised or listing.catalogue_count
            pages += 1
            urls.extend(u for u in listing.book_urls if u not in urls)
            url = listing.next_url
        urls = urls[: args.limit]
        for u in urls:
            try:
                rows.append((await fetch_book(fetcher, u)).to_row())
            except (FetchError, ParseError) as exc:
                failures.append({"url": u, "error": str(exc)})
    result = {"advertised_catalogue_count": advertised, "listing_pages_visited": pages,
              "books_fetched": len(rows), "failed": failures, "rows": rows}
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    log.info("Dry run: %d books parsed, %d failed, no database writes.", len(rows), len(failures))
    return EXIT_OK if not failures else EXIT_INCOMPLETE


async def run_with_checkpoint(args: argparse.Namespace, cp: Checkpoint, mode: str, writer=None) -> int:
    checkpoint_path = args.state_dir / "checkpoint.json"
    stats = RunStats(mode=mode)
    if writer is None:
        from books_scraper.db import SupabaseBookStore

        writer = SupabaseBookStore(load_supabase_settings(args.env_file))

    def save() -> None:
        cp.save(checkpoint_path)

    try:
        async with Fetcher(http_settings(args)) as fetcher:
            if mode == "retry-failed":
                listing_failed = [u for u, i in cp.failed.items() if i["stage"] == "listing"]
                if listing_failed or not cp.listing_complete:
                    await crawl_listing(fetcher, cp, stats, save)
                targets = [u for u, i in cp.failed.items() if i["stage"] != "listing"]
            else:
                await crawl_listing(fetcher, cp, stats, save)
                if mode == "resume":  # everything not yet confirmed, including earlier failures
                    targets = [u for u in cp.discovered if not cp.is_completed(u)]
                else:
                    targets = cp.pending()
            log.info("%s: %d book pages to process", mode, len(targets))
            await process_books(targets, fetcher, writer, cp, stats, save,
                                max(1, args.batch_size), args.state_dir / "failed_batches")
    except KeyboardInterrupt:
        stats.interrupted = True
        log.warning("Interrupted. Progress is saved; continue with: python -m books_scraper resume")
    finally:
        stats.finished_at = utc_now()
        summary = summarize(cp, stats)
        if summary["complete"] and not cp.finished_at:
            cp.finished_at = utc_now()
        save()
        report_dir = args.state_dir / "reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        report_path = report_dir / f"{cp.run_id}-{mode}-{stats.finished_at.replace(':', '')}.json"
        summary["failed_url_details"] = cp.failed
        report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
        print_summary(summary, report_path)
    if stats.interrupted:
        return EXIT_INTERRUPTED
    return EXIT_OK if summary["complete"] else EXIT_INCOMPLETE


def print_summary(summary: dict, report_path: Path) -> None:
    t, inv = summary["run_totals"], summary["this_invocation"]
    lines = [
        "",
        f"=== {inv['mode']} summary (run {t['run_id']}) ===",
        f"Listing pages visited:        {t['listing_pages_visited']}"
        f" (this invocation: {inv['listing_pages_visited']})",
        f"Advertised catalogue count:   {t['advertised_catalogue_count']}",
        f"Unique book URLs discovered:  {t['unique_book_urls_discovered']}"
        f"  -> {'matches' if t['discovered_matches_advertised'] else 'DOES NOT MATCH'} advertised count",
        f"Books parsed (this invocation): {inv['books_parsed']} of {inv['books_attempted']} attempted",
        f"Confirmed database writes:    {t['confirmed_database_writes']}"
        f" (this invocation: {inv['rows_written']} rows)",
        f"Not yet written:              {t['not_yet_written']}",
        f"Failed URLs:                  {t['failed_urls']} {t['failed_by_stage'] or ''}",
        f"Failed batches (this invocation): {inv['batches_failed']}",
        f"Result: {'COMPLETE' if summary['complete'] else 'INCOMPLETE'}"
        + ("" if summary["complete"] else " - see failures above; use `resume` or `retry-failed`"),
        f"Report: {report_path}",
    ]
    print("\n".join(lines), file=sys.stderr)


async def cmd_verify(args: argparse.Namespace) -> int:
    from books_scraper.db import SupabaseBookStore
    from books_scraper.verify import verify

    store = SupabaseBookStore(load_supabase_settings(args.env_file))
    async with Fetcher(http_settings(args)) as fetcher:
        report = await verify(store, fetcher, args.start_url, args.sample,
                              args.state_dir / "verify-snapshot.json")
    report["verified_at"] = utc_now()
    path = args.state_dir / "reports" / f"verify-{report['verified_at'].replace(':', '')}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    log.info("Verification %s; report saved to %s", "PASSED" if report["ok"] else "FOUND PROBLEMS", path)
    return EXIT_OK if report["ok"] else EXIT_INCOMPLETE


def cmd_browse(args: argparse.Namespace) -> int:
    from books_scraper.browse import serve

    books, label = _load_books(args)
    if not books:
        log.warning("No books found in %s. Run `run` (or `dry-run --output`) first.", label)
    serve(books, label, args.port)
    return EXIT_OK


def _load_books(args: argparse.Namespace) -> tuple[list[dict], str]:
    from books_scraper.browse import COLUMNS, load_from_json

    if args.from_json:
        return load_from_json(args.from_json), f"file {args.from_json.name}"
    from books_scraper.db import SupabaseBookStore

    store = SupabaseBookStore(load_supabase_settings(args.env_file))
    return store.fetch_for_source(args.start_url, COLUMNS), "Supabase table public.books"


def cmd_export_site(args: argparse.Namespace) -> int:
    from books_scraper.site import build_site

    books, label = _load_books(args)
    if not books:
        log.error("No books found in %s; nothing to export.", label)
        return EXIT_INCOMPLETE
    path = build_site(books, args.out, utc_now(), "books.toscrape.com")
    log.info("Wrote %d books to %s", len(books), path)
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    no_log_file = ("dry-run", "browse", "export-site")
    setup_logging(args.state_dir, args.verbose, to_file=args.command not in no_log_file)
    signal.signal(signal.SIGTERM, _raise_interrupt)
    checkpoint_path = args.state_dir / "checkpoint.json"
    try:
        if args.command == "browse":
            return cmd_browse(args)
        if args.command == "export-site":
            return cmd_export_site(args)
        if args.command == "dry-run":
            return asyncio.run(cmd_dry_run(args))
        if args.command == "verify":
            return asyncio.run(cmd_verify(args))
        if args.command == "run":
            load_supabase_settings(args.env_file)  # fail fast before any crawling
            if checkpoint_path.is_file() and not args.restart:
                old = Checkpoint.load(checkpoint_path)
                if not old.finished_at:
                    log.error("An unfinished run exists (%s, %d/%d written). Use `resume` to continue "
                              "it, or `run --restart` to start a fresh full run.",
                              old.run_id, len(old.completed), len(old.discovered))
                    return EXIT_CONFIG
            # A fresh run re-scrapes and upserts every book, refreshing existing rows.
            return asyncio.run(run_with_checkpoint(args, Checkpoint(start_url=args.start_url), "run"))
        if not checkpoint_path.is_file():
            log.error("No checkpoint at %s. Start with: python -m books_scraper run", checkpoint_path)
            return EXIT_CONFIG
        cp = Checkpoint.load(checkpoint_path)
        if args.command == "retry-failed" and not cp.failed and cp.listing_complete:
            log.info("No failed URLs recorded in %s.", checkpoint_path)
            return EXIT_OK
        load_supabase_settings(args.env_file)
        return asyncio.run(run_with_checkpoint(args, cp, args.command))
    except ConfigError as exc:
        log.error("%s", exc)
        return EXIT_CONFIG
    except KeyboardInterrupt:
        log.warning("Interrupted.")
        return EXIT_INTERRUPTED
    except (FetchError, ParseError) as exc:
        log.error("%s", exc)
        return EXIT_INCOMPLETE
