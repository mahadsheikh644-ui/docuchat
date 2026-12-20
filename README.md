# DocuChat

**An AI support chatbot that answers customers using a business's own documents.**
Upload a price list, FAQ or policy PDF; paste one line of code into the website; customers get
instant answers that come from those documents, with the source shown, and a polite
"please call us" when the documents don't cover the question.

![Chat widget on the demo clinic website](docs/widget-offline.jpg)

*The widget on the built-in demo site (a made-up dental clinic). This screenshot is offline mode,
which quotes the best matching passage; with a Claude API key, Claude writes a short answer
from the passages instead.*

## What it does

- **Answers from your documents only (RAG).** Each question is matched against the business's
  documents; only the best passages go to Claude, which is told to answer from them and nothing else.
- **Says "I don't know" instead of making things up.** If no passage is relevant enough, the bot
  gives the business's contact details without calling the AI at all (no cost, no guessing).
- **Shows its sources.** Answers carry [1]-style markers and a "Source: prices.pdf" line.
- **One line to install** on any website (WordPress, Shopify, plain HTML). Runs inside a Shadow DOM,
  so the site's styles can't break it.
- **Many businesses, one server.** Each bot only ever searches its own documents.
- **Admin page** to create bots, upload PDF/TXT/Markdown, copy the embed code, and see every
  question customers asked, with the unanswered ones flagged: a to-do list of missing information.
- **Safety:** admin API key, per-bot list of allowed websites, rate limiting, upload size limits,
  documents treated as data (not instructions) to resist prompt injection.

![Admin page](docs/admin.jpg)

## How it works

```
Upload:  PDF/TXT/MD -> extract text -> split into ~900-character chunks at section headings
         -> embed each chunk (bge-small, runs locally) -> store in Qdrant with the bot's id

Chat:    question -> embed -> Qdrant: 5 closest chunks for this bot -> drop weak matches
         -> none left? reply with contact details
         -> otherwise Claude (streamed) with the chunks -> widget shows text as it arrives
```

| Part | Where |
|---|---|
| API (FastAPI) | `app/main.py` |
| Reading files and chunking | `app/ingest.py` |
| Embeddings (local, no API cost) | `app/embeddings.py` |
| Vector database (Qdrant) | `app/vectorstore.py` |
| Prompt and Claude call | `app/rag.py`, `app/llm.py` |
| Chat widget, demo site, admin page | `app/static/` |
| Bots, documents, question log (SQLite) | `app/db.py` |

**Design choices**

- *Embeddings run locally* (fastembed, ONNX on the CPU), so indexing documents costs nothing
  and no document text leaves the server until a question is asked.
- *Qdrant* runs as a server in Docker, and embedded (no server) for local development and tests.
- *Claude Opus 5.5 at low effort*: support answers are short, and low effort keeps them fast and
  cheap. Model and effort are settings (`CLAUDE_MODEL`, `CLAUDE_EFFORT`). Server-side refusal
  fallbacks are on, so a request a safety check declines is retried on a fallback model rather
  than failing.
- *A score threshold before the AI call.* Measured on the sample documents, real questions
  scored 0.54-0.87 and unrelated ones 0.46-0.52, so `MIN_SCORE=0.50` filters clear misses and the
  prompt handles the borderline ones.

## Run it

### With Docker (recommended)

```bash
python3 scripts/init_env.py      # creates .env with a random admin key (printed once)
# edit .env: put your Claude API key in ANTHROPIC_API_KEY
#            (or set LLM_PROVIDER=offline to try it without one)
docker compose up -d --build --wait
```

### Without Docker

```bash
python -m venv .venv
.venv/Scripts/activate            # Windows; on Linux/macOS: source .venv/bin/activate
pip install -r requirements-dev.txt
python scripts/init_env.py
uvicorn app.asgi:app --port 8000
```

Then open:

| Page | Address |
|---|---|
| Demo website with the chat | http://localhost:8000/demo |
| Admin (log in with `ADMIN_API_KEY` from `.env`) | http://localhost:8000/admin |
| API documentation | http://localhost:8000/docs |

The first start creates the demo bot from `sample_docs/` and downloads the embedding model
(~130 MB, once).

**Claude API key:** create one at https://platform.claude.com under API keys. API usage is billed
to that Console account (separate from a claude.ai subscription).

## Test it

```bash
pytest
```

45 tests cover chunking, file handling, admin auth, bot isolation, the "no match means no AI call"
rule, allowed websites, per-visitor rate limiting, request size limits, prompt construction and
escaping, and the Claude request
(checked with a fake client, so tests need no key or network). GitHub Actions runs them, then
builds the Docker stack and asks the demo bot a question.

## Add it to a website

In the admin page, create a bot, upload documents, and copy the line it shows, for example:

```html
<script src="https://chat.yourdomain.com/widget.js" data-bot="bot_AbC123xYz" defer></script>
```

Options: `data-color="#16a34a"` (button color), `data-open="true"` (open on page load).

## API

| Method | Path | |
|---|---|---|
| POST | `/api/admin/bots` | create a bot |
| GET / PUT / DELETE | `/api/admin/bots[/{id}]` | list, edit, delete |
| POST | `/api/admin/bots/{id}/documents` | upload files (multipart `files`) |
| GET / DELETE | `/api/admin/bots/{id}/documents[/{doc}]` | list, remove |
| GET | `/api/admin/bots/{id}/questions?unanswered_only=true` | question log |
| GET | `/api/bots/{id}/public` | widget settings (public) |
| POST | `/api/bots/{id}/chat` | ask; replies as server-sent events: `sources`, `delta`, `done`, `error` |

Admin endpoints need the header `X-Admin-Key`.

## Limits and next steps

- Scanned PDFs (photos of pages) have no text layer; they need OCR first.
- The rate limiter is in memory, so it is per server process; use Redis when running several.
- **Behind a reverse proxy** (Nginx or Caddy for HTTPS, a load balancer), set `TRUSTED_PROXIES` in
  `.env` to the proxy's address. Otherwise every visitor arrives from the proxy's address and they
  all share one rate limit. Only list your own proxy: any address listed can claim to be any visitor.
- Requests over 256 KB (`MAX_REQUEST_KB`) are refused, except document uploads.
- The embedding model is English-first. Roman Urdu questions match reasonably; for Urdu script,
  switch `EMBEDDING_MODEL` to a multilingual model and re-upload the documents.
- Possible additions: hand-off to WhatsApp, website crawling as a document source, answer feedback buttons.

## What I can build for you

**An AI assistant for your website that knows your business.** I set it up with your price
lists, FAQs and policies, match it to your brand, and install it on your site. It answers
customers day and night, tells them to call you when it doesn't know, and shows you every
question people ask, so you can see what your customers want.
