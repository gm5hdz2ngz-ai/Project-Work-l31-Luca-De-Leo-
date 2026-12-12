"""Regressioni dei provider: HTTP controllato, MCP reale e database temporanei."""

import copy
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from test_chat import Scripted, call, chat, decide, events, send, settings
from vena_pw.business import Business
from vena_pw.config import Profile
from vena_pw.harness import Harness
from vena_pw.main import create_app
from vena_pw.profiles import Profiles
from vena_pw.providers import CompatibleProvider, ProviderError


# Riproduce risposte e contatori del provider senza consumare quote di servizi esterni.
def stream_response(reason="length", usage=None, model="vendor/test", extra=None):
    frame = {
        "id": "gen-test",
        "model": model,
        "choices": [{"delta": {}, "finish_reason": reason, "native_finish_reason": "MAX_TOKENS"}],
        "usage": usage
        or {
            "prompt_tokens": 1587,
            "completion_tokens": 1024,
            "completion_tokens_details": {"reasoning_tokens": 1024},
        },
    }
    frames = [frame, *([] if extra is None else [extra])]
    return "".join("data: " + json.dumps(f) + "\n\n" for f in frames) + "data: [DONE]\n\n"


# OpenRouter riceve il parametro proprietario; locale, Groq e cloud generico non lo ereditano.
@pytest.mark.parametrize("name", ["local", "vena", "tailscale", "groq", "openrouter", "cloud"])
async def test_provider_payload_is_separate(name):
    requests = []

    # Intercetta solo il corpo sintetico per verificare i parametri del provider.
    def reply(request):
        requests.append(json.loads(request.content))
        return httpx.Response(200, text=stream_response())

    profile = Profile(
        name,
        "Test",
        "https://example.org/v1",
        "test",
        "synthetic-key",
        max_output_tokens=4096,
        reasoning_effort="low" if name == "openrouter" else None,
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as client:
        result = [e async for e in CompatibleProvider(profile, client).stream([], 4096)]
    body = requests[0]
    assert body["max_tokens"] == 4096
    assert body.get("reasoning") == ({"effort": "low"} if name == "openrouter" else None)
    assert ("chat_template_kwargs" in body) == (name in {"local", "vena", "tailscale"})
    assert "reasoning_effort" not in body
    assert result[-1]["provider_metadata"] == {
        "model": "vendor/test",
        "request_id": "gen-test",
        "native_finish_reason": "MAX_TOKENS",
        "reasoning_tokens": 1024,
    }
    assert result[-1]["usage"]["total_tokens"] == 2611  # reasoning è già incluso nell'output


# I metadati persistono quando l'ultimo frame non li ripete; nessun testo di reasoning viene salvato.
async def test_provider_metadata_allowlist_and_empty_final_frame():
    frames = stream_response(extra={"choices": [], "usage": {}, "model": None})
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text=frames))
    ) as c:
        result = [
            e
            async for e in CompatibleProvider(
                Profile("local", "Test", "https://example.org/v1", "t"), c
            ).stream([], 1024)
        ]
    assert result[-1]["provider_metadata"]["reasoning_tokens"] == 1024
    assert result[-1]["provider_metadata"]["model"] == "vendor/test"


