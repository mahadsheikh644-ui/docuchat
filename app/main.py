"""DocuChat API: admin endpoints to manage bots and documents, a public endpoint to chat."""

import hmac
import json
import logging
import time
from collections import defaultdict, deque
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.config import Settings, get_settings
from app.db import Bot, Document, Question, make_session_factory
from app.embeddings import Embedder, make_embedder
from app.ingest import UnsupportedFile, chunk_text, extract_text
from app.llm import Answerer, AnswerError, ClaudeAnswerer, OfflineAnswerer
from app.rag import no_answer_message
from app.vectorstore import VectorStore

STATIC = Path(__file__).parent / "static"
SAMPLE_DOCS = Path(__file__).parent.parent / "sample_docs"
DEMO_BOT_ID = "bot_demo"
log = logging.getLogger("docuchat")


# ---------- request / response shapes ----------

class BotIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    welcome_message: str = Field("Hi! Ask me anything about us.", max_length=500)
    fallback_contact: str = Field("", max_length=300)
    allowed_origins: str = Field("", max_length=2000)
    color: str = Field("#2563eb", pattern=r"^#[0-9a-fA-F]{6}$")


class BotOut(BotIn):
    id: str
    documents: int = 0


class DocumentOut(BaseModel):
    id: int
    filename: str
    characters: int
    chunks: int


class UploadResult(BaseModel):
    added: list[DocumentOut]
    errors: list[str]


class QuestionOut(BaseModel):
    question: str
    answered: bool
    asked_at: str


MAX_TURN_CHARS = 4000


class Turn(BaseModel):
    role: Literal["user", "assistant"]
    content: str

    @field_validator("content")
    @classmethod
    def shorten(cls, v: str) -> str:
        # Shortened rather than rejected: a long earlier answer must not break the conversation.
        return v[:MAX_TURN_CHARS]


class ChatIn(BaseModel):
    message: str = Field(min_length=1)
    history: list[Turn] = Field(default=[], max_length=20)

    @field_validator("message")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message is empty")
        return v.strip()


class RateLimiter:
    """Allows `limit` requests per minute per key. In memory: fine for one server process."""

    def __init__(self, limit: int):
        self.limit = limit
        self.hits: dict[str, deque] = defaultdict(deque)

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        q = self.hits[key]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        if len(self.hits) > 10_000:  # forget idle visitors
            for k in [k for k, v in self.hits.items() if not v]:
                del self.hits[k]
        return True


class BodySizeLimit:
    """Answers 413 to a request body over the limit, before the app reads it into memory.

    Document uploads get a larger limit; the upload endpoint still checks each file's size.
    """

    def __init__(self, app, max_bytes: int, upload_max_bytes: int):
        self.app = app
        self.max_bytes = max_bytes
        self.upload_max_bytes = upload_max_bytes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        is_upload = scope["method"] == "POST" and scope["path"].endswith("/documents")
        limit = self.upload_max_bytes if is_upload else self.max_bytes

        length = dict(scope["headers"]).get(b"content-length")
        if length is not None:
            if not length.isdigit() or int(length) > limit:
                return await self.too_large(scope, receive, send)
            return await self.app(scope, receive, send)

        # No Content-Length (chunked): read up to the limit here, then hand the body on.
        chunks, size = [], 0
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return
            size += len(message.get("body", b""))
            if size > limit:
                return await self.too_large(scope, receive, send)
            chunks.append(message.get("body", b""))
            if not message.get("more_body"):
                break
        body = b"".join(chunks)

        async def replay():
            nonlocal body
            if body is None:
                return await receive()
            message, body = {"type": "http.request", "body": body, "more_body": False}, None
            return message

        await self.app(scope, replay, send)

    async def too_large(self, scope, receive, send):
        response = JSONResponse({"detail": "Request is too large"}, status_code=413)
        await response(scope, receive, send)


def sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def create_app(settings: Settings | None = None, *, embedder: Embedder | None = None,
               store: VectorStore | None = None, answerer: Answerer | None = None) -> FastAPI:
    settings = settings or get_settings()
    embedder = embedder or make_embedder(settings.embedder, settings.embedding_model,
                                         settings.model_cache_dir)
    store = store or VectorStore.connect(settings.qdrant_url, settings.qdrant_path,
                                         settings.qdrant_collection, embedder.dim)
    if answerer is None:
        answerer = (OfflineAnswerer() if settings.llm_provider == "offline" else
                    ClaudeAnswerer(settings.claude_model, settings.claude_effort,
                                   settings.claude_max_tokens))
    SessionLocal = make_session_factory(settings.database_url)
    limiter = RateLimiter(settings.chat_rate_limit_per_minute)

    app = FastAPI(title="DocuChat", version="1.0.0",
                  description="AI support chatbot that answers from a business's own documents.")
    # The widget runs on customers' websites, so the public endpoints must accept any origin.
    # Each bot's own allowed_origins list is checked inside the endpoints.
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["GET", "POST", "PUT", "DELETE"],
                       allow_headers=["Content-Type", "X-Admin-Key"])
    # A batch of up to 10 files of the maximum size, plus room for the form fields.
    app.add_middleware(BodySizeLimit, max_bytes=settings.max_request_kb * 1024,
                       upload_max_bytes=(settings.max_upload_mb * 10 + 1) * 1024 * 1024)
    proxies = [p.strip() for p in settings.trusted_proxies.split(",") if p.strip()]
    if proxies:
        # Added last, so it runs first: request.client becomes the real visitor's address.
        app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=proxies)
    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    app.state.settings, app.state.store, app.state.embedder = settings, store, embedder

    def get_db():
        with SessionLocal() as db:
            yield db

    DB = Annotated[Session, Depends(get_db)]

    def require_admin(x_admin_key: Annotated[str, Header()] = "") -> None:
        if not settings.admin_api_key:
            raise HTTPException(503, "Admin API is off: set ADMIN_API_KEY")
        if not hmac.compare_digest(x_admin_key.encode(), settings.admin_api_key.encode()):
            raise HTTPException(401, "Wrong or missing X-Admin-Key header")

    Admin = Depends(require_admin)

    def get_bot(db: Session, bot_id: str) -> Bot:
        bot = db.get(Bot, bot_id)
        if bot is None:
            raise HTTPException(404, "Bot not found")
        return bot

    def bot_out(db: Session, bot: Bot) -> BotOut:
        count = db.scalar(select(func.count()).where(Document.bot_id == bot.id))
        return BotOut(id=bot.id, name=bot.name, welcome_message=bot.welcome_message,
                      fallback_contact=bot.fallback_contact, allowed_origins=bot.allowed_origins,
                      color=bot.color, documents=count or 0)

    # ---------- pages ----------

    @app.get("/", include_in_schema=False)
    def home():
        return RedirectResponse("/demo")

    @app.get("/demo", include_in_schema=False)
    def demo_page():
        return FileResponse(STATIC / "demo.html")

    @app.get("/admin", include_in_schema=False)
    def admin_page():
        return FileResponse(STATIC / "admin.html")

    @app.get("/widget.js", include_in_schema=False)
    def widget():
        return FileResponse(STATIC / "widget.js", media_type="application/javascript")

    @app.get("/health", tags=["system"])
    def health():
        return {"status": "ok"}

    # ---------- admin: bots ----------

    @app.post("/api/admin/bots", response_model=BotOut, status_code=201, dependencies=[Admin],
              tags=["admin"])
    def create_bot(body: BotIn, db: DB):
        bot = Bot(**body.model_dump())
        db.add(bot)
        db.commit()
        return bot_out(db, bot)

    @app.get("/api/admin/bots", response_model=list[BotOut], dependencies=[Admin], tags=["admin"])
    def list_bots(db: DB):
        return [bot_out(db, b) for b in db.scalars(select(Bot).order_by(Bot.created_at))]

    @app.put("/api/admin/bots/{bot_id}", response_model=BotOut, dependencies=[Admin], tags=["admin"])
    def update_bot(bot_id: str, body: BotIn, db: DB):
        bot = get_bot(db, bot_id)
        for key, value in body.model_dump().items():
            setattr(bot, key, value)
        db.commit()
        return bot_out(db, bot)

    @app.delete("/api/admin/bots/{bot_id}", status_code=204, dependencies=[Admin], tags=["admin"])
    def delete_bot(bot_id: str, db: DB):
        bot = get_bot(db, bot_id)
        store.delete_bot(bot.id)
        db.delete(bot)
        db.commit()

    # ---------- admin: documents ----------

    @app.post("/api/admin/bots/{bot_id}/documents", response_model=UploadResult,
              dependencies=[Admin], tags=["admin"])
    async def upload_documents(bot_id: str, files: list[UploadFile], db: DB):
        bot = await run_in_threadpool(get_bot, db, bot_id)
        added, errors = [], []
        max_bytes = settings.max_upload_mb * 1024 * 1024
        for upload in files:
            name = Path(upload.filename or "document").name
            data = await upload.read(max_bytes + 1)
            if len(data) > max_bytes:
                errors.append(f"{name}: larger than {settings.max_upload_mb} MB")
                continue
            try:
                text = await run_in_threadpool(extract_text, name, data)
            except UnsupportedFile as exc:
                errors.append(str(exc))
                continue
            chunks = chunk_text(text, settings.chunk_chars, settings.chunk_overlap)
            vectors = await run_in_threadpool(embedder.embed_documents, [c.text for c in chunks])
            doc = Document(bot_id=bot.id, filename=name, characters=len(text), chunks=len(chunks))
            db.add(doc)
            db.flush()  # assigns doc.id
            try:
                await run_in_threadpool(store.add, bot.id, doc.id, name, chunks, vectors)
            except Exception:
                db.rollback()
                await run_in_threadpool(store.delete_document, bot.id, doc.id)
                raise
            db.commit()
            added.append(DocumentOut(id=doc.id, filename=name, characters=doc.characters,
                                     chunks=doc.chunks))
        if not added and errors:
            raise HTTPException(422, {"errors": errors})
        return UploadResult(added=added, errors=errors)

    @app.get("/api/admin/bots/{bot_id}/documents", response_model=list[DocumentOut],
             dependencies=[Admin], tags=["admin"])
    def list_documents(bot_id: str, db: DB):
        bot = get_bot(db, bot_id)
        return [DocumentOut(id=d.id, filename=d.filename, characters=d.characters, chunks=d.chunks)
                for d in sorted(bot.documents, key=lambda d: d.id)]

    @app.delete("/api/admin/bots/{bot_id}/documents/{document_id}", status_code=204,
                dependencies=[Admin], tags=["admin"])
    def delete_document(bot_id: str, document_id: int, db: DB):
        doc = db.get(Document, document_id)
        if doc is None or doc.bot_id != bot_id:
            raise HTTPException(404, "Document not found")
        store.delete_document(bot_id, document_id)
        db.delete(doc)
        db.commit()

    @app.get("/api/admin/bots/{bot_id}/questions", response_model=list[QuestionOut],
             dependencies=[Admin], tags=["admin"])
    def list_questions(bot_id: str, db: DB, unanswered_only: bool = False, limit: int = 100):
        get_bot(db, bot_id)
        query = select(Question).where(Question.bot_id == bot_id)
        if unanswered_only:
            query = query.where(Question.answered.is_(False))
        rows = db.scalars(query.order_by(Question.id.desc()).limit(min(limit, 500)))
        return [QuestionOut(question=q.question, answered=q.answered,
                            asked_at=q.created_at.isoformat()) for q in rows]

    # ---------- public: widget ----------

    def public_bot(db: Session, bot_id: str, request: Request) -> Bot:
        bot = get_bot(db, bot_id)
        if not bot.origin_allowed(request.headers.get("origin")):
            raise HTTPException(403, "This website is not allowed to use this bot")
        return bot

    @app.get("/api/bots/{bot_id}/public", tags=["widget"])
    def public_config(bot_id: str, request: Request, db: DB):
        bot = public_bot(db, bot_id, request)
        return {"name": bot.name, "welcome_message": bot.welcome_message, "color": bot.color}

    @app.post("/api/bots/{bot_id}/chat", tags=["widget"],
              responses={200: {"content": {"text/event-stream": {}},
                               "description": "Server-sent events: sources, delta (text), done, error"}})
    async def chat(bot_id: str, body: ChatIn, request: Request, db: DB):
        bot = await run_in_threadpool(public_bot, db, bot_id, request)
        ip = request.client.host if request.client else "unknown"
        if not limiter.allow(f"{ip}:{bot.id}"):
            raise HTTPException(429, "Too many messages. Please wait a minute.")
        question = body.message[: settings.max_question_chars]
        history = [t.model_dump() for t in body.history[-settings.max_history_messages:]]

        vector = await run_in_threadpool(embedder.embed_query, question)
        hits = await run_in_threadpool(store.search, bot.id, vector, settings.top_k)
        hits = [h for h in hits if h.score >= settings.min_score]

        db.add(Question(bot_id=bot.id, question=question, answered=bool(hits)))
        db.commit()
        name, contact = bot.name, bot.fallback_contact

        async def events():
            sources = [{"index": i, "filename": h.filename, "excerpt": h.text[:300]}
                       for i, h in enumerate(hits, start=1)]
            yield sse("sources", sources)
            if not hits:
                yield sse("delta", no_answer_message(contact))
                yield sse("done", {})
                return
            try:
                async for text in answerer.stream(bot_name=name, fallback_contact=contact,
                                                  question=question, history=history, hits=hits):
                    yield sse("delta", text)
            except AnswerError as exc:
                yield sse("error", str(exc))
                return
            except Exception:
                log.exception("chat failed")
                yield sse("error", "Something went wrong. Please try again.")
                return
            yield sse("done", {})

        return StreamingResponse(events(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    if settings.seed_demo:
        seed_demo(SessionLocal, store, embedder, settings)
    return app


def seed_demo(SessionLocal, store: VectorStore, embedder: Embedder, settings: Settings) -> None:
    """Create the demo clinic bot from sample_docs/, once."""
    with SessionLocal() as db:
        if db.get(Bot, DEMO_BOT_ID) is not None or not SAMPLE_DOCS.is_dir():
            return
        log.info("Creating the demo bot from %s (first run downloads the search model)", SAMPLE_DOCS)
        bot = Bot(id=DEMO_BOT_ID, name="Sunrise Dental Clinic", color="#0f766e",
                  welcome_message="Hi! I'm Sunrise Dental's assistant. Ask me about prices, "
                                  "opening hours, payments or appointments.",
                  fallback_contact="Please call or WhatsApp us on 0300 1234567.")
        db.add(bot)
        db.flush()
        store.delete_bot(DEMO_BOT_ID)  # in case an earlier run stopped halfway
        for path in sorted(SAMPLE_DOCS.glob("*.md")):
            text = extract_text(path.name, path.read_bytes())
            chunks = chunk_text(text, settings.chunk_chars, settings.chunk_overlap)
            doc = Document(bot_id=bot.id, filename=path.name, characters=len(text), chunks=len(chunks))
            db.add(doc)
            db.flush()
            store.add(bot.id, doc.id, path.name, chunks, embedder.embed_documents([c.text for c in chunks]))
        db.commit()


logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
