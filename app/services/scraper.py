"""Fetching and parsing logic for the Web Scraping API.

This module is site-agnostic: it fetches whatever URL the caller provides.
Static HTML is read with httpx + BeautifulSoup; when a page needs JavaScript
to render its content, it automatically falls back to headless Chromium
(Playwright).
"""

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx
import soupsieve
from bs4 import BeautifulSoup, Tag
from fastapi import HTTPException, status
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout
from playwright.async_api import async_playwright
from soupsieve import SelectorSyntaxError

from app.schemas.scrape import ScrapeMode

REQUEST_TIMEOUT = 10.0
RENDER_TIMEOUT_MS = 30_000
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# A static page below these thresholds is probably a JavaScript shell.
MIN_STATIC_TEXT = 300
MIN_STATIC_LINKS = 5

ALLOWED_CONTENT = ("html", "xml", "text/plain")


def validate_url(url: str) -> None:
    """Reject non-HTTP(S) URLs and anything pointing at an internal address.

    A scraping endpoint that fetches arbitrary URLs is an SSRF surface: without
    this check a caller could reach localhost, private networks or cloud
    metadata endpoints. This is a best-effort guard done before the request.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "URL must use http:// or https://"
        )
    host = parsed.hostname
    if not host:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "URL must include a host")

    host = host.lower()
    if host == "localhost" or host.endswith(".localhost"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "URL host is not allowed")

    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Could not resolve host: {host}"
        ) from exc

    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "URL host resolves to a blocked (private/internal) address",
            )


def validate_selectors(*selectors: str | None) -> None:
    """Reject malformed CSS selectors early with a 400 instead of a 502."""
    for selector in selectors:
        if not selector:
            continue
        try:
            soupsieve.compile(selector)
        except SelectorSyntaxError as exc:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Invalid CSS selector {selector!r}: {exc}",
            ) from exc


def _check_upstream_status(code: int) -> None:
    """Translate upstream HTTP status codes into clear API errors."""
    if code == 429:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "The website is rate-limiting requests (HTTP 429). Try again later.",
        )
    if code in (401, 403):
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"The website refused the request (HTTP {code}).",
        )
    if code >= 400:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"The website returned status {code}."
        )


async def fetch(url: str) -> tuple[str, str]:
    """Download a static page and return (final_url, html).

    Maps network failures to meaningful HTTP errors instead of 500s.
    """
    validate_url(url)

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=REQUEST_TIMEOUT,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            response = await client.get(url)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status.HTTP_504_GATEWAY_TIMEOUT, "Upstream request timed out"
        ) from exc
    except httpx.ConnectError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Could not connect to the website."
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"Failed to fetch URL: {exc}"
        ) from exc

    _check_upstream_status(response.status_code)

    content_type = response.headers.get("content-type", "").lower()
    if content_type and not any(token in content_type for token in ALLOWED_CONTENT):
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"Unsupported content type: {content_type}",
        )

    return str(response.url), response.text


# Tags that never hold visible page content. Removing them keeps script
# payloads (e.g. Next.js hydration data) out of the text and link parsing.
NON_CONTENT_TAGS = ("script", "style", "noscript", "template")


def _soup(html: str) -> BeautifulSoup:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(NON_CONTENT_TAGS):
        tag.decompose()
    return soup


def _clean(text: str) -> str:
    return " ".join(text.split())


def _looks_js_rendered(html: str, wait_selector: str | None = None) -> bool:
    """Heuristic: does this static HTML look like a JavaScript shell?

    When the caller gave a selector (news), we simply check whether it already
    matches. Otherwise a page with readable text and links is treated as static.
    """
    soup = _soup(html)
    if wait_selector:
        return not soup.select(wait_selector)

    text = soup.get_text(" ", strip=True)
    links = soup.find_all("a", href=True)
    if len(text) >= MIN_STATIC_TEXT and (
        len(links) >= MIN_STATIC_LINKS or soup.title is not None
    ):
        return False
    return len(text) < MIN_STATIC_TEXT


async def render_html(
    url: str, wait_selector: str | None = None, timeout_ms: int = RENDER_TIMEOUT_MS
) -> tuple[str, str]:
    """Render a JavaScript-driven page in headless Chromium.

    The SSRF guard is applied to the initial URL, to every host the browser
    contacts (including redirects), and to the final URL after redirects.
    """
    validate_url(url)

    blocked = False
    checked_hosts = {urlparse(url).hostname or ""}

    async def _guard(route):
        """Abort any browser request that targets a private/internal address."""
        nonlocal blocked
        request = route.request
        parsed = urlparse(request.url)

        if parsed.scheme not in ("http", "https"):
            if request.is_navigation_request():
                blocked = True
                await route.abort()
            else:
                await route.continue_()
            return

        host = parsed.hostname or ""
        if request.is_navigation_request() or host not in checked_hosts:
            try:
                await asyncio.to_thread(validate_url, request.url)
            except HTTPException:
                if request.is_navigation_request():
                    blocked = True
                await route.abort()
                return
            checked_hosts.add(host)

        await route.continue_()

    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch(headless=True, args=["--no-sandbox"])
            try:
                context = await browser.new_context(user_agent=USER_AGENT)
                await context.route("**/*", _guard)
                page = await context.new_page()

                try:
                    response = await page.goto(
                        url, wait_until="domcontentloaded", timeout=timeout_ms
                    )
                except PlaywrightTimeout as exc:
                    raise HTTPException(
                        status.HTTP_504_GATEWAY_TIMEOUT,
                        "The browser timed out loading the page.",
                    ) from exc
                except PlaywrightError as exc:
                    if blocked:
                        raise HTTPException(
                            status.HTTP_400_BAD_REQUEST,
                            "Blocked navigation to a private/internal address",
                        ) from exc
                    raise HTTPException(
                        status.HTTP_502_BAD_GATEWAY,
                        f"The browser could not load the page: {exc}",
                    ) from exc

                if blocked:
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST,
                        "Blocked navigation to a private/internal address",
                    )
                if response is not None:
                    _check_upstream_status(response.status)

                try:
                    await asyncio.to_thread(validate_url, page.url)
                except HTTPException as exc:
                    raise HTTPException(
                        status.HTTP_400_BAD_REQUEST,
                        "Redirected to a private/internal address",
                    ) from exc

                if wait_selector:
                    try:
                        await page.wait_for_selector(wait_selector, timeout=timeout_ms)
                    except PlaywrightTimeout as exc:
                        raise HTTPException(
                            status.HTTP_502_BAD_GATEWAY,
                            f"Timed out waiting for {wait_selector!r}. The page may "
                            "still be loading, blocking automated requests, or the "
                            "selector may be wrong.",
                        ) from exc
                else:
                    try:
                        await page.wait_for_load_state("networkidle", timeout=8_000)
                    except PlaywrightTimeout:
                        pass
                    await page.wait_for_timeout(800)

                return page.url, await page.content()
            finally:
                await browser.close()
    except PlaywrightError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"The browser failed: {exc}"
        ) from exc


async def fetch_page(
    url: str, mode: ScrapeMode = "auto", wait_selector: str | None = None
) -> tuple[str, str]:
    """Fetch a page, using static HTTP or a browser according to `mode`.

    mode="static"  -> httpx only
    mode="browser" -> Playwright only
    mode="auto"    -> httpx first, then Playwright if the HTML looks JS-rendered
    """
    if mode == "browser":
        return await render_html(url, wait_selector)

    final_url, html = await fetch(url)
    if mode == "static":
        return final_url, html

    if _looks_js_rendered(html, wait_selector):
        return await render_html(url, wait_selector)
    return final_url, html


def parse_title(html: str) -> tuple[str | None, str | None]:
    soup = _soup(html)

    title = None
    if soup.title and soup.title.string:
        title = _clean(soup.title.string) or None

    description = None
    for attrs in (
        {"name": "description"},
        {"property": "og:description"},
        {"name": "twitter:description"},
    ):
        meta = soup.find("meta", attrs=attrs)
        if meta and meta.get("content"):
            description = _clean(str(meta["content"])) or None
            break

    return title, description


def parse_links(html: str, base_url: str, scope: str = "all") -> list[str]:
    """Return unique absolute links, optionally filtered by host.

    scope: "all" | "internal" (same host) | "external" (other hosts)
    """
    soup = _soup(html)
    base_host = (urlparse(base_url).hostname or "").lower()

    links: list[str] = []
    seen: set[str] = set()

    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue

        absolute = urljoin(base_url, href)
        parsed = urlparse(absolute)
        if parsed.scheme not in ("http", "https"):
            continue

        # Drop the fragment so "page#top" and "page" count as one link.
        absolute = parsed._replace(fragment="").geturl()

        host = (parsed.hostname or "").lower()
        if scope == "internal" and host != base_host:
            continue
        if scope == "external" and host == base_host:
            continue

        if absolute not in seen:
            seen.add(absolute)
            links.append(absolute)

    return links


def _article_from_item(
    item: Tag,
    base_url: str,
    title_selector: str | None,
    link_selector: str | None,
    summary_selector: str | None,
) -> dict | None:
    """Build one {title, link, summary} dict from a matched element."""
    # Title: explicit selector, else first heading, else the longest anchor,
    # else the element's own text.
    title_el = item.select_one(title_selector) if title_selector else None
    if title_el is None:
        title_el = item.find(["h1", "h2", "h3", "h4", "h5"])
    if title_el is None:
        anchors = item.find_all("a", href=True)
        title_el = max(
            anchors, key=lambda a: len(_clean(a.get_text(" ", strip=True))), default=None
        )
    if title_el is None:
        title_el = item
    title = _clean(title_el.get_text(" ", strip=True))[:300] or None

    # Link: explicit selector, else the element itself, else its first anchor.
    link = None
    if link_selector:
        el = item.select_one(link_selector)
        if el is not None and el.get("href"):
            link = urljoin(base_url, el["href"])
    elif item.name == "a" and item.get("href"):
        link = urljoin(base_url, item["href"])
    else:
        # Prefer the anchor whose label is longest — usually the headline.
        anchors = item.find_all("a", href=True)
        anchor = max(
            anchors,
            key=lambda a: len(_clean(a.get_text(" ", strip=True))),
            default=None,
        )
        if anchor is not None:
            link = urljoin(base_url, anchor["href"])
    if link and not link.startswith(("http://", "https://")):
        link = None

    # Summary: explicit selector, else the first meaningful paragraph.
    summary = None
    if summary_selector:
        el = item.select_one(summary_selector)
        if el is not None:
            summary = _clean(el.get_text(" ", strip=True))[:300] or None
    else:
        for p in item.find_all("p"):
            text = _clean(p.get_text(" ", strip=True))
            if text and text != title and len(text) > 20:
                summary = text[:300]
                break

    if not title and not link:
        return None
    return {"title": title, "link": link, "summary": summary}


def _dedupe(articles: list[dict]) -> list[dict]:
    result: list[dict] = []
    seen: set[str] = set()
    for article in articles:
        key = article.get("link") or article.get("title") or ""
        if not key or key in seen:
            continue
        seen.add(key)
        result.append(article)
    return result


def _detect_articles(
    soup: BeautifulSoup,
    base_url: str,
    title_selector: str | None,
    link_selector: str | None,
    summary_selector: str | None,
) -> list[dict]:
    """Automatic news detection used when no item selector is supplied.

    Tries, in order:
      1. Semantic <article> elements.
      2. Repeated sibling cards (a grid/list of similar elements containing links).
      3. Standalone anchors with a meaningful label.
    """
    def build(items):
        return [
            a
            for a in (
                _article_from_item(i, base_url, title_selector, link_selector, summary_selector)
                for i in items
            )
            if a
        ]

    # 1) <article> tags
    semantic = soup.find_all("article")
    if len(semantic) >= 2:
        articles = build(semantic)
        if len(articles) >= 2:
            return articles

    # 2) Repeated sibling containers (works for most listing/card layouts).
    # Each child is scored by how "article-like" it is, so utility rows
    # (e.g. "5 comments", share buttons) do not beat real headlines.
    def child_quality(child: Tag) -> int:
        if child.name in NON_CONTENT_TAGS:
            return 0
        heading = child.find(["h1", "h2", "h3", "h4", "h5"])
        if heading is not None and len(_clean(heading.get_text(" ", strip=True))) >= 10:
            return 2
        anchors = child.find_all("a", href=True)
        if any(len(_clean(a.get_text(" ", strip=True))) >= 20 for a in anchors):
            return 2
        if len(_clean(child.get_text(" ", strip=True))) >= 60:
            return 1
        return 0

    best_items: list[Tag] = []
    best_score = 0.0
    for container in soup.find_all(True):
        groups: dict[tuple, list[Tag]] = {}
        for child in container.find_all(recursive=False):
            if not isinstance(child, Tag):
                continue
            signature = (child.name, tuple(child.get("class") or []))
            groups.setdefault(signature, []).append(child)

        for kids in groups.values():
            if len(kids) < 3:
                continue
            # News cards link to their article. Requiring anchors keeps plain
            # paragraphs (e.g. example.com's text blocks) from being treated
            # as article cards.
            anchored = sum(
                1
                for k in kids
                if (k.name == "a" and k.get("href")) or k.find("a", href=True)
            )
            if anchored < 3:
                continue
            qualities = [child_quality(k) for k in kids]
            if sum(1 for q in qualities if q) < 3:
                continue
            score = float(sum(qualities))
            if score > best_score:
                best_score = score
                best_items = kids

    if best_items:
        articles = build(best_items)
        if len(articles) >= 3:
            return articles

    # 3) Meaningful links as a last resort.
    fallback: list[dict] = []
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        text = _clean(anchor.get_text(" ", strip=True))
        if len(text) < 25:
            continue
        link = urljoin(base_url, href)
        if not link.startswith(("http://", "https://")):
            continue
        fallback.append({"title": text[:300], "link": link, "summary": None})

    # A real listing page has many headline links. One or two means this is
    # not a listing (or the page failed to render), so return nothing rather
    # than a single stray link such as an address or map.
    return fallback if len(fallback) >= 3 else []


def extract_articles(
    html: str,
    base_url: str,
    item_selector: str | None = None,
    title_selector: str | None = None,
    link_selector: str | None = None,
    summary_selector: str | None = None,
) -> list[dict]:
    """Extract news articles from a listing page.

    If `item_selector` is provided the page is parsed exactly with it, otherwise
    articles are detected automatically. All selectors are optional.
    """
    validate_selectors(item_selector, title_selector, link_selector, summary_selector)
    soup = _soup(html)

    if item_selector:
        items = soup.select(item_selector)
        articles = [
            a
            for a in (
                _article_from_item(i, base_url, title_selector, link_selector, summary_selector)
                for i in items
            )
            if a
        ]
    else:
        articles = _detect_articles(
            soup, base_url, title_selector, link_selector, summary_selector
        )

    return _dedupe(articles)
