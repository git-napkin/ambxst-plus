"""External MCP stdio client fixture with an explicitly fake capture backend."""
from pathlib import Path
import sys

local_mcp = Path(__file__).resolve().parents[1] / "integrations" / "local-mcp"
sys.path.insert(0, str(local_mcp))

from server import ConsentClient, Server  # noqa: E402


socket_path = sys.argv[1]
server = Server(capture=True, app_consent_client=ConsentClient(socket_path))
server.serve(sys.stdin, sys.stdout)
