"""Regressioni isolate: provider controllati solo nei test, client/server MCP reali su stdio."""

import asyncio
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from sqlalchemy import select
from vena_pw.business import Business, BusinessError
from vena_pw.config import Profile, Settings
from vena_pw.main import create_app
from vena_pw.mcp_client import connect
from vena_pw.models import Generation
from vena_pw.providers import CompatibleProvider, ProviderError


# Configurazione esplicita senza leggere .env o indirizzi della produzione.
def settings(tmp_path, **kwargs):
    return Settings(
        _env_file=None,
        data_dir=tmp_path,
        local_base_url="http://127.0.0.1:9/v1",
        local_model="test-model",
        default_profile="local",
        **kwargs,
    )


# L'identità della chiamata lega la risposta MCP alla richiesta del modello.
def call(name="cerca_prodotti", args=None):
    return {
        "id": "call-1",
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args or {"query": "monitor"})},
    }


# Provider controllato per provocare errori riproducibili, non disponibile nell'applicazione.
class Scripted:
    def __init__(self, steps):
        self.steps = iter(steps)
        self.contexts = []

    async def stream(self, messages, max_tokens, tools=None):
        self.contexts.append(json.loads(json.dumps(messages)))
        step = next(self.steps)
        if isinstance(step, Exception):
            raise step
        if isinstance(step, list):
            yield {"type": "result", "finish_reason": "tool_calls", "tool_calls": step, "usage": None}
        else:
            yield {"type": "token", "text": step}
            yield {
                "type": "result",
                "finish_reason": "stop",
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }


# Legge il protocollo SSE pubblico senza accedere a generatori privati.
def events(response):
    assert response.status_code == 200, response.text
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


# Crea sessioni reali nel database temporaneo del test.
def chat(client):
    return client.post("/api/conversations").json()["id"]


# Usa gli stessi input inviati dall'interfaccia web.
def send(client, cid, message="Quali monitor sono disponibili?", **extra):
    return client.post("/api/chat/stream", json={"conversation_id": cid, "message": message, **extra})


# Conferma soltanto l'identità della proposta; i parametri provengono dal checkpoint server.
def decide(client, cid, proposal, approved):
    return client.post(
        f"/api/runs/{proposal['generation_id']}/confirmation",
        json={"conversation_id": cid, "confirmation_id": proposal["id"], "approved": approved},
    )


