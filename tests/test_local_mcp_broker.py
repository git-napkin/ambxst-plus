"""Expose isolated local MCP broker fixtures to the standard CI pytest run."""
from pathlib import Path
import sys


LOCAL_MCP_TESTS = Path(__file__).resolve().parents[1] / "integrations" / "local-mcp"
sys.path.insert(0, str(LOCAL_MCP_TESTS))

from test_broker_fixture import BrokerFixtureTests as TestLocalMcpBroker  # noqa: E402,F401
