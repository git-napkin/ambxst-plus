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

_last_backend = None
_cursor_position = None


def _chunk(kind, payload):
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", binascii.crc32(kind + payload) & 0xffffffff))


def fake_png(width=2, height=2, pixel=b"\x22\x44\x66\xff"):
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    rows = b"".join(b"\0" + pixel * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", header)
            + _chunk(b"tEXt", b"fixture\0" + b"x" * 50000)
            + _chunk(b"IDAT", zlib.compress(rows)) + _chunk(b"IEND", b""))


class FakeBackend:
    def __init__(self, _target, cancel_check=None):
        global _last_backend
        self.geometry = (1, "synthetic", 2, 2, 0, 0, 1.0, 0)
        self.identity = (1, 2, 3)
        self.cancel_check = cancel_check
        _last_backend = self

    def check(self):
        if self.cancel_check and self.cancel_check():
            raise InterruptedError("fixture backend cancelled")

    def _overlay_mapped(self):
        overlay_file = os.environ.get("FAKE_CAPTURE_OVERLAY_FILE")
        return (os.environ.get("FAKE_CAPTURE_OVERLAY") == "1"
                or (overlay_file and Path(overlay_file).exists()))

    def verify_capture_surface(self):
        self.check()
        if self._overlay_mapped():
            raise PermissionError("synthetic assistant overlay is still mapped for capture")
        self.check()

    def verify_click_target(self, x, y):
        overlay_file = os.environ.get("FAKE_CLICK_OVERLAY_FILE")
        if os.environ.get("FAKE_CLICK_OVERLAY") == "1" or (overlay_file and Path(overlay_file).exists()):
            raise PermissionError("synthetic assistant overlay is still mapped")
        if _cursor_position != (x, y):
            raise ValueError("synthetic cursor missed approved point")

    def capture(self):
        self.check()
        marker = os.environ.get("FAKE_CAPTURE_STARTED")
        if marker:
            with open(marker, "w", encoding="utf-8") as stream:
                stream.write("started")
            while not self.cancel_check():
                time.sleep(0.01)
            raise InterruptedError("fixture capture cancelled")
        pixel = b"\xdd\x22\x11\xff" if self._overlay_mapped() else b"\x22\x44\x66\xff"
        return {"type": "image", "mimeType": "image/png",
                "data": base64.b64encode(fake_png(pixel=pixel)).decode("ascii")}

    def matches_capture(self, approved_png):
        marker = os.environ.get("FAKE_RECAPTURE_STARTED")
        if marker:
            with open(marker, "w", encoding="utf-8") as stream:
                stream.write("started")
            while not self.cancel_check():
                time.sleep(0.01)
            raise InterruptedError("fixture recapture cancelled")
        output_file = os.environ.get("FAKE_RECAPTURE_OUTPUT_CHANGED_FILE")
        if os.environ.get("FAKE_RECAPTURE_OUTPUT_CHANGED") == "1" or (output_file and Path(output_file).exists()):
            self.geometry = (1, "changed", 2, 2, 0, 0, 1.0, 0)
        changed_file = os.environ.get("FAKE_RECAPTURE_CONTENT_CHANGED_FILE")
        changed = os.environ.get("FAKE_RECAPTURE_CONTENT_CHANGED") == "1" or (changed_file and Path(changed_file).exists())
        return approved_png == fake_png(pixel=b"\x22\x44\x67\xff" if changed else b"\x22\x44\x66\xff")


if __name__ == "__main__":
    def fake_click(target, x, y, _cancel_check=None, before_button_check=None):
        global _cursor_position
        _cursor_position = (x, y)  # Simulated pointer movement in the fake compositor.
        output_file = os.environ.get("FAKE_CLICK_OUTPUT_CHANGED_FILE")
        if (os.environ.get("FAKE_CLICK_OUTPUT_CHANGED") == "1"
                or (output_file and Path(output_file).exists())):
            _last_backend.geometry = (1, "changed", 2, 2, 0, 0, 1.0, 0)
        marker = os.environ.get("FAKE_CLICK_DISPATCH")
        if before_button_check is not None and before_button_check() is not True:
            raise InterruptedError("fixture pre-button check denied dispatch")
        if _cursor_position != (x, y):
            raise PermissionError("fixture cursor changed after the pre-button check")
        if marker:
            import json
            with open(marker, "w", encoding="utf-8") as stream:
                json.dump({"target": target, "x": x, "y": y,
                           "button": "left", "count": 1}, stream)

    arguments = sys.argv[1:]
    socket_path = arguments[1] if arguments[:1] == ["--socket"] else arguments[0]
    def fake_dispatch(target, x, y, cancel_check, before_button_check):
        fake_click(target, x, y, cancel_check, before_button_check)

    run(socket_path, capture_backend_factory=FakeBackend, click_dispatcher=fake_dispatch,
        capture_reference_seconds=float(os.environ.get("FAKE_CAPTURE_REFERENCE_TTL", "15")))
