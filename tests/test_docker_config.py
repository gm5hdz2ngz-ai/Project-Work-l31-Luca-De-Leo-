"""Verifica il Compose con il parser Docker reale, senza accesso al daemon o installazioni."""

import importlib.util
import shutil
from pathlib import Path
import json
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[1]
pytestmark = pytest.mark.skipif(shutil.which("docker") is None, reason="CLI Docker non installata")


# Il profilo normale pubblica soltanto su loopback e conserva i dati in un volume dedicato.
def test_compose_persistence_and_local_binding(tmp_path):
    env = tmp_path / "empty.env"
    env.write_text("")
    raw = subprocess.check_output(
        [
            "docker",
            "compose",
            "--env-file",
            str(env),
            "-p",
            "pw-config-test",
            "-f",
            str(ROOT / "compose.yaml"),
            "config",
            "--format",
            "json",
        ],
        text=True,
    )
    data = json.loads(raw)
    app = data["services"]["app"]
    assert app["ports"][0]["host_ip"] == "127.0.0.1"
    assert app["ports"][0]["target"] == 8016
    assert app["volumes"] == [{"type": "volume", "source": "vena-data", "target": "/data", "volume": {}}]
    assert app["environment"]["VENA_PW_DATA_DIR"] == "/data"
    assert app["read_only"] is True and app["init"] is True
    assert "privileged" not in app and "network_mode" not in app


# La configurazione del collaudo non eredita servizi, bind mount o credenziali personali.
def test_docker_check_configuration_is_isolated(tmp_path):
    spec = importlib.util.spec_from_file_location("check_docker", ROOT / "scripts/check_docker.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    target = module.prepare(tmp_path, "vena-pw-check-fixture", 18018)
    data = json.loads(target.read_text())
    app = data["services"]["app"]
    assert list(data["services"]) == ["app"]
    assert app["environment"]["VENA_PW_LOCAL_BASE_URL"] == "http://127.0.0.1:9/v1"
    assert all("KEY" not in key for key in app["environment"])
    assert app["ports"][0]["published"] == "18018" and app["restart"] == "no"
    assert data["volumes"]["vena-data"]["name"] == "vena-pw-check-fixture_vena-data"
    assert not any(v["type"] == "bind" for v in app["volumes"])
