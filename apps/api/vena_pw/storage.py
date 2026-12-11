"""Persistenza locale del prototipo: transazioni brevi, senza connessioni alla produzione."""

from pathlib import Path

from sqlalchemy import create_engine, delete, event, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from .models import Base, Conversation, Generation, Message, RunEvent, RunState


# Distingue richieste concorrenti da errori del modello, restituendo un conflitto esplicito alla chat.
class BusyConversation(Exception):
    pass


# Incapsula SQLAlchemy e impedisce che lo streaming mantenga una transazione aperta durante la rete.
class Store:
    # Crea soltanto il database richiesto e abilita i vincoli relazionali SQLite.
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine("sqlite:///" + str(path), connect_args={"check_same_thread": False})
        event.listen(self.engine, "connect", self._foreign_keys)
        self.session = sessionmaker(bind=self.engine, expire_on_commit=False)
        Base.metadata.create_all(self.engine)

    # SQLite richiede l'abilitazione dei vincoli per ogni connessione.
    @staticmethod
    def _foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

    # Chiude il pool quando termina l'applicazione o un test isolato.
    def close(self):
        self.engine.dispose()

    # Converte una riga senza esporre lo stato interno ORM.
    @staticmethod
    def row(item):
        return {column.name: getattr(item, column.name) for column in item.__table__.columns}

    # Crea una conversazione vuota senza contattare il modello.
    def create_conversation(self, title="Nuova chat"):
        with self.session.begin() as db:
            item = Conversation(title=title)
            db.add(item)
            db.flush()
            return self.row(item)

    # Restituisce le chat in ordine temporale per la barra laterale.
    def conversations(self):
        with self.session() as db:
            return [
                self.row(x) for x in db.scalars(select(Conversation).order_by(Conversation.created_at.desc()))
            ]

    # Restituisce i messaggi con lo stato effettivo della loro generazione.
    def messages(self, conversation_id):
        with self.session() as db:
            if db.get(Conversation, conversation_id) is None:
                raise KeyError(conversation_id)
            rows = db.execute(
                select(Message, Generation.status)
                .join(Generation)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.created_at, Message.id)
            )
            return [{**self.row(message), "status": status} for message, status in rows]

    # Riserva atomicamente la conversazione e registra richiesta e parametri effettivi.
    def start(self, conversation_id, message, profile, context, max_tokens):
        try:
            with self.session.begin() as db:
                db.execute(text("BEGIN IMMEDIATE"))
                if db.scalar(
                    select(Generation.id).where(
                        Generation.conversation_id == conversation_id,
                        Generation.status.in_(["running", "waiting_confirmation"]),
                    )
                ):
                    raise BusyConversation(
                        "Completa o nega la conferma pendente prima di inviare un altro messaggio."
                    )
                conversation = db.get(Conversation, conversation_id)
                if conversation is None:
                    raise KeyError(conversation_id)
                run = Generation(
                    conversation_id=conversation_id, profile=profile.name, model_name=profile.model or None
                )
                db.add(run)
                db.flush()
                db.add(
                    Message(
                        conversation_id=conversation_id, generation_id=run.id, role="user", content=message
                    )
                )
                if conversation.title == "Nuova chat":
                    conversation.title = message[:70]
                db.add(
                    RunEvent(
                        generation_id=run.id,
                        kind="run_started",
                        payload={
                            "conversation_id": conversation_id,
                            "iteration": 1,
                            "profile": profile.name,
                            "model": profile.model or None,
                            "messages": context,
                            "max_tokens": max_tokens,
                        },
                    )
                )
                return run.id
        except IntegrityError as exc:
            raise BusyConversation("È già in corso una risposta in questa conversazione.") from exc

    # Salva anche le risposte incomplete, distinguendole da quelle utilizzabili come contesto successivo.
    def finish(self, run_id, content, status, reason, usage=None):
        usage = usage or {}
        with self.session.begin() as db:
            run = db.get(Generation, run_id)
            if run is None or run.status != "running":
                return
            run.status, run.finish_reason = status, reason
            run.prompt_tokens = usage.get("prompt_tokens")
            run.completion_tokens = usage.get("completion_tokens")
            if content:
                db.add(
                    Message(
                        conversation_id=run.conversation_id,
                        generation_id=run.id,
                        role="assistant",
                        content=content,
                        metadata_json={"finish_reason": reason},
                    )
                )
            db.add(
                RunEvent(
                    generation_id=run.id,
                    kind="generation_finished",
                    payload={
                        "conversation_id": run.conversation_id,
                        "status": status,
                        "stop_reason": reason,
                        "content": content,
                        "usage": usage or None,
                    },
                )
            )

    # Un riavvio non fa passare un'esecuzione interrotta per completata e non lascia chat bloccate.
    def recover_interrupted(self):
        with self.session() as db:
            pending = list(db.scalars(select(Generation.id).where(Generation.status == "running")))
        for run_id in pending:
            self.finish(run_id, "", "interrupted", "application_restarted")

    # Alimenta il pannello debug esclusivamente con eventi realmente registrati dal backend.
    def events(self, run_id):
        with self.session() as db:
            if db.get(Generation, run_id) is None:
                raise KeyError(run_id)
            return [
                self.row(x)
                for x in db.scalars(
                    select(RunEvent).where(RunEvent.generation_id == run_id).order_by(RunEvent.id)
                )
            ]

    # Registra un evento reale restituendo lo stesso oggetto inviato alla UI in streaming.
    def log(self, run_id, kind, payload):
        with self.session.begin() as db:
            run = db.get(Generation, run_id)
            item = RunEvent(
                generation_id=run_id, kind=kind, payload={"conversation_id": run.conversation_id, **payload}
            )
            db.add(item)
            db.flush()
            return self.row(item)

    # Sospende il ciclo senza tenere aperte transazioni, connessioni HTTP o processi MCP.
    def suspend(self, run_id, state):
        with self.session.begin() as db:
            run = db.get(Generation, run_id)
            run.status = "waiting_confirmation"
            # Il debug mostra i consumi già misurati anche mentre l'utente valuta la proposta.
            usage = state.get("usage") or {}
            run.prompt_tokens = usage.get("prompt_tokens")
            run.completion_tokens = usage.get("completion_tokens")
            previous = db.get(RunState, run_id)
            if previous:
                previous.state = state
            else:
                db.add(RunState(generation_id=run_id, state=state))

    # Fornisce solo la proposta da mostrare, senza esporre il contesto interno al browser.
    def pending(self, conversation_id):
        with self.session() as db:
            run = db.scalar(
                select(Generation).where(
                    Generation.conversation_id == conversation_id, Generation.status == "waiting_confirmation"
                )
            )
            if not run:
                return None
            state = db.get(RunState, run.id).state
            return {"generation_id": run.id, "conversation_id": conversation_id, **state["confirmation"]}

    # Consuma una conferma una sola volta; il browser non può sostituire i parametri approvati.
    def claim(self, run_id, conversation_id, confirmation_id, approved):
        with self.session.begin() as db:
            db.execute(text("BEGIN IMMEDIATE"))
            run = db.get(Generation, run_id)
            if not run or run.conversation_id != conversation_id or run.status != "waiting_confirmation":
                raise BusyConversation("Conferma non più disponibile.")
            state = dict(db.get(RunState, run_id).state)
            if state["confirmation"]["id"] != confirmation_id:
                raise BusyConversation("Questa conferma non corrisponde alla proposta corrente.")
            run.status = "running"
            state["approved"] = approved
            db.get(RunState, run_id).state = state
            return run.profile, state

    # Elimina solo la chat richiesta e i suoi dipendenti, senza accedere al database aziendale.
    # Il lock serializza eliminazione, invio e conferma: un'esecuzione attiva non può sparire.
    def delete_conversation(self, conversation_id):
        with self.session.begin() as db:
            db.execute(text("BEGIN IMMEDIATE"))
            if db.get(Conversation, conversation_id) is None:
                raise KeyError(conversation_id)
            if db.scalar(
                select(Generation.id).where(
                    Generation.conversation_id == conversation_id, Generation.status == "running"
                )
            ):
                raise BusyConversation("Interrompi l’esecuzione prima di eliminare la conversazione.")
            runs = select(Generation.id).where(Generation.conversation_id == conversation_id)
            db.execute(delete(RunState).where(RunState.generation_id.in_(runs)))
            db.execute(delete(RunEvent).where(RunEvent.generation_id.in_(runs)))
            db.execute(delete(Message).where(Message.conversation_id == conversation_id))
            db.execute(delete(Generation).where(Generation.conversation_id == conversation_id))
            db.execute(delete(Conversation).where(Conversation.id == conversation_id))

    # Elenca tutte le esecuzioni della chat, incluse quelle fallite, per consultare i log precedenti.
    def runs(self, conversation_id):
        with self.session() as db:
            if db.get(Conversation, conversation_id) is None:
                raise KeyError(conversation_id)
            return [
                self.row(run)
                for run in db.scalars(
                    select(Generation)
                    .where(Generation.conversation_id == conversation_id)
                    .order_by(Generation.created_at.desc(), Generation.id)
                )
            ]

    # Esporta una fotografia coerente della sola conversazione, senza configurazioni o credenziali.
    def export_conversation(self, conversation_id):
        with self.session() as db:
            db.execute(text("BEGIN"))
            conversation = db.get(Conversation, conversation_id)
            if conversation is None:
                raise KeyError(conversation_id)
            runs = list(
                db.scalars(
                    select(Generation)
                    .where(Generation.conversation_id == conversation_id)
                    .order_by(Generation.created_at, Generation.id)
                )
            )
            run_ids = [run.id for run in runs]
            return {
                "format_version": 1,
                "conversation": self.row(conversation),
                "messages": [
                    self.row(m)
                    for m in db.scalars(
                        select(Message)
                        .where(Message.conversation_id == conversation_id)
                        .order_by(Message.created_at, Message.id)
                    )
                ],
                "runs": [self.row(run) for run in runs],
                "events": [
                    self.row(e)
                    for e in db.scalars(
                        select(RunEvent).where(RunEvent.generation_id.in_(run_ids)).order_by(RunEvent.id)
                    )
                ],
            }
