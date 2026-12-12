"""Adattamento del proxy streaming di vena_inference/manager/main.py.
Il contratto interno separa token e risultato terminale. Nessun fallback invia dati a un altro provider.
"""

import json
import re
from collections.abc import AsyncIterator
from typing import Protocol

import httpx

from .config import Profile
from .usage import normalize_usage


# Errore con codice controllato: gli errori HTTP grezzi possono contenere URL o informazioni riservate.
class ProviderError(Exception):
    # Collega il codice tecnico a un messaggio mostrabile nel debug.
    def __init__(self, code: str, message: str):
        self.code = code
        super().__init__(message)


# Contratto sostituibile per provider reali e per il sostituti isolati usati esclusivamente nei test.
class Provider(Protocol):
    # Emette token e un solo evento terminale, lasciando il controllo del flusso al servizio chat.
    def stream(
        self, messages: list[dict], max_tokens: int, tools: list[dict] | None = None
    ) -> AsyncIterator[dict]: ...


# Usa l'endpoint Chat Completions di server locali, cloud compatibili e vLLM raggiungibile via VPN.
class CompatibleProvider:
    # Il client HTTP è iniettato dall'applicazione: connessioni riutilizzabili e trasporto simulabile nei test.
    def __init__(self, profile: Profile, client: httpx.AsyncClient):
        profile.validate()
        self.profile, self.client = profile, client

    # Legge anche il frame dei consumi successivo a finish_reason e riconosce interruzioni e tool inattesi.
    async def stream(self, messages, max_tokens, tools=None):
        headers = {"Authorization": f"Bearer {self.profile.api_key}"} if self.profile.api_key else {}
        body = {
            "model": self.profile.model,
            "messages": messages,
            "stream": True,
            "max_tokens": max_tokens,
            "stream_options": {"include_usage": True},
        }
        if tools:
            body.update(tools=tools, tool_choice="auto")
        if self.profile.name in {"local", "vena", "tailscale"}:
            body["chat_template_kwargs"] = {"enable_thinking": self.profile.thinking}
        # I parametri proprietari sono inviati solo all'adattatore del profilo selezionato.
        if self.profile.name == "openrouter" and self.profile.reasoning_effort is not None:
            body["reasoning"] = {"effort": self.profile.reasoning_effort}
        usage, finish_reason, ended = None, None, False
        metadata = {}
        calls = {}
        total_bytes = 0
        try:
            async with self.client.stream(
                "POST", self.profile.base_url + "/chat/completions", json=body, headers=headers
            ) as response:
                if response.status_code >= 400:
                    messages = {
                        401: "Autenticazione rifiutata dal provider (HTTP 401). Controllare la chiave API.",
                        402: "Il provider richiede credito disponibile (HTTP 402).",
                        429: "Limite di richieste o token del provider raggiunto (HTTP 429). Riprovare più tardi.",
                    }
                    raise ProviderError(
                        "http_error",
                        messages.get(
                            response.status_code, f"Il modello ha restituito HTTP {response.status_code}."
                        ),
                    )
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    raw = line[5:].strip()
                    if not raw:
                        continue
                    if raw == "[DONE]":
                        ended = True
                        break
                    try:
                        event = json.loads(raw)
                    except ValueError as exc:
                        raise ProviderError(
                            "invalid_stream", "Il modello ha inviato un evento non valido."
                        ) from exc
                    if not isinstance(event, dict) or event.get("error"):
                        raise ProviderError(
                            "provider_error", "Il modello ha segnalato un errore nello stream."
                        )
                    # I frame sono fotografie cumulative della singola chiamata, non incrementi.
                    # Un frame vuoto finale non cancella consumi validi già ricevuti.
                    # Conserva solo metadati tecnici: mai il testo del ragionamento o risposte grezze.
                    for source, target in (("model", "model"), ("id", "request_id")):
                        value = event.get(source)
                        if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9._:/-]{1,256}", value):
                            metadata[target] = value
                    raw_usage = event.get("usage")
                    details = (
                        raw_usage.get("completion_tokens_details") if isinstance(raw_usage, dict) else None
                    )
                    reasoning = details.get("reasoning_tokens") if isinstance(details, dict) else None
                    if type(reasoning) is int and reasoning >= 0:
                        metadata["reasoning_tokens"] = reasoning
                    measured = normalize_usage(event.get("usage"))
                    if measured is not None:
                        usage = measured
                    choices = event.get("choices") or []
                    if not choices:
                        continue
                    if not isinstance(choices, list) or not isinstance(choices[0], dict):
                        raise ProviderError("invalid_stream", "Formato delle scelte del modello non valido.")
                    choice = choices[0]
                    native = choice.get("native_finish_reason")
                    if isinstance(native, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", native):
                        metadata["native_finish_reason"] = native
                    delta = choice.get("delta") or {}
                    if not isinstance(delta, dict):
                        raise ProviderError("invalid_stream", "Formato del messaggio del modello non valido.")
                    for part in delta.get("tool_calls") or []:
                        index = part.get("index")
                        if type(index) is not int or index < 0 or index > 7:
                            raise ProviderError("invalid_tools", "Numero o indice dei tool non valido.")
                        call = calls.setdefault(
                            index, {"id": "", "type": "function", "function": {"name": "", "arguments": ""}}
                        )
                        if part.get("id"):
                            call["id"] += part["id"]
                        for key in ["name", "arguments"]:
                            value = (part.get("function") or {}).get(key)
                            if value:
                                call["function"][key] += value
                        total_bytes += len(json.dumps(part))
                        if total_bytes > 64000:
                            raise ProviderError("invalid_tools", "Parametri degli strumenti troppo grandi.")
                    token = delta.get("content")
                    if isinstance(token, str) and token:
                        yield {"type": "token", "text": token}
                    if choice.get("finish_reason"):
                        finish_reason = choice["finish_reason"]
        except httpx.TimeoutException as exc:
            raise ProviderError("timeout", "Tempo massimo di risposta del modello superato.") from exc
        except httpx.RequestError as exc:
            raise ProviderError(
                "connection_error", "Impossibile raggiungere il modello configurato."
            ) from exc
        if not ended or not finish_reason:
            raise ProviderError("incomplete_stream", "Connessione terminata senza una risposta completa.")
        if calls and finish_reason != "tool_calls":
            raise ProviderError(
                "incomplete_tools", "Chiamata strumento incompleta: nessuna operazione eseguita."
            )
        if finish_reason == "tool_calls" and (
            not calls or any(not c["id"] or not c["function"]["name"] for c in calls.values())
        ):
            raise ProviderError("invalid_tools", "Chiamata strumento priva di identità.")
        yield {
            "type": "result",
            "finish_reason": finish_reason,
            "usage": usage,
            "provider_metadata": metadata,
            "tool_calls": [calls[k] for k in sorted(calls)],
        }