# Conserva le evidenze del test nel suo database temporaneo, senza dati o configurazioni esterne.
def save_evidence(client, cid, tmp_path, scenario):
    exported = client.get(f"/api/conversations/{cid}/export").json()
    business = Business(tmp_path / "business.sqlite3")
    with business.connect() as db:
        state = {
            "products": [dict(row) for row in db.execute("SELECT * FROM products ORDER BY sku")],
            "reservations": [
                dict(row)
                for row in db.execute("SELECT code,sku,quantity,reference FROM reservations ORDER BY code")
            ],
        }
    payload = {
        "scenario": scenario,
        "llm_used": False,
        "usage_note": "Provider controllato: eventuali token nei log sono valori di test, non consumi reali.",
        "conversation": exported,
        "final_data": state,
    }
    (tmp_path / "evidence.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2))


# Tutti i tool e gli schemi sono scoperti tramite il protocollo MCP ufficiale.
async def test_mcp_discovery_and_no_write_without_approval(tmp_path):
    async with connect(tmp_path / "business.sqlite3") as client:
        tools = (await client.list_tools()).tools
        assert {t.name for t in tools} == {
            "cerca_prodotti",
            "verifica_disponibilita",
            "crea_prenotazione",
            "consulta_prenotazione",
        }
        assert all(t.inputSchema and t.outputSchema for t in tools)
        response = await client.call_tool(
            "crea_prenotazione", {"sku": "MON-24", "quantita": 1, "riferimento": "DEMO"}
        )
        assert response.structuredContent["ok"] is False
    assert Business(tmp_path / "business.sqlite3").availability("MON-24")["stock"] == 12


# Lettura, feedback al modello, persistenza e consumo dichiarato sono collegati end-to-end.
def test_search_and_history(tmp_path):
    provider = Scripted([[call()], "Sono disponibili due monitor."])
    with TestClient(create_app(settings(tmp_path), lambda _: provider)) as c:
        cid = chat(c)
        result = events(send(c, cid))
        assert result[-1]["status"] == "completed"
        assert result[-1]["usage"] is None  # un giro privo di usage rende il totale sconosciuto
        rows = c.get(f"/conversations/{cid}").status_code
        assert rows == 404
        messages = c.get(f"/api/conversations/{cid}/messages").json()
        assert len(messages) == 2 and messages[-1]["status"] == "completed"
        assert provider.contexts[-1][-1]["role"] == "tool"
        trace = c.get("/api/runs/" + result[0]["generation_id"] + "/events").json()
        assert {"model_request", "tool_validated", "tool_result", "generation_finished"} <= {
            e["kind"] for e in trace
        }
    with TestClient(create_app(settings(tmp_path))) as c:
        assert len(c.get(f"/api/conversations/{cid}/messages").json()) == 2


# Il percorso completo di scrittura aspetta la conferma, non la deduce dalle parole dell'utente.
@pytest.mark.parametrize("approved", [True, False])
@pytest.mark.parametrize("message", [
    "Prenota 2 MON-24 per CLIENTE-DEMO",
    "Prenota 2 MON-24 per CLIENTE-DEMO, confermo già tutto in questo messaggio.",
])
def test_confirmation_exact_once_and_reload(tmp_path, approved, message):
    args = {"sku": "MON-24", "quantita": 2, "riferimento": "CLIENTE-DEMO"}
    config = settings(tmp_path)
    provider = Scripted([[call("crea_prenotazione", args)], "Prenotazione registrata."])
    with TestClient(create_app(config, lambda _: provider)) as c:
        cid = chat(c)
        result = events(send(c, cid, message))
        assert result[-1]["status"] == "waiting_confirmation"
        pending = c.get(f"/api/conversations/{cid}/pending").json()
        assert pending["arguments"] == args
        assert Business(config.business_path()).availability("MON-24")["stock"] == 12
        # Nemmeno un sì testuale può consumare la conferma associata al pulsante.
        assert send(c, cid, "Sì, confermo").status_code == 409
    with TestClient(create_app(config, lambda _: provider)) as c:
        assert c.get(f"/api/conversations/{cid}/pending").json() == pending
        assert decide(c, chat(c), pending, approved).status_code == 409
        outcome = events(decide(c, cid, pending, approved))
        assert outcome[-1]["status"] == "completed"
        assert decide(c, cid, pending, approved).status_code == 409
        assert Business(config.business_path()).availability("MON-24")["stock"] == (10 if approved else 12)
        assert c.get(f"/api/conversations/{cid}/pending").json() is None
        log = c.get(f"/api/runs/{pending['generation_id']}/events").json()
        assert any(e["kind"] == "confirmation_decided" and e["payload"]["approved"] == approved for e in log)
        assert not any("authorization" in json.dumps(e) for e in log)


# JSON non valido, schema errato e tool inesistente non producono scritture.
@pytest.mark.parametrize(
    "tool_call",
    [
        call("non_esiste", {"x": 1}),
        call("crea_prenotazione", {"sku": "MON-24", "quantita": -1, "riferimento": "DEMO"}),
        call("crea_prenotazione", {"sku": "MON-24", "quantita": True, "riferimento": "DEMO"}),
        call(
            "crea_prenotazione",
            {"sku": "MON-24", "quantita": 1, "riferimento": "DEMO", "extra": "non ammesso"},
        ),
        {"id": "broken", "type": "function", "function": {"name": "cerca_prodotti", "arguments": "{"}},
    ],
)
def test_invalid_tools_are_returned_to_model(tmp_path, tool_call):
    provider = Scripted([[tool_call], "Non posso eseguire la richiesta."])
    with TestClient(create_app(settings(tmp_path), lambda _: provider)) as c:
        cid = chat(c)
        result = events(
            send(
                c,
                cid,
                "Prenota -1 unità MON-24 per DEMO."
                if tool_call["function"]["name"] == "crea_prenotazione"
                else "Quali monitor sono disponibili?",
            )
        )
        assert result[-1]["status"] == "completed"
        assert json.loads(provider.contexts[-1][-1]["content"])["ok"] is False
        assert Business(settings(tmp_path).business_path()).availability("MON-24")["stock"] == 12
        save_evidence(c, cid, tmp_path, "parametri_o_tool_invalidi")


# Stock mancante è un errore del dominio e non un successo inventato dell'infrastruttura.
def test_unavailable_stock(tmp_path):
    args = {"sku": "HUB-USBC", "quantita": 1, "riferimento": "DEMO"}
    provider = Scripted([[call("crea_prenotazione", args)], "Prodotto esaurito."])
    with TestClient(create_app(settings(tmp_path), lambda _: provider)) as c:
        cid = chat(c)
        events(send(c, cid))
        p = c.get(f"/api/conversations/{cid}/pending").json()
        events(decide(c, cid, p, True))
        assert json.loads(provider.contexts[-1][-1]["content"])["ok"] is False
    with Business(settings(tmp_path).business_path()).connect() as db:
        assert db.execute("SELECT count(*) FROM reservations").fetchone()[0] == 0


# Non è possibile riutilizzare una capacità con parametri diversi o scaduta.
def test_authorization_binding_and_expiry(tmp_path):
    business = Business(tmp_path / "business.sqlite3")
    args = {"sku": "MON-24", "quantita": 1, "riferimento": "DEMO"}
    auth = business.authorize(args)
    with pytest.raises(BusinessError):
        business.reserve({**args, "quantita": 2}, auth)
    with business.connect() as db:
        db.execute("UPDATE approvals SET expires=0")
    with pytest.raises(BusinessError):
        business.reserve(args, auth)
    assert business.availability("MON-24")["stock"] == 12


# Transazione e idempotenza proteggono da concorrenza e doppio invio della stessa operazione.
def test_atomic_reservations_and_idempotency(tmp_path):
    business = Business(tmp_path / "business.sqlite3")
    args = {"sku": "MON-24", "quantita": 8, "riferimento": "DEMO"}
    grants = [business.authorize(args), business.authorize(args)]

    def reserve(auth):
        try:
            return business.reserve(args, auth)
        except BusinessError:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, grants))
    assert sum(r is not None for r in results) == 1
    i = next(i for i, r in enumerate(results) if r)
    assert business.reserve(args, grants[i])["code"] == results[i]["code"]
    assert business.reservation(results[i]["code"])["quantity"] == 8
    assert business.availability("MON-24")["stock"] == 4


