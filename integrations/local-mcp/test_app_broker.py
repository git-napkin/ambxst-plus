"""Headless stdio MCP -> private Unix socket -> fake approval/capture tests."""
import json
import base64
import os
from pathlib import Path
import runpy
import select
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from app_broker import _capture_pixel_to_logical, runtime_socket_path


ROOT = Path(__file__).resolve().parents[2]
FAKE_STDIO_SERVER = ROOT / "tests" / "local_mcp_fake_stdio_server.py"
REAL_STDIO_SERVER = ROOT / "integrations" / "local-mcp" / "server.py"
FAKE_BRIGHTNESS_SERVER = ROOT / "tests" / "local_mcp_fake_brightness_stdio_server.py"
FAKE_BROKER = ROOT / "tests" / "local_mcp_fake_broker.py"
SHORT_BROKER = ROOT / "tests" / "local_mcp_short_broker.py"
ENV_PATH = {"PATH": os.defpath}
SESSION_ID = "a" * 32
SESSION_GENERATION = 7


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
        self.owner = self._start_broker(FAKE_BROKER)
        self.assertEqual(read_line(self.owner), {"type": "ready"})

    def test_click_pixel_maps_to_output_logical_center_and_rejects_transforms(self):
        geometry = (1, "serial", 1920, 1080, -1280, 40, 1.5, 0)
        self.assertEqual(_capture_pixel_to_logical(3, 5, geometry), (-1278, 43))
        with self.assertRaises(ValueError):
            _capture_pixel_to_logical(3, 5, geometry[:-1] + (1,))
        with self.assertRaises(ValueError):
            _capture_pixel_to_logical(1920, 0, geometry)

    def test_fake_compositor_capture_changes_bytes_when_assistant_layer_is_mapped(self):
        fixture = runpy.run_path(str(FAKE_BROKER), run_name="local_mcp_capture_fixture")
        overlay = Path(self.temp.name) / "assistant-overlay"
        previous = os.environ.get("FAKE_CAPTURE_OVERLAY_FILE")
        os.environ["FAKE_CAPTURE_OVERLAY_FILE"] = str(overlay)
        try:
            overlay.touch()
            backend = fixture["FakeBackend"]("DP-test")
            mapped = base64.b64decode(backend.capture()["data"], validate=True)
            overlay.unlink()
            unmapped = base64.b64decode(backend.capture()["data"], validate=True)
            self.assertNotEqual(mapped, unmapped)
        finally:
            if previous is None:
                os.environ.pop("FAKE_CAPTURE_OVERLAY_FILE", None)
            else:
                os.environ["FAKE_CAPTURE_OVERLAY_FILE"] = previous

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

    def _start_broker(self, script, short=False, extra_env=None):
        child_env = {**ENV_PATH, "XDG_RUNTIME_DIR": self.temp.name, **(extra_env or {})}
        if short:
            process = subprocess.Popen(
                [sys.executable, str(script), self.socket_path],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1, env=child_env,
            )
        else:
            process = subprocess.Popen(
                [sys.executable, "-I", "-u", str(script), "--socket", self.socket_path],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, bufsize=1, env=child_env,
            )
        process.stdin.write(json.dumps({"type": "session", "sessionId": SESSION_ID,
                                        "generation": SESSION_GENERATION}) + "\n")
        process.stdin.flush()
        return process

    def _start_mcp_server(self):
        return subprocess.Popen(
            [sys.executable, "-I", "-u", str(FAKE_STDIO_SERVER), self.socket_path],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env=ENV_PATH,
        )

    def _start_real_mcp_server(self):
        return subprocess.Popen(
            [sys.executable, "-I", "-u", str(REAL_STDIO_SERVER), "--app-consent"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
            env={**ENV_PATH, "XDG_RUNTIME_DIR": self.temp.name},
        )

    def _start_brightness_call(self, monitor="DP-test", value=73):
        client = subprocess.Popen(
            [sys.executable, "-I", "-u", str(FAKE_BRIGHTNESS_SERVER), self.socket_path],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1, env=ENV_PATH,
        )
        client.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                       "clientInfo": {"name": "fixture", "version": "1"}}}) + "\n")
        client.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
        client.stdin.write(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call",
            "params": {"name": "set_brightness", "arguments": {"monitor": monitor,
                                                                      "value": value}}}) + "\n")
        client.stdin.flush()
        self.assertEqual(read_line(client)["result"]["protocolVersion"], "2025-11-25")
        return client

    def _brightness_binding(self, message_type, event, approved=True, **overrides):
        value = {"type": message_type, "handle": event["handle"], "approved": approved}
        if approved:
            value.update({"sessionId": SESSION_ID, "generation": SESSION_GENERATION,
                "target": event["target"], "targetRevision": 11,
                "monitorIdentity": "DP-test|fixture-model|4|100", "value": event["value"]})
            value.update(overrides)
        return value

    def test_approved_brightness_requires_live_target_binding_and_fake_dispatch(self):
        client = self._start_brightness_call()
        try:
            event = read_line(self.owner)
            self.assertEqual((event["type"], event["action"], event["target"], event["value"]),
                             ("request", "set_monitor_brightness", "DP-test", 73))
            self._owner_write(self._brightness_binding("decision", event))
            self.assertEqual(read_line(self.owner), {"type": "before_brightness", "handle": event["handle"]})
            self._owner_write(self._brightness_binding("before_brightness_result", event))
            self.assertEqual(read_line(self.owner), {"type": "dispatch_brightness",
                "handle": event["handle"], "target": "DP-test", "value": 73})
            self._owner_write(self._brightness_binding("brightness_dispatched", event))
            result = read_line(client)
            self.assertEqual(result["result"]["content"][0]["text"],
                             "Dispatched brightness 73% to DP-test.")
            self.assertEqual(read_line(self.owner), {"type": "complete",
                "handle": event["handle"], "success": True})
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

    def test_brightness_binding_mismatch_denies_before_dispatch(self):
        client = self._start_brightness_call(value=47)
        try:
            event = read_line(self.owner)
            self._owner_write(self._brightness_binding("decision", event, value=48))
            self.assertTrue(read_line(client)["result"]["isError"])
            self.assertEqual(read_line(self.owner), {"type": "complete",
                "handle": event["handle"], "success": False})
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

    def test_stale_display_denied_at_pre_dispatch_check(self):
        client = self._start_brightness_call(value=56)
        try:
            event = read_line(self.owner)
            self._owner_write(self._brightness_binding("decision", event))
            self.assertEqual(read_line(self.owner), {"type": "before_brightness", "handle": event["handle"]})
            self._owner_write(self._brightness_binding("before_brightness_result", event,
                                                        approved=False))
            self.assertTrue(read_line(client)["result"]["isError"])
            self.assertEqual(read_line(self.owner), {"type": "complete",
                "handle": event["handle"], "success": False})
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

    def test_cancel_after_approval_prevents_brightness_result(self):
        client = self._start_brightness_call(value=38)
        try:
            event = read_line(self.owner)
            self._owner_write(self._brightness_binding("decision", event))
            self.assertEqual(read_line(self.owner), {"type": "before_brightness", "handle": event["handle"]})
            self._owner_write(self._brightness_binding("before_brightness_result", event))
            self.assertEqual(read_line(self.owner), {"type": "dispatch_brightness",
                "handle": event["handle"], "target": "DP-test", "value": 38})
            self._owner_write({"type": "cancel", "handle": event["handle"]})
            self.assertTrue(read_line(client)["result"]["isError"])
            self.assertEqual(read_line(self.owner), {"type": "complete",
                "handle": event["handle"], "success": False})
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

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

    def _owner_binding(self, message_type, event, approved=True, **overrides):
        value = {"type": message_type, "handle": event["handle"], "approved": approved}
        if approved:
            value.update({
                "sessionId": SESSION_ID,
                "generation": SESSION_GENERATION,
                "target": event["target"],
                "targetRevision": 11,
                "captureId": event["captureId"],
                "width": 2,
                "height": 2,
            })
            value.update(overrides)
        return value

    def _owner_write(self, value):
        self.owner.stdin.write(json.dumps(value) + "\n")
        self.owner.stdin.flush()

    def _read_request_event(self):
        event = read_line(self.owner)
        self.assertEqual(event["type"], "request")
        self.assertEqual(event["action"], "capture_named_output")
        self.assertEqual(event["target"], "DP-test")
        self.assertEqual(event["peerUid"], os.getuid())
        self.assertGreater(event["peerPid"], 0)
        self.assertRegex(event["captureId"], r"^[0-9a-f]{32}$")
        return event

    def _respond(self, event, approved):
        self._owner_write(self._owner_binding("decision", event, approved))

    def _authorize_capture_stages(self, event):
        before = read_line(self.owner)
        self.assertEqual(before, {"type": "before_capture", "handle": event["handle"]})
        self._owner_write(self._owner_binding("before_capture_result", event))
        after = read_line(self.owner)
        self.assertEqual(after, {"type": "after_capture", "handle": event["handle"]})
        self._owner_write(self._owner_binding("after_capture_result", event))

    def test_stdio_call_crosses_private_socket_and_app_owner_returns_fake_image(self):
        mode = os.stat(self.socket_path).st_mode & 0o777
        self.assertEqual(mode, 0o600)
        self.assertEqual(os.stat(Path(self.socket_path).parent).st_mode & 0o777, 0o700)
        client = self._start_capture_call()
        try:
            event = self._read_request_event()
            self.assertEqual(event["peerPid"], client.pid)
            self._respond(event, True)
            self._authorize_capture_stages(event)
            response = read_line(client)
            self.assertEqual(response["id"], 2)
            image = response["result"]["content"][1]
            self.assertEqual(image["type"], "image")
            self.assertTrue(image["data"].startswith("iVBORw0KGgo"))
            image_bytes = base64.b64decode(image["data"])
            self.assertGreater(len(image_bytes), 48 * 1024)
            self.assertEqual(image_bytes[12:16], b"IHDR")
            self.assertEqual(read_line(self.owner), {"type": "complete",
                "handle": event["handle"], "success": True,
                "captureId": event["captureId"]})
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

    def test_real_stdio_click_uses_one_owner_approved_fresh_capture_and_fake_dispatch(self):
        marker = str(Path(self.temp.name) / "click.json")
        overlay_file = str(Path(self.temp.name) / "overlay-active")
        output_changed_file = str(Path(self.temp.name) / "output-changed")
        content_changed_file = str(Path(self.temp.name) / "content-changed")
        self.owner.stdin.write('{"type":"shutdown"}\n')
        self.owner.stdin.flush()
        self.owner.wait(timeout=2)
        self._close_process(self.owner)
        self.owner = self._start_broker(FAKE_BROKER,
            extra_env={"FAKE_CLICK_DISPATCH": marker,
                       "FAKE_CLICK_OVERLAY_FILE": overlay_file,
                       "FAKE_CLICK_OUTPUT_CHANGED_FILE": output_changed_file,
                       "FAKE_RECAPTURE_CONTENT_CHANGED_FILE": content_changed_file})
        self.assertEqual(read_line(self.owner), {"type": "ready"})
        client = self._start_real_mcp_server()
        try:
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":1, "method":"initialize",
                "params":{"protocolVersion":"2025-11-25", "capabilities":{},
                          "clientInfo":{"name":"fixture","version":"1"}}}) + "\n")
            client.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":2, "method":"tools/call",
                "params":{"name":"capture", "arguments":{"output":"DP-test"}}}) + "\n")
            client.stdin.flush()
            self.assertEqual(read_line(client)["result"]["protocolVersion"], "2025-11-25")
            capture_event = self._read_request_event()
            capture_id = capture_event["captureId"]
            self.assertRegex(capture_id, r"^[0-9a-f]{32}$")
            self.assertEqual(capture_event["peerPid"], client.pid)
            self._respond(capture_event, True)
            self._authorize_capture_stages(capture_event)
            captured = read_line(client)["result"]["content"]
            self.assertIn(capture_id, captured[0]["text"])
            self.assertEqual(captured[1]["type"], "image")
            self.assertEqual(read_line(self.owner), {"type":"complete",
                "handle":capture_event["handle"], "success":True,
                "captureId":capture_id})

            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":3, "method":"tools/call",
                "params":{"name":"click", "arguments":{"capture_id":capture_id,
                                                               "x":1,"y":1}}}) + "\n")
            client.stdin.flush()
            revoked_event = read_line(self.owner)
            self._owner_write(self._click_binding("decision", revoked_event))
            self.assertEqual(read_line(self.owner)["type"], "before_click")
            self._owner_write(self._click_binding("before_click_result", revoked_event))
            commit_event = read_line(self.owner)
            self.assertEqual(commit_event["type"], "before_click_commit")
            self._owner_write({"type":"before_click_commit_result",
                "handle":revoked_event["handle"], "approved":False})
            revoked = read_line(client)
            self.assertTrue(revoked["result"]["isError"])
            self.assertEqual(read_line(self.owner), {"type":"complete",
                "handle":revoked_event["handle"], "success":False})
            self.assertFalse(Path(marker).exists())

            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":4, "method":"tools/call",
                "params":{"name":"capture", "arguments":{"output":"DP-test"}}}) + "\n")
            client.stdin.flush()
            replacement_event = self._read_request_event()
            capture_id = replacement_event["captureId"]
            self._respond(replacement_event, True)
            self._authorize_capture_stages(replacement_event)
            replacement_capture = read_line(client)["result"]["content"]
            self.assertEqual(replacement_capture[1]["type"], "image")
            self.assertEqual(read_line(self.owner), {"type":"complete",
                "handle":replacement_event["handle"], "success":True,
                "captureId":capture_id})

            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":5, "method":"tools/call",
                "params":{"name":"click", "arguments":{"capture_id":capture_id,
                                                               "x":1,"y":1}}}) + "\n")
            client.stdin.flush()
            click_event = read_line(self.owner)
            self.assertEqual((click_event["type"], click_event["action"],
                              click_event["target"], click_event["captureId"],
                              click_event["x"], click_event["y"]),
                             ("request", "click_named_output", "DP-test", capture_id, 1, 1))
            self.assertTrue(click_event["previewData"].startswith("iVBORw0KGgo"))
            self.assertEqual(click_event["peerPid"], client.pid)
            click_grant = "c" * 32
            self._owner_write(self._click_binding("decision", click_event, grantId=click_grant))
            before = read_line(self.owner)
            self.assertEqual(before, {"type":"before_click", "handle":click_event["handle"],
                "captureId":capture_id, "target":"DP-test", "targetRevision":11,
                "x":1, "y":1, "grantId":click_grant})
            self._owner_write(self._click_binding("before_click_result", click_event,
                                                   grantId=click_grant))
            commit = read_line(self.owner)
            self.assertEqual(commit, {"type":"before_click_commit",
                "handle":click_event["handle"], "captureId":capture_id,
                "target":"DP-test", "targetRevision":11, "x":1, "y":1,
                "grantId":click_grant})
            self._owner_write(self._click_binding("before_click_commit_result", click_event,
                                                   grantId=click_grant))
            final = read_line(self.owner)
            self.assertEqual(final["type"], "before_click_final")
            self._owner_write(self._click_binding("before_click_final_result", click_event,
                                                   grantId=click_grant))
            clicked = read_line(client)
            self.assertEqual(clicked["id"], 5)
            self.assertIn("One left click dispatched", clicked["result"]["content"][0]["text"])
            self.assertEqual(read_line(self.owner), {"type":"complete",
                "handle":click_event["handle"], "success":True})
            self.assertEqual(json.loads(Path(marker).read_text()),
                {"target":"DP-test", "x":1, "y":1, "button":"left", "count":1})

            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":6, "method":"tools/call",
                "params":{"name":"click", "arguments":{"capture_id":capture_id,
                                                               "x":1,"y":1}}}) + "\n")
            client.stdin.flush()
            reused = read_line(client)
            self.assertTrue(reused["result"]["isError"])
            self.assertFalse(read_line(self.owner)["success"])

            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":7, "method":"tools/call",
                "params":{"name":"capture", "arguments":{"output":"DP-test"}}}) + "\n")
            client.stdin.flush()
            overlay_capture = self._read_request_event()
            self._respond(overlay_capture, True)
            self._authorize_capture_stages(overlay_capture)
            read_line(client)
            self.assertEqual(read_line(self.owner)["success"], True)
            overlay_id = overlay_capture["captureId"]
            Path(overlay_file).touch()
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":8, "method":"tools/call",
                "params":{"name":"click", "arguments":{"capture_id":overlay_id,
                                                               "x":1,"y":1}}}) + "\n")
            client.stdin.flush()
            overlay_event = read_line(self.owner)
            self._owner_write(self._click_binding("decision", overlay_event))
            self.assertEqual(read_line(self.owner)["type"], "before_click")
            self._owner_write(self._click_binding("before_click_result", overlay_event))
            self.assertEqual(read_line(self.owner)["type"], "before_click_commit")
            self._owner_write(self._click_binding("before_click_commit_result", overlay_event))
            overlay_denied = read_line(client)
            self.assertTrue(overlay_denied["result"]["isError"])
            self.assertFalse(Path(marker).read_text() == "")
            self.assertEqual(json.loads(Path(marker).read_text()),
                {"target":"DP-test", "x":1, "y":1, "button":"left", "count":1})
            self.assertFalse(read_line(self.owner)["success"])

            Path(overlay_file).unlink()

            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":9, "method":"tools/call",
                "params":{"name":"capture", "arguments":{"output":"DP-test"}}}) + "\n")
            client.stdin.flush()
            changed_capture = self._read_request_event()
            self._respond(changed_capture, True)
            self._authorize_capture_stages(changed_capture)
            read_line(client)
            self.assertEqual(read_line(self.owner)["success"], True)
            changed_id = changed_capture["captureId"]
            Path(output_changed_file).touch()
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":10, "method":"tools/call",
                "params":{"name":"click", "arguments":{"capture_id":changed_id,
                                                               "x":1,"y":1}}}) + "\n")
            client.stdin.flush()
            changed_event = read_line(self.owner)
            self._owner_write(self._click_binding("decision", changed_event))
            self.assertEqual(read_line(self.owner)["type"], "before_click")
            self._owner_write(self._click_binding("before_click_result", changed_event))
            self.assertEqual(read_line(self.owner)["type"], "before_click_commit")
            self._owner_write(self._click_binding("before_click_commit_result", changed_event))
            changed_denied = read_line(client)
            self.assertTrue(changed_denied["result"]["isError"])
            self.assertEqual(json.loads(Path(marker).read_text()),
                {"target":"DP-test", "x":1, "y":1, "button":"left", "count":1})
            self.assertFalse(read_line(self.owner)["success"])

            Path(output_changed_file).unlink()
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":11, "method":"tools/call",
                "params":{"name":"capture", "arguments":{"output":"DP-test"}}}) + "\n")
            client.stdin.flush()
            content_capture = self._read_request_event()
            self._respond(content_capture, True)
            self._authorize_capture_stages(content_capture)
            read_line(client)
            self.assertTrue(read_line(self.owner)["success"])
            Path(content_changed_file).touch()
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":12, "method":"tools/call",
                "params":{"name":"click", "arguments":{"capture_id":content_capture["captureId"],
                                                               "x":1,"y":1}}}) + "\n")
            client.stdin.flush()
            content_event = read_line(self.owner)
            self._owner_write(self._click_binding("decision", content_event))
            self.assertEqual(read_line(self.owner)["type"], "before_click")
            self._owner_write(self._click_binding("before_click_result", content_event))
            self.assertEqual(read_line(self.owner)["type"], "before_click_commit")
            self._owner_write(self._click_binding("before_click_commit_result", content_event))
            content_denied = read_line(client)
            self.assertTrue(content_denied["result"]["isError"])
            self.assertFalse(read_line(self.owner)["success"])
            self.assertEqual(json.loads(Path(marker).read_text()),
                {"target":"DP-test", "x":1, "y":1, "button":"left", "count":1})
        finally:
            if client.poll() is None:
                client.terminate()
                client.wait(timeout=2)
            self._close_process(client)

    def _click_binding(self, message_type, event, approved=True, **overrides):
        value = {"type":message_type, "handle":event["handle"], "approved":approved}
        if approved:
            value.update({"sessionId":SESSION_ID, "generation":SESSION_GENERATION,
                "target":event["target"], "targetRevision":11,
                "captureId":event["captureId"], "x":event["x"], "y":event["y"],
                "grantId":"c" * 32})
            value.update(overrides)
        return value

    def test_cancel_during_fresh_capture_stops_before_click(self):
        started = Path(self.temp.name) / "recapture-started"
        marker = Path(self.temp.name) / "click.json"
        self.owner.stdin.write('{"type":"shutdown"}\n')
        self.owner.stdin.flush()
        self.owner.wait(timeout=2)
        self._close_process(self.owner)
        self.owner = self._start_broker(FAKE_BROKER, extra_env={
            "FAKE_RECAPTURE_STARTED": str(started), "FAKE_CLICK_DISPATCH": str(marker)})
        self.assertEqual(read_line(self.owner), {"type":"ready"})
        client = self._start_real_mcp_server()
        try:
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":1, "method":"initialize",
                "params":{"protocolVersion":"2025-11-25", "capabilities":{},
                          "clientInfo":{"name":"fixture","version":"1"}}}) + "\n")
            client.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":2, "method":"tools/call",
                "params":{"name":"capture", "arguments":{"output":"DP-test"}}}) + "\n")
            client.stdin.flush()
            self.assertEqual(read_line(client)["result"]["protocolVersion"], "2025-11-25")
            capture = self._read_request_event()
            self._respond(capture, True)
            self._authorize_capture_stages(capture)
            read_line(client)
            self.assertTrue(read_line(self.owner)["success"])
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":3, "method":"tools/call",
                "params":{"name":"click", "arguments":{"capture_id":capture["captureId"],
                                                               "x":1,"y":1}}}) + "\n")
            client.stdin.flush()
            event = read_line(self.owner)
            self._owner_write(self._click_binding("decision", event))
            self.assertEqual(read_line(self.owner)["type"], "before_click")
            self._owner_write(self._click_binding("before_click_result", event))
            self.assertEqual(read_line(self.owner)["type"], "before_click_commit")
            self._owner_write(self._click_binding("before_click_commit_result", event))
            deadline = time.monotonic() + 2
            while not started.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertTrue(started.exists(), "fresh capture did not start")
            self._owner_write({"type":"cancel", "handle":event["handle"]})
            self.assertTrue(read_line(client)["result"]["isError"])
            self.assertFalse(read_line(self.owner)["success"])
            self.assertFalse(marker.exists())
        finally:
            if client.poll() is None:
                client.terminate()
                client.wait(timeout=2)
            self._close_process(client)

    def test_expired_capture_reference_denies_click_before_prompt(self):
        self.owner.stdin.write('{"type":"shutdown"}\n')
        self.owner.stdin.flush()
        self.owner.wait(timeout=2)
        self._close_process(self.owner)
        self.owner = self._start_broker(FAKE_BROKER, extra_env={
            "FAKE_CAPTURE_REFERENCE_TTL": "0.02"})
        self.assertEqual(read_line(self.owner), {"type":"ready"})
        client = self._start_real_mcp_server()
        try:
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":1, "method":"initialize",
                "params":{"protocolVersion":"2025-11-25", "capabilities":{},
                          "clientInfo":{"name":"fixture","version":"1"}}}) + "\n")
            client.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":2, "method":"tools/call",
                "params":{"name":"capture", "arguments":{"output":"DP-test"}}}) + "\n")
            client.stdin.flush()
            read_line(client)
            capture = self._read_request_event()
            self._respond(capture, True)
            self._authorize_capture_stages(capture)
            read_line(client)
            self.assertTrue(read_line(self.owner)["success"])
            time.sleep(0.05)
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":3, "method":"tools/call",
                "params":{"name":"click", "arguments":{"capture_id":capture["captureId"],
                                                               "x":1,"y":1}}}) + "\n")
            client.stdin.flush()
            self.assertTrue(read_line(client)["result"]["isError"])
            self.assertFalse(read_line(self.owner)["success"])
        finally:
            if client.poll() is None:
                client.terminate()
                client.wait(timeout=2)
            self._close_process(client)

    def test_capture_hides_approval_overlay_then_clicks_static_target(self):
        overlay = Path(self.temp.name) / "assistant-overlay"
        dispatched = Path(self.temp.name) / "click.json"
        self.owner.stdin.write('{"type":"shutdown"}\n')
        self.owner.stdin.flush()
        self.owner.wait(timeout=2)
        self._close_process(self.owner)
        self.owner = self._start_broker(FAKE_BROKER, extra_env={
            "FAKE_CAPTURE_OVERLAY_FILE": str(overlay),
            "FAKE_CLICK_DISPATCH": str(dispatched)})
        self.assertEqual(read_line(self.owner), {"type":"ready"})
        client = self._start_real_mcp_server()
        try:
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":1, "method":"initialize",
                "params":{"protocolVersion":"2025-11-25", "capabilities":{},
                          "clientInfo":{"name":"fixture","version":"1"}}}) + "\n")
            client.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":2, "method":"tools/call",
                "params":{"name":"capture", "arguments":{"output":"DP-test"}}}) + "\n")
            client.stdin.flush()
            self.assertEqual(read_line(client)["result"]["protocolVersion"], "2025-11-25")
            overlay.touch()
            capture = self._read_request_event()
            self._respond(capture, True)
            before_capture = read_line(self.owner)
            self.assertEqual(before_capture, {"type":"before_capture", "handle":capture["handle"]})
            self.assertTrue(overlay.exists(), "fixture must start with the assistant layer mapped")
            overlay.unlink()  # Fake the approved popup hide and its QML acknowledgement.
            self._owner_write(self._owner_binding("before_capture_result", capture))
            after_capture = read_line(self.owner)
            self.assertEqual(after_capture, {"type":"after_capture", "handle":capture["handle"]})
            self._owner_write(self._owner_binding("after_capture_result", capture))
            captured = read_line(client)
            self.assertEqual(captured["id"], 2)
            self.assertEqual(captured["result"]["content"][1]["type"], "image")
            self.assertTrue(read_line(self.owner)["success"])

            capture_id = capture["captureId"]
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":3, "method":"tools/call",
                "params":{"name":"click", "arguments":{"capture_id":capture_id,
                                                               "x":1,"y":1}}}) + "\n")
            client.stdin.flush()
            click = read_line(self.owner)
            self._owner_write(self._click_binding("decision", click))
            self.assertEqual(read_line(self.owner)["type"], "before_click")
            self._owner_write(self._click_binding("before_click_result", click))
            self.assertEqual(read_line(self.owner)["type"], "before_click_commit")
            self._owner_write(self._click_binding("before_click_commit_result", click))
            self.assertEqual(read_line(self.owner)["type"], "before_click_final")
            self._owner_write(self._click_binding("before_click_final_result", click))
            self.assertEqual(read_line(client)["id"], 3)
            self.assertTrue(read_line(self.owner)["success"])
            self.assertEqual(json.loads(dispatched.read_text()),
                {"target":"DP-test", "x":1, "y":1, "button":"left", "count":1})
        finally:
            if client.poll() is None:
                client.terminate()
                client.wait(timeout=2)
            self._close_process(client)

    def test_capture_fails_closed_when_overlay_hide_is_not_acknowledged(self):
        overlay = Path(self.temp.name) / "assistant-overlay"
        self.owner.stdin.write('{"type":"shutdown"}\n')
        self.owner.stdin.flush()
        self.owner.wait(timeout=2)
        self._close_process(self.owner)
        self.owner = self._start_broker(FAKE_BROKER, extra_env={
            "FAKE_CAPTURE_OVERLAY_FILE": str(overlay)})
        self.assertEqual(read_line(self.owner), {"type":"ready"})
        client = self._start_real_mcp_server()
        try:
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":1, "method":"initialize",
                "params":{"protocolVersion":"2025-11-25", "capabilities":{},
                          "clientInfo":{"name":"fixture","version":"1"}}}) + "\n")
            client.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized"}\n')
            client.stdin.write(json.dumps({"jsonrpc":"2.0", "id":2, "method":"tools/call",
                "params":{"name":"capture", "arguments":{"output":"DP-test"}}}) + "\n")
            client.stdin.flush()
            read_line(client)
            overlay.touch()
            capture = self._read_request_event()
            self._respond(capture, True)
            self.assertEqual(read_line(self.owner)["type"], "before_capture")
            self._owner_write(self._owner_binding("before_capture_result", capture))
            self.assertTrue(read_line(client)["result"]["isError"])
            self.assertFalse(read_line(self.owner)["success"])
        finally:
            if client.poll() is None:
                client.terminate()
                client.wait(timeout=2)
            self._close_process(client)

    def test_cancel_during_capture_overlay_handoff_prevents_backend_capture(self):
        marker = Path(self.temp.name) / "capture-started"
        self.owner.stdin.write('{"type":"shutdown"}\n')
        self.owner.stdin.flush()
        self.owner.wait(timeout=2)
        self._close_process(self.owner)
        self.owner = self._start_broker(FAKE_BROKER, extra_env={"FAKE_CAPTURE_STARTED": str(marker)})
        self.assertEqual(read_line(self.owner), {"type":"ready"})
        client = self._start_capture_call()
        try:
            event = self._read_request_event()
            self._respond(event, True)
            self.assertEqual(read_line(self.owner), {"type":"before_capture", "handle":event["handle"]})
            self._owner_write({"type":"cancel", "handle":event["handle"]})
            self.assertTrue(read_line(client)["result"]["isError"])
            self.assertFalse(read_line(self.owner)["success"])
            self.assertFalse(marker.exists(), "cancelled hide handoff must not start capture")
        finally:
            if client.poll() is None:
                client.terminate()
                client.wait(timeout=2)
            self._close_process(client)

    def test_approval_is_single_connection_and_not_reused(self):
        first = self._start_capture_call()
        second = None
        try:
            event1 = self._read_request_event()
            self._respond(event1, True)
            self._authorize_capture_stages(event1)
            image_reply = read_line(first)
            self.assertEqual(image_reply["result"]["content"][1]["type"], "image")
            self.assertEqual(read_line(self.owner), {"type": "complete",
                "handle": event1["handle"], "success": True,
                "captureId": event1["captureId"]})

            second = self._start_capture_call()
            event2 = self._read_request_event()
            self.assertNotEqual(event2["handle"], event1["handle"])
            self._respond(event2, False)
            denied = read_line(second)
            self.assertTrue(denied["result"]["isError"])
        finally:
            for process in (first, second):
                if process:
                    if process.poll() is None:
                        process.terminate()
                        process.wait(timeout=2)
                    self._close_process(process)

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

    def _start_blocking_backend(self):
        marker = str(Path(self.temp.name) / "capture-started")
        self.owner.stdin.write('{"type":"shutdown"}\n')
        self.owner.stdin.flush()
        self.owner.wait(timeout=2)
        self._close_process(self.owner)
        self.owner = self._start_broker(FAKE_BROKER, extra_env={"FAKE_CAPTURE_STARTED": marker})
        self.assertEqual(read_line(self.owner), {"type": "ready"})
        return marker

    def _wait_for_marker(self, marker):
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            if os.path.exists(marker):
                return
            time.sleep(0.01)
        self.fail("fake backend did not enter capture")

    def test_session_stop_cancels_during_fake_backend(self):
        marker = self._start_blocking_backend()
        client = self._start_capture_call()
        try:
            event = self._read_request_event()
            self._respond(event, True)
            self.assertEqual(read_line(self.owner), {"type": "before_capture", "handle": event["handle"]})
            self._owner_write(self._owner_binding("before_capture_result", event))
            self._wait_for_marker(marker)
            self._owner_write({"type": "cancel", "handle": event["handle"]})
            response = read_line(client)
            self.assertTrue(response["result"]["isError"])
            self.assertEqual(read_line(self.owner), {"type": "complete",
                "handle": event["handle"], "success": False})
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

    def test_client_disconnect_cancels_during_fake_backend(self):
        marker = self._start_blocking_backend()
        client = self._start_capture_call()
        event = self._read_request_event()
        self._respond(event, True)
        self.assertEqual(read_line(self.owner), {"type": "before_capture", "handle": event["handle"]})
        self._owner_write(self._owner_binding("before_capture_result", event))
        self._wait_for_marker(marker)
        client.terminate()
        client.wait(timeout=2)
        self._close_process(client)
        self.assertEqual(read_line(self.owner), {"type": "complete",
            "handle": event["handle"], "success": False})

    def test_revocation_during_transfer_closes_partial_image(self):
        client = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        client.settimeout(2)
        client.connect(self.socket_path)
        client.sendall(json.dumps({"version": 1, "action": "capture_named_output",
                                   "target": "DP-test"}).encode())
        event = self._read_request_event()
        self._respond(event, True)
        self.assertEqual(read_line(self.owner), {"type": "before_capture", "handle": event["handle"]})
        self._owner_write(self._owner_binding("before_capture_result", event))
        self.assertEqual(read_line(self.owner), {"type": "after_capture", "handle": event["handle"]})
        self._owner_write(self._owner_binding("after_capture_result", event))
        header = json.loads(client.recv(4096))
        self.assertGreater(header["chunks"], 1)
        first_chunk = client.recv(48 * 1024 + 1)
        self.assertEqual(len(first_chunk), 48 * 1024)
        self._owner_write({"type": "cancel", "handle": event["handle"]})
        self.assertEqual(client.recv(48 * 1024 + 1), b"")
        self.assertEqual(read_line(self.owner), {"type": "complete",
            "handle": event["handle"], "success": False})
        client.close()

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

    def test_brightness_request_validation_rejects_bool_range_and_extra_fields(self):
        for value in (True, 0, 101):
            client = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            client.connect(self.socket_path)
            client.send(json.dumps({"version": 1, "action": "set_monitor_brightness",
                                    "target": "DP-test", "value": value}).encode())
            self.assertEqual(json.loads(client.recv(128)), {"version": 1, "approved": False})
            client.close()

    def test_stale_generation_is_rejected_before_app_backend_stage(self):
        client = self._start_capture_call()
        try:
            event = self._read_request_event()
            self._owner_write(self._owner_binding("decision", event, generation=SESSION_GENERATION + 1))
            response = read_line(client)
            self.assertTrue(response["result"]["isError"])
            self.assertEqual(read_line(self.owner), {"type": "complete",
                "handle": event["handle"], "success": False})
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

    def test_owner_lock_at_pre_capture_check_denies_without_returning_image(self):
        client = self._start_capture_call()
        try:
            event = self._read_request_event()
            self._respond(event, True)
            self.assertEqual(read_line(self.owner),
                             {"type": "before_capture", "handle": event["handle"]})
            self._owner_write(self._owner_binding("before_capture_result", event, approved=False))
            response = read_line(client)
            self.assertTrue(response["result"]["isError"])
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)

    def test_stale_owner_state_after_fake_capture_suppresses_result(self):
        client = self._start_capture_call()
        try:
            event = self._read_request_event()
            self._respond(event, True)
            before = read_line(self.owner)
            self.assertEqual(before["type"], "before_capture")
            self._owner_write(self._owner_binding("before_capture_result", event))
            after = read_line(self.owner)
            self.assertEqual(after["type"], "after_capture")
            self._owner_write(self._owner_binding("after_capture_result", event,
                                                  approved=False))
            response = read_line(client)
            self.assertTrue(response["result"]["isError"])
        finally:
            client.terminate()
            client.wait(timeout=2)
            self._close_process(client)


if __name__ == "__main__":
    unittest.main()
