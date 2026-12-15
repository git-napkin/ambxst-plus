import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import unittest

from session_boundary_fixture import serve_one


class FakeBackend:
    def __init__(self):
        self.generation = 7
        self.values = []

    def set_brightness(self, value):
        self.values.append(value)


class LocalSessionBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.backend = FakeBackend()
        self.context = {
            "session_id": "app-session-test",
            "target": "DP-test",
            "target_revision": 3,
            "scope": frozenset({"set_brightness"}),
            "generation": 5,
            "expires_at": 100.0,
        }
        self.approvals = []

    @staticmethod
    def _request(value=55):
        return json.dumps({"version": 1, "action": "set_brightness", "value": value})

    def _local_child_request(
        self, request, approve=lambda _prompt: True, second_packet=None,
        tolerate_protocol_reset=False,
    ):
        with tempfile.TemporaryDirectory(prefix="ambxst-mcp-session-") as runtime:
            path = str(Path(runtime) / "broker.sock")
            listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            listener.bind(path)
            os.chmod(path, 0o600)
            listener.listen(1)
            child = subprocess.Popen(
                [sys.executable, "-c", (
                    "import socket,sys; s=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET); "
                    "s.connect(sys.argv[1]); s.sendall(sys.argv[2].encode()); "
                    "s.sendall(sys.argv[3].encode()) if len(sys.argv)>3 else None; "
                    "print(s.recv(128).decode())"
                ), path, request] + ([second_packet] if second_packet is not None else []),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                connection, _ = listener.accept()
                result = serve_one(
                    connection,
                    lambda: dict(self.context),
                    lambda prompt: self.approvals.append(prompt) or approve(prompt),
                    self.backend,
                    clock=lambda: self.now,
                )
                output, error = child.communicate(timeout=3)
                if tolerate_protocol_reset:
                    self.assertTrue(
                        error == "" or "ConnectionResetError" in error,
                        error,
                    )
                else:
                    self.assertEqual(error, "")
            finally:
                listener.close()
                if child.poll() is None:
                    child.kill()
                    child.wait(timeout=2)
            try:
                client_result = json.loads(output)
            except json.JSONDecodeError:
                client_result = None
            return result, client_result, child.pid

    def test_kernel_session_identity_is_pid_uid_not_client_binary_claim(self):
        result, client_result, child_pid = self._local_child_request(self._request())
        prompt = self.approvals[0]
        self.assertEqual(result, {"ok": True})
        self.assertEqual(client_result, {"ok": True})
        self.assertEqual(prompt.peer.pid, child_pid)
        self.assertEqual(prompt.peer.uid, os.getuid())
        self.assertEqual(
            prompt.peer.display_identity,
            f"Local process session (UID {os.getuid()}, PID {child_pid})",
        )
        self.assertNotIn("python", prompt.peer.display_identity.lower())
        self.assertEqual(self.backend.values, [55])

    def test_each_new_local_connection_requires_its_own_approval(self):
        first, _, first_pid = self._local_child_request(self._request(30))
        second, _, second_pid = self._local_child_request(
            self._request(40), approve=lambda _prompt: False
        )
        self.assertEqual(first, {"ok": True})
        self.assertEqual(second, {"ok": False})
        self.assertEqual(len(self.approvals), 2)
        self.assertEqual(self.approvals[0].peer.pid, first_pid)
        self.assertEqual(self.approvals[1].peer.pid, second_pid)
        self.assertNotEqual(first_pid, second_pid)
        self.assertEqual(self.backend.values, [30])

    def test_target_change_during_visible_approval_denies_action(self):
        def change_target(_prompt):
            self.context["target_revision"] += 1
            return True

        result, client_result, _child_pid = self._local_child_request(
            self._request(), approve=change_target
        )
        self.assertEqual(result, {"ok": False})
        self.assertEqual(client_result, {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_expiry_change_cannot_extend_the_deadline_shown_for_approval(self):
        self.context["expires_at"] = 20.0

        def extend_expiry(_prompt):
            self.now = 30.0
            self.context["expires_at"] = 100.0
            return True

        result, client_result, _child_pid = self._local_child_request(
            self._request(), approve=extend_expiry
        )
        self.assertEqual(result, {"ok": False})
        self.assertEqual(client_result, {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_scope_change_during_approval_invalidates_the_request(self):
        def expand_scope(_prompt):
            self.context["scope"] = frozenset({"set_brightness", "query"})
            return True

        result, client_result, _child_pid = self._local_child_request(
            self._request(), approve=expand_scope
        )
        self.assertEqual(result, {"ok": False})
        self.assertEqual(client_result, {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_one_connection_cannot_queue_a_second_action(self):
        result, client_result, _child_pid = self._local_child_request(
            self._request(40), second_packet=self._request(70),
            tolerate_protocol_reset=True,
        )
        self.assertEqual(result, {"ok": False})
        self.assertEqual(self.approvals, [])
        self.assertEqual(self.backend.values, [])

    def test_malformed_or_unsupported_request_never_prompts_or_calls_backend(self):
        for request in (
            "{bad",
            '{"version":1,"action":"set_brightness","value":30,"value":80}',
            json.dumps({"version": 1, "action": "shell", "value": 1}),
            json.dumps({"version": 1, "action": "set_brightness", "value": True}),
            "x" * 4097,
        ):
            with self.subTest(request=request[:20]):
                result, client_result, _child_pid = self._local_child_request(request)
                self.assertEqual(result, {"ok": False})
                self.assertEqual(client_result, {"ok": False})
        self.assertEqual(self.approvals, [])
        self.assertEqual(self.backend.values, [])


if __name__ == "__main__":
    unittest.main()
