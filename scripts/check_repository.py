"""Controlli locali prima della consegna; non sostituiscono la revisione manuale della pubblicazione."""

import hashlib
import ipaddress
import json
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[1]


# Esamina soltanto i file che Git includerebbe, escludendo dati locali e strumenti di collaudo.
def main():
    raw = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=ROOT
    )
    files = [ROOT / item.decode() for item in raw.split(b"\0") if item]
    issues = []
    private_key = re.compile(r"-{5}BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-{5}")
    ipv4 = re.compile(r"(?<![\w.])(?:[0-9]{1,3}\.){3}[0-9]{1,3}(?![\w.])")
    for file in files:
        relative = str(file.relative_to(ROOT))
        if file.is_symlink():
            issues.append((relative, "collegamento simbolico non previsto nella consegna"))
            continue
        if file.name == ".env" or file.suffix.lower() in {".pem", ".key", ".sqlite3", ".db", ".zip", ".log"}:
            issues.append((relative, "file locale o riservato incluso"))
        if file.suffix.lower() in {".png", ".jpg"}:
            continue
        text = file.read_text(errors="replace")
        if private_key.search(text):
            issues.append((relative, "possibile chiave privata"))
        for candidate in ipv4.findall(text):
            try:
                address = ipaddress.ip_address(candidate)
            except ValueError:
                continue
            # Le versioni dei pacchetti possono avere quattro componenti numeriche: si cercano IP in URL.
            if (
                ("://" + candidate) in text
                and not address.is_loopback
                and (address.is_private or address in ipaddress.ip_network("100.64.0.0/10"))
            ):
                issues.append((relative, "indirizzo infrastrutturale in URL"))
    for candidate in [
        ".env",
        ".local/chat.sqlite3",
        ".checks/result.json",
        "apps/web/node_modules",
        "apps/web/dist/index.html",
    ]:
        result = subprocess.run(["git", "check-ignore", "-q", candidate], cwd=ROOT)
        if result.returncode != 0:
            issues.append((candidate, "esclusione Git mancante"))
    remote = subprocess.check_output(["git", "remote"], cwd=ROOT, text=True).strip()
    result = {
        "files_examined": len(files),
        "issues": issues,
        "remote_configured": bool(remote),
        "scope": "Controllo dei pattern noti e delle esclusioni; non una certificazione di assenza di segreti.",
    }
    manifest = ROOT / "docs/originali.sha256.json"
    if manifest.exists():
        result["originals_present_and_unchanged"] = {
            name: hashlib.sha256((ROOT.parent / name).read_bytes()).hexdigest() == digest
            for name, digest in json.loads(manifest.read_text()).items()
            if (ROOT.parent / name).exists()
        }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return bool(issues)


if __name__ == "__main__":
    raise SystemExit(main())
