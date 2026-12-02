from pydantic import BaseModel, Field, HttpUrl


class TitleResponse(BaseModel):
    url: str = Field(..., description="Final URL that was scraped")
    title: str | None = Field(None, description="Contents of the <title> tag")
    description: str | None = Field(
        None, description="Meta description (name=description or og:description)"
    )


class LinksRequest(BaseModel):
    url: HttpUrl = Field(..., description="Page to extract links from")
    internal_only: bool = Field(
        False, description="Only return links that stay on the same host"
    )


class LinksResponse(BaseModel):
    url: str = Field(..., description="Final URL that was scraped")
    total: int = Field(..., description="Number of unique links returned")
    links: list[str] = Field(..., description="Unique absolute links found on the page")


class NewsArticle(BaseModel):
    title: str | None = Field(None, description="Article title")
    link: str | None = Field(None, description="Absolute URL of the article")
    summary: str | None = Field(None, description="Short summary, if a selector is set")


class NewsResponse(BaseModel):
    source_url: str = Field(..., description="Final URL that was scraped")
    count: int = Field(..., description="Number of articles parsed")
    articles: list[NewsArticle] = Field(..., description="Structured news items")
