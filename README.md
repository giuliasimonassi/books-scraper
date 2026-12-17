# books-scraper

Scrapes every book from <https://books.toscrape.com/>, stores it in a Supabase (PostgreSQL)
table, and lets you search and filter the books on a local web page.

**Live demo:** <https://giuliasimonassi.github.io/books-scraper/>. The full catalogue is scraped by
GitHub Actions and published as a static page (see "Online version" below).

![The book browser on GitHub Pages, showing 1,000 scraped books with search and filters](docs/browse-screenshot.png)

*The live version on GitHub Pages with the full catalogue of 1,000 books. The local `browse`
command shows the same interface.*

## Purpose

Books to Scrape is a practice site built for scraping. This project collects the whole catalogue
(title, price, stock, rating, category, description, cover image), stores it in a database
that can be re-imported safely without duplicates, and presents it through a small web interface
with search, filters and sorting. It is built with Python, `httpx`, BeautifulSoup and the
official Supabase Python client.

## Data collection

Data comes from the public sandbox site <https://books.toscrape.com/>, which exists for scraping
practice. There is no API, so the scraper downloads the HTML pages and parses them.

### How the scraper works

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

## Data persistence

- **What:** one row per book in the table `public.books` (fields below).
- **Where:** a Supabase PostgreSQL database that you create yourself. The schema is in
  `supabase/migrations/20261118000000_create_books.sql`.
- **Why a database:** the brief asks for one, and PostgreSQL gives unique constraints (no
  duplicate books on re-import), exact `NUMERIC` prices and a place the interface can query.
  Supabase was chosen because it is hosted PostgreSQL with a free tier and no server to run.
- **Local run state:** checkpoints, logs, reports and failed batches go to `./state/` on your
  machine so an interrupted run can resume. This folder is git-ignored.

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

## Setup

### Installation

Requires Python 3.10+. Dependencies (`requirements.txt`): `httpx`, `beautifulsoup4`, `supabase`,
`python-dotenv`. Development tools (`requirements-dev.txt`) add `pytest` and `ruff`.

```bash
git clone <your-repo-url> books-scraper
cd books-scraper
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

### Supabase: create the table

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

### Supabase: credentials

```bash
cp .env.example .env
```

Fill in `SUPABASE_URL` (`https://<project-ref>.supabase.co`) and `SUPABASE_SERVICE_ROLE_KEY`
(Project Settings → API keys: the `service_role` key or a `sb_secret_…` secret key). Variables
already set in your shell override `.env`. The key is never logged. Keep it server-side only.

## User interaction

The project is used from the command line, and the results are viewed in the browser.

### Try it without a database

```bash
python -m books_scraper dry-run --limit 20 --output sample.json   # scrape 20 books, no DB
python -m books_scraper browse --from-json sample.json            # open http://127.0.0.1:8000
```

### Browse the imported books

```bash
python -m books_scraper browse            # reads public.books from Supabase
```

This starts a local web server on `127.0.0.1` (port 8000, change with `--port`). The page has
a title search, category and minimum-rating filters, an "in stock only" option, and sorting by
title, price or rating. Each book links to its page on the original site. The Supabase key is
used only by the Python server and never reaches the browser. Stop it with Ctrl+C.

### Online version (GitHub Pages)

The workflow `.github/workflows/pages.yml` scrapes the whole catalogue with `dry-run` (no
database and no secrets), turns it into one static page with `export-site`, and publishes it
on GitHub Pages. It runs on every push to `main`, every Monday, and on demand. To build the same
page locally:

```bash
python -m books_scraper dry-run --limit 1000 --output books.json
python -m books_scraper export-site --from-json books.json --out site   # open site/index.html
```

### All commands

All commands are run from the project root. State (checkpoint, logs, reports, failed batches)
goes to `./state/`, which is git-ignored.

