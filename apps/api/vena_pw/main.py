"""Chat VENA universitaria con harness MCP, conferme e configurazione locale dei provider."""

import asyncio
import json
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from uuid import UUID
from typing import Literal

import httpx
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .business import Business
from .config import ROOT, Settings
from .harness import SYSTEM, Harness
from .mcp_client import connect
from .profiles import Profiles
from .providers import CompatibleProvider, ProviderError
from .storage import BusyConversation, Store
from .usage import normalize_usage


# Valida le richieste di chat prima di creare una generazione o contattare il modello.
class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_id: UUID
    message: str = Field(min_length=1, max_length=8000)
    profile: str | None = None


# La conferma contiene solo identità e decisione, mai parametri modificabili dal browser.
class ConfirmationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    conversation_id: str
    confirmation_id: str
    approved: bool


# I campi di configurazione rimangono separati dai contenuti passati al modello.
class ProfileRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(max_length=2000)
    model: str = Field(max_length=200)
    api_key: str = Field(default="", max_length=4096, repr=False)
    clear_key: bool = False
    make_default: bool = True
    thinking: bool = False
    max_output_tokens: int | None = Field(default=None, ge=1, le=8192, strict=True)
    reasoning_effort: Literal["low", "medium", "high"] | None = None


# Mantiene il framing SSE della base VENA senza inserire HTML nel browser.
def sse(payload):
    return "data: " + json.dumps(payload, ensure_ascii=False) + "\n\n"


# Gli SDK asincroni possono raggruppare errori durante la chiusura dei task MCP.
def cause(exc):
    if isinstance(exc, BaseExceptionGroup):
        leaves = [cause(child) for child in exc.exceptions]
        return next((item for item in leaves if isinstance(item, (ProviderError, TimeoutError))), exc)
    return exc