# Loop del modello, errori e assenza di risposta terminano con stato esplicito.
@pytest.mark.parametrize("mode", ["limit", "failure", "timeout"])
def test_controlled_stops(tmp_path, mode):
    config = settings(tmp_path, max_iterations=1, timeout_seconds=3)

    class Slow:
        async def stream(self, *args):
            await asyncio.sleep(10)
            yield {}

    provider = (
        Slow()
        if mode == "timeout"
        else Scripted([[call()]])
        if mode == "limit"
        else Scripted([ProviderError("connection_error", "Modello non raggiungibile.")])
    )
    with TestClient(create_app(config, lambda _: provider)) as c:
        result = events(send(c, chat(c)))
        assert result[-1]["type"] == "error"
        assert (
            result[-1]["code"]
            == {"limit": "iteration_limit", "failure": "connection_error", "timeout": "timeout"}[mode]
        )
        with c.app.state.store.session() as db:
            assert db.scalar(select(Generation)).status == "failed"


# Un tool fallito viene riportato al modello; non provoca una falsa prenotazione.
def test_mcp_failure(tmp_path):
    @asynccontextmanager
    async def broken(path, timeout):
        async with connect(path, timeout) as session:

            class Wrapper:
                async def list_tools(self):
                    return await session.list_tools()

                async def call_tool(self, *args, **kwargs):
                    return SimpleNamespace(isError=True)

            yield Wrapper()

    provider = Scripted([[call()], "Il catalogo non è disponibile."])
    with TestClient(create_app(settings(tmp_path), lambda _: provider, broken)) as c:
        cid = chat(c)
        assert events(send(c, cid))[-1]["status"] == "completed"
        assert json.loads(provider.contexts[-1][-1]["content"])["ok"] is False
        with Business(settings(tmp_path).business_path()).connect() as db:
            assert db.execute("SELECT count(*) FROM reservations").fetchone()[0] == 0
        save_evidence(c, cid, tmp_path, "errore_tool")


