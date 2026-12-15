import io
import json
import tempfile
import unittest
from unittest.mock import patch

from scripts.ai import chatgpt_plan_cli


class FakeStore(dict):
    def identities(self):
        return list(self)


class FakeServer:
    def __init__(self, *_args, **_kwargs):
        self.attempt = type("Attempt", (), {
            "browser_url": lambda _: "https://auth.openai.com/api/accounts/authorize?client_id=dynamic_agent_client",
            "redirect_uri": "http://127.0.0.1:1234/auth/callback",
        })()
        self.callback_received = type("Event", (), {"is_set": lambda _: True})()
        self.callback_target = "/auth/callback?fake"
        self.timeout = None
        self.closed = False
        self.clock = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.closed = True
        return False

    def handle_request(self):
        self.clock[0] += self.timeout


class CliTests(unittest.TestCase):
    def test_status_unconfigured_and_expired(self):
        store = FakeStore()
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            code = chatgpt_plan_cli.run(["status"], store_factory=lambda: store,
                authority_factory=object, output=output, config_dir=directory)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["state"], "signed_out")

        store[("client", "subject")] = {"expires_at": 1, "scope": ""}
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            chatgpt_plan_cli.run(["status"], store_factory=lambda: store,
                authority_factory=object, output=output, config_dir=directory)
        self.assertEqual(json.loads(output.getvalue())["state"], "expired")

    def test_signin_uses_cli_flow_with_mocked_authority(self):
        store = FakeStore()
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(chatgpt_plan_cli.Sessions, "complete", return_value=("client", "subject")):
            code = chatgpt_plan_cli.run(["signin"], store_factory=lambda: store,
                authority_factory=object, listener_factory=FakeServer,
                output=output, config_dir=directory)
        self.assertEqual(code, 0)
        rows = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual(rows[0]["state"], "waiting_for_authorization")
        self.assertEqual(rows[1]["state"], "connected")

    def test_signin_has_overall_deadline_and_closes_listener(self):
        output = io.StringIO()
        clock = [0.0]
        servers = []

        def listener_factory(*args, **kwargs):
            server = FakeServer(*args)
            server.callback_received = type("Event", (), {"is_set": lambda _: False})()
            server.clock = clock
            servers.append(server)
            return server

        with tempfile.TemporaryDirectory() as directory:
            code = chatgpt_plan_cli.run(["signin"], store_factory=FakeStore,
                authority_factory=object, listener_factory=listener_factory,
                output=output, config_dir=directory, monotonic=lambda: clock[0],
                signin_timeout=2)
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(output.getvalue().splitlines()[-1])["error"],
                         "Sign-in timed out")
        self.assertTrue(servers[0].closed)

    def test_signout_reports_remote_revocation(self):
        store = FakeStore({("client", "subject"): {"refresh_token": "fake"}})
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(chatgpt_plan_cli.Sessions, "sign_out", return_value=False):
            code = chatgpt_plan_cli.run(["signout", "--client-id", "client", "--subject", "subject"],
                store_factory=lambda: store, authority_factory=object,
                output=output, config_dir=directory)
        self.assertEqual(code, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["state"], "signed_out")
        self.assertFalse(result["remote_revocation_confirmed"])
