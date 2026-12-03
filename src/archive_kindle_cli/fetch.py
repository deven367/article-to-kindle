"""Fetching snapshots from archive.today mirrors.

archive.today aggressively rate-limits and serves an anti-bot challenge
(reCAPTCHA) to flagged IPs. This module keeps a persistent cookie jar,
primes the session on the homepage, paces retries, detects the challenge,
and optionally opens an interactive browser. Live pages use a separate HTTP fetch.
"""

from __future__ import annotations

import re
import sys
import time
from dataclasses import dataclass
from http.cookiejar import Cookie, MozillaCookieJar
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
import requests

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
)

#: Known archive.today mirror domains; every mirror serves every snapshot.
MIRRORS = {
    "archive.today",
    "archive.is",
    "archive.ph",
    "archive.li",
    "archive.md",
    "archive.vn",
    "archive.fo",
    "archive.yt",
    "archive.wf",
}

_ID_RE = re.compile(
    r"^(?:(?:https?://)?(?:www\.)?(?:%s)/)?([A-Za-z0-9_-]+)(?:[?#].*)?$"
    % "|".join(map(re.escape, sorted(MIRRORS))),
    re.IGNORECASE,
)

#: Body markers that indicate the anti-bot challenge instead of content.
_CHALLENGE_MARKERS = (
    "g-recaptcha",
    "chk_captcha",
    "one more step",
    "security check",
)