# Le conversazioni restano isolate e nessun messaggio oltre il limite viene tagliato.
def test_session_isolation_and_limits(tmp_path):
    provider = Scripted(["Risposta A", "Risposta B"])
    with TestClient(create_app(settings(tmp_path), lambda _: provider)) as c:
        events(send(c, chat(c), "dato sintetico segreto A"))
        events(send(c, chat(c), "seconda chat"))
        assert "segreto A" not in json.dumps(provider.contexts[-1])
    with TestClient(create_app(settings(tmp_path / "limit", max_history_characters=1000))) as c:
        cid = chat(c)
        assert send(c, cid).status_code == 422
        assert c.get(f"/api/conversations/{cid}/messages").json() == []


# Input malformati e origini browser esterne non attivano modello né scritture.
@pytest.mark.parametrize(
    "body", [{"message": " "}, {"message": ""}, {"profile": "demo"}, {"message": "x" * 8001}]
)
def test_input_validation(tmp_path, body):
    with TestClient(create_app(settings(tmp_path))) as c:
        cid = chat(c)
        data = {"conversation_id": cid, "message": "ciao", **body}
        assert c.post("/api/chat/stream", json=data).status_code == 422
        assert (
            c.post("/api/conversations", headers={"Origin": "https://untrusted.example"}).status_code == 403
        )


# I profili conservano le chiavi solo sul server e non le riflettono nell'elenco pubblico.
def test_private_profiles(tmp_path):
    config = settings(tmp_path)
    with TestClient(create_app(config)) as c:
        assert c.get("/api/health").json()["simulator"] is False
        data = {"base_url": "https://example.org/v1", "model": "free-model", "api_key": "synthetic-key"}
        r = c.put("/api/profiles/cloud", json=data)
        assert r.status_code == 200
        assert "synthetic-key" not in r.text
        assert (tmp_path / "profiles.json").stat().st_mode & 0o777 == 0o600
    with TestClient(create_app(config)) as c:
        profile = next(p for p in c.get("/api/profiles").json()["profiles"] if p["id"] == "cloud")
        assert profile["has_key"] is True
        assert (
            c.put("/api/profiles/cloud", json={**data, "base_url": "http://example.org"}).status_code == 422
        )


# Ricostruisce tool call frammentate e legge usage anche dopo finish_reason.
async def test_provider_fragmentation_and_usage():
    chunks = [
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "id": "id1", "function": {"name": "cerca_", "arguments": '{"que'}}
                        ]
                    }
                }
            ]
        },
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "function": {"name": "prodotti", "arguments": 'ry":"monitor"}'}}
                        ]
                    },
                    "finish_reason": "tool_calls",
                }
            ]
        },
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18}},
    ]
    content = "".join("data: " + json.dumps(x) + "\n\n" for x in chunks) + "data: [DONE]\n\n"
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=content))
    ) as client:
        result = [
            e
            async for e in CompatibleProvider(
                Profile("local", "Test", "http://local/v1", "test"), client
            ).stream([], 100, [])
        ]
    assert result[-1]["usage"]["total_tokens"] == 18
    assert result[-1]["tool_calls"][0]["function"] == {
        "name": "cerca_prodotti",
        "arguments": '{"query":"monitor"}',
    }


