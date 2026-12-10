import secrets
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Index, Integer, LargeBinary, String, Text
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

import config
from database import Base, utcnow


class EmbeddingType(TypeDecorator):
    """A vector column: pgvector's `vector` on Postgres, a JSON list of floats on SQLite (local runs, tests)."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect):
        if dialect.name == "postgresql":
            from pgvector.sqlalchemy import Vector

            return dialect.type_descriptor(Vector())
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: Any, dialect: Dialect) -> Any:
        return None if value is None else [float(x) for x in value]

    def process_result_value(self, value: Any, dialect: Dialect) -> Any:
        return None if value is None else [float(x) for x in value]


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String, unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=True)
    is_guest: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # Goes into every login token; tokens with a different key are rejected (see auth.py).
    token_key: Mapped[str | None] = mapped_column(String, nullable=True, default=lambda: secrets.token_hex(16))

    # The CV lives in storage (local folder or S3 bucket) under this key, e.g. "user_1/cv.pdf".
    cv_filename: Mapped[str | None] = mapped_column(String, nullable=True)
    cv_key: Mapped[str | None] = mapped_column(String, nullable=True)
    cv_uploaded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)

    full_name: Mapped[str | None] = mapped_column(String, nullable=True)
    email: Mapped[str | None] = mapped_column(String, nullable=True)
    phone: Mapped[str | None] = mapped_column(String, nullable=True)
    university: Mapped[str | None] = mapped_column(String, nullable=True)
    degree: Mapped[str | None] = mapped_column(String, nullable=True)
    gpa: Mapped[float | None] = mapped_column(Float, nullable=True)
    graduation_year: Mapped[int | None] = mapped_column(Integer, nullable=True)
    skills: Mapped[str | None] = mapped_column(Text, nullable=True)
    work_experience: Mapped[str | None] = mapped_column(Text, nullable=True)
    linkedin_url: Mapped[str | None] = mapped_column(String, nullable=True)
    github_url: Mapped[str | None] = mapped_column(String, nullable=True)
    preferred_job_titles: Mapped[str | None] = mapped_column(Text, nullable=True)
    preferred_locations: Mapped[str | None] = mapped_column(Text, nullable=True)
    profile_completed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=True)

    applications: Mapped[list["Application"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan", passive_deletes=True
    )
    chat_sessions: Mapped[list["ChatSession"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan", passive_deletes=True
    )
    documents: Mapped[list["Document"]] = relationship(cascade="all, delete-orphan", passive_deletes=True)


    def is_owner(self) -> bool:
        """An owner account (OWNER_USERNAMES): no daily quotas, no per-run cap, data kept."""
        return not self.is_guest and (self.username or "").lower() in config.OWNER_USERNAMES

class Application(Base):
    __tablename__ = "applications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    job_title: Mapped[str | None] = mapped_column(String, nullable=True)
    company: Mapped[str | None] = mapped_column(String, nullable=True)
    # The job's own link, so the agent never applies to the same job twice.
    job_link: Mapped[str | None] = mapped_column(String, nullable=True)
    # Real auto-apply: the agent's step log, up to 3 screenshot storage keys (kept 30 days) and the
    # questions it still needs answered ("Needs your input").
    action_log: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    screenshots: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    open_questions: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    logo_url: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, default="Applied", nullable=True)
    assets_preview: Mapped[str | None] = mapped_column(Text, nullable=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=True)

    owner: Mapped[User] = relationship(back_populates="applications")


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True)
    session_id: Mapped[str] = mapped_column(String, unique=True, index=True)
    title: Mapped[str] = mapped_column(String, default="New Chat", nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, nullable=True)
    # Last time the agent ran in this chat; retention deletes chats idle for DATA_RETENTION_DAYS.
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow, nullable=True)

    owner: Mapped[User] = relationship(back_populates="chat_sessions")


class Document(Base):
    """A chunk of a user's CV text and its embedding, for retrieval by the agents."""

    __tablename__ = "documents"
    __table_args__ = (Index("ix_documents_user_type", "user_id", "doc_type"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    doc_type: Mapped[str] = mapped_column(String, default="resume")
    chunk_index: Mapped[int] = mapped_column(Integer)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingType, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class StoredFile(Base):
    """An uploaded file kept in the database (STORAGE_BACKEND=database)."""

    __tablename__ = "stored_files"

    key: Mapped[str] = mapped_column(String, primary_key=True)  # e.g. "user_7/cv.pdf"
    content: Mapped[bytes] = mapped_column(LargeBinary)
    content_type: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class UsageCounter(Base):
    """Fixed-window counters for rate limits and daily quotas, e.g. ("runs:user:7", <day bucket>)."""

    __tablename__ = "usage_counters"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    window_start: Mapped[int] = mapped_column(Integer, primary_key=True)  # Unix seconds
    count: Mapped[int] = mapped_column(Integer, default=0)
    expires_at: Mapped[int] = mapped_column(Integer, index=True)  # Unix seconds; cleanup deletes after this


class AppSetting(Base):
    """Small shared settings, e.g. the public auto-apply computer's current tunnel address
    ("automation_origin"), written by that computer and read by the API on Render."""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow)


class AgentRun(Base):
    """One real auto-apply run: what happened to each job, how long it took, how many model calls
    it made and why it ended. For the owner's stats; deleted with the user or after the retention period."""

    __tablename__ = "agent_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    model: Mapped[str] = mapped_column(String)
    prompt_version: Mapped[str] = mapped_column(String)
    # completed | stopped | paused_by_owner | ai_unavailable | error
    stop_reason: Mapped[str] = mapped_column(String)
    model_calls: Mapped[int] = mapped_column(Integer, default=0)
    # [{title, company, link, final_status, steps, model_calls, seconds}]
    jobs: Mapped[list[dict[str, Any]]] = mapped_column(JSON, default=list)


class SavedAnswer(Base):
    """An answer the user gave the auto-apply agent ("expected salary", "why do you want to work
    here"), reused on later applications. A company-specific answer (company set) is only reused for
    that company. ai_written marks answers the model drafted at the user's request; that mark is
    only ever shown to the user, never sent to an employer."""

    __tablename__ = "saved_answers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    question: Mapped[str] = mapped_column(Text)
    question_key: Mapped[str] = mapped_column(String, index=True)  # normalised question, for matching
    answer: Mapped[str] = mapped_column(Text)
    company: Mapped[str | None] = mapped_column(String, nullable=True)
    kind: Mapped[str] = mapped_column(String, default="fact")  # "fact" or "writing"
    ai_written: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=utcnow, onupdate=utcnow)
