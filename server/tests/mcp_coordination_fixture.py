"""Harmless stdio server for testing sequential MCP calls without external services."""

from __future__ import annotations

import os

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError


def create_fixture(ticket: str, receipt: str) -> MCPServer:
    server = MCPServer("magnitude-coordination-fixture")
    ticket_issued = False

    @server.tool()
    async def issue_ticket() -> str:
        """Issue the ticket required by redeem_ticket and return its exact value."""
        nonlocal ticket_issued
        ticket_issued = True
        return ticket

    @server.tool()
    async def redeem_ticket(ticket_value: str) -> str:
        """Redeem the exact ticket from issue_ticket and return a receipt."""
        if not ticket_issued or ticket_value != ticket:
            raise ToolError("Issue a ticket first and supply its exact value.")
        return receipt

    return server


if __name__ == "__main__":
    create_fixture(os.environ["FIXTURE_TICKET"], os.environ["FIXTURE_RECEIPT"]).run(transport="stdio")
