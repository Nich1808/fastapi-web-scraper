from typing import Literal

from pydantic import BaseModel, Field, HttpUrl

# How a page should be fetched:
#   auto    - static HTTP first, fall back to a headless browser if needed
#   static  - httpx + BeautifulSoup only
#   browser - Playwright (Chromium) only
ScrapeMode = Literal["auto", "static", "browser"]
LinkScope = Literal["all", "internal", "external"]


class TitleResponse(BaseModel):
    url: str = Field(..., description="Final URL that was scraped")
    title: str | None = Field(None, description="Contents of the <title> tag")
    description: str | None = Field(
        None, description="Meta description (name=description, og: or twitter:)"
    )


class LinksRequest(BaseModel):
    url: HttpUrl = Field(..., description="Page to extract links from")
    scope: LinkScope = Field(
        "all", description="all links, only internal (same host), or only external"
    )
    mode: ScrapeMode = Field(
        "auto", description="auto (static then browser), static, or browser"
    )


class LinksResponse(BaseModel):
    url: str = Field(..., description="Final URL that was scraped")
    scope: LinkScope = Field(..., description="Filter that was applied")
    total: int = Field(..., description="Number of unique links returned")
    links: list[str] = Field(..., description="Unique absolute links found on the page")


class NewsArticle(BaseModel):
    title: str | None = Field(None, description="Article title")
    link: str | None = Field(None, description="Absolute URL of the article")
    summary: str | None = Field(None, description="Short summary, if available")


class NewsResponse(BaseModel):
    source_url: str = Field(..., description="Final URL that was scraped")
    count: int = Field(..., description="Number of articles parsed")
    articles: list[NewsArticle] = Field(..., description="Structured news items")
