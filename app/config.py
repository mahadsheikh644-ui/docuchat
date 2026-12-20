"""All settings come from environment variables (or a .env file)."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Protects the admin API (creating bots, uploading documents). Empty = admin API disabled.
    admin_api_key: str = ""

    # Where bots, documents and question logs are stored.
    database_url: str = "sqlite:///./data/docuchat.db"

    # Vector database. Set QDRANT_URL to use a Qdrant server (Docker Compose does this);
    # otherwise Qdrant runs embedded and stores vectors in QDRANT_PATH (":memory:" for tests).
    qdrant_url: str = ""
    qdrant_path: str = "./data/qdrant"
    qdrant_collection: str = "docuchat_chunks"

    # "fastembed": a small local embedding model (BAAI/bge-small-en-v1.5, downloaded on first use).
    # "hash": keyword hashing with no download; only for tests and quick offline checks.
    embedder: str = "fastembed"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    model_cache_dir: str = "./data/models"

    # "claude" answers with the Claude API. "offline" returns the best matching passages
    # word for word, so the whole app can be demoed without API credentials.
    llm_provider: str = "claude"
    claude_model: str = "claude-opus-5-5"
    claude_effort: str = "low"  # support answers are short; raise to "medium" if answers feel thin
    claude_max_tokens: int = 4096

    # Retrieval
    chunk_chars: int = 900
    chunk_overlap: int = 150
    top_k: int = 5
    # Passages scoring below this are ignored. If nothing is left, the bot says it doesn't know
    # instead of calling Claude, which stops made-up answers and saves money.
    # Measured with bge-small on the sample documents: real questions scored 0.54-0.87, unrelated
    # ones (weather, cricket) 0.46-0.52. Scores overlap, so this only filters clear misses;
    # borderline questions reach Claude, which is told to say it doesn't know.
    min_score: float = 0.50

    # On first start, create the "bot_demo" bot from sample_docs/ so /demo works straight away.
    seed_demo: bool = True

    # Addresses of a reverse proxy in front of DocuChat (Nginx, Caddy, a load balancer), comma
    # separated, e.g. "172.16.0.0/12". Only requests from these may say who the real visitor is
    # (X-Forwarded-For); without this, every visitor behind the proxy shares one rate limit.
    # Never use "*" on a server the internet can reach directly: visitors could fake addresses.
    trusted_proxies: str = ""

    # Limits
    max_request_kb: int = 256  # every request except document uploads
    max_upload_mb: int = 10
    max_question_chars: int = 1000
    max_history_messages: int = 6
    chat_rate_limit_per_minute: int = 20


@lru_cache
def get_settings() -> Settings:
    return Settings()