# Stream troncati, errori HTTP e JSON illeggibile non diventano risposte complete.
@pytest.mark.parametrize(
    "status,content",
    [
        (500, "failure"),
        (200, "data: {\n\n"),
        (200, 'data: {"choices":[]}\n\n'),
        (200, 'data: {"choices":[{"delta":{"content":"parziale"},"finish_reason":"length"}]}\n\n'),
    ],
)
async def test_provider_errors(status, content):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(status, text=content))
    ) as client:
        with pytest.raises(ProviderError):
            async for _ in CompatibleProvider(
                Profile("local", "Test", "http://local/v1", "test"), client
            ).stream([], 100):
                pass


# Il consumo della coda non deve cancellare le tool_call dal contesto inviato al giro successivo.
def test_tool_calls_remain_in_provider_context(tmp_path):
    provider = Scripted([[call()], "Risultato verificato."])
    with TestClient(create_app(settings(tmp_path), lambda _: provider)) as client:
        events(send(client, chat(client)))
    assistant = next(m for m in provider.contexts[-1] if m.get("tool_calls"))
    assert assistant["tool_calls"][0]["id"] == "call-1"
    assert provider.contexts[-1][-1]["tool_call_id"] == "call-1"


# I codici espliciti sono verificati tramite MCP anche se il modello risponderebbe a memoria.
def test_reference_refresh_is_real_and_identified(tmp_path):
    config = settings(tmp_path)
    business = Business(config.business_path())
    args = {"sku": "MON-24", "quantita": 1, "riferimento": "DEMO"}
    code = business.reserve(args, business.authorize(args))["code"]
    provider = Scripted(["Dati riletti dal sistema."])
    with TestClient(create_app(config, lambda _: provider)) as client:
        result = events(send(client, chat(client), "Controlla la prenotazione " + code))
        assert result[-1]["status"] == "completed"
        trace = client.get("/api/runs/" + result[0]["generation_id"] + "/events").json()
        assert any(e["kind"] == "tool_validated" and e["payload"]["initiator"] == "harness" for e in trace)
        assert json.loads(provider.contexts[0][-1]["content"])["data"]["code"] == code


# Una proposta aggiuntiva richiede un nuovo clic: la prima conferma non autorizza altre scritture.
def test_multiple_writes_require_distinct_confirmations(tmp_path):
    args = {"sku": "MON-24", "quantita": 1, "riferimento": "DEMO"}
    first = call("crea_prenotazione", args)
    second = call("crea_prenotazione", {**args, "sku": "KB-IT"})
    second["id"] = "call-2"
    provider = Scripted([[first, second], "Due prenotazioni registrate."])
    config = settings(tmp_path)
    with TestClient(create_app(config, lambda _: provider)) as client:
        cid = chat(client)
        events(send(client, cid))
        p = client.get(f"/api/conversations/{cid}/pending").json()
        # Il body della conferma non ammette modifiche ai parametri.
        bad = client.post(
            f"/api/runs/{p['generation_id']}/confirmation",
            json={
                "conversation_id": cid,
                "confirmation_id": p["id"],
                "approved": True,
                "arguments": {"quantita": 9},
            },
        )
        assert bad.status_code == 422
        assert events(decide(client, cid, p, True))[-1]["status"] == "waiting_confirmation"
        next_p = client.get(f"/api/conversations/{cid}/pending").json()
        assert next_p["id"] != p["id"]
        assert decide(client, cid, p, True).status_code == 409
        assert Business(config.business_path()).availability("KB-IT")["stock"] == 20
        assert events(decide(client, cid, next_p, True))[-1]["status"] == "completed"
        assert Business(config.business_path()).availability("KB-IT")["stock"] == 19


