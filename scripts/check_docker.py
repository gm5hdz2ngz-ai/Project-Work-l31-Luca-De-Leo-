"""Collauda un progetto Compose isolato: nessun container o volume di VENA viene modificato."""

import argparse
import json
from pathlib import Path
import socket
import subprocess
import uuid

ROOT = Path(__file__).resolve().parents[1]


# Usa il parser Compose reale e poi isola porta, configurazione e nomi delle risorse di prova.
def prepare(directory, project, port):
    empty = directory / "empty.env"
    empty.write_text("# Nessuna configurazione personale nei test Docker.\n")
    raw = subprocess.check_output(
        [
            "docker",
            "compose",
            "--env-file",
            str(empty),
            "-p",
            project,
            "-f",
            str(ROOT / "compose.yaml"),
            "config",
            "--format",
            "json",
        ],
        text=True,
    )
    config = json.loads(raw)
    app = config["services"]["app"]
    app.pop("env_file", None)
    app["environment"] = {
        "VENA_PW_DATA_DIR": "/data",
        "VENA_PW_DEFAULT_PROFILE": "local",
        "VENA_PW_LOCAL_BASE_URL": "http://127.0.0.1:9/v1",
        "VENA_PW_LOCAL_MODEL": "test-only",
    }
    app["ports"] = [{"target": 8016, "published": str(port), "host_ip": "127.0.0.1", "protocol": "tcp"}]
    app["restart"] = "no"
    target = directory / "compose.test.json"
    target.write_text(json.dumps(config, indent=2))
    return target


# Esegue il collaudo senza richiedere GPU o invocare provider LLM esterni.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sudo", action="store_true", help="Usa sudo interattivo per i soli comandi Docker")
    args = parser.parse_args()
    project = "vena-pw-check-" + uuid.uuid4().hex[:10]
    directory = ROOT / ".checks" / project
    directory.mkdir(parents=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    config = prepare(directory, project, port)
    prefix = ["sudo"] if args.sudo else []
    compose = [*prefix, "docker", "compose", "-p", project, "-f", str(config)]
    report = {"project": project, "port": port, "status": "started", "external_llm_used": False}

    # Salva le evidenze tecniche nel PW, senza redigere la relazione o acquisire screenshot.
    def save():
        (directory / "result.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n")

    save()
    started = False
    try:
        subprocess.run([*prefix, "docker", "info", "--format", "{{.ServerVersion}}"], check=True)
        started = True
        subprocess.run([*compose, "up", "-d", "--build", "--wait", "--wait-timeout", "120"], check=True)
        first = r"""
import asyncio,json,os,urllib.request
from pathlib import Path
from vena_pw.mcp_client import connect
from vena_pw.business import Business
assert os.getuid()==10001
assert not Path('/app/.env').exists() and not Path('/app/.env.docker').exists()
assert not Path('/app/apps/web/node_modules').exists()
with urllib.request.urlopen('http://127.0.0.1:8016/api/health') as r: assert json.load(r)['mcp_implemented']
with urllib.request.urlopen('http://127.0.0.1:8016/') as r: assert r.status==200
request=urllib.request.Request('http://127.0.0.1:8016/api/conversations',method='POST')
with urllib.request.urlopen(request) as r: conversation=json.load(r)['id']
async def check():
    path=Path('/data/business.sqlite3')
    async with connect(path) as client:
        assert len((await client.list_tools()).tools)==4
        arguments={'sku':'MON-24','quantita':1,'riferimento':'DOCKER-TEST'}
        denied=await client.call_tool('crea_prenotazione',arguments)
        assert denied.structuredContent['ok'] is False
        grant=Business(path).authorize(arguments)
        result=await client.call_tool('crea_prenotazione',arguments,meta={'authorization':grant})
        assert result.structuredContent['ok'] is True
        return result.structuredContent['data']['code']
code=asyncio.run(check())
print(json.dumps({'conversation':conversation,'reservation':code,'uid':os.getuid()}))
"""
        result = subprocess.run(
            [*compose, "exec", "-T", "app", "python", "-"],
            input=first,
            text=True,
            stdout=subprocess.PIPE,
            check=True,
        )
        data = json.loads(result.stdout.strip().splitlines()[-1])
        report["initial_checks"] = data
        subprocess.run([*compose, "restart", "app"], check=True)
        subprocess.run([*compose, "up", "-d", "--wait", "--wait-timeout", "120"], check=True)
        second = r"""
import json,sys,urllib.request
from pathlib import Path
from vena_pw.business import Business
state=json.loads(sys.argv[1])
with urllib.request.urlopen('http://127.0.0.1:8016/api/conversations') as r:
    assert any(c['id']==state['conversation'] for c in json.load(r))
b=Business(Path('/data/business.sqlite3'))
assert b.reservation(state['reservation'])['quantity']==1
assert b.availability('MON-24')['stock']==11
print('Persistenza verificata dopo riavvio del solo container di prova.')
"""
        subprocess.run(
            [*compose, "exec", "-T", "app", "python", "-", json.dumps(data)],
            input=second,
            text=True,
            check=True,
        )
        report.update(
            status="passed",
            checks=[
                "build",
                "non-root",
                "HTTP e frontend",
                "MCP reale",
                "rifiuto senza conferma",
                "prenotazione autorizzata",
                "persistenza dopo riavvio",
            ],
        )
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        report.update(status="failed", error=str(exc))
    finally:
        if started:
            # down è limitato al nome casuale del collaudo e conserva il volume per l'ispezione.
            result = subprocess.run([*compose, "down"], check=False)
            report["cleanup_exit_code"] = result.returncode
        save()
        print("Esito e configurazione di prova:", directory, flush=True)
        print("Il volume sintetico di prova è conservato; nessun volume preesistente è rimosso.", flush=True)
    return int(report['status'] != 'passed' or report.get('cleanup_exit_code', 0) != 0)


if __name__ == "__main__":
    raise SystemExit(main())
