import io
import json
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import server


def exchange(instance, calls):
    requests = [
        {"id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18",
         "capabilities": {}, "clientInfo": {"name": "fixture", "version": "1"}}},
        {"method": "notifications/initialized"},
        *calls,
    ]
    stream = io.BytesIO(b"".join(json.dumps({"jsonrpc": "2.0", **r}).encode() + b"\n"
                                 for r in requests))
    output = io.StringIO()
    instance.serve(stream, output)
    return list(map(json.loads, output.getvalue().splitlines()))


def call(name, **args):
    return {"id": 5, "method": "tools/call", "params": {"name": name, "arguments": args}}


class Protocol(unittest.TestCase):
    def test_default(self):
        result = exchange(server.Server(), [{"id": 2, "method": "tools/list"},
                                            call("version"), call("capture"), call("brightness", percent=50)])
        self.assertEqual(["version"], [t["name"] for t in result[1]["result"]["tools"]])
        self.assertTrue(result[2]["result"]["content"][0]["text"])
        self.assertTrue(all("error" in r for r in result[3:]))

    def test_mutation_scope(self):
        desktop = Mock()
        desktop.brightness.return_value = server.message("ok")
        responses = exchange(server.Server(desktop, mutate=True), [
            call("brightness", percent=True), call("brightness", percent=101),
            call("brightness", percent=40, output="other"), call("capture"),
            {k: v for k, v in call("brightness", percent=65).items() if k != "id"},
            call("brightness", percent=50)])
        self.assertTrue(all("error" in r or r["result"].get("isError") for r in responses[1:-1]))
        desktop.brightness.assert_called_once_with(50)
        desktop.capture.assert_not_called()

    def test_capture_scope(self):
        desktop = Mock()
        desktop.capture.return_value = {"type": "image", "mimeType": "image/png", "data": "AA=="}
        responses = exchange(server.Server(desktop, capture=True), [
            call("brightness", percent=50), call("capture", x=-1), call("capture")])
        self.assertTrue(all("error" in r or r["result"].get("isError") for r in responses[1:-1]))
        desktop.capture.assert_called_once_with()
        self.assertEqual(responses[-1]["result"]["content"][0]["type"], "image")

    def test_changed_or_ambiguous_output(self):
        output = {"name": "DP-1", "id": 3, "width": 1920, "height": 1080,
                  "x": -720, "y": 0, "scale": 1.5, "transform": 1}
        with tempfile.TemporaryDirectory() as directory, socket.socket(socket.AF_UNIX) as sock, \
                socket.socket(socket.AF_UNIX) as control:
            sock.bind(str(Path(directory) / "wayland-0"))
            sock.listen(16)
            instance = Path(directory) / "hypr" / "test"
            instance.mkdir(parents=True)
            control.bind(str(instance / ".socket.sock"))
            control.listen(16)
            with patch.dict(server.os.environ, XDG_RUNTIME_DIR=directory, WAYLAND_DISPLAY="wayland-0",
                            HYPRLAND_INSTANCE_SIGNATURE="test"), \
                    patch.object(server, "run") as run:
                run.return_value = json.dumps([output]).encode()
                desktop = server.Desktop("DP-1", None)
                for options in ([output, output], [{**output, "scale": 2}], []):
                    run.return_value = json.dumps(options).encode()
                    with self.assertRaises(ValueError):
                        desktop.capture()
                self.assertTrue(all(c.args == ("hyprctl", "-j", "monitors") for c in run.call_args_list))


if __name__ == "__main__":
    unittest.main()