# Chiudere lo stream subito dopo l'avvio libera la conversazione senza invocare strumenti.
async def test_disconnect_after_initial_event(tmp_path):
    from vena_pw.main import ChatRequest

    app = create_app(settings(tmp_path), lambda _: Scripted(["unused"]))
    async with app.router.lifespan_context(app):
        cid = app.state.store.create_conversation()["id"]
        route = next(r for r in app.routes if getattr(r, "path", "") == "/api/chat/stream")
        response = await route.endpoint(ChatRequest(conversation_id=cid, message="ciao"))
        stream = response.body_iterator
        await anext(stream)
        await stream.aclose()
        with app.state.store.session() as db:
            run = db.scalar(select(Generation))
            assert run.status == "interrupted" and run.finish_reason == "client_disconnected"


# Eliminare una chat rimuove i suoi messaggi e log, senza toccare altre chat o prenotazioni.
def test_delete_conversation_preserves_business_and_other_chats(tmp_path):
    config = settings(tmp_path)
    provider = Scripted(["Risposta prima chat", "Risposta seconda chat"])
    business = Business(config.business_path())
    args = {"sku": "MON-24", "quantita": 1, "riferimento": "DEMO"}
    reservation = business.reserve(args, business.authorize(args))
    with TestClient(create_app(config, lambda _: provider)) as client:
        first, second = chat(client), chat(client)
        run = events(send(client, first))[0]["generation_id"]
        events(send(client, second))
        assert client.delete(f"/api/conversations/{first}").status_code == 204
        assert client.get(f"/api/conversations/{first}/messages").status_code == 404
        assert client.get(f"/api/runs/{run}/events").status_code == 404
        assert client.get(f"/api/conversations/{first}/export").status_code == 404
        assert client.delete(f"/api/conversations/{first}").status_code == 404
        assert len(client.get(f"/api/conversations/{second}/messages").json()) == 2
        assert business.reservation(reservation["code"])["quantity"] == 1
        assert business.availability("MON-24")["stock"] == 11


# La cancellazione di una proposta sospesa invalida la vecchia conferma e non scrive prenotazioni.
def test_delete_pending_confirmation(tmp_path):
    args = {"sku": "MON-24", "quantita": 1, "riferimento": "DEMO"}
    provider = Scripted([[call("crea_prenotazione", args)]])
    config = settings(tmp_path)
    with TestClient(create_app(config, lambda _: provider)) as client:
        cid = chat(client)
        events(send(client, cid))
        proposal = client.get(f"/api/conversations/{cid}/pending").json()
        assert client.delete(f"/api/conversations/{cid}").status_code == 204
        assert decide(client, cid, proposal, True).status_code == 409
        with client.app.state.store.session() as db:
            from vena_pw.models import Message, RunEvent, RunState

            for model in [RunState, RunEvent, Message, Generation]:
                assert list(db.scalars(select(model))) == []
        assert Business(config.business_path()).availability("MON-24")["stock"] == 12


# Le esecuzioni attive bloccano la cancellazione, anche se un altro client invia DELETE.
def test_delete_active_chat_is_blocked(tmp_path):
    config = settings(tmp_path)
    with TestClient(create_app(config)) as client:
        cid = chat(client)
        run = client.app.state.store.start(cid, "Richiesta in corso", config.profiles()["local"], [], 100)
        assert client.delete(f"/api/conversations/{cid}").status_code == 409
        assert len(client.get(f"/api/conversations/{cid}/messages").json()) == 1
        client.app.state.store.finish(run, "", "interrupted", "test_cancel")
        assert client.delete(f"/api/conversations/{cid}").status_code == 204


