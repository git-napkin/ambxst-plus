"""External MCP stdio client fixture with an explicitly fake capture backend."""
import base64
import json
import os
from pathlib import Path
import sys

local_mcp = Path(__file__).resolve().parents[1] / "integrations" / "local-mcp"
sys.path.insert(0, str(local_mcp))

from server import ConsentClient, Server  # noqa: E402


class FakeCapture:
    def capture(self, output):
        return {
            "type": "image",
            "mimeType": "image/png",
            "data": base64.b64encode(("fake:" + output).encode()).decode(),
        }


socket_path = sys.argv[1]
server = Server(capture=True, app_consent_client=ConsentClient(socket_path),
                app_capture_backend=FakeCapture())
server.serve(sys.stdin, sys.stdout)
