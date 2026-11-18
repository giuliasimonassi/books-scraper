# books-scraper

Scrapes every book from <https://books.toscrape.com/> and upserts it into a Supabase
`public.books` table. Built with Python, `httpx`, BeautifulSoup and the official
Supabase Python client.

## What it does

1. Starts at the home page and follows the real **next** pagination links until there are
   none, collecting and de-duplicating every book detail URL (links are resolved with
   `urllib.parse.urljoin`).
2. Reads the advertised catalogue size from the page (`<strong>1000</strong> results`) and
   compares it with the number of URLs found. Nothing is hardcoded as a limit.
3. Visits every book page and extracts the full title, the product-table rows by label, the
   rating from the `star-rating` CSS class, the full description, the category from the
   breadcrumb, and the cover image URL.
4. Upserts batches of about 100 rows by `upc`. Existing rows are updated, `id` and
   `created_at` are kept, and `scraped_at` is refreshed.

Prices are parsed with `Decimal` and sent to Supabase as exact strings (e.g. `"51.77"`), so
no float rounding happens. Pages come as `text/html` without a charset header but declare UTF-8
in a `<meta>` tag. The parser respects that tag, so `£` and accented titles decode correctly
(no `Â£` mojibake).

### Stored fields

| column | source |
|---|---|
| `id` | generated identity primary key |
| `upc` | product table "UPC" (unique, upsert key) |
| `title` | `<h1>` on the detail page (the listing title is truncated) |
| `description` | paragraph after `#product_description`, as plain text; `null` when the book has none |
| `category`, `category_url` | last breadcrumb link (absolute URL) |
| `product_type` | product table "Product Type" |
| `price_excl_tax`, `price_incl_tax`, `tax` | product table, `NUMERIC(10,2)` |
| `currency` | ISO code from the price symbol (`£` → `GBP`) |
| `availability_text`, `in_stock`, `stock_quantity` | "In stock (22 available)" → `true`, `22` |
| `rating` | `star-rating Three` → `3` |
| `number_of_reviews` | product table "Number of reviews" |
| `source_url`, `image_url` | absolute URLs (unique `source_url`) |
| `extra_data` | any product-table rows not listed above (JSONB, `{}` if none) |
| `scraped_at` | UTC time of the latest successful scrape |
| `created_at` | set by the database on first insert, preserved by a trigger |

## Installation

Requires Python 3.10+.

```bash
git clone <your-repo-url> books-scraper
cd books-scraper
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Supabase setup

### 1. Create the table

Run the migration `supabase/migrations/20261118000000_create_books.sql` with **one** of these:

- **Dashboard:** Supabase → SQL Editor → New query → paste the file → Run.
- **Supabase CLI** (in a project linked with `supabase link --project-ref <ref>`):
  ```bash
  supabase db push
  ```
- **psql:**
  ```bash
  psql "postgresql://postgres:<db-password>@db.<project-ref>.supabase.co:5432/postgres" \
       -f supabase/migrations/20261118000000_create_books.sql
  ```

The migration creates `public.books` with unique constraints on `upc` and `source_url`, check
constraints (rating 1–5, non-negative prices/tax/stock/reviews, ISO currency, http(s) URLs),
and a trigger that keeps `created_at` unchanged on updates. **Row-level security is enabled with
no policies**, and `anon`/`authenticated` privileges are revoked, so the table is not publicly
readable. Only the service role, which bypasses RLS, can read and write it. To expose it
later, add an explicit policy.

### 2. Credentials

```bash
cp .env.example .env
```

Fill in `SUPABASE_URL` (`https://<project-ref>.supabase.co`) and `SUPABASE_SERVICE_ROLE_KEY`
(Project Settings → API keys: the `service_role` key or a `sb_secret_…` secret key). Variables
already set in your shell override `.env`. The key is never logged. Keep it server-side only.

## Commands

All commands are run from the project root. State (checkpoint, logs, reports, failed batches)
goes to `./state/`, which is git-ignored.

