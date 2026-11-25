import asyncio
import json
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

from books_scraper import cli
from books_scraper.checkpoint import Checkpoint
from books_scraper.config import HttpSettings
from books_scraper.http import Fetcher, FetchError, parse_retry_after
from books_scraper.parse import parse_availability, parse_book, parse_listing, parse_money
from tests.mirror_site import BOOKS, site

BASE = "https://books.toscrape.com/"
FAST = HttpSettings(delay=0, backoff_base=0.01, backoff_max=0.02, max_retries=3)


def mirror_transport(fail: dict[str, list[int]] | None = None, calls: list | None = None):
    """Serve the mirror; `fail` maps path -> list of status codes to return first."""
    pages = site()
    fail = {k: list(v) for k, v in (fail or {}).items()}

    def handler(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request.url.path)
        queued = fail.get(request.url.path)
        if queued:
            status = queued.pop(0)
            if status == 0:
                raise httpx.ConnectError("simulated reset", request=request)
            return httpx.Response(status, headers={"Retry-After": "0"})
        body = pages.get(request.url.path)
        if body is None:
            return httpx.Response(404)
        return httpx.Response(200, content=body, headers={"Content-Type": "text/html"})

    return httpx.MockTransport(handler)


# --------------------------------------------------------------------- parsing


def test_listing_home_and_catalogue_relative_links():
    pages = site()
    home = parse_listing(pages["/"], BASE, "text/html")
    assert home.catalogue_count == len(BOOKS)
    assert home.book_urls[0] == BASE + "catalogue/garden-of-small-hours_7/index.html"
    assert home.next_url == BASE + "catalogue/page-2.html"
    p2 = parse_listing(pages["/catalogue/page-2.html"], BASE + "catalogue/page-2.html")
    assert p2.next_url == BASE + "catalogue/page-3.html"
    assert p2.book_urls[0] == BASE + "catalogue/no-description-here_5/index.html"
    last = parse_listing(pages["/catalogue/page-3.html"], BASE + "catalogue/page-3.html")
    assert last.next_url is None


def test_detail_fields_unicode_and_precision():
    url = BASE + "catalogue/cafe-nandu_6/index.html"
    book = parse_book(site()["/catalogue/cafe-nandu_6/index.html"], url, "text/html")
    assert book.title == "Café Ñandú: Ελληνικά & 日本語 — a Test (Series #2)"  # full, not truncated
    assert book.upc == "bb22cc33dd44ee55"
    assert book.price_incl_tax == Decimal("1053.60") and book.tax == Decimal("0.00")
    assert book.currency == "GBP"
    assert book.rating == 5
    assert book.in_stock is True and book.stock_quantity == 3
    assert book.availability_text == "In stock (3 available)"
    assert book.category == "Travel"
    assert book.category_url == BASE + "catalogue/category/books/travel_2/index.html"
    assert book.image_url == BASE + "media/cache/fe/72/bb22cc33dd44ee55.jpg"
    assert book.description.startswith("Unicode check: naïve façade, “curly quotes”, €5 and £3")
    assert book.extra_data == {}
    row = book.to_row()
    assert row["price_incl_tax"] == "1053.60"  # sent as exact string, not float
    assert "id" not in row and "created_at" not in row
    json.dumps(row, ensure_ascii=False)


def test_missing_description_is_null():
    path = "/catalogue/no-description-here_5/index.html"
    book = parse_book(site()[path], BASE + path[1:])
    assert book.description is None and book.rating == 1


def test_description_keeps_line_breaks():
    path = "/catalogue/garden-of-small-hours_7/index.html"
    book = parse_book(site()[path], BASE + path[1:])
    assert book.description == "Short invented verses about clocks & kettles.\nSecond line…"


def test_unknown_table_rows_go_to_extra_data():
    path = "/catalogue/fourth-book_4/index.html"
    html = site()[path].replace(b"</table>", b"<tr><th>Edition</th><td>2nd</td></tr></table>")
    assert parse_book(html, BASE + path[1:]).extra_data == {"Edition": "2nd"}


def test_small_parsers():
    assert parse_money("£51.77") == (Decimal("51.77"), "GBP")
    assert parse_money("Â£51.77")[1] == "GBP"
    assert parse_availability("Out of stock") == (False, 0)
    assert parse_availability("In stock") == (True, None)
    assert parse_retry_after("7") == 7.0
    assert parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0
    assert parse_retry_after("garbage") is None


