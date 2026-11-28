"""Client MCP reale: inizializzazione, discovery e chiamate tramite processo stdio dedicato."""

import os
import sys
from pathlib import Path
from contextlib import asynccontextmanager
from datetime import timedelta

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


# Il processo MCP riceve solo variabili necessarie: non eredita le chiavi dei provider cloud.
@asynccontextmanager
async def connect(database, timeout=20):
    env = {key: os.environ[key] for key in ["PATH", "SYSTEMROOT", "WINDIR"] if key in os.environ}
    env.update({"PYTHONPATH": str(Path(__file__).resolve().parents[1]), "PYTHONDONTWRITEBYTECODE": "1"})
    params = StdioServerParameters(
        command=sys.executable, args=["-B", "-m", "vena_pw.mcp_server", "--database", str(database)], env=env
    )
    async with stdio_client(params) as streams:
        async with ClientSession(*streams, read_timeout_seconds=timedelta(seconds=timeout)) as session:
            await session.initialize()
            yield session
