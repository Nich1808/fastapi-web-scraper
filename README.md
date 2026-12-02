# Web Scraping API

A small **FastAPI** application that scrapes web pages and returns structured
JSON. Built for the ISTAD "Implement FastAPI Application" assignment.

## Endpoints

| Method | Path              | Description                                                  |
|--------|-------------------|--------------------------------------------------------------|
| GET    | `/scrape/title`   | Return the page `<title>` and meta description for a URL.    |
| POST   | `/scrape/links`   | Return all (unique, absolute) links found on a page.         |
| GET    | `/scrape/news`    | Scrape a news listing page into structured JSON (static or headless Chromium). |
| GET    | `/`               | Health check.                                                |

Open **`/docs`** for the interactive Swagger UI where every endpoint can be tested.

## Stack

- **FastAPI** + **Uvicorn** — web framework and ASGI server
- **Pydantic** — request/response validation
- **httpx** — async HTTP client (title & links endpoints)
- **BeautifulSoup4** — HTML parsing
- **Playwright** — headless Chromium for JavaScript-rendered pages (news endpoint)

## Setup

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

# 2. Install dependencies
pip install -r requirements.txt

# 3. Install the Chromium browser used by Playwright (news endpoint)
python -m playwright install chromium

# 4. Run the app (auto-reload in dev)
fastapi dev app/main.py
# or
uvicorn app.main:app --reload
```

Then open <http://127.0.0.1:8000/docs>.

### Docker

```bash
docker build -t web-scraping-api .
docker run -p 8000:8000 web-scraping-api
```

The image installs Chromium through Playwright, so the build is larger and
takes a few minutes the first time.

## Example requests

### Title & description

```bash
curl "http://127.0.0.1:8000/scrape/title?url=https://example.com"
```

```json
{
  "url": "https://example.com/",
  "title": "Example Domain",
  "description": null
}
```

### Links

```bash
curl -X POST "http://127.0.0.1:8000/scrape/links" \
  -H "Content-Type: application/json" \
  -d '{"url": "https://news.ycombinator.com", "scope": "internal", "mode": "auto"}'
```

```json
{
  "url": "https://news.ycombinator.com/",
  "scope": "internal",
  "total": 91,
  "links": ["https://news.ycombinator.com/news", "..."]
}
```

`scope` is `all` (default), `internal` (same host) or `external` (other hosts).

### News listing

Pass any news listing page as `url`. With `mode=auto` (the default) the page is
fetched with httpx first; if the HTML looks like an empty JavaScript shell the
endpoint automatically re-renders it in headless Chromium (Playwright) before
parsing with BeautifulSoup. No CSS selectors are needed — articles are
auto-detected (semantic `<article>` tags, repeated card layouts, or headline
links).

```bash
curl "http://127.0.0.1:8000/scrape/news?url=https://news.ycombinator.com"
```

```json
{
  "source_url": "https://news.ycombinator.com/",
  "count": 30,
  "articles": [
    {
      "title": "CellGemma – Model built to help accelerate discovery of new cancer therapies",
      "link": "https://deepmind.google/models/gemma/cellgemma/",
      "summary": null
    }
  ]
}
```

A JavaScript-rendered listing (this one also returns summaries):

```bash
curl "http://127.0.0.1:8000/scrape/news?url=https://www.aljazeera.com/news/&mode=browser"
```

If auto-detection misses a site's markup, pass exact selectors (all optional):

```bash
curl "http://127.0.0.1:8000/scrape/news?url=https://example-news.test&item_selector=article&title_selector=h2&link_selector=h2%20a&summary_selector=p"
```

| Query param        | Default  | Meaning                                                    |
|--------------------|----------|------------------------------------------------------------|
| `url`              | *(required)* | News listing page to scrape (validated `HttpUrl`)      |
| `item_selector`    | *(none)* | CSS selector matching one news item; omit to auto-detect    |
| `title_selector`   | *(none)* | CSS selector for the title inside an item (auto if omitted) |
| `link_selector`    | *(none)* | Link inside an item; uses the item's own `href` when omitted |
| `summary_selector` | *(none)* | CSS selector for a summary inside an item (optional)        |
| `mode`             | `auto`   | `auto` (static then browser), `static`, or `browser`        |

> Some sites rate-limit automated clients. ISTAD's Next.js site, for example,
> starts returning HTTP 429 to repeated requests, which this API reports as
> **503** (or **422** when nothing could be rendered). The sites above are
> reliable demo targets.

## Validation & error handling

- Missing/invalid URLs are rejected by Pydantic with **422**.
- Non-HTTP(S) URLs, unresolvable hosts, and internal/private addresses
  (SSRF protection) return **400**. The guard also applies to every navigation
  request made by the headless browser and to the final URL after redirects.
- Upstream timeouts return **504**, other fetch failures **502**.
- Unsupported content types return **415**, invalid CSS selectors **400**.
- Upstream rate limiting (**429**) is reported as **503**.
- If no articles can be extracted (site blocking, still loading, not a listing,
  or wrong selectors) the news endpoint returns **422** with a clear message
  instead of an empty list or junk entries. `<script>`, `<style>`,
  `<noscript>` and `<template>` content is stripped before parsing so
  Next.js/React payloads never leak into titles or links.

## Project structure

```
app/
├── main.py            # FastAPI app + router registration
├── routers/
│   └── scrape.py      # route definitions (APIRouter)
├── schemas/
│   └── scrape.py      # Pydantic request/response models
└── services/
    └── scraper.py     # fetching, SSRF guard, parsing logic
```
