from fastapi import FastAPI

from app.routers import scrape

app = FastAPI(
    title="Web Scraping API",
    description=(
        "A small FastAPI application that scrapes web pages: "
        "page title & meta description, all links, and structured news listings."
    ),
    version="1.0.0",
)

app.include_router(scrape.router)


@app.get("/", tags=["health"], summary="Health check")
async def root():
    return {"status": "ok", "docs": "/docs"}