# Vecchi profili senza i nuovi campi si riaprono; cambiare OpenRouter non modifica VENA.
def test_legacy_profiles_and_separate_persistent_budget(tmp_path):
    config = settings(tmp_path)
    old = {
        "name": "openrouter",
        "label": "OpenRouter",
        "base_url": "https://example.org/v1",
        "model": "openrouter/free",
        "api_key": "synthetic-key",
        "thinking": False,
    }
    (tmp_path / "profiles.json").write_text(
        json.dumps({"profiles": {"openrouter": old}, "default": "openrouter"})
    )
    with TestClient(create_app(config)) as c:
        profiles = {p["id"]: p for p in c.get("/api/profiles").json()["profiles"]}
        assert profiles["openrouter"]["effective_max_output_tokens"] == 4096
        assert profiles["openrouter"]["reasoning_effort"] == "low"
        assert profiles["local"]["effective_max_output_tokens"] == 1024
        values = {
            "base_url": old["base_url"],
            "model": old["model"],
            "max_output_tokens": 4096,
            "reasoning_effort": "low",
        }
        assert c.put("/api/profiles/openrouter", json=values).status_code == 200
        # Un client precedente che omette i campi non cancella le impostazioni nuove.
        assert (
            c.put("/api/profiles/openrouter", json={k: values[k] for k in ["base_url", "model"]}).status_code
            == 200
        )
    profiles = Profiles(config)
    assert profiles.default == "openrouter"
    assert profiles.items["openrouter"].max_output_tokens == 4096
    assert profiles.items["openrouter"].reasoning_effort == "low"
    assert profiles.items["openrouter"].api_key == "synthetic-key"
    assert profiles.items["vena"].output_limit(config.max_output_tokens) == 1024
    assert profiles.items["local"].reasoning_effort is None
    assert (tmp_path / "profiles.json").stat().st_mode & 0o777 == 0o600
    assert "synthetic-key" not in json.dumps(profiles.public())
    with TestClient(create_app(config)) as c:
        assert (
            c.put(
                "/api/profiles/openrouter",
                json={**values, "max_output_tokens": None, "reasoning_effort": None},
            ).status_code
            == 200
        )
    assert Profiles(config).items["openrouter"].output_limit(1024) == 1024


# Il backend rifiuta budget non interi, fuori limite e parametri OpenRouter assegnati ad altri provider.
@pytest.mark.parametrize("bad", [0, 8193, True, 2.5, "4096"])
def test_invalid_budget(tmp_path, bad):
    with TestClient(create_app(settings(tmp_path))) as c:
        r = c.put(
            "/api/profiles/local",
            json={"base_url": "https://example.org/v1", "model": "test", "max_output_tokens": bad},
        )
        assert r.status_code == 422


