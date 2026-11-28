"""Server MCP ufficiale su stdio: protocollo su stdout, diagnostica su stderr."""

import argparse
from pathlib import Path
from typing import Annotated, Generic, TypeVar

from mcp.server.fastmcp import FastMCP, Context
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from .business import Business, BusinessError

T = TypeVar("T")


# Descrive i campi effettivi dei prodotti; prezzi interi evitano arrotondamenti monetari.
class Product(BaseModel):
    sku: str
    name: str
    category: str
    price_cents: int
    stock: int


# La prenotazione esiste solo dopo una transazione conclusa: non contiene token di autorizzazione.
class Reservation(BaseModel):
    code: str
    sku: str
    quantity: int
    reference: str
    created_at: str


# Un contratto di output comune rende espliciti esito, dati ed errore per tutti i tool.
class ToolResult(BaseModel, Generic[T]):
    ok: bool
    data: T | None = None
    error: str | None = None


# Costruisce il server su un database esplicito, usabile in isolamento dai test.
def create_server(path: Path):
    business = Business(path)
    server = FastMCP("VENA PMI informatica")
    read = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    # Traduce solo errori previsti del dominio; i guasti inattesi restano errori MCP.
    def result(operation, *args):
        try:
            data = operation(*args)
            if isinstance(data, dict):
                data.pop("approval_id", None)
            return {"ok": True, "data": data, "error": None}
        except BusinessError as exc:
            return {"ok": False, "data": None, "error": str(exc)}

    # Cerca prodotti sintetici: l'harness riceve il catalogo reale dal database tramite MCP.
    @server.tool(annotations=read)
    def cerca_prodotti(
        query: Annotated[str, Field(min_length=1, max_length=100)],
    ) -> ToolResult[list[Product]]:
        """Cerca nel catalogo per nome, categoria o SKU; non modifica dati."""
        return result(business.search, query)

    # Rilegge le scorte prima di proporre un'operazione all'utente.
    @server.tool(annotations=read)
    def verifica_disponibilita(
        sku: Annotated[str, Field(min_length=1, max_length=40)],
    ) -> ToolResult[Product]:
        """Restituisce prodotto, prezzo in centesimi e quantità attualmente disponibile."""
        return result(business.availability, sku)

    # Il modello fornisce i parametri; la capacità di scrittura arriva separatamente dall'harness.
    @server.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False, destructiveHint=False, idempotentHint=True, openWorldHint=False
        )
    )
    def crea_prenotazione(
        sku: Annotated[str, Field(min_length=1, max_length=40)],
        quantita: Annotated[int, Field(ge=1, le=100)],
        riferimento: Annotated[str, Field(min_length=1, max_length=80)],
        ctx: Context,
    ) -> ToolResult[Reservation]:
        """Prenota un prodotto riducendo le scorte. Richiede conferma esplicita per SKU, quantità e riferimento sintetico."""
        meta = ctx.request_context.meta
        authorization = meta.model_dump().get("authorization", {}) if meta else {}
        return result(
            business.reserve, {"sku": sku, "quantita": quantita, "riferimento": riferimento}, authorization
        )

    # Permette di verificare la prenotazione dopo la scrittura, senza alterarla.
    @server.tool(annotations=read)
    def consulta_prenotazione(
        codice: Annotated[str, Field(min_length=1, max_length=40)],
    ) -> ToolResult[Reservation]:
        """Consulta una prenotazione usando il codice PRE restituito dal sistema."""
        return result(business.reservation, codice)

    return server


# Consente anche l'avvio indipendente con un qualsiasi client MCP compatibile con stdio.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--database", type=Path, required=True)
    args = parser.parse_args()
    create_server(args.database).run(transport="stdio")


if __name__ == "__main__":
    main()
