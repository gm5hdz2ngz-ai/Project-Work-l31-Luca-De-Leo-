"""Avvio locale unico: FastAPI serve anche la UI compilata; MCP viene gestito dall'harness."""

import argparse
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]


# Avvia solo il progetto universitario su loopback, senza systemd o modifiche a VENA.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8016)
    args = parser.parse_args()
    python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file() or not (ROOT / "apps/web/dist/index.html").is_file():
        raise SystemExit("Eseguire prima: python scripts/install.py")
    env = os.environ.copy()
    env.update(PYTHONPATH=str(ROOT / "apps/api"), PYTHONDONTWRITEBYTECODE="1")
    print(f"Apri http://127.0.0.1:{args.port} — Ctrl+C per chiudere.", flush=True)
    try:
        return subprocess.call(
            [
                str(python),
                "-B",
                "-m",
                "uvicorn",
                "vena_pw.main:create_app",
                "--factory",
                "--host",
                "127.0.0.1",
                "--port",
                str(args.port),
            ],
            cwd=ROOT,
            env=env,
        )
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