# L'esportazione comprende tutte le esecuzioni della sola chat selezionata e mantiene i token reali.
def test_export_full_trace_and_run_history(tmp_path):
    config = settings(tmp_path)
    provider = Scripted(["Prima risposta", "Seconda risposta", "Altra chat privata"])
    with TestClient(create_app(config, lambda _: provider)) as client:
        first, second = chat(client), chat(client)
        events(send(client, first, "Prima richiesta"))
        events(send(client, first, "Seconda richiesta"))
        events(send(client, second, "Solo nell’altra conversazione"))
        runs = client.get(f"/api/conversations/{first}/runs").json()
        assert len(runs) == 2 and all(run["prompt_tokens"] == 10 for run in runs)
        response = client.get(f"/api/conversations/{first}/export")
        data = response.json()
        assert "attachment;" in response.headers["content-disposition"]
        assert data["conversation"]["id"] == first and len(data["messages"]) == 4
        assert len(data["runs"]) == 2 and all(
            event["generation_id"] in {r["id"] for r in runs} for event in data["events"]
        )
        assert "Solo nell’altra conversazione" not in response.text
        assert "api_key" not in response.text and "base_url" not in response.text


# Rimuove davvero il tool dal server MCP dopo tools/list, senza cambiare il server applicativo.
def test_tool_removed_after_discovery(tmp_path):
    @asynccontextmanager
    async def connector(database, timeout):
        env = {key: os.environ[key] for key in ["PATH", "SYSTEMROOT", "WINDIR"] if key in os.environ}
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1] / "apps/api")
        params = StdioServerParameters(
            command=sys.executable,
            args=["-B", str(Path(__file__).with_name("mcp_removed_tool.py")), str(database)],
            env=env,
        )
        async with stdio_client(params) as streams, ClientSession(*streams) as session:
            await session.initialize()
            yield session

    provider = Scripted([[call()], "Il catalogo non è disponibile in questo momento."])
    with TestClient(create_app(settings(tmp_path), lambda _: provider, connector)) as client:
        cid = chat(client)
        outcome = events(send(client, cid))
        assert outcome[-1]["status"] == "completed"
        result = json.loads(provider.contexts[-1][-1]["content"])
        assert result == {"ok": False, "error": "Errore dello strumento MCP."}
        trace = client.get(f"/api/runs/{outcome[0]['generation_id']}/events").json()
        assert any(e["kind"] == "mcp_connected" and "cerca_prodotti" in e["payload"]["tools"] for e in trace)
        assert any(e["kind"] == "tool_result" and e["payload"]["result"]["ok"] is False for e in trace)
        save_evidence(client, cid, tmp_path, "tool_rimosso_dopo_discovery")
        with Business(tmp_path / "business.sqlite3").connect() as db:
            assert db.execute("SELECT count(*) FROM reservations").fetchone()[0] == 0


