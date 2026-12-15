"""Headless stdio MCP -> private Unix socket -> fake approval/capture tests."""
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from app_broker import runtime_socket_path


ROOT = Path(__file__).resolve().parents[2]
BROKER = Path(__file__).with_name("app_broker.py")
FAKE_STDIO_SERVER = ROOT / "tests" / "local_mcp_fake_stdio_server.py"
SHORT_BROKER = ROOT / "tests" / "local_mcp_short_broker.py"
ENV_PATH = {"PATH": os.defpath}


def read_line(process, timeout=3.0):
    ready, _, _ = select.select([process.stdout], [], [], timeout)
    if not ready:
        raise TimeoutError("child did not produce a protocol line")
    line = process.stdout.readline()
    if not line:
        raise EOFError("child closed its protocol stream")
    return json.loads(line)


class AppBrokerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        os.chmod(self.temp.name, 0o700)
        self.socket_path = runtime_socket_path(self.temp.name)
        self.owner = self._start_broker(BROKER)
        self.assertEqual(read_line(self.owner), {"type": "ready"})

    def tearDown(self):
        if getattr(self, "owner", None) and self.owner.poll() is None:
            self.owner.stdin.write('{"type":"shutdown"}\n')
            self.owner.stdin.flush()
            try:
                self.owner.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.owner.kill()
                self.owner.wait(timeout=2)
        if getattr(self, "owner", None):
            for stream in (self.owner.stdin, self.owner.stdout, self.owner.stderr):
                if stream and not stream.closed:
                    stream.close()
        if getattr(self, "temp", None):
            self.temp.cleanup()

    @staticmethod
    def _close_process(process):
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream and not stream.closed:
                stream.close()

    def _start_broker(self, script, short=False):
        if short:
            return subprocess.Popen(
                [sys.executable, str(script), self.socket_path],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1, env={**ENV_PATH, "XDG_RUNTIME_DIR": self.temp.name},
            )
        return subprocess.Popen(
            [sys.executable, "-I", "-u", str(script), "--socket", self.socket_path],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env={**ENV_PATH, "XDG_RUNTIME_DIR": self.temp.name},
        )

    def _start_mcp_server(self):
        return subprocess.Popen(
            [sys.executable, "-I", "-u", str(FAKE_STDIO_SERVER), self.socket_path],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env=ENV_PATH,
        )

    def _start_capture_call(self):
        client = self._start_mcp_server()
        initialize = {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25", "capabilities": {},
                "clientInfo": {"name": "offline-fixture", "version": "1"},
            },
        }
        client.stdin.write(json.dumps(initialize) + "\n")
        client.stdin.flush()
        self.assertEqual(read_line(client)["result"]["protocolVersion"], "2025-11-25")
        client.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        client.stdin.write(json.dumps({
            "jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "capture", "arguments": {"output": "DP-test"}},
        }) + "\n")
        client.stdin.flush()
        return client

    def _read_request_event(self):
        event = read_line(self.owner)
        self.assertEqual(event["type"], "request")
        self.assertEqual(event["action"], "capture_named_output")
        self.assertEqual(event["target"], "DP-test")
        self.assertEqual(event["peerUid"], os.getuid())
        self.assertGreater(event["peerPid"], 0)
        return event

    def _respond(self, event, approved):
        self.owner.stdin.write(json.dumps({
            "type": "decision", "handle": event["handle"], "approved": approved,
        }) + "\n")
        self.owner.stdin.flush()

    def test_stdio_call_crosses_private_socket_and_reaches_fake_capture(self):
        mode = os.stat(self.socket_path).st_mode & 0o777
        self.assertEqual(mode, 0o600)
        self.assertEqual(os.stat(Path(self.socket_path).parent).st_mode & 0o777, 0o700)
        client = self._start_capture_call()
        try:
            event = self._read_request_event()
            self.assertEqual(event["peerPid"], client.pid)
            self._respond(event, True)
            response = read_line(client)
            self.assertEqual(response["id"], 2)
            image = response["result"]["content"][0]
            self.assertEqual(image["type"], "image")
            self.assertEqual(image["data"], "ZmFrZTpEUC10ZXN0")
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

    def test_denial_returns_tool_error_without_fake_capture(self):
        client = self._start_capture_call()
        try:
            event = self._read_request_event()
            self._respond(event, False)
            response = read_line(client)
            self.assertEqual(response["id"], 2)
            self.assertTrue(response["result"]["isError"])
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

    def test_expired_owner_decision_denies_waiting_stdio_call(self):
        self.owner.stdin.write('{"type":"shutdown"}\n')
        self.owner.stdin.flush()
        self.owner.wait(timeout=2)
        self._close_process(self.owner)
        self.owner = self._start_broker(SHORT_BROKER, short=True)
        self.assertEqual(read_line(self.owner), {"type": "ready"})
        client = self._start_capture_call()
        try:
            self._read_request_event()
            response = read_line(client, timeout=2)
            self.assertEqual(response["id"], 2)
            self.assertTrue(response["result"]["isError"])
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

    def test_disconnect_during_prompt_cancels_pending_request(self):
        client = self._start_capture_call()
        event = self._read_request_event()
        client.terminate()
        client.wait(timeout=2)
        self._close_process(client)
        closed = read_line(self.owner)
        self.assertEqual(closed, {"type": "disconnected", "handle": event["handle"]})

    def test_strict_request_validation_rejects_extra_fields_and_duplicate_keys(self):
        for request in (
            {"version": 1, "action": "capture_named_output", "target": "DP-test", "path": "/tmp/x"},
            {"version": 1, "action": "capture_named_output", "target": "../DP-test"},
        ):
            with self.subTest(request=request):
                client = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                client.connect(self.socket_path)
                client.send(json.dumps(request).encode())
                self.assertEqual(json.loads(client.recv(128)), {"version": 1, "approved": False})
                client.close()
        client = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        client.connect(self.socket_path)
        client.send(b'{"version":1,"action":"capture_named_output","target":"DP-test","target":"DP-2"}')
        self.assertEqual(json.loads(client.recv(128)), {"version": 1, "approved": False})
        client.close()


if __name__ == "__main__":
    unittest.main()