# Settings, provider e connessione MCP sono iniettabili soltanto dal codice dei test.
def create_app(settings=None, provider_factory=None, connector=connect):
    config = settings or Settings()
    profiles = Profiles(config)

    # Inizializza esclusivamente i database del Project Work e un client HTTP riutilizzabile.
    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Store(config.database_path())
        app.state.store.recover_interrupted()
        app.state.business = Business(config.business_path())
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(config.timeout_seconds), follow_redirects=False, trust_env=False
            ) as client:
                app.state.client = client
                yield
        finally:
            app.state.store.close()

    app = FastAPI(title="V.E.N.A. — Project Work", version="0.2.0", lifespan=lifespan)

    # L'app è locale monoutente; blocca richieste browser provenienti da siti esterni.
    @app.middleware("http")
    async def origin_guard(request: Request, call_next):
        origin = request.headers.get("origin")
        if origin and (urlsplit(origin).hostname not in {"127.0.0.1", "localhost", "::1"}):
            return JSONResponse({"detail": "Origine non consentita: applicazione locale."}, status_code=403)
        return await call_next(request)

    # Controlla l'app senza richiedere una GPU o far partire un'inferenza.
    @app.get("/api/health")
    def health():
        return {"status": "ok", "mcp_implemented": True, "simulator": False}

    # Fornisce i preset e lo stato di configurazione senza restituire chiavi API.
    @app.get("/api/profiles")
    def available_profiles():
        return profiles.public()

    # Salva le impostazioni nella sola installazione del Project Work, con permessi restrittivi.
    @app.put("/api/profiles/{name}")
    def save_profile(name: str, payload: ProfileRequest):
        if name not in profiles.items:
            raise HTTPException(404, "Profilo sconosciuto.")
        try:
            values = payload.model_dump()
            # I client precedenti mantengono le impostazioni aggiuntive omettendo i nuovi campi.
            for optional in ("max_output_tokens", "reasoning_effort"):
                if optional not in payload.model_fields_set:
                    values.pop(optional)
            profiles.save(name, values)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        return profiles.public()

    # Verifica endpoint e modello senza generare testo e senza esporre risposte grezze del provider.
    @app.post("/api/profiles/{name}/check")
    async def check_profile(name: str):
        profile = profiles.items.get(name)
        if not profile:
            raise HTTPException(404, "Profilo sconosciuto.")
        try:
            profile.validate()
            headers = {"Authorization": f"Bearer {profile.api_key}"} if profile.api_key else {}
            response = await app.state.client.get(profile.base_url + "/models", headers=headers, timeout=10)
            response.raise_for_status()
            models = [
                x["id"]
                for x in response.json().get("data", [])
                if isinstance(x, dict) and isinstance(x.get("id"), str)
            ]
            return {
                "ok": profile.model in models,
                "model": profile.model,
                "message": "Modello disponibile."
                if profile.model in models
                else "Endpoint raggiungibile; modello non presente nel catalogo.",
                "models": models[:200],
            }
        except (ValueError, httpx.HTTPError):
            raise HTTPException(
                422, "Verifica fallita: controllare endpoint, chiave e disponibilità del server."
            ) from None

    # Elenca conversazioni persistenti del prototipo monoutente.
    @app.get("/api/conversations")
    def conversations():
        return app.state.store.conversations()

    # Crea una chat senza attivare il modello né scritture aziendali.
    @app.post("/api/conversations", status_code=201)
    def new_conversation():
        return app.state.store.create_conversation()

    # La cancellazione riguarda la cronologia locale, mai le prenotazioni già registrate.
    @app.delete("/api/conversations/{conversation_id}", status_code=204)
    def delete_conversation(conversation_id: UUID):
        try:
            app.state.store.delete_conversation(str(conversation_id))
        except KeyError:
            raise HTTPException(404, "Conversazione non trovata.") from None
        except BusyConversation as exc:
            raise HTTPException(409, str(exc)) from None
        return Response(status_code=204)

    # Il debug può selezionare qualsiasi esecuzione, non soltanto l'ultimo messaggio.
    @app.get("/api/conversations/{conversation_id}/runs")
    def conversation_runs(conversation_id: UUID):
        try:
            return app.state.store.runs(str(conversation_id))
        except KeyError:
            raise HTTPException(404, "Conversazione non trovata.") from None

    # Il file JSON scaricabile contiene dati ed eventi reali della sola chat scelta.
    @app.get("/api/conversations/{conversation_id}/export")
    def export_conversation(conversation_id: UUID):
        try:
            data = app.state.store.export_conversation(str(conversation_id))
        except KeyError:
            raise HTTPException(404, "Conversazione non trovata.") from None
        return JSONResponse(
            data,
            headers={
                "Content-Disposition": f'attachment; filename="vena-conversazione-{conversation_id}.json"',
                "Cache-Control": "no-store",
            },
        )

    # Recupera messaggi e stati senza mescolare conversazioni diverse.
    @app.get("/api/conversations/{conversation_id}/messages")
    def messages(conversation_id: UUID):
        try:
            return app.state.store.messages(str(conversation_id))
        except KeyError:
            raise HTTPException(404, "Conversazione non trovata.") from None

    # Ripristina una proposta in attesa dopo il refresh della pagina o il riavvio dell'app.
    @app.get("/api/conversations/{conversation_id}/pending")
    def pending(conversation_id: UUID):
        return app.state.store.pending(str(conversation_id))

    # Il debug visualizza soltanto righe effettivamente scritte dal ciclo agentico.
    @app.get("/api/runs/{run_id}/events")
    def run_events(run_id: UUID):
        try:
            return app.state.store.events(str(run_id))
        except KeyError:
            raise HTTPException(404, "Esecuzione non trovata.") from None

    # Unico punto di invocazione del ciclo, condiviso da primo invio e ripresa dopo conferma.
    def stream_run(run_id, profile, state):
        # Converte anche checkpoint precedenti prima del primo evento e di possibili disconnessioni.
        known = state.pop("usage_known", True)
        state["usage"] = normalize_usage(state["usage"]) if known else None
        store = app.state.store

        # Garantisce uno stato terminale anche per timeout e chiusure della connessione.
        async def generate():
            finished = False
            try:
                yield sse({"type": "generation_started", "generation_id": run_id, "profile": profile.name})
                provider = (
                    provider_factory(profile)
                    if provider_factory
                    else CompatibleProvider(profile, app.state.client)
                )
                # La ripresa conserva il budget della proposta anche se il profilo cambia nel frattempo.
                state.setdefault("max_output_tokens", profile.output_limit(config.max_output_tokens))
                harness = Harness(config, store, provider, connector)
                async with asyncio.timeout(config.timeout_seconds):
                    async for item in harness.run(run_id, state):
                        if item["type"] == "done":
                            finished = True
                        yield sse(item)
            except Exception as exc:
                exc = cause(exc)
                code = (
                    exc.code
                    if isinstance(exc, ProviderError)
                    else "timeout"
                    if isinstance(exc, TimeoutError)
                    else "execution_error"
                )
                message = (
                    str(exc)
                    if isinstance(exc, ProviderError)
                    else "Esecuzione non riuscita o tempo massimo superato. Consultare gli eventi disponibili."
                )
                store.log(run_id, "execution_error", {"iteration": state["iteration"], "code": code})
                store.finish(run_id, state["content"], "failed", code, state["usage"])
                finished = True
                yield sse({"type": "error", "generation_id": run_id, "code": code, "message": message})
            finally:
                if not finished:
                    store.finish(
                        run_id,
                        state["content"],
                        "interrupted",
                        "client_disconnected",
                        state["usage"],
                    )

        return StreamingResponse(
            generate(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
        )

    # Costruisce il contesto dalla sola chat corrente e rifiuta limiti superati senza tagli nascosti.
    @app.post("/api/chat/stream")
    async def chat(payload: ChatRequest):
        text = payload.message.strip()
        if not text:
            raise HTTPException(422, "Il messaggio non può essere vuoto.")
        profile = profiles.items.get(payload.profile or profiles.default)
        if not profile:
            raise HTTPException(422, "Profilo non configurato.")
        try:
            profile.validate()
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from None
        store = app.state.store
        cid = str(payload.conversation_id)
        try:
            history = store.messages(cid)
        except KeyError:
            raise HTTPException(404, "Conversazione non trovata.") from None
        context = [{"role": "system", "content": SYSTEM}]
        context.extend(
            {"role": m["role"], "content": m["content"]} for m in history if m["status"] == "completed"
        )
        context.append({"role": "user", "content": text})
        if len(json.dumps(context, ensure_ascii=False)) > config.max_history_characters:
            raise HTTPException(
                422,
                "Cronologia oltre il limite configurato: apri una nuova conversazione. Nessun contenuto è stato tagliato.",
            )
        try:
            run_id = store.start(cid, text, profile, context, profile.output_limit(config.max_output_tokens))
        except KeyError:
            raise HTTPException(404, "Conversazione non trovata.") from None
        except BusyConversation as exc:
            raise HTTPException(409, str(exc)) from None
        return stream_run(run_id, profile, Harness.initial(context))

    # Riprende lo stesso ciclo con i parametri già salvati e una decisione consumata atomicamente.
    @app.post("/api/runs/{run_id}/confirmation")
    async def confirm(run_id: UUID, payload: ConfirmationRequest):
        try:
            name, state = app.state.store.claim(
                str(run_id), payload.conversation_id, payload.confirmation_id, payload.approved
            )
        except BusyConversation as exc:
            raise HTTPException(409, str(exc)) from None
        return stream_run(str(run_id), profiles.items[name], state)

    # Dopo la build, un solo processo serve API e interfaccia sulla medesima origine locale.
    if (ROOT / "apps/web/dist/index.html").is_file():
        app.mount("/", StaticFiles(directory=ROOT / "apps/web/dist", html=True), name="frontend")
    return app
