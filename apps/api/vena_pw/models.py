"""Adattamento dei modelli Conversation, Message e Generation della vecchia VENA.
UUID e JSON sono tipi portabili; il prototipo universitario è locale e monoutente.
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import ForeignKey, Integer, JSON, String, Text, Index, text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


# Produce identificativi equivalenti agli UUID già usati da VENA, serializzabili in SQLite e JSON.
def new_id() -> str:
    return str(uuid.uuid4())


# Mantiene timestamp UTC espliciti nei dati e negli eventi mostrati dal pannello debug.
def now() -> str:
    return datetime.now(timezone.utc).isoformat()


# Metadati condivisi dai modelli SQLAlchemy, come nella base VENA originale.
class Base(DeclarativeBase):
    pass


# Conserva titolo e identità della conversazione per ricostruire la cronologia del frontend.
class Conversation(Base):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    title: Mapped[str] = mapped_column(String(255), default="Nuova chat")
    created_at: Mapped[str] = mapped_column(String, default=now)


# Registra ciascuna generazione con stato, modello e consumi; nessun valore viene stimato implicitamente.
class Generation(Base):
    __tablename__ = "generations"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    status: Mapped[str] = mapped_column(String, default="running")
    profile: Mapped[str] = mapped_column(String)
    model_name: Mapped[str | None] = mapped_column(String, nullable=True)
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    finish_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[str] = mapped_column(String, default=now)
    __table_args__ = (
        Index(
            "one_active_run_per_chat", "conversation_id", unique=True, sqlite_where=text("status = 'running'")
        ),
    )


# Adatta Message: mantiene ruolo, contenuto e metadati JSON e collega il messaggio alla generazione.
class Message(Base):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_id)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id"), index=True)
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[str] = mapped_column(String, default=now)


# Ogni riga è un evento reale; il relativo JSON può essere esportato senza ricostruire log simulati.
class RunEvent(Base):
    __tablename__ = "run_events"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id"), index=True)
    kind: Mapped[str] = mapped_column(String)
    payload: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(String, default=now)


# Conserva il punto del ciclo agentico sospeso per una conferma, anche dopo refresh o riavvio.
class RunState(Base):
    __tablename__ = "run_states"
    generation_id: Mapped[str] = mapped_column(ForeignKey("generations.id"), primary_key=True)
    state: Mapped[dict] = mapped_column(JSON)