| Task | Command |
|---|---|
| 1. Dry run: small sample, **no database writes**, no credentials needed | `python -m books_scraper dry-run --limit 5` |
| 2. Scrape and import the full catalogue | `python -m books_scraper run` |
| 3. Resume an interrupted run | `python -m books_scraper resume` |
| 4. Retry failed URLs | `python -m books_scraper retry-failed` |
| Verify what is in Supabase | `python -m books_scraper verify` |
| Browse the books in a local web page | `python -m books_scraper browse` (or `--from-json sample.json`) |
| Build a static page of the books | `python -m books_scraper export-site --from-json books.json` |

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
  browse.py       local web interface (search, filter, sort)
  site.py         static version of the interface for GitHub Pages
  config.py       settings and credential loading
supabase/migrations/20261118000000_create_books.sql
tests/
```

## Learning

**What I learned**

- *Scraping without an API.* The data only exists as HTML, so the scraper follows the real
  "next" links page by page and reads each field from a known place (the `<h1>`, the product
  table, the `star-rating` CSS class). The listing pages shorten long titles, so the full title
  has to come from each book's own page.
- *Character encoding.* The site sends no charset in its HTTP header and declares UTF-8 only in
  a `<meta>` tag. Decoding the bytes the wrong way turns `£` into `Â£`. Handing the raw bytes
  to BeautifulSoup, which reads the `<meta>` tag, fixes this.
- *Safe re-imports.* Rows are upserted by UPC, so running the import twice updates the
  existing rows instead of duplicating them. A URL only counts as done after Supabase confirms
  the write, so an interrupted run can resume without losing or repeating books.
- *Keeping a secret secret.* The Supabase service-role key bypasses row-level security, so it
  lives in a git-ignored `.env` file (with a placeholder `.env.example` in the repo) and in
  GitHub Actions secrets. It is never logged and never sent to the browser.

**A challenge and how I approached it**

When I checked my repository against the submission requirements, two problems showed up.
First, all the code was on an unmerged branch (`feature/books-scraper`), so `main`, the branch a
grader sees, contained only a `.gitignore`. Second, the brief asks for the data to be presented
"through an interface of your choice", and the project only had command-line tools for scraping
and verifying. I merged the branch into `main` and added the `browse` command. It is a small
local web page built with Python's standard library, so it needs no new dependencies. Because it
can also read the JSON file written by `dry-run --output`, anyone can try the interface without
creating a Supabase project. Tests cover the filtering, the sorting and HTML escaping, so book
titles cannot inject HTML into the page.

## Limitations and assistance

**Limitations**

- The full import and the `browse` command against Supabase need your own Supabase project and
  service-role key. Without them, `dry-run` and `browse --from-json` still work.
- The Supabase table is deliberately not publicly readable (row-level security on, no
  policies). The public GitHub Pages version is therefore built from a fresh scrape, not from the
  database, and it is a snapshot that refreshes weekly.
- The parser is written for books.toscrape.com's current HTML. If the site's layout changed,
  the selectors in `parse.py` would need updating.
- Cover images are stored as URLs, not downloaded.
- `browse` loads all books into memory and filters them in Python. That is fine for 1,000 books,
  but a much larger catalogue would need filtering in the database.

**Assistance**

- **ChatGPT (prompt writing):** before starting this project, I described to ChatGPT what I
  wanted to achieve and asked it to turn that into a detailed prompt for Claude Code (Claude Opus
  5.5). The prompt set out the goal, the steps I wanted followed and the output I expected. I
  then used it to start the work in Claude Code.
- **Claude Code (building):** the code, tests, database migration, GitHub Actions workflows and documentation were
  written with **Claude Code** (Anthropic's Claude), working from my instructions. The commits
  are marked with a `Co-Authored-By: Claude` trailer.
- **My role:** I described what to build (first to ChatGPT, to prepare the prompt) and
  directed the work in Claude Code, checked the
  result against the course requirements, decided what to fix, and ran the publication audit
  (see `AUDIT.md`).
- **Libraries:** httpx, Beautiful Soup 4, supabase-py, python-dotenv, pytest and ruff.
- **No code was copied from tutorials.** The test mirror's book data is invented, not copied from
  the site.