# Un parametro proprietario non può essere assegnato accidentalmente all’inferenza privata.
def test_reasoning_cannot_leak_to_other_provider(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as c:
        r = c.put(
            "/api/profiles/local",
            json={"base_url": "https://example.org/v1", "model": "test", "reasoning_effort": "low"},
        )
        assert r.status_code == 422


# Ogni passaggio usa il limite del profilo; la conferma riaperta mantiene il budget iniziale.
def test_budget_survives_confirmation_and_restart(tmp_path):
    budgets = []
    provider = Scripted(
        [
            [call("crea_prenotazione", {"sku": "MON-24", "quantita": 1, "riferimento": "BUDGET"})],
            "Registrata.",
        ]
    )
    original = provider.stream

    # Registra il budget realmente passato al client durante proposta e ripresa.
    async def record(messages, max_tokens, tools=None):
        budgets.append(max_tokens)
        async for event in original(messages, max_tokens, tools):
            yield event

    provider.stream = record
    config = settings(tmp_path)
    with TestClient(create_app(config, lambda _: provider)) as c:
        assert (
            c.put(
                "/api/profiles/local",
                json={"base_url": "https://example.org/v1", "model": "test", "max_output_tokens": 4096},
            ).status_code
            == 200
        )
        cid = chat(c)
        result = events(send(c, cid, "Prenota 1 MON-24 per BUDGET"))
        proposal = c.get(f"/api/conversations/{cid}/pending").json()
        assert result[-1]["status"] == "waiting_confirmation"
        c.put(
            "/api/profiles/local",
            json={"base_url": "https://example.org/v1", "model": "test", "max_output_tokens": 2048},
        )
    with TestClient(create_app(config, lambda _: provider)) as c:
        events(decide(c, cid, proposal, True))
        trace = c.get(f"/api/conversations/{cid}/export").json()["events"]
        assert all(
            e["payload"]["max_tokens"] == 4096 for e in trace if e["kind"] in {"run_started", "model_request"}
        )
    assert budgets == [4096, 4096]
    assert Business(config.business_path()).availability("MON-24")["stock"] == 11


# Un provider può interrompersi prima o dopo una scrittura: nessun retry automatico e nessun duplicato.
@pytest.mark.parametrize("after_write", [False, True])
def test_length_has_no_automatic_retry_or_duplicate(tmp_path, after_write):
    calls = []

    # Riproduce un arresto length senza cambiare il server MCP o la logica di scrittura.
    class Limited:
        # Il primo passaggio propone la scrittura; il successivo può finire senza testo.
        async def stream(self, messages, max_tokens, tools=None):
            calls.append(max_tokens)
            if after_write and len(calls) == 1:
                yield {
                    "type": "result",
                    "finish_reason": "tool_calls",
                    "usage": None,
                    "tool_calls": [
                        call("crea_prenotazione", {"sku": "MON-24", "quantita": 1, "riferimento": "LIMIT"})
                    ],
                }
            else:
                yield {
                    "type": "result",
                    "finish_reason": "length",
                    "tool_calls": [],
                    "usage": {"prompt_tokens": 1587, "completion_tokens": 1024},
                    "provider_metadata": {"model": "vendor/test", "reasoning_tokens": 1024},
                }

    config = settings(tmp_path)
    with TestClient(create_app(config, lambda _: Limited())) as c:
        cid = chat(c)
        result = events(send(c, cid, "Prenota 1 MON-24 per LIMIT"))
        if after_write:
            proposal = c.get(f"/api/conversations/{cid}/pending").json()
            result = events(decide(c, cid, proposal, True))
            assert decide(c, cid, proposal, True).status_code == 409
        assert result[-1]["status"] == "incomplete" and result[-1]["finish_reason"] == "length"
        trace = c.get(f"/api/conversations/{cid}/export").json()
        last = next(e for e in reversed(trace["events"]) if e["kind"] == "model_result")
        assert last["payload"]["provider_metadata"]["reasoning_tokens"] == 1024
        assert last["payload"]["usage"]["total_tokens"] == 2611
    assert len(calls) == (2 if after_write else 1)
    with Business(config.business_path()).connect() as db:
        assert db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == int(after_write)


# La conversione usa interi e non altera il contratto MCP né il risultato originale del tool.
@pytest.mark.parametrize(
    "cents,expected",
    [(0, "0,00 €"), (1, "0,01 €"), (14900, "149,00 €"), (74900, "749,00 €"), (123456, "1.234,56 €")],
)
def test_price_feedback_is_exact_and_non_mutating(cents, expected):
    result = {"ok": True, "data": [{"sku": "TEST", "price_cents": cents}], "error": None}
    before = copy.deepcopy(result)
    state = {"messages": []}
    Harness.feedback(state, call(), result)
    presented = json.loads(state["messages"][-1]["content"])
    assert presented["data"][0]["price_eur"] == expected
    assert presented["data"][0]["price_cents"] == cents
    assert result == before


# Con MCP reale il prezzo in euro viene aggiunto solo al contesto del modello, non al protocollo.
def test_notebook_price_through_real_mcp(tmp_path):
    provider = Scripted([[call("verifica_disponibilita", {"sku": "NB-14"})], "Il prezzo è 749,00 €."])
    with TestClient(create_app(settings(tmp_path), lambda _: provider)) as c:
        cid = chat(c)
        events(send(c, cid, "Quanto costa NB-14?"))
        trace = c.get(f"/api/conversations/{cid}/export").json()["events"]
    raw = next(e["payload"]["result"]["data"] for e in trace if e["kind"] == "tool_result")
    assert set(raw) == {"sku", "name", "category", "price_cents", "stock"}
    assert raw["price_cents"] == 74900
    presented = json.loads(provider.contexts[-1][-1]["content"])["data"]
    assert presented["price_eur"] == "749,00 €"


# Quota, credito e autenticazione restano errori HTTP, non arresti per budget del modello.
@pytest.mark.parametrize(
    "status,word", [(401, "Autenticazione"), (402, "credito"), (429, "Limite di richieste")]
)
async def test_http_errors_do_not_become_length(status, word):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(status, text="private response"))
    ) as c:
        with pytest.raises(ProviderError, match=word) as error:
            async for _ in CompatibleProvider(
                Profile("local", "Test", "https://example.org/v1", "test"), c
            ).stream([], 1024):
                pass
        assert error.value.code == "http_error"
        assert "private response" not in str(error.value)
