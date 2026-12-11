"""Regressioni dei consumi: valori sintetici, HTTP simulato e database temporanei."""

import json

import httpx
import pytest
from fastapi.testclient import TestClient
from test_chat import call, chat, decide, events, send, settings
from vena_pw.config import Profile
from vena_pw.main import create_app
from vena_pw.providers import CompatibleProvider, ProviderError


# Riproduce i frame SSE di un provider senza collegarsi a servizi esterni.
@pytest.mark.parametrize(
    "frames, expected",
    [
        (
            [{"prompt_tokens": 10, "completion_tokens": 5}],
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        ),
        (
            [{"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 99}],
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        ),
        ([{"prompt_tokens": 10}], {"prompt_tokens": 10}),
        ([{"prompt_tokens": True, "completion_tokens": -1, "total_tokens": "12"}], None),
        (
            [{"prompt_tokens": 0, "completion_tokens": 0}],
            {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        ),
        (
            [
                {"prompt_tokens": 10, "completion_tokens": 2},
                {"prompt_tokens": 10, "completion_tokens": 5},
                {},
            ],
            {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
        ),
    ],
)
async def test_usage_stream_snapshots(frames, expected):
    chunks = [{"choices": [{"delta": {"content": "Ciao"}, "finish_reason": "stop"}]}]
    chunks.extend({"choices": [], "usage": frame} for frame in frames)
    content = "".join("data: " + json.dumps(x) + "\n\n" for x in chunks) + "data: [DONE]\n\n"
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=content))
    ) as client:
        result = [
            e
            async for e in CompatibleProvider(
                Profile("local", "Test", "http://local/v1", "test"), client
            ).stream([], 100)
        ]
    assert result[-1]["usage"] == expected


# Fornisce consumi distinti per iterazione, oppure un errore durante lo stream.
class MeteredProvider:
    # Ogni elemento rappresenta una sola chiamata LLM del ciclo agentico.
    def __init__(self, steps):
        self.steps = iter(steps)

    # Il sostituto esiste soltanto nei test: non stima token e non usa modelli reali.
    async def stream(self, messages, max_tokens, tools=None):
        calls, usage = next(self.steps)
        if isinstance(usage, Exception):
            yield {"type": "token", "text": "Risposta interrotta"}
            raise usage
        yield {
            "type": "result",
            "finish_reason": "tool_calls" if calls else "stop",
            "tool_calls": calls,
            "usage": usage,
        }


# Attraversa MCP e controlla che SSE, database, log ed esportazione mostrino lo stesso consumo.
@pytest.mark.parametrize(
    "first, second, expected",
    [
        (
            {"prompt_tokens": 10, "completion_tokens": 5},
            {"prompt_tokens": 20, "completion_tokens": 7},
            {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42},
        ),
        ({"prompt_tokens": 10}, {"prompt_tokens": 20, "completion_tokens": 7}, {"prompt_tokens": 30}),
        (None, {"prompt_tokens": 20, "completion_tokens": 7}, None),
        ({"prompt_tokens": 10, "completion_tokens": 5}, None, None),
    ],
)
def test_usage_across_tool_iterations(tmp_path, first, second, expected):
    provider = MeteredProvider([([call()], first), ([], second)])
    with TestClient(create_app(settings(tmp_path), lambda _: provider)) as client:
        cid = chat(client)
        result = events(send(client, cid))
        assert result[-1]["status"] == "completed"
        assert result[-1]["usage"] == expected
        exported = client.get(f"/api/conversations/{cid}/export").json()
        run = exported["runs"][0]
        for key in ("prompt_tokens", "completion_tokens"):
            assert run[key] == (expected or {}).get(key)
        finish = [e for e in exported["events"] if e["kind"] == "generation_finished"][-1]
        assert finish["payload"]["usage"] == expected


# La conferma sospende il ciclo: i consumi devono essere visibili e sommati una sola volta alla ripresa.
@pytest.mark.parametrize("approved", [True, False])
def test_usage_survives_confirmation(tmp_path, approved):
    args = {"sku": "MON-24", "quantita": 1, "riferimento": "DEMO"}
    provider = MeteredProvider(
        [
            ([call("crea_prenotazione", args)], {"prompt_tokens": 10, "completion_tokens": 5}),
            ([], {"prompt_tokens": 20, "completion_tokens": 7}),
        ]
    )
    config = settings(tmp_path)
    with TestClient(create_app(config, lambda _: provider)) as client:
        cid = chat(client)
        events(send(client, cid, "Prenota un monitor per DEMO"))
        proposal = client.get(f"/api/conversations/{cid}/pending").json()
        run = client.get(f"/api/conversations/{cid}/runs").json()[0]
        assert (run["prompt_tokens"], run["completion_tokens"]) == (10, 5)
    # La conferma funziona anche dopo la riapertura dell'applicazione.
    with TestClient(create_app(config, lambda _: provider)) as client:
        result = events(decide(client, cid, proposal, approved))
        assert result[-1]["status"] == "completed"
        run = client.get(f"/api/conversations/{cid}/runs").json()[0]
        assert (run["prompt_tokens"], run["completion_tokens"]) == ((30, 12) if approved else (10, 5))


# Un arresto fuori dalla richiesta LLM conserva consumi completi; uno stream interrotto no.
@pytest.mark.parametrize("interrupt", [False, True])
def test_usage_on_controlled_stop(tmp_path, interrupt):
    provider = MeteredProvider(
        [
            ([call()], {"prompt_tokens": 10, "completion_tokens": 5}),
            ([], ProviderError("incomplete_stream", "Interruzione di test")),
        ]
    )
    with TestClient(
        create_app(settings(tmp_path, max_iterations=2 if interrupt else 1), lambda _: provider)
    ) as client:
        cid = chat(client)
        result = events(send(client, cid))
        assert result[-1]["code"] == ("incomplete_stream" if interrupt else "iteration_limit")
        exported = client.get(f"/api/conversations/{cid}/export").json()
        run = exported["runs"][0]
        assert (run["prompt_tokens"], run["completion_tokens"]) == ((None, None) if interrupt else (10, 5))
        # Il dettaglio del primo passaggio rimane consultabile anche con totale sconosciuto.
        measured = [e for e in exported["events"] if e["kind"] == "model_result"]
        assert measured[0]["payload"]["usage"]["prompt_tokens"] == 10


# La chiusura del browser durante il secondo stream non deve mostrare il consumo del primo come totale.
async def test_usage_on_client_disconnect(tmp_path):
    from vena_pw.main import ChatRequest

    provider = MeteredProvider(
        [
            ([call()], {"prompt_tokens": 10, "completion_tokens": 5}),
            ([], ProviderError("incomplete_stream", "Interruzione di test")),
        ]
    )
    app = create_app(settings(tmp_path), lambda _: provider)
    async with app.router.lifespan_context(app):
        cid = app.state.store.create_conversation()["id"]
        route = next(r for r in app.routes if getattr(r, "path", "") == "/api/chat/stream")
        response = await route.endpoint(ChatRequest(conversation_id=cid, message="Cerca monitor"))
        stream = response.body_iterator
        async for item in stream:
            if json.loads(item[6:])["type"] == "token":
                await stream.aclose()
                break
        run = app.state.store.runs(cid)[0]
        assert run["status"] == "interrupted"
        assert run["prompt_tokens"] is None and run["completion_tokens"] is None


# Le conferme già salvate dalla vecchia versione rimangono utilizzabili senza falsi totali.
@pytest.mark.parametrize("known", [True, False])
def test_legacy_usage_checkpoint(tmp_path, known):
    from vena_pw.models import RunState

    args = {"sku": "MON-24", "quantita": 1, "riferimento": "DEMO"}
    provider = MeteredProvider(
        [
            ([call("crea_prenotazione", args)], {"prompt_tokens": 10, "completion_tokens": 5}),
            ([], {"prompt_tokens": 20, "completion_tokens": 7}),
        ]
    )
    with TestClient(create_app(settings(tmp_path), lambda _: provider)) as client:
        cid = chat(client)
        events(send(client, cid, "Prenota un monitor per DEMO"))
        proposal = client.get(f"/api/conversations/{cid}/pending").json()
        with client.app.state.store.session.begin() as db:
            saved = db.get(RunState, proposal["generation_id"])
            saved.state = {**saved.state, "usage_known": known}
        result = events(decide(client, cid, proposal, True))
        assert result[-1]["usage"] == (
            {"prompt_tokens": 30, "completion_tokens": 12, "total_tokens": 42} if known else None
        )
