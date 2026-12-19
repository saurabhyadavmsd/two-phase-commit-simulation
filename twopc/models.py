"""Database models shared by the coordinator and the participants.

Each node owns its own database (a separate MySQL schema in Docker, or a
SQLite file / in-memory database when run locally).
"""
from datetime import datetime, timezone

from sqlalchemy import Column, DateTime, Integer, String, Text, create_engine
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


def utcnow():
    return datetime.now(timezone.utc)


class Account(Base):
    """A resource managed by a participant (e.g. a bank account)."""

    __tablename__ = "accounts"
    id = Column(String(64), primary_key=True)
    balance = Column(Integer, nullable=False, default=0)


class ParticipantLog(Base):
    """Write-ahead log of a participant's view of each transaction."""

    __tablename__ = "participant_log"
    tx_id = Column(String(64), primary_key=True)
    state = Column(String(16), nullable=False)  # PREPARED | ABORTED | COMMITTED
    account_id = Column(String(64), nullable=False)
    amount = Column(Integer, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class CoordinatorLog(Base):
    """Write-ahead log of the coordinator's decision for each transaction."""

    __tablename__ = "coordinator_log"
    tx_id = Column(String(64), primary_key=True)
    decision = Column(String(16), nullable=False)  # PENDING | COMMIT | ABORT
    votes = Column(Text, nullable=False, default="{}")  # JSON {participant: vote}
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


def make_session_factory(db_url: str):
    """Create tables if needed and return a session factory for ``db_url``."""
    kwargs = {"pool_pre_ping": True}
    if db_url.startswith("sqlite"):
        from sqlalchemy.pool import StaticPool

        kwargs = {"connect_args": {"check_same_thread": False}, "poolclass": StaticPool}
    engine = create_engine(db_url, **kwargs)
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)
