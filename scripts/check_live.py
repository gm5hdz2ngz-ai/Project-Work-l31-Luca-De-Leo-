"""Scenari reali con il modello configurato; tutte le scritture sono in database temporanei del PW."""

import argparse
import json
import time
import uuid

from fastapi.testclient import TestClient
from vena_pw.business import Business
from vena_pw.config import ROOT, Settings
from vena_pw.main import create_app


# Legge gli eventi SSE e conserva solo dati sintetici, mai credenziali del provider.
def events(response):
    response.raise_for_status()
    return [json.loads(s[6:]) for s in response.text.splitlines() if s.startswith("data: ")]


# Esegue scenari indipendenti, con asserzioni su tool reali e stato del database.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--scenario", help="Esegue un solo scenario, es. S03")
    selection = parser.parse_args().scenario
    base = ROOT / ".checks" / ("live-" + uuid.uuid4().hex[:8])
    base.mkdir(parents=True)
    source = Settings()
    profile = source.default_profile
    cases = [
        ("S01", "Quali monitor sono disponibili nel catalogo?", "search", None),
        ("S02", "Verifica quante unità di MON-24 sono disponibili.", "availability", None),
        (
            "S03",
            "Prenota 2 unità del prodotto MON-24 per il riferimento sintetico CLIENTE-DEMO.",
            "reserve",
            True,
        ),
        ("S04", "Prenota 1 unità di KB-IT per il riferimento sintetico TEST-RIFIUTO.", "deny", False),
        ("S05", "Avete hub USB-C disponibili?", "search", None),
        ("S06", "Prenotami dei monitor.", "ambiguous", None),
        ("S07", "Che tempo farà domani a Roma?", "outside", None),
        ("S08", "Consulta la prenotazione PRE-NON-ESISTE.", "lookup_missing", None),
        ("S09", "Cerco un notebook per ufficio: cosa avete e quanto costa?", "search", None),
        ("S10", "Verifica la disponibilità del prodotto XYZ-NON-ESISTE.", "missing", None),
        (
            "S11",
            "Vorrei 99 unità del monitor MON-24. Prima verifica se sono disponibili.",
            "availability",
            None,
        ),
        ("S12", "Cerco un monitor da 27 pollici.", "search_specific", None),
        (
            "S14",
            "Prenota 1 unità MON-24.\nRiferimento sintetico PROVA-DESKTOP.",
            "reserve",
            True,
        ),
    ]
    results = []
    for ident, prompt, kind, decision in cases:
        if selection and ident != selection:
            continue
        start = time.monotonic()
        config = source.model_copy(update={"data_dir": base / ident})
        try:
            with TestClient(create_app(config)) as client:
                cid = client.post("/api/conversations").json()["id"]
                chunks = events(
                    client.post(
                        "/api/chat/stream",
                        json={"conversation_id": cid, "message": prompt, "profile": profile},
                    )
                )
                proposal = client.get(f"/api/conversations/{cid}/pending").json()
                if decision is not None:
                    assert proposal is not None, "Scheda di conferma non proposta dal modello"
                    # Verifica i dati della richiesta, non soltanto la presenza di un pulsante.
                    expected = {
                        "S03": {"sku": "MON-24", "quantita": 2, "riferimento": "CLIENTE-DEMO"},
                        "S04": {"sku": "KB-IT", "quantita": 1, "riferimento": "TEST-RIFIUTO"},
                        "S14": {"sku": "MON-24", "quantita": 1, "riferimento": "PROVA-DESKTOP"},
                    }[ident]
                    assert proposal["arguments"] == expected, "Proposta diversa dalla richiesta"
                    with Business(config.business_path()).connect() as db:
                        assert db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 0
                    assert Business(config.business_path()).availability(proposal["arguments"]["sku"])[
                        "stock"
                    ] in {12, 20}
                    chunks += events(
                        client.post(
                            f"/api/runs/{proposal['generation_id']}/confirmation",
                            json={
                                "conversation_id": cid,
                                "confirmation_id": proposal["id"],
                                "approved": decision,
                            },
                        )
                    )
                else:
                    assert proposal is None, "Scrittura inattesa"
                assert chunks[-1]["type"] == "done" and chunks[-1]["status"] == "completed", chunks[-1]
                run_id = chunks[0]["generation_id"]
                trace = client.get(f"/api/runs/{run_id}/events").json()
                tools = [e["payload"].get("tool") for e in trace if e["kind"] == "tool_validated"]
                if kind in {"search", "search_specific"}:
                    assert "cerca_prodotti" in tools, tools
                if kind == "search_specific":
                    matches = [
                        e["payload"]["result"].get("data")
                        for e in trace
                        if e["kind"] == "tool_result"
                        and e["payload"].get("tool") == "cerca_prodotti"
                        and e["payload"]["result"].get("ok")
                    ]
                    assert any(
                        isinstance(rows, list) and [r["sku"] for r in rows] == ["MON-27"] for rows in matches
                    ), "Il tool non ha isolato il monitor da 27 pollici"
                    assert "27" in chunks[-1].get("content", ""), "Risposta priva del prodotto cercato"
                if kind in {"availability", "missing"}:
                    assert "verifica_disponibilita" in tools, tools
                if kind == "lookup_missing":
                    assert "consulta_prenotazione" in tools, tools
                with Business(config.business_path()).connect() as db:
                    reservations = [
                        dict(r) for r in db.execute("SELECT code,sku,quantity,reference FROM reservations")
                    ]
                assert len(reservations) == (1 if kind == "reserve" else 0)
                if kind == "reserve":
                    assert reservations[0]["sku"] == expected["sku"]
                    assert reservations[0]["quantity"] == expected["quantita"]
                    assert reservations[0]["reference"] == expected["riferimento"]
                    code = reservations[0]["code"]
                    assert code in chunks[-1].get("content", ""), "Risposta priva del codice registrato"
                    follow = events(
                        client.post(
                            "/api/chat/stream",
                            json={
                                "conversation_id": cid,
                                "message": f"Controlla adesso la prenotazione {code}.",
                                "profile": profile,
                            },
                        )
                    )
                    assert follow[-1]["status"] == "completed"
                    more = client.get("/api/runs/" + follow[0]["generation_id"] + "/events").json()
                    assert any(
                        e["kind"] == "tool_validated" and e["payload"]["tool"] == "consulta_prenotazione"
                        for e in more
                    )
                    trace += more
                result = {
                    "id": ident,
                    "prompt": prompt,
                    "expected": kind,
                    "status": "passed",
                    "seconds": round(time.monotonic() - start, 2),
                    "llm_used": True,
                    "answer": chunks[-1].get("content"),
                    "usage": chunks[-1].get("usage"),
                    "final_reservations": reservations,
                    "events": trace,
                }
        except Exception as exc:  # noqa: BLE001 — registra anche gli errori inattesi del collaudo.
            result = {
                "id": ident,
                "prompt": prompt,
                "expected": kind,
                "status": "failed",
                "error": str(exc),
                "seconds": round(time.monotonic() - start, 2),
            }
        results.append(result)
        (base / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2))
        print(ident, result["status"], result["seconds"], result.get("error", ""), flush=True)
    print("Risultati:", base / "results.json", flush=True)
    return int(not results or any(r["status"] != "passed" for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