# ------------------------------------------------------------------------ http


def test_retries_on_429_5xx_and_network_errors():
    calls = []
    transport = mirror_transport({"/": [429, 503, 0]}, calls)

    async def go():
        async with Fetcher(FAST, transport=transport) as f:
            return await f.get(BASE)

    assert asyncio.run(go()).status == 200
    assert calls == ["/"] * 4


def test_permanent_404_is_not_retried_and_retries_are_bounded():
    calls = []

    async def go(url):
        async with Fetcher(FAST, transport=mirror_transport({"/": [500] * 10}, calls)) as f:
            return await f.get(url)

    with pytest.raises(FetchError):
        asyncio.run(go(BASE + "missing.html"))
    assert calls == ["/missing.html"]
    with pytest.raises(FetchError):
        asyncio.run(go(BASE))
    assert calls.count("/") == FAST.max_retries + 1


# ------------------------------------------------------------- full pipeline


class FakeWriter:
    def __init__(self, fail_times: int = 0):
        self.rows: dict[str, dict] = {}
        self.fail_times = fail_times
        self.calls = 0

    def upsert(self, rows):
        self.calls += 1
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("simulated database outage")
        for r in rows:
            self.rows[r["upc"]] = r
        return len(rows)


def run_cli(tmp_path: Path, mode: str, writer, transport, batch_size=2, cp=None):
    args = cli.build_parser().parse_args(
        [mode, "--state-dir", str(tmp_path), "--delay", "0", "--batch-size", str(batch_size)])
    original = cli.Fetcher
    cli.Fetcher = lambda settings: original(FAST, transport=transport)
    try:
        cp = cp or (Checkpoint.load(tmp_path / "checkpoint.json") if mode != "run"
                    else Checkpoint(start_url=BASE))
        return asyncio.run(cli.run_with_checkpoint(args, cp, mode, writer=writer))
    finally:
        cli.Fetcher = original


def test_full_run_counts_and_rerun_has_no_duplicates(tmp_path):
    writer = FakeWriter()
    assert run_cli(tmp_path, "run", writer, mirror_transport()) == 0
    cp = Checkpoint.load(tmp_path / "checkpoint.json")
    assert cp.catalogue_count == 5 and len(cp.discovered) == 5 and len(cp.completed) == 5
    assert len(cp.listing_pages_visited) == 3 and cp.finished_at
    assert run_cli(tmp_path, "run", writer, mirror_transport()) == 0  # fresh run refreshes all
    assert len(writer.rows) == 5 and writer.calls == 6


def test_failed_batch_is_saved_then_resume_persists_it(tmp_path):
    writer = FakeWriter(fail_times=1)
    assert run_cli(tmp_path, "run", writer, mirror_transport()) == 1
    cp = Checkpoint.load(tmp_path / "checkpoint.json")
    assert len(cp.completed) == 3 and len(cp.failed) == 2
    assert all(i["stage"] == "write" for i in cp.failed.values())
    dumps = list((tmp_path / "failed_batches").glob("*.json"))
    assert len(dumps) == 1 and len(json.loads(dumps[0].read_text())["rows"]) == 2
    assert run_cli(tmp_path, "resume", writer, mirror_transport()) == 0
    cp = Checkpoint.load(tmp_path / "checkpoint.json")
    assert len(cp.completed) == 5 and not cp.failed and len(writer.rows) == 5


def test_book_failure_continues_and_retry_failed_fixes_it(tmp_path):
    writer = FakeWriter()
    bad = "/catalogue/fourth-book_4/index.html"
    assert run_cli(tmp_path, "run", writer, mirror_transport({bad: [500] * 10})) == 1
    cp = Checkpoint.load(tmp_path / "checkpoint.json")
    assert list(cp.failed) == [BASE + bad[1:]] and len(cp.completed) == 4
    assert run_cli(tmp_path, "retry-failed", writer, mirror_transport()) == 0
    assert len(Checkpoint.load(tmp_path / "checkpoint.json").completed) == 5


