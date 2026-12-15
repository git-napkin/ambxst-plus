"""App-owner broker fixture with a synthetic PNG backend; test use only."""
import base64
import binascii
import struct
import sys
import os
import time
import zlib
from pathlib import Path

local_mcp = Path(__file__).resolve().parents[1] / "integrations" / "local-mcp"
sys.path.insert(0, str(local_mcp))

from app_broker import run  # noqa: E402


def _chunk(kind, payload):
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", binascii.crc32(kind + payload) & 0xffffffff))


def fake_png(width=2, height=2):
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    rows = b"".join(b"\0" + b"\x22\x44\x66\xff" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header)
            + _chunk(b"tEXt", b"fixture\0" + b"x" * 50000)
            + _chunk(b"IDAT", zlib.compress(rows)) + _chunk(b"IEND", b""))


class FakeBackend:
    def __init__(self, _target, cancel_check=None):
        self.geometry = (1, "synthetic", 2, 2, 0, 0, 1.0, 0)
        self.identity = (1, 2, 3)
        self.cancel_check = cancel_check

    def check(self):
        if self.cancel_check and self.cancel_check():
            raise InterruptedError("fixture backend cancelled")

    def capture(self):
        marker = os.environ.get("FAKE_CAPTURE_STARTED")
        if marker:
            with open(marker, "w", encoding="utf-8") as stream:
                stream.write("started")
            while not self.cancel_check():
                time.sleep(0.01)
            raise InterruptedError("fixture capture cancelled")
        return {"type": "image", "mimeType": "image/png",
                "data": base64.b64encode(fake_png()).decode("ascii")}


if __name__ == "__main__":
    def fake_click(target, x, y, _cancel_check=None):
        marker = os.environ.get("FAKE_CLICK_DISPATCH")
        if marker:
            import json
            with open(marker, "w", encoding="utf-8") as stream:
                json.dump({"target": target, "x": x, "y": y,
                           "button": "left", "count": 1}, stream)

    arguments = sys.argv[1:]
    socket_path = arguments[1] if arguments[:1] == ["--socket"] else arguments[0]
    run(socket_path, capture_backend_factory=FakeBackend, click_dispatcher=fake_click)
