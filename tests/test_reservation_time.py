"""Orari delle prenotazioni: sola presentazione, senza migrazioni dei dati UTC."""

import copy
import json
from datetime import datetime, timezone
from zoneinfo import ZoneInfo, reset_tzpath

import pytest
from fastapi.testclient import TestClient
from test_chat import Scripted, call, chat, decide, events, send, settings
from vena_pw.business import Business
from vena_pw.harness import Harness
from vena_pw.main import create_app


# Attraversa la stessa funzione che prepara il risultato MCP per il modello della chat.
def presented_time(value, tool="consulta_prenotazione"):
    original = {"ok": True, "data": {"code": "PRE-TEST", "created_at": value}, "error": None}
    before = copy.deepcopy(original)
    state = {"messages": []}
    Harness.feedback(state, call(tool, {"codice": "PRE-TEST"}), original)
    assert original == before
    result = json.loads(state["messages"][-1]["content"])["data"]
    assert result["created_at"] == value
    return result


# Verifica inverno, estate, mezzanotte, salti e ripetizioni dell'ora durante i cambi stagionali.
@pytest.mark.parametrize(
    "value,expected",
    [
        ("2026-12-12 16:10:01", "12/12/2026 17:10:01 CET (Europe/Rome, UTC+01:00)"),
        ("2026-07-12 16:10:01", "12/07/2026 18:10:01 CEST (Europe/Rome, UTC+02:00)"),
        ("2026-12-31 23:30:00", "01/01/2027 00:30:00 CET (Europe/Rome, UTC+01:00)"),
        ("2026-03-29 00:59:59", "29/03/2026 01:59:59 CET (Europe/Rome, UTC+01:00)"),
        ("2026-03-29 01:00:00", "29/03/2026 03:00:00 CEST (Europe/Rome, UTC+02:00)"),
        ("2026-10-25 00:30:00", "25/10/2026 02:30:00 CEST (Europe/Rome, UTC+02:00)"),
        ("2026-10-25 01:30:00", "25/10/2026 02:30:00 CET (Europe/Rome, UTC+01:00)"),
        ("2026-12-12T16:10:01Z", "12/12/2026 17:10:01 CET (Europe/Rome, UTC+01:00)"),
        ("2026-12-12T11:10:01-05:00", "12/12/2026 17:10:01 CET (Europe/Rome, UTC+01:00)"),
    ],
)
def test_italian_reservation_time(value, expected):
    result = presented_time(value)
    assert result["created_at_local"] == expected
    assert result["created_at_utc"].endswith("+00:00")


# Date non interpretabili non provocano errori sul ciclo né vengono sostituite con l'ora corrente.
@pytest.mark.parametrize("value", ["non disponibile", "2026-99-99", "", None])
def test_invalid_timestamp_is_not_invented(value):
    result = presented_time(value)
    assert "created_at_local" not in result and "created_at_utc" not in result


# Il pacchetto dichiarato deve funzionare anche senza le zone del sistema, come su Windows.
def test_timezone_package_without_system_database():
    import zoneinfo

    previous = zoneinfo.TZPATH
    try:
        reset_tzpath(())
        zone = ZoneInfo.no_cache("Europe/Rome")
        local = datetime(2026, 12, 12, 16, tzinfo=timezone.utc).astimezone(zone)
        assert local.hour == 17 and local.tzname() == "CET"
    finally:
        reset_tzpath(previous)


# Creazione e consultazione reali condividono la presentazione; database e contratto MCP restano UTC.
def test_real_mcp_creation_and_lookup_keep_original_time(tmp_path):
    config = settings(tmp_path)
    provider = Scripted(
        [
            [call("crea_prenotazione", {"sku": "MON-24", "quantita": 1, "riferimento": "ORARIO"})],
            "Prenotazione registrata.",
            "Prenotazione consultata.",
        ]
    )
    with TestClient(create_app(config, lambda _: provider)) as c:
        cid = chat(c)
        events(send(c, cid, "Prenota 1 MON-24 per ORARIO"))
        proposal = c.get(f"/api/conversations/{cid}/pending").json()
        events(decide(c, cid, proposal, True))
        raw = Business(config.business_path())
        with raw.connect() as db:
            saved = dict(db.execute("SELECT code,created_at FROM reservations").fetchone())
        code, original = saved["code"], saved["created_at"]
        events(send(c, cid, "Consulta " + code))
        trace = c.get(f"/api/conversations/{cid}/export").json()["events"]
        for tool in ("crea_prenotazione", "consulta_prenotazione"):
            data = next(
                e["payload"]["result"]["data"]
                for e in trace
                if e["kind"] == "tool_result" and e["payload"]["tool"] == tool
            )
            assert data["created_at"] == original
            assert set(data) == {"code", "sku", "quantity", "reference", "created_at"}
        shown = []
        for context in provider.contexts[1:]:
            data = json.loads(context[-1]["content"])["data"]
            assert data["created_at"] == original
            assert "Europe/Rome" in data["created_at_local"]
            shown.append(data["created_at_local"])
        assert shown[0] == shown[1]
        with raw.connect() as db:
            assert (
                db.execute("SELECT created_at FROM reservations WHERE code=?", (code,)).fetchone()[0]
                == original
            )
            assert db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
