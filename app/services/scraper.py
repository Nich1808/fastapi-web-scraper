"""Fetching and parsing logic for the Web Scraping API.

Kept separate from the routers so the HTTP layer only deals with
validation and responses, and the scraping rules live in one place.
"""

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from fastapi import HTTPException, status
from soupsieve import SelectorSyntaxError

REQUEST_TIMEOUT = 10.0
USER_AGENT = (
    "Mozilla/5.0 (compatible; ISTAD-WebScrapingAPI/1.0; "
    "+https://github.com/) AppleWebKit/537.36"
)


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
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "URL host is not allowed"
        )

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


async def fetch(url: str) -> tuple[str, str]:
    """Download a page and return (final_url, html).

    Maps network failures to meaningful HTTP errors instead of 500s.
    """
    validate_url(url)

    try:
        async with httpx.AsyncClient(
            follow_redirects=True, timeout=REQUEST_TIMEOUT, headers={"User-Agent": USER_AGENT}
        ) as client:
            response = await client.get(url)
    except httpx.TimeoutException as exc:
        raise HTTPException(
            status.HTTP_504_GATEWAY_TIMEOUT, "Upstream request timed out"
        ) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, f"Failed to fetch URL: {exc}"
        ) from exc

    if response.status_code >= 400:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Upstream returned status {response.status_code}",
        )

    content_type = response.headers.get("content-type", "").lower()
    if content_type and not any(
        token in content_type for token in ("html", "xml", "text/plain")
    ):
        raise HTTPException(
            status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            f"Unsupported content type: {content_type}",
        )

    return str(response.url), response.text


def _soup(html: str) -> BeautifulSoup:
    return BeautifulSoup(html, "html.parser")


def parse_title(html: str) -> tuple[str | None, str | None]:
    soup = _soup(html)

    title = None
    if soup.title and soup.title.string:
        title = soup.title.string.strip()

    description = None
    meta = soup.find("meta", attrs={"name": "description"}) or soup.find(
        "meta", attrs={"property": "og:description"}
    )
    if meta and meta.get("content"):
        description = str(meta["content"]).strip()

    return title, description


def parse_links(html: str, base_url: str, internal_only: bool = False) -> list[str]:
    soup = _soup(html)
    base_host = urlparse(base_url).hostname or ""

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
        if internal_only and parsed.hostname != base_host:
            continue
        if absolute not in seen:
            seen.add(absolute)
            links.append(absolute)

    return links


def parse_news(
    html: str,
    base_url: str,
    item_selector: str,
    title_selector: str,
    link_selector: str,
    summary_selector: str | None = None,
) -> list[dict]:
    soup = _soup(html)

    try:
        items = soup.select(item_selector)
    except SelectorSyntaxError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Invalid CSS selector: {exc}"
        ) from exc

    articles: list[dict] = []
    for item in items:
        title_el = item.select_one(title_selector)
        title = title_el.get_text(strip=True) if title_el else None

        link = None
        link_el = item.select_one(link_selector)
        if link_el and link_el.get("href"):
            link = urljoin(base_url, link_el["href"])

        summary = None
        if summary_selector:
            summary_el = item.select_one(summary_selector)
            if summary_el:
                summary = summary_el.get_text(strip=True)

        if title or link:
            articles.append({"title": title, "link": link, "summary": summary})

    return articles
