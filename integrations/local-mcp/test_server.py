import io
from contextlib import redirect_stderr
import json
import os
import socket
import signal
import subprocess
import tempfile
import threading
import time
import sys
import unittest
from unittest.mock import patch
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
    def test_assistant_layer_check_is_scoped_to_named_output_and_fails_closed(self):
        desktop = server.Desktop.__new__(server.Desktop)
        desktop.output = "DP-1"
        desktop.cancel_check = None
        layers = {"DP-1": {"levels": []},
                  "DP-2": {"levels": [[{"namespace": "ambxst+:assistant"}]]}}
        with patch.object(server, "run", return_value=json.dumps(layers)):
            self.assertFalse(desktop._assistant_overlay_mapped())
        layers["DP-1"]["levels"] = [[{"namespace": "ambxst+:assistant"}]]
        with patch.object(server, "run", return_value=json.dumps(layers)):
            self.assertTrue(desktop._assistant_overlay_mapped())
        with patch.object(server, "run", return_value=json.dumps({"DP-2": {"levels": []}})):
            with self.assertRaises(ValueError):
                desktop._assistant_overlay_mapped()

    def _track_helper_run(self, *argv, cancel_check=None):
        original_popen = subprocess.Popen
        self.launched_helpers = []

        def tracking_popen(*args, **kwargs):
            process = original_popen(*args, **kwargs)
            self.launched_helpers.append(process)
            return process

        with patch.object(server.subprocess, "Popen", side_effect=tracking_popen):
            return server.run(*argv, cancel_check=cancel_check)

    def _assert_helper_reaped(self):
        self.assertEqual(len(self.launched_helpers), 1)
        process = self.launched_helpers[0]
        self.assertIsNotNone(process.returncode)
        with self.assertRaises(ChildProcessError):
            os.waitpid(process.pid, os.WNOHANG)
        return process

    def test_helper_process_is_killed_when_capture_is_revoked(self):
        started = time.monotonic()
        with self.assertRaises(InterruptedError):
            server.run(sys.executable, "-c", "import time; time.sleep(10)",
                       cancel_check=lambda: time.monotonic() - started > 0.1)
        self.assertLess(time.monotonic() - started, 2)

    def test_waitid_exception_still_cleans_and_reaps_helper(self):
        real_killpg = os.killpg
        with patch.object(server.os, "waitid", side_effect=RuntimeError("waitid injected")), \
             patch.object(server.os, "killpg", wraps=real_killpg) as killpg:
            with self.assertRaisesRegex(RuntimeError, "waitid injected"):
                self._track_helper_run(sys.executable, "-c", "import time; time.sleep(10)")
        self._assert_helper_reaped()
        process_pid = killpg.call_args_list[0].args[0]
        self.assertTrue(all(call.args[0] == process_pid for call in killpg.call_args_list))
        self.assertEqual([call.args[1] for call in killpg.call_args_list],
                         [signal.SIGTERM, signal.SIGKILL])

    def test_cancellation_callback_exception_still_cleans_and_reaps_helper(self):
        class CallbackFailure(RuntimeError):
            pass

        with self.assertRaisesRegex(CallbackFailure, "callback injected"):
            self._track_helper_run(sys.executable, "-c", "import time; time.sleep(10)",
                                   cancel_check=lambda: (_ for _ in ()).throw(
                                       CallbackFailure("callback injected")))
        self._assert_helper_reaped()

    def test_lost_child_ownership_refuses_stale_process_group_signal(self):
        class CallbackFailure(RuntimeError):
            pass

        original_popen = subprocess.Popen
        launched = []

        def tracking_popen(*args, **kwargs):
            process = original_popen(*args, **kwargs)
            launched.append(process)
            return process

        def reap_then_fail():
            while launched[0].poll() is None:
                time.sleep(0.005)
            raise CallbackFailure("ownership lost")

        previous_cleanup_state = server._helper_group_cleanup_safe
        self.addCleanup(setattr, server, "_helper_group_cleanup_safe", previous_cleanup_state)
        with patch.object(server.subprocess, "Popen", side_effect=tracking_popen), \
             patch.object(server.os, "killpg") as killpg:
            with self.assertRaisesRegex(CallbackFailure, "ownership lost") as raised:
                server.run(sys.executable, "-c", "pass", cancel_check=reap_then_fail)
        self.assertTrue(any("refusing a stale group signal" in note
                            for note in getattr(raised.exception, "__notes__", [])))
        killpg.assert_not_called()
        self.assertEqual(len(launched), 1)
        self.assertIsNotNone(launched[0].returncode)
        with self.assertRaises(ChildProcessError):
            os.waitpid(launched[0].pid, os.WNOHANG)
        self.assertFalse(server._helper_group_cleanup_safe)
        with patch.object(server.subprocess, "Popen") as spawn:
            with self.assertRaisesRegex(ValueError, "helper cleanup is unavailable"):
                server.run(sys.executable, "-c", "pass")
            spawn.assert_not_called()

    def test_helper_group_escalates_after_leader_exits(self):
        with tempfile.TemporaryDirectory() as temp:
            child_pid_path = Path(temp) / "child.pid"
            child_ready_path = Path(temp) / "child.ready"
            child_armed_path = Path(temp) / "child.armed"
            child_code = """
import os, signal, sys, time
parent, ready, armed = int(sys.argv[1]), sys.argv[2], sys.argv[3]
signal.signal(signal.SIGTERM, signal.SIG_IGN)
open(armed, "w", encoding="ascii").write("armed")
while True:
    try:
        state = open(f"/proc/{parent}/stat", encoding="ascii").read().split(") ", 1)[1][0]
    except FileNotFoundError:
        break
    if state == "Z":
        break
    time.sleep(.002)
open(ready, "w", encoding="ascii").write("ready")
while True:
    time.sleep(1)
"""
            parent_code = """
import os, subprocess, sys
child = subprocess.Popen([sys.executable, "-c", sys.argv[4], str(os.getpid()), sys.argv[2], sys.argv[3]])
while not os.path.exists(sys.argv[3]):
    import time
    time.sleep(.002)
open(sys.argv[1], "w", encoding="ascii").write(f"{os.getpid()} {child.pid}")
"""
            child_pid = None

            def leader_has_exited():
                if not child_pid_path.exists():
                    return False
                parent_pid, _child_pid = map(int, child_pid_path.read_text().split())
                try:
                    state = Path(f"/proc/{parent_pid}/stat").read_text().rsplit(") ", 1)[1][0]
                except FileNotFoundError:
                    return True
                return state == "Z"

            try:
                with self.assertRaises(InterruptedError):
                    server.run(sys.executable, "-c", parent_code, str(child_pid_path),
                               str(child_ready_path), str(child_armed_path), child_code,
                               cancel_check=leader_has_exited)
                _parent_pid, child_pid = map(int, child_pid_path.read_text().split())
                self.assertTrue(child_armed_path.exists())
                self.assertEqual(child_ready_path.read_text(), "ready")
                deadline = time.monotonic() + 1
                while time.monotonic() < deadline:
                    try:
                        stat_line = Path(f"/proc/{child_pid}/stat").read_text()
                        state = stat_line.rsplit(") ", 1)[1][0]
                    except FileNotFoundError:
                        break
                    if state in "ZX":
                        break
                    time.sleep(0.01)
                self.assertTrue(
                    not Path(f"/proc/{child_pid}/stat").exists()
                    or Path(f"/proc/{child_pid}/stat").read_text().rsplit(") ", 1)[1][0] in "ZX",
                    "TERM-ignoring helper descendant remained live",
                )
            finally:
                if child_pid is None and child_pid_path.exists():
                    try:
                        _parent_pid, child_pid = map(int, child_pid_path.read_text().split())
                    except (OSError, ValueError):
                        child_pid = None
                if child_pid and Path(f"/proc/{child_pid}/stat").exists():
                    try:
                        state = Path(f"/proc/{child_pid}/stat").read_text().rsplit(") ", 1)[1][0]
                        if state not in "ZX":
                            pidfd = os.pidfd_open(child_pid)
                            try:
                                signal.pidfd_send_signal(pidfd, signal.SIGKILL)
                            finally:
                                os.close(pidfd)
                    except ProcessLookupError:
                        pass

    def test_default(self):
        result = exchange(server.Server(), [{"id": 2, "method": "tools/list"},
                                            call("version"), call("capture"), call("brightness", percent=50)])
        self.assertEqual(["version"], [t["name"] for t in result[1]["result"]["tools"]])
        self.assertTrue(result[2]["result"]["content"][0]["text"])
        self.assertTrue(all("error" in r for r in result[3:]))

    def test_mutation_scope(self):
        desktop = Mock()
        responses = exchange(server.Server(desktop), [
            {"id": 2, "method": "tools/list"}, call("brightness", percent=50)])
        self.assertEqual(["version"], [t["name"] for t in responses[1]["result"]["tools"]])
        self.assertIn("error", responses[-1])
        desktop.assert_not_called()

    def test_capture_scope(self):
        desktop = Mock()
        desktop.capture.return_value = {"type": "image", "mimeType": "image/png", "data": "AA=="}
        responses = exchange(server.Server(desktop, capture=True), [
            call("brightness", percent=50), call("capture", x=-1), call("capture")])
        self.assertTrue(all("error" in r or r["result"].get("isError") for r in responses[1:-1]))
        desktop.capture.assert_called_once_with()
        self.assertEqual(responses[-1]["result"]["content"][0]["type"], "image")

    def test_app_consent_mode_returns_owner_authorized_image(self):
        class Approval:
            def __init__(self, approved):
                self.approved = approved
                self.targets = []

            def capture_named_output(self, target):
                self.targets.append(target)
                if not self.approved:
                    raise ValueError("denied")
                return {"type": "image", "mimeType": "image/png", "data": "ZmFrZQ==",
                        "capture_id": "a" * 32, "target": target,
                        "width": 2, "height": 2}

        approval = Approval(True)
        responses = exchange(server.Server(
            capture=True, app_consent_client=approval
        ), [
            {"id": 2, "method": "tools/list"},
            call("capture", output="DP-1"),
            call("capture", output="../tmp"),
            call("capture", output="DP-1", path="/tmp/x"),
        ])
        listed = next(item for item in responses[1]["result"]["tools"]
                       if item["name"] == "capture")
        self.assertEqual(listed["inputSchema"]["required"], ["output"])
        self.assertFalse(listed["inputSchema"]["additionalProperties"])
        self.assertEqual(responses[2]["result"]["content"][1]["data"], "ZmFrZQ==")
        self.assertTrue(responses[3]["result"]["isError"])
        self.assertTrue(responses[4]["result"]["isError"])
        self.assertEqual(approval.targets, ["DP-1"])

    def test_stdio_click_tool_is_bound_to_the_app_approved_capture(self):
        class Approval:
            def __init__(self):
                self.clicks = []

            def capture_named_output(self, target):
                return {"type": "image", "mimeType": "image/png", "data": "ZmFrZQ==",
                        "capture_id": "a" * 32, "width": 640, "height": 480,
                        "target": target}

            def click_named_output(self, capture_id, x, y):
                if capture_id != "a" * 32 or x >= 640 or y >= 480:
                    raise ValueError("stale")
                self.clicks.append((capture_id, x, y))
                return {"type": "text", "text": "One approved left click dispatched."}

        approval = Approval()
        responses = exchange(server.Server(capture=True, app_consent_client=approval), [
            {"id": 2, "method": "tools/list"},
            call("capture", output="DP-1"),
            call("click", capture_id="a" * 32, x=321, y=123),
            call("click", capture_id="a" * 32, x=True, y=123),
            call("click", capture_id="a" * 32, x=640, y=123),
            call("click", capture_id="b" * 32, x=321, y=123, button="right"),
        ])
        listed = [item["name"] for item in responses[1]["result"]["tools"]]
        self.assertEqual(listed, ["version", "capture", "set_brightness", "click"])
        click_tool = responses[1]["result"]["tools"][3]
        self.assertEqual(click_tool["inputSchema"]["required"], ["capture_id", "x", "y"])
        self.assertFalse(click_tool["inputSchema"]["additionalProperties"])
        self.assertEqual(responses[2]["result"]["content"][0]["type"], "text")
        self.assertIn("a" * 32, responses[2]["result"]["content"][0]["text"])
        self.assertEqual(responses[2]["result"]["content"][1]["type"], "image")
        self.assertEqual(responses[3]["result"]["content"][0]["text"],
                         "One approved left click dispatched.")
        self.assertTrue(all(response["result"]["isError"] for response in responses[4:]))
        self.assertEqual(approval.clicks, [("a" * 32, 321, 123)])

    def test_app_consent_denial_returns_tool_error(self):
        approval = Mock()
        approval.capture_named_output.side_effect = ValueError("denied")
        response = exchange(server.Server(capture=True, app_consent_client=approval),
                            [call("capture", output="DP-1")])
        self.assertTrue(response[-1]["result"]["isError"])

    def test_app_consent_brightness_is_typed_and_not_available_without_broker(self):
        class Approval:
            def __init__(self):
                self.calls = []

            def set_monitor_brightness(self, monitor, value):
                self.calls.append((monitor, value))
                return {"type": "text", "text": f"Dispatched brightness {value}% to {monitor}."}

        approval = Approval()
        responses = exchange(server.Server(app_consent_client=approval), [
            {"id": 2, "method": "tools/list"},
            call("set_brightness", monitor="DP-1", value=73),
            call("set_brightness", monitor="DP-1", value=True),
            call("set_brightness", monitor="../DP-1", value=73),
        ])
        names = [item["name"] for item in responses[1]["result"]["tools"]]
        self.assertIn("set_brightness", names)
        self.assertEqual(responses[2]["result"]["content"][0]["text"],
                         "Dispatched brightness 73% to DP-1.")
        self.assertTrue(all(item["result"]["isError"] for item in responses[3:]))
        self.assertEqual(approval.calls, [("DP-1", 73)])
        direct = exchange(server.Server(), [{"id": 2, "method": "tools/list"}])[1]
        self.assertNotIn("set_brightness", [item["name"] for item in direct["result"]["tools"]])

    def test_partial_app_image_is_discarded_as_tool_error(self):
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / "capture.sock")
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            listener.bind(path)
            listener.listen(1)

            def send_partial_image():
                peer, _ = listener.accept()
                try:
                    peer.recv(4096)
                    peer.sendall(json.dumps({
                        "version": 1, "approved": True, "mimeType": "image/png",
                        "width": 2, "height": 2, "totalBytes": 100, "chunks": 1
                    }, separators=(",", ":")).encode())
                    peer.sendall(b"partial-png")
                finally:
                    peer.close()
                    listener.close()

            sender = threading.Thread(target=send_partial_image, daemon=True)
            sender.start()
            client = server.ConsentClient(path, timeout=2)
            response = exchange(server.Server(capture=True, app_consent_client=client),
                                [call("capture", output="DP-1")])
            sender.join(timeout=2)
            result = response[-1]["result"]
            self.assertTrue(result["isError"])
            self.assertNotIn("data", result["content"][0])

    def test_app_consent_cli_does_not_construct_desktop_backend(self):
        captured = {}

        def unexpected_desktop(_output):
            self.fail("app consent must not construct a direct desktop capture backend")

        class FakeConsentClient:
            pass

        class FakeServer:
            def __init__(self, desktop, capture, app_consent_client=None):
                captured.update(desktop=desktop, capture=capture,
                                app_consent_client=app_consent_client)

            def serve(self, _source, _dest):
                return None

        server.main(["--app-consent"], desktop_factory=unexpected_desktop,
                    server_factory=FakeServer, stdin=io.TextIOWrapper(io.BytesIO()),
                    stdout=io.StringIO(), consent_client_factory=FakeConsentClient)
        self.assertIsNone(captured["desktop"])
        self.assertTrue(captured["capture"])
        self.assertIsInstance(captured["app_consent_client"], FakeConsentClient)

    def test_enrollment_entry_point_serves_then_stops_on_closed_stdio(self):
        constructed = []

        class FakeDesktop:
            def __init__(self, output):
                constructed.append(output)
                self.capture_calls = 0

            def capture(self):
                self.capture_calls += 1
                raise AssertionError("fixture must never invoke desktop capture")

        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "initialize",
             "params": {"protocolVersion": "2025-11-25", "capabilities": {},
                        "clientInfo": {"name": "fixture", "version": "1"}}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        source = io.TextIOWrapper(io.BytesIO(
            b"".join(json.dumps(item).encode() + b"\n" for item in requests)
        ))
        destination = io.StringIO()
        # Real server loop receives EOF after tools/list and returns cleanly.
        server.main(["--output", "DP-1", "--allow-capture"],
                    desktop_factory=FakeDesktop, stdin=source, stdout=destination)
        self.assertEqual(constructed, ["DP-1"])
        self.assertEqual(len(destination.getvalue().splitlines()), 2)
        listed = json.loads(destination.getvalue().splitlines()[1])
        self.assertEqual([item["name"] for item in listed["result"]["tools"]],
                         ["version", "capture"])

    def test_malformed_capture_enrollment_fails_before_backend_creation(self):
        def unexpected_backend(_output):
            self.fail("invalid enrollment must fail before constructing a desktop backend")

        invalid_arguments = (
            ["--output", "DP-1"],
            ["--allow-capture"],
            ["--output", "DP-1", "--allow-capture", "--brightness-shell-pid", "123"],
            ["--output", "DP-1", "--allow-capture", "--enable-input"],
            ["--output", "DP-1", "--allow-capture", "--listen"],
        )
        for args in invalid_arguments:
            with self.subTest(args=args), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                server.main(args, desktop_factory=unexpected_backend)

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
                desktop = server.Desktop("DP-1")
                for options in ([output, output], [{**output, "scale": 2}], []):
                    run.return_value = json.dumps(options).encode()
                    with self.assertRaises(ValueError):
                        desktop.capture()
                self.assertTrue(all(c.args == ("hyprctl", "-j", "monitors") for c in run.call_args_list))


if __name__ == "__main__":
    unittest.main()
