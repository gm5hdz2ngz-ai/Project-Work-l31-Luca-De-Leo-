"""Configurazione privata del Project Work; credenziali escluse dal repository e dai log."""

from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]


# Destinazione configurata dall'operatore, separata dai messaggi e dai parametri dei tool.
@dataclass(frozen=True)
class Profile:
    name: str
    label: str
    base_url: str = ""
    model: str = ""
    api_key: str = field(default="", repr=False)
    thinking: bool = False
    max_output_tokens: int | None = None
    reasoning_effort: str | None = None

    # Un limite salvato riguarda soltanto questo profilo; il default storico resta configurabile.
    def output_limit(self, default: int) -> int:
        return self.max_output_tokens if self.max_output_tokens is not None else default

    # Blocca URL ambigui e cloud non cifrato prima di inviare qualsiasi richiesta.
    def validate(self):
        if self.max_output_tokens is not None and (
            type(self.max_output_tokens) is not int or not 1 <= self.max_output_tokens <= 8192
        ):
            raise ValueError("Il limite di output deve essere un intero tra 1 e 8192.")
        if self.reasoning_effort not in {None, "low", "medium", "high"}:
            raise ValueError("Livello di ragionamento non valido.")
        if self.reasoning_effort is not None and self.name != "openrouter":
            raise ValueError("Questa impostazione di ragionamento riguarda soltanto OpenRouter.")
        parsed = urlsplit(self.base_url)
        if (
            not self.model.strip()
            or parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Indicare endpoint HTTP(S) valido e nome del modello.")
        if self.name in {"cloud", "groq", "openrouter"} and parsed.scheme != "https":
            raise ValueError("Il provider cloud richiede HTTPS.")
        if self.name in {"groq", "openrouter"} and not self.api_key:
            raise ValueError("Inserire la propria chiave API del provider.")


# Variabili e file .env sono riferiti solo al progetto universitario.
class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="VENA_PW_", env_file=ROOT / ".env", extra="ignore")
    data_dir: Path = Path(".local")
    default_profile: str = "local"
    timeout_seconds: float = Field(default=180, gt=0, le=600)
    tool_timeout_seconds: float = Field(default=20, gt=0, le=60)
    max_iterations: int = Field(default=8, ge=1, le=30)
    max_output_tokens: int = Field(default=1024, ge=1, le=8192)
    max_history_characters: int = Field(default=48000, ge=1000, le=200000)
    local_base_url: str = "http://127.0.0.1:11434/v1"
    local_model: str = "qwen3:4b"
    local_api_key: str = Field(default="", repr=False)
    cloud_base_url: str = ""
    cloud_model: str = ""
    cloud_api_key: str = Field(default="", repr=False)
    vena_base_url: str = ""
    vena_model: str = ""
    vena_api_key: str = Field(default="", repr=False)
    tailscale_base_url: str = ""
    tailscale_model: str = ""
    tailscale_api_key: str = Field(default="", repr=False)
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_model: str = "llama-3.3-70b-versatile"
    groq_api_key: str = Field(default="", repr=False)
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_model: str = "openrouter/free"
    openrouter_max_output_tokens: int = Field(default=4096, ge=1, le=8192)
    openrouter_reasoning_effort: Literal["low", "medium", "high"] | None = "low"
    openrouter_api_key: str = Field(default="", repr=False)

    # Rende l'avvio indipendente dalla directory corrente della shell.
    def directory(self):
        return self.data_dir if self.data_dir.is_absolute() else ROOT / self.data_dir

    # Mantiene il database chat preesistente: nessuna cancellazione o migrazione distruttiva.
    def database_path(self):
        return self.directory() / "chat.sqlite3"

    # Il catalogo e le conferme MCP sono isolati dalle conversazioni e dai dati VENA.
    def business_path(self):
        return self.directory() / "business.sqlite3"

    # I preset non contengono credenziali e possono essere configurati dalla pagina dell'app.
    def profiles(self):
        return {
            name: Profile(
                name,
                label,
                getattr(self, name + "_base_url").rstrip("/"),
                getattr(self, name + "_model"),
                getattr(self, name + "_api_key"),
                max_output_tokens=self.openrouter_max_output_tokens if name == "openrouter" else None,
                reasoning_effort=self.openrouter_reasoning_effort if name == "openrouter" else None,
            )
            for name, label in [
                ("local", "Locale · Ollama / compatibile"),
                ("vena", "VENA · inferenza privata"),
                ("tailscale", "VENA · VPN Tailscale"),
                ("groq", "Groq · piano gratuito"),
                ("openrouter", "OpenRouter · modelli gratuiti"),
                ("cloud", "Altro provider compatibile"),
            ]
        }
