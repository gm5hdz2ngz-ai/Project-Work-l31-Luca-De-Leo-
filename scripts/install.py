"""Installa il solo Project Work in .venv e compila la UI: nessun servizio di sistema viene modificato."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]


# Esegue comandi espliciti, interrompendo l'installazione al primo errore.
def run(args, cwd=ROOT):
    subprocess.run(args, cwd=cwd, check=True)


# Su Windows npm è uno script .cmd: avvia il suo entry point con node.exe,
# evitando il passaggio attraverso cmd.exe e i problemi con percorsi contenenti spazi.
def npm_command(platform=None):
    npm = shutil.which("npm")
    if not npm:
        raise SystemExit("Installare Node.js 22 LTS (con npm), poi ripetere il comando.")
    if (platform or os.name) != "nt":
        return [npm]
    node = shutil.which("node")
    if not node:
        raise SystemExit("node.exe non è disponibile nel PATH. Reinstallare Node.js e riaprire il terminale.")
    for folder in [Path(npm).resolve().parent, Path(node).resolve().parent]:
        entry = folder / "node_modules" / "npm" / "bin" / "npm-cli.js"
        if entry.is_file():
            return [node, str(entry)]
    raise SystemExit("npm-cli.js non trovato: usare l’installazione standard di Node.js con npm incluso.")


# Prepara dipendenze riproducibili senza sudo, chiavi cloud o download automatico di modelli.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dev", action="store_true", help="Include gli strumenti per eseguire i test")
    args = parser.parse_args()
    if sys.version_info < (3, 11):
        raise SystemExit("È richiesto Python 3.11 o superiore.")
    npm = npm_command()
    environment = ROOT / ".venv"
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.exists():
        venv.EnvBuilder(with_pip=True).create(environment)
    # Evita che npm modifichi dipendenze collegate da un altro progetto durante lo sviluppo locale.
    modules = ROOT / "apps/web/node_modules"
    if modules.is_symlink():
        raise SystemExit(
            "node_modules è un collegamento esterno: usare una copia pulita del repository per installare."
        )
    run([str(python), "-m", "pip", "install", "-r", "requirements.lock"])
    if args.dev:
        run([str(python), "-m", "pip", "install", "-r", "requirements-dev.txt"])
    run([*npm, "ci", "--no-audit", "--no-fund"], ROOT / "apps/web")
    run([*npm, "run", "build"], ROOT / "apps/web")
    print("Installazione completata. Avvio: python scripts/run.py")


if __name__ == "__main__":
    main()
