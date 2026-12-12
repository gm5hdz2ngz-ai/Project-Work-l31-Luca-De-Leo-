"""Collaudo browser con modello reale: dati isolati, nessuno screenshot o modifica ai servizi VENA."""

import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import tempfile
from urllib.request import urlopen
import uuid

ROOT = Path(__file__).resolve().parents[1]


# Aspetta l'app avviata dal test e rileva errori prima di aprire il browser.
def wait_ready(url, process):
    for _ in range(80):
        if process.poll() is not None:
            raise RuntimeError("Avvio del processo di prova fallito.")
        try:
            with urlopen(url, timeout=1) as response:
                if response.status == 200:
                    return
        except OSError:
            time.sleep(0.15)
    raise TimeoutError("Applicazione non disponibile.")


# Usa un database nuovo e termina solo il processo creato dalla prova.
def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--tokens-only", action="store_true", help="Verifica i consumi senza prenotazioni.")
    group.add_argument("--profiles-only", action="store_true", help="Verifica UI e profili senza inferenza.")
    args = parser.parse_args()
    browser_script = (
        "tests/profiles.mjs"
        if args.profiles_only
        else "tests/token_usage.mjs"
        if args.tokens_only
        else "tests/browser.mjs"
    )
    # La prova delle impostazioni può coesistere con l'app già aperta per l'inserimento della chiave.
    port = 8019 if args.profiles_only else 8017
    with socket.socket() as check:
        check.bind(("127.0.0.1", port))
    run = ROOT / ".checks" / ("browser-" + uuid.uuid4().hex[:8])
    run.mkdir(parents=True)
    with tempfile.TemporaryDirectory(prefix="vpw-") as browser_tmp:
        env = os.environ.copy()
        env.update(
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONPATH=str(ROOT / "apps/api"),
            VENA_PW_DATA_DIR=str(run / "data"),
            TMPDIR=browser_tmp,
            PW_EVIDENCE_DIR=str(run),
            PW_BASE_URL=f"http://127.0.0.1:{port}",
        )
        with (run / "api.log").open("w") as log:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "uvicorn",
                    "vena_pw.main:create_app",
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
                wait_ready(f"http://127.0.0.1:{port}/api/health", process)
                result = subprocess.run(
                    ["node", browser_script],
                    cwd=ROOT / "apps/web",
                    env=env,
                    text=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    timeout=480,
                )
                (run / "browser.log").write_text(result.stdout)
                print(result.stdout)
                print(json.dumps({"exit_code": result.returncode, "directory": str(run)}))
                return result.returncode
            finally:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
