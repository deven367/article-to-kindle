# AGENTS.md

Guide for coding agents working in this repo. People should start with [README.md](README.md).

## What this is

`article-to-kindle` is a Python (`>=3.13`, `uv`) CLI that converts live HTML pages and `archive.today` snapshots into Kindle-ready EPUB 3 files with embedded images, plus optional Send to Kindle delivery via SMTP (`--send`).

## Rules

- **One generic extractor — no per-site subclasses.** `extract.py` uses shared DOM heuristics (in-article chrome widget stripping, wrapper-yielding content-root selection, `<picture>` / broken `<img>`-in-`<source>` recovery, hero-image hoisting, paywall text detection, and `/author/<slug>` byline links). Do not introduce `AtlanticExtractor`-style class hierarchies. Only if a future site genuinely breaks the generic path should you add a data-driven `SiteProfile` registry.
- **Keep Kindle E999 hygiene intact.** `archive.today` snapshots inject a `#hashtags` scroll-progress table wrapped in `<!--[if !IE]><!-->` conditional comments, and failed image downloads can leave `src`-less `<img>` tags. Both cause Amazon's Send to Kindle converter to bounce with `E999`. Always strip `#hashtags`, all HTML comments, and failed `<img>` tags wholesale.
- **Respect `archive.today` fetch semantics.** Mirrors (`archive.ph`/`is`/`today`/`li`/`md`/`vn`/`fo`/`yt`/`wf`) share aggressive per-IP 429/reCAPTCHA throttling across both pages and images. Snapshots place the toolbar in `#HEADER`, content in `#CONTENT`, the original URL in `input[name="q"]`, and root-relative image `src`s (`/Pxjvq/<hash>.webp`) that resolve against `https://archive.ph/`. `--browser` opens a headed Chromium with a persistent profile (`~/.cache/article-to-kindle/browser-profile`, falling back to legacy `~/.cache/archive-kindle` if present) and copies solved cookies (`cf_clearance`/`qki`) into the requests jar.
- **Keep `--send` stdlib-only and safe.** `send.py` uses `smtplib` only (no extra dependencies), validates `AK_SMTP_USER` / `AK_SMTP_PASSWORD` / `AK_KINDLE_EMAIL` before converting, saves the EPUB locally first, and enforces Amazon's 50 MB cap. `.env`, `*.epub`, and `dist/` are gitignored — never commit them.
- **Preserve pre-0.2.0 compatibility.** Keep `src/archive_kindle_cli/` and the `archive-kindle` console script alias in `pyproject.toml` unless intentionally making a breaking release.
- **Keep user docs in sync.** When CLI flags or usage examples change, update both `README.md` and `docs/index.html`.
- **Branch + PR workflow.** Work on a branch and open a pull request rather than pushing directly to `main`.

## Map

```text
src/article_to_kindle/
  cli.py                 Typer CLI: convert, version (exit codes: 0 ok, 1 error, 2 captcha)
  fetch.py               Live HTML fetch or archive.today session, retries, --browser fallback
  extract.py             DOM -> Article: toolbar/junk/paywall removal, content root, images, metadata
  images.py              SHA1-deduped download, Pillow normalization (JPEG/PNG), logo filter, local-base fallback
  epub_builder.py        EPUB 3 + NCX: cover, chapter XHTML, heading-text TOC (h2/h3), Kindle CSS, dc:source
  pipeline.py            convert_html() shared orchestration
  send.py                --send via stdlib SMTP (.env/env loading, 50 MB check)
src/archive_kindle_cli/  Pre-0.2.0 import compatibility shim
tests/                   Hermetic pytest suite (local mock HTTP servers + Pxjvq.html fixture)
Pxjvq.html, Pxjvq_files/ Committed browser-saved archive.today snapshot fixture for tests/test_pipeline.py
docs/index.html          Static landing page (GitHub Pages)
.github/workflows/       ci.yml (pytest + >=75% cov), publish.yml (PyPI trusted publisher)
```

## Tests

```bash
make env          # create .venv and install dev extras
make sync         # refresh uv.lock and sync dev extras
make test         # uv run pytest (hermetic, >=75% coverage required)
```

Run `make test` before calling a change done.
