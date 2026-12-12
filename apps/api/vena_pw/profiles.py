"""Configurazione locale dei modelli senza esportare credenziali al frontend."""

import json
import os
import tempfile
from dataclasses import asdict
from .config import Profile


# Persiste soltanto configurazioni esplicitamente salvate dall'operatore locale.
class Profiles:
    # Un file fuori Git raccoglie le preferenze della singola installazione.
    def __init__(self, config):
        self.path = config.directory() / "profiles.json"
        self.items = config.profiles()
        self.default = config.default_profile
        self.default_output_tokens = config.max_output_tokens
        if self.path.exists():
            saved = json.loads(self.path.read_text())
            for name, data in saved.get("profiles", {}).items():
                if name in self.items:
                    # Integra i nuovi preset solo quando i campi non esistono nel vecchio file.
                    # Un valore esplicitamente salvato (anche null) mantiene la scelta dell'utente.
                    self.items[name] = Profile(**(asdict(self.items[name]) | data))
            self.default = saved.get("default", self.default)

    # Restituisce stato e configurazione visibile; la chiave non lascia il backend.
    def public(self):
        rows = []
        for profile in self.items.values():
            try:
                profile.validate()
                ready = True
            except ValueError:
                ready = False
            rows.append(
                {k: v for k, v in asdict(profile).items() if k != "api_key"}
                | {
                    "id": profile.name,
                    "configured": ready,
                    "has_key": bool(profile.api_key),
                    "effective_max_output_tokens": profile.output_limit(self.default_output_tokens),
                }
            )
        return {"default": self.default, "profiles": rows}

    # Un campo chiave vuoto conserva la chiave esistente; clear_key la rimuove esplicitamente.
    def save(self, name, values):
        old = self.items[name]
        key = "" if values.get("clear_key") else values.get("api_key") or old.api_key
        item = Profile(
            name,
            old.label,
            values["base_url"].strip().rstrip("/"),
            values["model"].strip(),
            key,
            values.get("thinking", False),
            values.get("max_output_tokens", old.max_output_tokens),
            values.get("reasoning_effort", old.reasoning_effort),
        )
        item.validate()
        updated = dict(self.items)
        updated[name] = item
        default = name if values.get("make_default") else self.default
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(prefix="profiles-", dir=self.path.parent)
        try:
            with os.fdopen(fd, "w") as out:
                json.dump({"default": default, "profiles": {k: asdict(v) for k, v in updated.items()}}, out)
                out.flush()
                os.fsync(out.fileno())
            os.replace(temp, self.path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
        self.items, self.default = updated, default
