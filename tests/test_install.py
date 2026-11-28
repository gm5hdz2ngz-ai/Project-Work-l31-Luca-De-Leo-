"""Verifiche del selettore di comandi: non simulano un collaudo completo di Windows."""

import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


# Importa l'installer senza eseguire installazioni, subprocess o creazione di ambienti.
def installer():
    spec = importlib.util.spec_from_file_location("pw_installer", ROOT / "scripts/install.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Linux conserva il percorso npm effettivamente trovato senza introdurre una shell.
def test_posix_npm_command(monkeypatch):
    module = installer()
    monkeypatch.setattr(module.shutil, "which", lambda name: "/usr/bin/npm" if name == "npm" else None)
    assert module.npm_command("posix") == ["/usr/bin/npm"]


# Windows separa gli argomenti anche quando Node.js è installato in una cartella con spazi.
def test_windows_npm_entry_with_spaces(tmp_path, monkeypatch):
    module = installer()
    folder = tmp_path / "Program Files" / "nodejs"
    folder.mkdir(parents=True)
    entry = folder / "node_modules/npm/bin/npm-cli.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("")
    paths = {"npm": str(folder / "npm.cmd"), "node": str(folder / "node.exe")}
    monkeypatch.setattr(module.shutil, "which", paths.get)
    assert module.npm_command("nt") == [paths["node"], str(entry)]


# Un wrapper npm altrove non impedisce di trovare l'installazione standard accanto a node.exe.
def test_windows_npm_wrapper(tmp_path, monkeypatch):
    module = installer()
    folder = tmp_path / "node"
    folder.mkdir()
    entry = folder / "node_modules/npm/bin/npm-cli.js"
    entry.parent.mkdir(parents=True)
    entry.write_text("")
    paths = {"npm": str(tmp_path / "shims/npm.cmd"), "node": str(folder / "node.exe")}
    monkeypatch.setattr(module.shutil, "which", paths.get)
    assert module.npm_command("nt") == [paths["node"], str(entry)]


# Un'installazione incompleta viene segnalata prima di creare un ambiente o installare pacchetti.
@pytest.mark.parametrize("paths", [{}, {"npm": "C:/npm.cmd"}, {"npm": "C:/npm.cmd", "node": "C:/node.exe"}])
def test_missing_node_toolchain(monkeypatch, paths):
    module = installer()
    monkeypatch.setattr(module.shutil, "which", paths.get)
    with pytest.raises(SystemExit):
        module.npm_command("nt")