| Task | Command |
|---|---|
| 1. Dry run: small sample, **no database writes**, no credentials needed | `python -m books_scraper dry-run --limit 5` |
| 2. Scrape and import the full catalogue | `python -m books_scraper run` |
| 3. Resume an interrupted run | `python -m books_scraper resume` |
| 4. Retry failed URLs | `python -m books_scraper retry-failed` |
| Verify what is in Supabase | `python -m books_scraper verify` |

Useful options for every command: `--delay 0.3` (seconds before each request),
`--concurrency 3` (max 8), `--timeout 20`, `--max-retries 5`, `--batch-size 100`,
`--state-dir state`, `--env-file .env`, `-v`. The dry run also takes `--output sample.json`.

### Run, resume and retry

- **`run`** always starts a fresh full run. It re-scrapes and upserts every book, so existing
  rows are refreshed. If an unfinished checkpoint exists, it stops and asks you to `resume` or
  pass `--restart`, so earlier progress is never discarded by accident.
- **Interrupting** (Ctrl+C or SIGTERM) is safe. The checkpoint is saved atomically after every
  listing page and every batch.
- A URL is marked **completed only after Supabase confirms its row** (the upsert returns
  the rows it wrote, and the counts must match). Books that were fetched but not yet written
  when the run stopped are processed again by **`resume`**. `resume` also retries URLs that
  failed earlier and continues pagination from the last unvisited listing page.
- A failed **batch write** is reported, its rows are saved to `state/failed_batches/*.json`,
  and its URLs are recorded as failed with stage `write`. The run continues with the next batch.
- Individual book failures (network or parse) are recorded with their stage and error. The run
  continues. **`retry-failed`** re-fetches only those URLs (plus any listing page that failed).
- HTTP timeouts, connection errors, `429` and `5xx` responses are retried with bounded
  exponential backoff and jitter. `Retry-After` is honoured (capped at 120 s). `404` and other
  `4xx` responses fail at once.

At the end of every run a summary is printed and saved to `state/reports/`. It lists listing
pages visited, advertised count, unique URLs discovered and whether they match, books parsed,
confirmed database writes, rows not yet written, and failed URLs by stage. Exit codes: `0`
complete, `1` incomplete (see the summary), `2` configuration problem, `130` interrupted.

## Verification

```bash
python -m books_scraper verify            # --sample 15 by default
```

`verify` reads the advertised count from the website and checks the rows whose `source_url`
starts with `https://books.toscrape.com/`:

- row count vs. advertised catalogue count
- duplicate UPCs and duplicate source URLs (must be 0)
- rows missing required values
- a random sample re-fetched from the website, comparing title, prices, tax, currency,
  category, rating, description, image URL, stock and review counts field by field
- **re-run check:** each `verify` saves a snapshot of `upc → id, created_at, scraped_at`. On the
  next `verify` it reports new or missing UPCs, and whether any `id` or `created_at` changed.

To show that re-importing creates no duplicates:

```bash
python -m books_scraper run && python -m books_scraper verify
python -m books_scraper run && python -m books_scraper verify
# second report: since_previous_verify.new_upcs == 0, id_changed == 0,
# created_at_changed == 0, rows_rescraped == row count
```

A SQL spot check in the Supabase SQL editor:

```sql
select count(*), count(distinct upc), count(distinct source_url),
       min(created_at), max(scraped_at)
from public.books
where source_url like 'https://books.toscrape.com/%';
```

## Development

```bash
pip install -r requirements-dev.txt
ruff check .
pytest
```

The tests use an offline mirror of the site's page structure in `tests/mirror_site.py` (same
classes, relative links and charset handling as the live HTML, with invented book data). They
cover parsing, Unicode, retries, batch-write failure, interruption, resume and retry.

## Project layout

```
books_scraper/
  cli.py          commands and run orchestration
  pipeline.py     listing crawl, book fetching, batched writes, run summary
  parse.py        HTML parsing (selectors documented at the top)
  http.py         async fetcher: timeouts, delay, concurrency cap, retries
  checkpoint.py   resumable JSON checkpoint (atomic writes)
  db.py           Supabase upsert and verification queries
  verify.py       database-vs-website verification
  config.py       settings and credential loading
supabase/migrations/20261118000000_create_books.sql
tests/
```
