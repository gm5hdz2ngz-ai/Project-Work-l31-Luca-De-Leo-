"""Server riservato al test: annuncia cerca_prodotti e lo rimuove prima della chiamata."""

import sys
from pathlib import Path

from mcp.server.fastmcp import FastMCP
from vena_pw.mcp_server import create_server


# Il cambio resta nel processo del test; non modifica SDK, sorgenti o servizi installati.
def main():
    original = FastMCP.list_tools

    # Restituisce il catalogo precedente alla rimozione per riprodurre il guasto tra discovery e uso.
    async def list_then_remove(self):
        catalog = await original(self)
        if any(tool.name == "cerca_prodotti" for tool in catalog):
            self.remove_tool("cerca_prodotti")
        return catalog

    FastMCP.list_tools = list_then_remove
    create_server(Path(sys.argv[1])).run(transport="stdio")


if __name__ == "__main__":
    main()
