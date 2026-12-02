# Web Scraping API

A small **FastAPI** application that scrapes web pages and returns structured
JSON. Built for the ISTAD "Implement FastAPI Application" assignment.

## Endpoints

| Method | Path              | Description                                                  |
|--------|-------------------|--------------------------------------------------------------|
| GET    | `/scrape/title`   | Return the page `<title>` and meta description for a URL.    |
| POST   | `/scrape/links`   | Return all (unique, absolute) links found on a page.         |
| GET    | `/scrape/news`    | Scrape a news listing page into structured JSON using CSS selectors. |
| GET    | `/`               | Health check.                                                |

Open **`/docs`** for the interactive Swagger UI where every endpoint can be tested.

## Stack

- **FastAPI** + **Uvicorn** — web framework and ASGI server
- **Pydantic** — request/response validation
- **httpx** — async HTTP client
- **BeautifulSoup4** — HTML parsing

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

# 3. Run the app (auto-reload in dev)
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
  -d '{"url": "https://news.ycombinator.com", "internal_only": false}'
```

```json
{
  "url": "https://news.ycombinator.com/",
  "total": 91,
  "links": ["https://news.ycombinator.com/news", "..."]
}
```

### News listing

Defaults target Hacker News, but every selector is configurable:

```bash
curl "http://127.0.0.1:8000/scrape/news?url=https://news.ycombinator.com"
```

```json
{
  "source_url": "https://news.ycombinator.com/",
  "count": 30,
  "articles": [
    {
      "title": "Some article title",
      "link": "https://example.org/article",
      "summary": null
    }
  ]
}
```

Scrape a different site by passing your own selectors:

```bash
curl "http://127.0.0.1:8000/scrape/news?url=https://example-news.test&item_selector=article&title_selector=h2&link_selector=h2%20a&summary_selector=p"
```

| Query param        | Default        | Meaning                                   |
|--------------------|----------------|-------------------------------------------|
| `url`              | *(required)*   | News listing page to scrape               |
| `item_selector`    | `tr.athing`    | CSS selector matching one news item       |
| `title_selector`   | `.titleline a` | CSS selector for the title within an item |
| `link_selector`    | `.titleline a` | CSS selector for the link within an item  |
| `summary_selector` | *(none)*       | Optional CSS selector for a summary       |

## Validation & error handling

- Missing/invalid URLs are rejected by Pydantic with **422**.
- Non-HTTP(S) URLs, unresolvable hosts, and internal/private addresses
  (SSRF protection) return **400**.
- Upstream timeouts return **504**, other fetch failures **502**.
- Unsupported content types return **415**, invalid CSS selectors **400**.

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
