from fastapi import APIRouter, HTTPException, Query, status
from pydantic import HttpUrl

from app.schemas.scrape import (
    LinksRequest,
    LinksResponse,
    NewsResponse,
    ScrapeMode,
    TitleResponse,
)
from app.services import scraper

router = APIRouter(prefix="/scrape", tags=["scrape"])


@router.get(
    "/title",
    response_model=TitleResponse,
    summary="Return the title and meta description of any page",
    responses={
        400: {"description": "Invalid URL, blocked host, or bad input"},
        502: {"description": "Website refused the request or could not be loaded"},
        504: {"description": "Website timed out"},
    },
)
async def scrape_title(
    url: HttpUrl = Query(
        ...,
        description="Absolute URL of the page to scrape",
        examples=["https://example.com"],
    ),
    mode: ScrapeMode = Query(
        "auto", description="auto (static then browser), static, or browser"
    ),
):
    final_url, html = await scraper.fetch_page(str(url), mode=mode)
    title, description = scraper.parse_title(html)
    return TitleResponse(url=final_url, title=title, description=description)


@router.post(
    "/links",
    response_model=LinksResponse,
    summary="Return all unique links found on any page",
    responses={
        400: {"description": "Invalid URL, blocked host, or bad input"},
        502: {"description": "Website refused the request or could not be loaded"},
        504: {"description": "Website timed out"},
    },
)
async def scrape_links(payload: LinksRequest):
    final_url, html = await scraper.fetch_page(str(payload.url), mode=payload.mode)
    links = scraper.parse_links(html, final_url, scope=payload.scope)
    return LinksResponse(
        url=final_url, scope=payload.scope, total=len(links), links=links
    )


@router.get(
    "/news",
    response_model=NewsResponse,
    summary="Extract news articles from any listing page",
    responses={
        400: {"description": "Invalid URL, blocked host, or invalid CSS selector"},
        422: {"description": "No articles could be extracted"},
        502: {"description": "Website refused the request or could not be loaded"},
        503: {"description": "Website is rate-limiting requests"},
        504: {"description": "Website timed out"},
    },
)
async def scrape_news(
    url: HttpUrl = Query(
        ...,
        description="News listing page to scrape",
        examples=["https://news.ycombinator.com"],
    ),
    item_selector: str | None = Query(
        None,
        description=(
            "CSS selector for each news card/item. Leave empty to auto-detect."
        ),
        examples=["article", "li.item", "tr.athing"],
    ),
    title_selector: str | None = Query(
        None,
        description="CSS selector for the title inside an item (auto if empty)",
    ),
    link_selector: str | None = Query(
        None,
        description=(
            "CSS selector for the link inside an item. Leave empty to use the "
            "item itself or its first link."
        ),
    ),
    summary_selector: str | None = Query(
        None, description="CSS selector for a summary inside an item (optional)"
    ),
    mode: ScrapeMode = Query(
        "auto", description="auto (static then browser), static, or browser"
    ),
):
    scraper.validate_selectors(
        item_selector, title_selector, link_selector, summary_selector
    )
    final_url, html = await scraper.fetch_page(
        str(url), mode=mode, wait_selector=item_selector
    )
    articles = scraper.extract_articles(
        html,
        final_url,
        item_selector=item_selector,
        title_selector=title_selector,
        link_selector=link_selector,
        summary_selector=summary_selector,
    )
    if not articles:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "No articles could be extracted. The page may not be a news listing, "
            "or the CSS selectors do not match this website.",
        )
    return NewsResponse(source_url=final_url, count=len(articles), articles=articles)
