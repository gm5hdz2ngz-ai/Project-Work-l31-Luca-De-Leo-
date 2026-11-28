"""Catalogo sintetico e prenotazioni: SQLite transazionale, condiviso con il server MCP."""

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


# Ordina le chiavi JSON per confrontare i parametri con quelli confermati.
def canonical(arguments):
    return json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


# Errore di dominio presentabile al modello, distinto da guasti interni o di trasporto.
class BusinessError(Exception):
    pass


# Incapsula il piccolo sistema informativo della PMI, senza accessi a dati esterni.
class Business:
    # Al riavvio aggiunge solo i prodotti mancanti, senza azzerare le scorte.
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS products (
                    sku TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
                    price_cents INTEGER NOT NULL CHECK(price_cents >= 0),
                    stock INTEGER NOT NULL CHECK(stock >= 0));
                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY, digest TEXT NOT NULL, arguments TEXT NOT NULL,
                    expires REAL NOT NULL, used INTEGER NOT NULL DEFAULT 0 CHECK(used IN (0,1)));
                CREATE TABLE IF NOT EXISTS reservations (
                    code TEXT PRIMARY KEY, approval_id TEXT UNIQUE NOT NULL REFERENCES approvals(id),
                    sku TEXT NOT NULL REFERENCES products(sku), quantity INTEGER NOT NULL CHECK(quantity > 0),
                    reference TEXT NOT NULL, created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP);
            """)
            db.executemany(
                "INSERT OR IGNORE INTO products VALUES (?,?,?,?,?)",
                [
                    ("MON-24", "Monitor IPS 24 pollici", "Monitor", 14900, 12),
                    ("MON-27", "Monitor IPS 27 pollici", "Monitor", 22900, 6),
                    ("NB-14", "Notebook 14 pollici 16 GB RAM 512 GB SSD", "Notebook", 74900, 4),
                    ("KB-IT", "Tastiera italiana USB", "Accessori", 2500, 20),
                    ("MOUSE-W", "Mouse wireless", "Accessori", 1900, 30),
                    ("SSD-1T", "SSD NVMe 1 TB", "Archiviazione", 8900, 8),
                    ("HUB-USBC", "Hub USB-C 7 porte", "Accessori", 4900, 0),
                    ("WEBCAM-HD", "Webcam Full HD", "Accessori", 3900, 9),
                ],
            )

    # Usa connessioni brevi e vincoli attivi; il timeout evita attese indefinite sui lock.
    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    # Combina le parole della ricerca: ogni termine deve comparire in nome, SKU o categoria.
    # I valori restano parametri SQL; %, _ e backslash vengono cercati come caratteri letterali.
    def search(self, query):
        # Elimina le parole duplicate mantenendo l’ordine della ricerca.
        terms = list(dict.fromkeys(query.split()))
        if not terms:
            return []
        condition = "(name LIKE ? ESCAPE '\\' OR sku LIKE ? ESCAPE '\\' OR category LIKE ? ESCAPE '\\')"
        parameters = []
        for term in terms:
            pattern = "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            parameters.extend([pattern, pattern, pattern])
        # Varia soltanto il numero di condizioni costanti, mai il testo SQL con contenuti dell'utente.
        sql = (
            "SELECT * FROM products WHERE "
            + " AND ".join([condition] * len(terms))
            + " ORDER BY sku LIMIT 20"
        )
        with self.connect() as db:
            return [dict(row) for row in db.execute(sql, parameters)]

    # Espone la disponibilità corrente: non viene dedotta dal modello o dalla cronologia.
    def availability(self, sku):
        with self.connect() as db:
            row = db.execute("SELECT * FROM products WHERE sku=?", (sku,)).fetchone()
            if not row:
                raise BusinessError("Prodotto non trovato.")
            return dict(row)

    # Crea una capacità temporanea solo dopo il clic di conferma gestito dall'harness.
    def authorize(self, arguments):
        token = secrets.token_urlsafe(32)
        identifier = secrets.token_hex(16)
        with self.connect() as db:
            db.execute(
                "INSERT INTO approvals(id,digest,arguments,expires) VALUES (?,?,?,?)",
                (
                    identifier,
                    hashlib.sha256(token.encode()).hexdigest(),
                    canonical(arguments),
                    time.time() + 120,
                ),
            )
        return {"id": identifier, "token": token}

    # Controlla conferma e scorte nella stessa transazione, evitando doppie prenotazioni.
    def reserve(self, arguments, authorization):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            approval = db.execute(
                "SELECT * FROM approvals WHERE id=?", (authorization.get("id", ""),)
            ).fetchone()
            digest = hashlib.sha256(str(authorization.get("token", "")).encode()).hexdigest()
            if (
                not approval
                or not secrets.compare_digest(approval["digest"], digest)
                or approval["arguments"] != canonical(arguments)
            ):
                raise BusinessError("Conferma esplicita assente o non corrispondente ai parametri.")
            existing = db.execute(
                "SELECT * FROM reservations WHERE approval_id=?", (approval["id"],)
            ).fetchone()
            if existing:
                return dict(existing)
            if approval["expires"] < time.time() or approval["used"]:
                raise BusinessError("Conferma scaduta o già utilizzata.")
            changed = db.execute(
                "UPDATE products SET stock=stock-? WHERE sku=? AND stock>=?",
                (arguments["quantita"], arguments["sku"], arguments["quantita"]),
            ).rowcount
            if changed != 1:
                raise BusinessError(
                    "Prodotto non disponibile nella quantità richiesta; nessuna prenotazione creata."
                )
            code = "PRE-" + secrets.token_hex(6).upper()
            db.execute(
                "INSERT INTO reservations(code,approval_id,sku,quantity,reference) VALUES (?,?,?,?,?)",
                (code, approval["id"], arguments["sku"], arguments["quantita"], arguments["riferimento"]),
            )
            db.execute("UPDATE approvals SET used=1 WHERE id=?", (approval["id"],))
            return dict(db.execute("SELECT * FROM reservations WHERE code=?", (code,)).fetchone())

    # Ricerca una prenotazione con il codice generato dal sistema, senza elencare dati di altri utenti.
    def reservation(self, code):
        with self.connect() as db:
            row = db.execute(
                "SELECT code,sku,quantity,reference,created_at FROM reservations WHERE code=?", (code,)
            ).fetchone()
            if not row:
                raise BusinessError("Prenotazione non trovata.")
            return dict(row)