def test_listing_failure_then_resume_continues_pagination(tmp_path):
    writer = FakeWriter()
    assert run_cli(tmp_path, "run", writer, mirror_transport({"/catalogue/page-2.html": [503] * 10})) == 1
    cp = Checkpoint.load(tmp_path / "checkpoint.json")
    assert len(cp.discovered) == 2 and not cp.listing_complete
    assert run_cli(tmp_path, "resume", writer, mirror_transport()) == 0
    cp = Checkpoint.load(tmp_path / "checkpoint.json")
    assert len(cp.discovered) == 5 and len(cp.completed) == 5


def test_interrupt_before_write_is_redone_on_resume(tmp_path):
    class InterruptingWriter(FakeWriter):
        def upsert(self, rows):
            if self.calls == 1:
                self.calls += 1
                raise KeyboardInterrupt
            return super().upsert(rows)

    writer = InterruptingWriter()
    assert run_cli(tmp_path, "run", writer, mirror_transport()) == 130
    cp = Checkpoint.load(tmp_path / "checkpoint.json")
    assert len(cp.completed) == 2 and len(cp.pending()) == 3  # fetched-but-unwritten stays pending
    assert run_cli(tmp_path, "resume", writer, mirror_transport()) == 0
    assert len(writer.rows) == 5


def test_run_refuses_to_clobber_unfinished_checkpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "x")
    Checkpoint(start_url=BASE).save(tmp_path / "checkpoint.json")
    assert cli.main(["run", "--state-dir", str(tmp_path), "--env-file", ""]) == 2


def test_missing_credentials_message(tmp_path, monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    assert cli.main(["run", "--state-dir", str(tmp_path), "--env-file", ""]) == 2


# ---------------------------------------------------------------------- browse


def _mirror_rows():
    pages = site()
    return [parse_book(pages[f"/catalogue/{b.slug}/index.html"],
                       BASE + f"catalogue/{b.slug}/index.html", "text/html").to_row() for b in BOOKS]


def test_browse_filters_and_sorts():
    from books_scraper.browse import filter_books

    rows = _mirror_rows()
    assert [r["title"] for r in filter_books(rows, {"category": "Poetry"})] == [
        "Fifth Book", "The Garden of Small Hours"]
    assert {r["rating"] for r in filter_books(rows, {"min_rating": "4"})} == {4, 5}
    by_price = filter_books(rows, {"sort": "price_desc"})
    assert by_price[0]["upc"] == "bb22cc33dd44ee55"  # £1,053.60
    assert filter_books(rows, {"q": "GARDEN"})[0]["title"] == "The Garden of Small Hours"
    assert filter_books(rows, {"min_rating": "abc"}) == filter_books(rows, {})


def test_browse_page_escapes_content(tmp_path):
    from books_scraper.browse import load_from_json, render_page

    rows = _mirror_rows()
    rows[0]["title"] = "<script>alert(1)</script>"
    rows[0]["image_url"] = "javascript:alert(1)"
    path = tmp_path / "sample.json"
    path.write_text(json.dumps({"rows": rows}, default=str), encoding="utf-8")
    books = load_from_json(path)
    html = render_page(books, {}, "test")
    assert "<script>alert" not in html and "&lt;script&gt;" in html
    assert "javascript:" not in html
    assert "&quot;&gt;&lt;b&gt;" in render_page(books, {"q": '"><b>'}, "test")


def test_export_site_embeds_data_safely(tmp_path):
    from books_scraper.site import build_site

    rows = _mirror_rows()
    rows[0]["title"] = "</script><script>alert(1)</script>"
    path = build_site(rows, tmp_path / "site", "2026-01-01T00:00:00+00:00", "test")
    html = path.read_text(encoding="utf-8")
    assert "</script><script>alert" not in html
    data = html.split('<script id="books" type="application/json">')[1].split("</script>")[0]
    assert len(json.loads(data)) == len(BOOKS)
    assert json.loads(data)[0]["title"] == "</script><script>alert(1)</script>"
    assert (tmp_path / "site" / ".nojekyll").exists()


def test_export_site_cli(tmp_path):
    sample = tmp_path / "sample.json"
    sample.write_text(json.dumps({"rows": _mirror_rows()}, default=str), encoding="utf-8")
    code = cli.main(["export-site", "--from-json", str(sample), "--out", str(tmp_path / "out"),
                     "--state-dir", str(tmp_path / "state")])
    assert code == 0 and (tmp_path / "out" / "index.html").exists()
