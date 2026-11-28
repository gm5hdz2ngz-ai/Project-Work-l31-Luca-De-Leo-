"""Fotografa conversazioni di collaudo già eseguite, usando copie isolate dei soli database di prova."""

import argparse
import hashlib
import json
import os
import socket
import sqlite3
import subprocess
import sys
import uuid
from contextlib import closing
from pathlib import Path

from smoke_browser import wait_ready

ROOT = Path(__file__).resolve().parents[1]


# Il server di consultazione non legge .env e non dispone di un endpoint LLM utilizzabile.
def evidence_app():
    from vena_pw.config import Settings
    from vena_pw.main import create_app

    profile = os.environ["PW_EVIDENCE_PROFILE"]
    config = Settings(
        _env_file=None,
        data_dir=Path(os.environ["PW_EVIDENCE_DATA"]),
        default_profile=profile,
        **{
            f"{profile}_base_url": "http://127.0.0.1:9/v1",
            f"{profile}_model": os.environ["PW_EVIDENCE_MODEL"],
        },
    )
    return create_app(config)


# Usa il backup SQLite in lettura: i database originali del collaudo rimangono intatti.
def copy_database(source, destination):
    with (
        closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(destination)) as dst,
    ):
        src.backup(dst)


# Avvia solo processi temporanei e raccoglie schermate e log senza ripetere chiamate al modello.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--chrome", required=True)
    args = parser.parse_args()
    entries = json.loads(args.manifest.read_text())
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    work = ROOT / ".checks" / ("capture-" + uuid.uuid4().hex[:8])
    work.mkdir()
    collected = []
    for entry in entries:
        ident = entry["id"]
        if not ident.isalnum():
            raise ValueError("Identificativo scenario non valido")
        source = (ROOT / entry["data_dir"]).resolve()
        if not source.is_relative_to((ROOT / ".checks").resolve()):
            raise ValueError("Sono ammessi soltanto database di collaudo dentro .checks")
        data = work / ident
        data.mkdir()
        for filename in ["chat.sqlite3", "business.sqlite3"]:
            copy_database(source / filename, data / filename)
        with sqlite3.connect(data / "chat.sqlite3") as db:
            if db.execute("SELECT count(*) FROM generations WHERE status='running'").fetchone()[0]:
                raise ValueError("La prova selezionata è ancora in corso")
            profile, model = db.execute(
                "SELECT profile,model_name FROM generations ORDER BY created_at DESC LIMIT 1"
            ).fetchone()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        env = {
            key: os.environ[key]
            for key in ["PATH", "HOME", "SYSTEMROOT", "WINDIR", "DISPLAY", "XAUTHORITY"]
            if key in os.environ
        }
        env.update(
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONPATH=os.pathsep.join([str(ROOT / "apps/api"), str(ROOT / "scripts")]),
            PW_EVIDENCE_DATA=str(data),
            PW_EVIDENCE_PROFILE=profile,
            PW_EVIDENCE_MODEL=model or "modello-di-prova",
        )
        base = f"http://127.0.0.1:{port}"
        with (work / f"{ident}.log").open("w") as log:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "uvicorn",
                    "capture_evidence:evidence_app",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                ],
                cwd=ROOT,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
            try:
                wait_ready(base + "/api/health", process)
                subprocess.run(
                    [
                        "node",
                        "apps/web/tests/capture_evidence.mjs",
                        base,
                        entry["conversation_id"],
                        str(output / ident),
                        args.chrome,
                    ],
                    cwd=ROOT,
                    env=env,
                    check=True,
                    timeout=60,
                )
            finally:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        exported = json.loads((output / f"{ident}.json").read_text())
        with sqlite3.connect(data / "business.sqlite3") as db:
            db.row_factory = sqlite3.Row
            final = {
                "stock": {row["sku"]: row["stock"] for row in db.execute("SELECT sku,stock FROM products")},
                "reservations": [
                    dict(row) for row in db.execute("SELECT code,sku,quantity,reference FROM reservations")
                ],
            }
        record = {key: value for key, value in entry.items() if key not in {"data_dir", "conversation_id"}}
        record.update(
            screenshot_mode="Schermate della UI sulla cronologia persistita della prova, senza nuove inferenze",
            logs=f"{ident}.json",
            screenshots=[f"{ident}-chat.png", f"{ident}-debug.png"],
            final_data=final,
            usage=(
                [
                    {key: run.get(key) for key in ["prompt_tokens", "completion_tokens"]}
                    for run in exported["runs"]
                ]
                if entry["llm_used"]
                else None
            ),
            usage_note=(
                "Consumi restituiti dal provider; null significa non disponibile"
                if entry["llm_used"]
                else "Nessun LLM reale: i numeri eventualmente presenti nei log sono valori del provider di test"
            ),
        )
        exported["evidence_note"] = {
            "llm_used": entry["llm_used"],
            "usage_note": record["usage_note"],
            "screenshot_mode": record["screenshot_mode"],
        }
        (output / f"{ident}.json").write_text(json.dumps(exported, ensure_ascii=False, indent=2))
        collected.append(record)
        (output / "scenari.json").write_text(json.dumps(collected, ensure_ascii=False, indent=2))
        print(ident, "schermate e log acquisiti", flush=True)
    hashes = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(output.iterdir())
        if path.is_file()
    }
    (output / "sha256.json").write_text(json.dumps(hashes, indent=2))
    print("Evidenze:", output)


if __name__ == "__main__":
    main()
