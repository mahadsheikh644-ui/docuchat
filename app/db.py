"""Database tables: bots (one per business), their documents, and the questions people asked."""

import secrets
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_bot_id() -> str:
    return "bot_" + secrets.token_urlsafe(9).replace("-", "a").replace("_", "b")


class Base(DeclarativeBase):
    pass


class Bot(Base):
    __tablename__ = "bots"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_bot_id)
    name: Mapped[str] = mapped_column(String(120))
    welcome_message: Mapped[str] = mapped_column(Text, default="Hi! Ask me anything about us.")
    # Shown when the answer is not in the documents, e.g. "call us on 0300 1234567".
    fallback_contact: Mapped[str] = mapped_column(Text, default="")
    # Comma-separated website origins allowed to embed the widget. Empty = any website.
    allowed_origins: Mapped[str] = mapped_column(Text, default="")
    color: Mapped[str] = mapped_column(String(20), default="#2563eb")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    documents: Mapped[list["Document"]] = relationship(
        back_populates="bot", cascade="all, delete-orphan"
    )

    def origin_allowed(self, origin: str | None) -> bool:
        allowed = [o.strip().rstrip("/") for o in self.allowed_origins.split(",") if o.strip()]
        if not allowed:
            return True
        return origin is not None and origin.rstrip("/") in allowed


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    characters: Mapped[int] = mapped_column(Integer)
    chunks: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)

    bot: Mapped[Bot] = relationship(back_populates="documents")


class Question(Base):
    """Every question asked, so the owner can see what customers want and which answers are missing."""

    __tablename__ = "questions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    bot_id: Mapped[str] = mapped_column(ForeignKey("bots.id", ondelete="CASCADE"), index=True)
    question: Mapped[str] = mapped_column(Text)
    # False when no document matched, i.e. the documents are missing this answer.
    answered: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


def make_session_factory(database_url: str) -> sessionmaker:
    if database_url.startswith("sqlite:///./"):
        Path(database_url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, connect_args=connect_args)
    Base.metadata.create_all(engine)
    return sessionmaker(engine, expire_on_commit=False)
