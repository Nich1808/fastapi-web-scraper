from fastapi import APIRouter, Query
from pydantic import HttpUrl

from app.schemas.scrape import (
    LinksRequest,
    LinksResponse,
    NewsResponse,
    TitleResponse,
)
from app.services import scraper

router = APIRouter(prefix="/scrape", tags=["scrape"])


@router.get(
    "/title",
    response_model=TitleResponse,
    summary="Return the title and meta description of a page",
    responses={400: {"description": "Invalid or blocked URL"}, 502: {"description": "Upstream fetch failed"}},
)
async def scrape_title(
    url: HttpUrl = Query(..., description="Absolute URL of the page to scrape"),
):
    final_url, html = await scraper.fetch(str(url))
    title, description = scraper.parse_title(html)
    return TitleResponse(url=final_url, title=title, description=description)


@router.post(
    "/links",
    response_model=LinksResponse,
    summary="Return all links found on a page",
    responses={400: {"description": "Invalid or blocked URL"}, 502: {"description": "Upstream fetch failed"}},
)
async def scrape_links(payload: LinksRequest):
    final_url, html = await scraper.fetch(str(payload.url))
    links = scraper.parse_links(html, final_url, internal_only=payload.internal_only)
    return LinksResponse(url=final_url, total=len(links), links=links)


@router.get(
    "/news",
    response_model=NewsResponse,
    summary="Scrape a news listing page into structured JSON",
    responses={400: {"description": "Invalid URL or CSS selector"}},
)
async def scrape_news(
    url: HttpUrl = Query(
        ...,
        description="News listing page to scrape",
        examples=["https://news.ycombinator.com"],
    ),
    item_selector: str = Query(
        "tr.athing", description="CSS selector that matches each news item"
    ),
    title_selector: str = Query(
        ".titleline a", description="CSS selector for the title, inside an item"
    ),
    link_selector: str = Query(
        ".titleline a", description="CSS selector for the link, inside an item"
    ),
    summary_selector: str | None = Query(
        None, description="Optional CSS selector for a summary inside an item"
    ),
):
    final_url, html = await scraper.fetch(str(url))
    articles = scraper.parse_news(
        html,
        final_url,
        item_selector=item_selector,
        title_selector=title_selector,
        link_selector=link_selector,
        summary_selector=summary_selector,
    )
    return NewsResponse(source_url=final_url, count=len(articles), articles=articles)
