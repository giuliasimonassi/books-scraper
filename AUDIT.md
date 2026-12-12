# Publication audit: books-scraper

The course's audit prompt was run with my coding assistant (Claude Code) from the project root,
on 25 November 2026. I reviewed the findings, fixed the relevant issues, and ran the audit
again. This file is sanitized: it contains no secret values or personal data.

## What was checked

- Git status, tracked files, branches and the full commit history of every branch.
- Secrets and credentials: Supabase keys and JWTs, `sb_secret_…` keys, GitHub tokens, AWS keys,
  private keys, and password or API-key assignments, in tracked files and in history.
- Personal or sensitive data in files and in commit metadata (author and committer emails).
- Files that should be excluded: `.env`, local run state, caches, virtual environments and
  build output, plus whether `.gitignore` covers them.
- Dependencies, setup instructions and configuration examples.
- README coverage of purpose, data collection, persistence, user interaction, setup, learning,
  and limitations and assistance.
- GitHub Actions workflows: how secrets are passed in and which permissions are granted.

## Round 1: findings

**Confirmed issues to resolve before publishing**

| # | Issue | Location | Action needed? |
|---|---|---|---|
| 1 | All the code was on the unmerged branch `feature/books-scraper`. `main`, which a visitor sees, contained only `.gitignore`. | branch `main` | **Yes.** The submission would look empty. |
| 2 | The brief requires presenting the data "through an interface", but there was only a CLI for scraping and verifying. | whole project | **Yes.** A required feature was missing. |
| 3 | The README lacked the required sections Purpose, Data persistence, User interaction, Learning, and Limitations and assistance, and had no screenshot. | `README.md` | **Yes.** These are required. |

**Checked and found fine (no action)**

- No secrets in tracked files or in history. `.env.example` contains only placeholders
  (`your-project-ref`, `your-service-role-key`). Tests use `https://example.supabase.co`.
- `.gitignore` covers `.env`/`.env.*` (keeping `.env.example`), keys (`*.pem`, `*.key`,
  credential JSON files), `state/`, logs, dry-run output, Python caches, virtual environments
  and build folders. The local caches (`.pytest_cache`, `.ruff_cache`, `__pycache__`) are
  ignored and not tracked.
- The workflows read `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` from GitHub Actions
  secrets. The import workflow runs only when started by hand. CI has `contents: read` only.
- Dependencies are pinned to version ranges in `requirements.txt` and `requirements-dev.txt`.
  Python 3.10+ is documented.

**Possible concerns (not confirmed)**

- The service-role key bypasses row-level security. This is intended, because only the
  server-side scraper uses it, but the key must never be shared or put in front-end code. The
  README already says so.

## Fixes made

1. Fast-forward merged `feature/books-scraper` into `main`.
2. Added the `browse` command (`books_scraper/browse.py`): a local web page on `127.0.0.1` with
   search, filters and sorting. It reads Supabase on the server side, so the key never reaches the
   browser, or a dry-run JSON file, so it works without credentials. All output is HTML-escaped,
   and only `http(s)` links are rendered. Tests were added for filtering, sorting and escaping.
3. Rewrote the README around the required sections, added a screenshot (`docs/`), and documented
   AI assistance.
4. New commits use a GitHub no-reply email address instead of a personal one.

## Round 2: re-audit after the fixes

- `main` contains the full project. `ruff check .` passes and all 17 tests pass.
- Secret scan of the working tree and of all history: 0 matches. No personal email in files or
  in commit metadata.
- `git status --ignored`: only caches are ignored, and nothing unintended is tracked.
- The README contains all seven required sections and a screenshot that exists in the repo.
- **No remaining issues found.**

## Remaining limitations

- The live site and Supabase could not be reached from the audit environment, so a full import
  and `verify` against a real database were not run during this audit. CI runs a live dry run
  on every push.
- The first screenshot used invented sample data from the offline test mirror. On 12 December
  2026 it was replaced with a screenshot of the live GitHub Pages site (1,000 real books),
  cropped so that no browser tabs or other personal content are visible.

## Could not verify

- Whether a secret was ever pasted into a GitHub issue, pull request, Actions log or the
  Supabase dashboard. The audit only covers the Git repository.
- The repository settings on GitHub (visibility, Actions secrets) are outside the files checked.
- Finding no issues does not prove the project is safe.

## Follow-up check: GitHub Pages workflow (25 November 2026)

A workflow was added to publish the project on GitHub Pages (`.github/workflows/pages.yml`).
I re-checked it for publication risks: it uses no repository secrets, its permissions are
limited to `contents: read`, `pages: write` and `id-token: write`, and only build output is
published. The page is built from a public scrape of the sandbox site, never from Supabase, so the database stays private. All book data is inserted into the page as text, not HTML (covered by a test). `site/` is git-ignored. No new issues were found.