_HEADERS = {
    "User-Agent": UA,
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


class FetchError(Exception):
    """Base class for snapshot fetch failures."""


class CaptchaBlocked(FetchError):
    """archive.today served its anti-bot challenge (rate limited / flagged IP)."""


def normalize_url(value: str) -> str:
    """Accept a mirror URL or a bare snapshot id; return canonical archive.ph URL."""
    m = _ID_RE.match(value.strip())
    if not m:
        raise FetchError(
            f"not an archive.today snapshot URL or id: {value!r} "
            f"(expected e.g. https://archive.ph/Pxjvq or Pxjvq)"
        )
    return f"https://archive.ph/{m.group(1)}"


def _is_challenge(status: int, body: str) -> bool:
    if status in (403, 429):
        return True
    low = body[:200_000].lower()
    return any(marker in low for marker in _CHALLENGE_MARKERS)


def _save_jar(session: requests.Session, cache_dir: Path) -> None:
    jar = session.cookies
    if isinstance(jar, MozillaCookieJar):
        try:
            jar.save(ignore_discard=True, ignore_expires=True)
        except OSError:
            pass


def _new_session(cache_dir: Path) -> requests.Session:
    jar = MozillaCookieJar(str(cache_dir / "cookies.txt"))
    try:
        jar.load(ignore_discard=True, ignore_expires=True)
    except (FileNotFoundError, requests.cookies.CookieConflictError):
        pass
    session = requests.Session()
    session.headers.update(_HEADERS)
    session.cookies = jar
    return session

def _has_article(html: str) -> bool:
    """True when the snapshot's #CONTENT holds substantial article text."""
    try:
        soup = BeautifulSoup(html, "lxml")
        el = soup.select_one("#CONTENT, #content")
        return bool(el) and len(el.get_text(" ", strip=True)) > 500
    except Exception:  # noqa: BLE001 - malformed HTML should just mean "not ready"
        return False

def _browser_cookie_to_jar_cookie(c: dict) -> Cookie:
    return Cookie(
        version=0,
        name=c["name"],
        value=c["value"],
        port=None,
        port_specified=False,
        domain=c.get("domain", ""),
        domain_specified=bool(c.get("domain")),
        domain_initial_dot=(c.get("domain") or "").startswith("."),
        path=c.get("path", "/"),
        path_specified=bool(c.get("path")),
        secure=bool(c.get("secure")),
        expires=c.get("expires", -1) or -1,
        discard=False,
        comment=None,
        comment_url=None,
        rest={"HttpOnly": c.get("httpOnly")},
        rfc2109=False,
    )


def _save_browser_cookies(ctx, cache_dir: Path) -> None:
    """Persist the browser session cookies so later requests reuse the clearance."""
    jar = MozillaCookieJar(str(cache_dir / "cookies.txt"))
    try:
        for c in ctx.cookies():
            jar.set_cookie(_browser_cookie_to_jar_cookie(c))
        jar.save(ignore_discard=True, ignore_expires=True)
    except OSError:
        pass


def _fetch_browser(target: str, cache_dir: Path, timeout: float, wait: float) -> str:
    """Fetch through a *headed* Chromium the user can solve the CAPTCHA in.

    A persistent profile keeps the solved-captcha cookies across runs, and
    those cookies are copied back into the requests jar so plain (non-browser)
    fetches work afterwards too.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:  # pragma: no cover - env-dependent
        raise FetchError(
            "playwright is not installed; run `uv pip install 'archive-kindle-cli[browser]'`"
        ) from exc

    profile = cache_dir / "browser-profile"
    profile.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile),
            headless=False,
            viewport={"width": 1366, "height": 900},
            locale="en-US",
        )
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(target, wait_until="domcontentloaded", timeout=timeout * 1000)
        print(
            "A browser window opened. Complete the CAPTCHA there; the CLI "
            "continues automatically once the snapshot loads.",
            file=sys.stderr,
        )
        deadline = time.monotonic() + wait
        html = ""
        ready = False
        while time.monotonic() < deadline:
            html = page.content()
            if not _is_challenge(200, html) and _has_article(html):
                ready = True
                break
            time.sleep(2)
        _save_browser_cookies(ctx, cache_dir)
        if not ready or _is_challenge(200, html):
            raise CaptchaBlocked(
                f"CAPTCHA not completed in time for {target}. "
                "Re-run with --browser and finish the challenge in the window."
            )
        return html

def fetch_snapshot(
    url: str,
    cache_dir: Path,
    *,
    use_browser: bool = False,
    timeout: float = 60.0,
    browser_wait: float = 180.0,
) -> str:
    """Return the snapshot page HTML for an archive.today URL or id."""
    target = normalize_url(url)
    cache_dir.mkdir(parents=True, exist_ok=True)

    if use_browser:
        return _fetch_browser(target, cache_dir, timeout, browser_wait)

    session = _new_session(cache_dir)
    # Prime the session on the homepage; it sets the site cookie that keeps
    # subsequent snapshot requests out of the challenge.
    try:
        session.get("https://archive.ph/", timeout=timeout)
    except requests.RequestException as exc:
        raise FetchError(f"could not reach archive.today: {exc}") from exc
    _save_jar(session, cache_dir)

    body: str | None = None
    for attempt in (0, 1):
        if attempt:
            time.sleep(20)  # gentle backoff between attempts
        try:
            resp = session.get(
                target, timeout=timeout, headers={"Referer": "https://archive.ph/"}
            )
        except requests.RequestException as exc:
            if attempt == 1:
                raise FetchError(f"request failed: {exc}") from exc
            continue
        _save_jar(session, cache_dir)
        body = resp.text
        if not _is_challenge(resp.status_code, body):
            return body

    raise CaptchaBlocked(
        f"archive.today served its anti-bot challenge for {target}. "
        f"Wait a few minutes and retry, use --browser, or fetch once in a "
        f"regular browser to clear the block."
    )


@dataclass(frozen=True)
class FetchedPage:
    html: str
    base_url: str
    is_snapshot: bool


def fetch_direct(url: str, *, timeout: float) -> FetchedPage:
    """Fetch the live HTML once and use the final URL to resolve resources."""
    try:
        with requests.get(url, headers=_HEADERS, timeout=timeout) as response:
            response.raise_for_status()
            media_type = response.headers.get("Content-Type", "").partition(";")[0].strip().lower()
            if media_type and media_type not in {"text/html", "application/xhtml+xml"}:
                raise FetchError(f"expected an HTML page, received {media_type}")
            if "charset" not in response.headers.get("Content-Type", "").lower():
                response.encoding = response.apparent_encoding
            return FetchedPage(response.text, response.url, False)
    except requests.RequestException as exc:
        raise FetchError(f"could not fetch {url}: {exc}") from exc


def fetch_page(target: str, cache_dir: Path, *, use_browser: bool = False) -> FetchedPage:
    """Dispatch snapshot identifiers and absolute live HTTP(S) URLs."""
    target = target.strip()
    if _ID_RE.fullmatch(target):
        url = normalize_url(target)
        return FetchedPage(fetch_snapshot(url, cache_dir, use_browser=use_browser), url, True)

    try:
        parsed = urlsplit(target)
        hostname = parsed.hostname
    except ValueError as exc:
        raise FetchError(f"invalid URL: {target!r}") from exc
    if parsed.scheme not in {"http", "https"} or not hostname:
        raise FetchError("expected an HTTP(S) URL or an archive.today snapshot id")
    if use_browser:
        raise FetchError("--browser is available only for archive.today snapshots")
    return fetch_direct(target, timeout=60.0)
