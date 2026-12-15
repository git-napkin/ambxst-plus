import json
import os
import subprocess
import sys
import socket
import threading
import unittest
from unittest import mock

import broker_fixture
from broker_fixture import serve_one


class FakeBackend:
    def __init__(self):
        self.generation = 3
        self.values = []

    def set_brightness(self, value):
        self.values.append(value)


class BrokerFixtureTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.context = {
            "session_id": "app-session-1",
            "target": "DP-1",
            "target_revision": 4,
            "scope": frozenset({"set_brightness"}),
            "expires_at": 50.0,
            "generation": 3,
        }
        self.backend = FakeBackend()
        self.approvals = []

    def request(self, **overrides):
        value = {
            "version": 1,
            "session_id": "app-session-1",
            "target": "DP-1",
            "target_revision": 4,
            "action": "set_brightness",
            "value": 60,
        }
        value.update(overrides)
        return json.dumps(value, separators=(",", ":")).encode()

    def run_channel(self, payload, approve=None, expected_pid=None,
                    close_during_approval=False, close_fd=os.close):
        broker, client = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        # Arm credentials before a peer can enqueue data; late SO_PASSCRED can
        # produce the kernel's unauthenticated pid=0 default credentials.
        broker.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)

        def operator_approval(prompt):
            self.approvals.append(prompt)
            if close_during_approval:
                client.shutdown(socket.SHUT_RDWR)
                client.close()
            return True if approve is None else approve(prompt)

        outcome = {}
        worker = threading.Thread(
            target=lambda: outcome.setdefault(
                "result",
                serve_one(
                    broker,
                    os.getpid() if expected_pid is None else expected_pid,
                    lambda: dict(self.context),
                    operator_approval,
                    self.backend,
                    clock=lambda: self.now,
                    close_fd=close_fd,
                ),
            )
        )
        worker.start()
        try:
            if client.fileno() >= 0:
                client.send(payload)
                response = b""
                if client.fileno() >= 0:
                    try:
                        response = client.recv(128)
                    except OSError:
                        pass
            else:
                response = b""
        finally:
            if client.fileno() >= 0:
                client.close()
            worker.join(timeout=2)
        self.assertFalse(worker.is_alive(), "broker did not close its one channel")
        return outcome.get("result"), response

    def test_approved_scoped_request_reaches_fake_backend(self):
        result, response = self.run_channel(self.request())
        self.assertEqual(result, {"ok": True})
        self.assertEqual(json.loads(response), {"ok": True})
        self.assertEqual(self.backend.values, [60])
        self.assertEqual(len(self.approvals), 1)
        self.assertEqual(self.approvals[0].peer.pid, os.getpid())
        self.assertEqual(self.approvals[0].peer.uid, os.getuid())
        self.assertEqual(self.approvals[0].scope, frozenset({"set_brightness"}))

    def test_kernel_credentials_bind_the_actual_spawned_adapter_process(self):
        broker, adapter_channel = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        broker.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
        request = self.request()
        child_code = (
            "import socket,sys; "
            "channel=socket.socket(fileno=int(sys.argv[1])); "
            "channel.send(bytes.fromhex(sys.argv[2])); "
            "print(channel.recv(128).decode())"
        )
        process = subprocess.Popen(
            [sys.executable, "-c", child_code, str(adapter_channel.fileno()), request.hex()],
            pass_fds=(adapter_channel.fileno(),),
            stdout=subprocess.PIPE,
            text=True,
        )
        adapter_channel.close()
        try:
            result = serve_one(
                broker,
                process.pid,
                lambda: dict(self.context),
                lambda consent: self.approvals.append(consent) or True,
                self.backend,
                clock=lambda: self.now,
            )
            output, _ = process.communicate(timeout=2)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=2)
        self.assertEqual(result, {"ok": True})
        self.assertEqual(json.loads(output), {"ok": True})
        self.assertEqual(self.approvals[0].peer.pid, process.pid)
        self.assertEqual(self.backend.values, [60])

    def test_operator_denial_does_not_call_backend(self):
        result, response = self.run_channel(self.request(), approve=lambda _request: False)
        self.assertEqual(result, {"ok": False})
        self.assertEqual(json.loads(response), {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_approval_callback_exception_denies_and_closes_pidfd_and_channel(self):
        pidfd = os.open(os.devnull, os.O_RDONLY)
        real_close = os.close
        closed_fds = []

        def close_and_record(fd):
            closed_fds.append(fd)
            real_close(fd)

        def fail_approval(_request):
            raise RuntimeError("approval UI failed")

        with mock.patch.object(broker_fixture.os, "pidfd_open", return_value=pidfd):
            result, response = self.run_channel(
                self.request(), approve=fail_approval, close_fd=close_and_record
            )
        self.assertEqual(result, {"ok": False})
        self.assertEqual(json.loads(response), {"ok": False})
        self.assertEqual(closed_fds, [pidfd])
        self.assertEqual(self.backend.values, [])

    def test_backend_exception_returns_denial_and_closes_channel(self):
        def fail_backend(_value):
            raise RuntimeError("backend failed")

        self.backend.set_brightness = fail_backend
        result, response = self.run_channel(self.request())
        self.assertEqual(result, {"ok": False})
        self.assertEqual(json.loads(response), {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_changed_session_or_target_fails_after_approval(self):
        def approve(_request):
            self.context["target_revision"] += 1
            return True

        result, _response = self.run_channel(self.request(), approve=approve)
        self.assertEqual(result, {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_changed_app_session_invalidates_approval(self):
        def approve(_request):
            self.context["session_id"] = "replacement-session"
            return True

        result, _response = self.run_channel(self.request(), approve=approve)
        self.assertEqual(result, {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_backend_restart_invalidates_approval(self):
        def approve(_request):
            self.backend.generation += 1
            return True

        result, _response = self.run_channel(self.request(), approve=approve)
        self.assertEqual(result, {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_changed_expiry_during_approval_does_not_extend_visible_consent(self):
        self.context["expires_at"] = 20.0

        def extend_expiry(_request):
            self.now = 30.0
            self.context["expires_at"] = 100.0
            return True

        result, _response = self.run_channel(self.request(), approve=extend_expiry)
        self.assertEqual(result, {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_changed_scope_during_approval_invalidates_consent(self):
        def expand_scope(_request):
            self.context["scope"] = frozenset({"set_brightness", "query"})
            return True

        result, _response = self.run_channel(self.request(), approve=expand_scope)
        self.assertEqual(result, {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_unexpected_os_peer_is_rejected(self):
        result, _response = self.run_channel(
            self.request(), expected_pid=os.getpid() + 1
        )
        self.assertEqual(result, {"ok": False})
        self.assertEqual(self.approvals, [])
        self.assertEqual(self.backend.values, [])

    def test_dead_channel_before_action_is_rejected(self):
        result, _response = self.run_channel(self.request(), close_during_approval=True)
        self.assertEqual(result, {"ok": False})
        self.assertEqual(self.backend.values, [])

    def test_spoofed_target_and_unapproved_scope_are_rejected(self):
        for payload in (
            self.request(target="DP-2"),
            self.request(action="arbitrary_command"),
            self.request(value=True),
        ):
            with self.subTest(payload=payload):
                result, _response = self.run_channel(payload)
                self.assertEqual(result, {"ok": False})
        self.assertEqual(self.approvals, [])
        self.assertEqual(self.backend.values, [])

    def test_oversized_and_malformed_messages_fail_closed(self):
        for payload in (
            b"x" * 4097,
            b"{broken}\n",
            b'{"version":1,"version":1}\n',
        ):
            with self.subTest(length=len(payload)):
                result, _response = self.run_channel(payload)
                self.assertEqual(result, {"ok": False})
        self.assertEqual(self.backend.values, [])


if __name__ == "__main__":
    unittest.main()