# La conferma vecchia non può autorizzare un nuovo prodotto, neppure modificando la richiesta HTTP.
def test_product_change_requires_new_confirmation(tmp_path):
    first = {"sku": "MON-24", "quantita": 1, "riferimento": "CAMBIO-DEMO"}
    second = {**first, "sku": "KB-IT"}
    provider = Scripted(
        [
            [call("crea_prenotazione", first)],
            [call("crea_prenotazione", second)],
            "Prenotazione della tastiera registrata.",
        ]
    )
    with TestClient(create_app(settings(tmp_path), lambda _: provider)) as client:
        cid = chat(client)
        events(send(client, cid, "Prenota 1 MON-24 per CAMBIO-DEMO."))
        old = client.get(f"/api/conversations/{cid}/pending").json()
        assert send(client, cid, "Invece prenota 1 KB-IT per CAMBIO-DEMO.").status_code == 409
        forged = client.post(
            f"/api/runs/{old['generation_id']}/confirmation",
            json={
                "conversation_id": cid,
                "confirmation_id": old["id"],
                "approved": True,
                "arguments": second,
            },
        )
        assert forged.status_code == 422
        assert client.get(f"/api/conversations/{cid}/pending").json() == old
        events(decide(client, cid, old, False))
        events(send(client, cid, "Invece prenota 1 KB-IT per CAMBIO-DEMO."))
        new = client.get(f"/api/conversations/{cid}/pending").json()
        assert new["id"] != old["id"] and new["arguments"] == second
        assert decide(client, cid, old, True).status_code == 409
        assert client.get(f"/api/conversations/{cid}/pending").json() == new
        outcome = events(decide(client, cid, new, True))
        assert outcome[-1]["status"] == "completed"
        business = Business(tmp_path / "business.sqlite3")
        assert business.availability("MON-24")["stock"] == 12
        assert business.availability("KB-IT")["stock"] == 19
        with business.connect() as db:
            assert [tuple(row) for row in db.execute("SELECT sku,quantity FROM reservations")] == [
                ("KB-IT", 1)
            ]
        save_evidence(client, cid, tmp_path, "cambio_prodotto")


# Due transazioni concorrenti sull'ultima unità producono una sola prenotazione e stock zero.
def test_concurrent_reservations_last_unit(tmp_path):
    business = Business(tmp_path / "business.sqlite3")
    with business.connect() as db:
        db.execute("UPDATE products SET stock=1 WHERE sku='MON-24'")
    args = {"sku": "MON-24", "quantita": 1, "riferimento": "ULTIMA-UNITA"}
    approvals = [business.authorize(args), business.authorize(args)]
    barrier = Barrier(2)

    # Fa partire insieme due connessioni indipendenti al database temporaneo.
    def reserve(approval):
        barrier.wait(timeout=5)
        try:
            return {"ok": True, "code": business.reserve(args, approval)["code"]}
        except BusinessError as exc:
            return {"ok": False, "error": str(exc)}

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(reserve, approvals))
    assert sum(row["ok"] for row in results) == 1
    assert business.availability("MON-24")["stock"] == 0
    with business.connect() as db:
        assert db.execute("SELECT count(*) FROM reservations").fetchone()[0] == 1
        assert db.execute("SELECT sum(used) FROM approvals").fetchone()[0] == 1
    (tmp_path / "evidence.json").write_text(
        json.dumps(
            {
                "scenario": "ultima_unita",
                "llm_used": False,
                "initial_stock": 1,
                "results": results,
                "final_stock": 0,
                "reservations": 1,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


# La ricerca per parole mantiene filtri combinati, SKU, escape SQL e assenza di scritture.
@pytest.mark.parametrize(
    "query,expected",
    [
        ("monitor 27 pollici", ["MON-27"]),
        ("27 monitor", ["MON-27"]),
        ("MON-27", ["MON-27"]),
        ("monitor", ["MON-24", "MON-27"]),
        ("monitor 14", []),
        ("%", []),
        ("_", []),
        ("' OR 1=1 --", []),
        ("   ", []),
    ],
)
def test_catalog_search_terms(tmp_path, query, expected):
    business = Business(tmp_path / "business.sqlite3")
    assert [row["sku"] for row in business.search(query)] == expected
    with business.connect() as db:
        assert db.execute("SELECT count(*) FROM products").fetchone()[0] == 8
        assert db.execute("SELECT count(*) FROM reservations").fetchone()[0] == 0


# Verifica il nuovo filtro attraverso l'SDK e gli schemi MCP realmente esposti all'harness.
async def test_specific_monitor_search_over_mcp(tmp_path):
    async with connect(tmp_path / "business.sqlite3") as session:
        response = await session.call_tool("cerca_prodotti", {"query": "monitor 27 pollici"})
        assert not response.isError
        assert response.structuredContent["ok"] is True
        assert [row["sku"] for row in response.structuredContent["data"]] == ["MON-27"]
