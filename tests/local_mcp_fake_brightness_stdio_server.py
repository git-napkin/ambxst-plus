"""Offline stdio MCP client fixture for the app-consent brightness tool."""
from pathlib import Path
import sys

local_mcp = Path(__file__).resolve().parents[1] / "integrations" / "local-mcp"
sys.path.insert(0, str(local_mcp))

from server import ConsentClient, Server  # noqa: E402


server = Server(app_consent_client=ConsentClient(sys.argv[1]))
server.serve(sys.stdin, sys.stdout)
