"""Short-timeout app broker fixture used only by offline tests."""
from pathlib import Path
import sys

local_mcp = Path(__file__).resolve().parents[1] / "integrations" / "local-mcp"
sys.path.insert(0, str(local_mcp))

from app_broker import run  # noqa: E402

run(sys.argv[1], approval_seconds=0.1)
