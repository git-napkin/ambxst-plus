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


class FakeResponse:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.closed = False

    def __iter__(self):
        return self.rows

    def close(self):
        self.closed = True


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

    def test_image_diagnostic_is_disabled_by_default_without_resolving_token_or_transport(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(chatgpt_plan_cli.Sessions, "access", side_effect=AssertionError("must not resolve token")):
            code = chatgpt_plan_cli.run(
                ["image-diagnostic", "--client-id", "client", "--subject", "subject", "--model", "model"],
                store_factory=lambda: FakeStore({("client", "subject"): {"expires_at": 9999999999}}),
                authority_factory=object, output=output, config_dir=directory,
                image_diagnostic_transport=lambda *_args: self.fail("disabled pilot must not call transport"),
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["state"], "image_diagnostic_disabled")

    def test_image_diagnostic_pilot_uses_one_fake_oauth_responses_request_for_exact_scope(self):
        import base64
        from scripts.ai.providers.chatgpt_plan_image_diagnostic import RESPONSES_URL

        store = FakeStore({("client-a", "subject-a"): {"expires_at": 9999999999}})
        output = io.StringIO()
        calls = []
        response = FakeResponse([
            "event: response.output_text.delta\n",
            'data: {"delta":"0384"}\n',
            "\n",
            "event: response.completed\n",
            'data: {"response":{}}\n',
            "\n",
        ])

        def fake_transport(url, headers, body):
            calls.append((url, headers, body))
            return response

        catalog_calls = []

        def fake_catalog(access_token, client_id, subject):
            catalog_calls.append((access_token, client_id, subject))
            return [{
                "model": "model-a", "provider": "chatgpt_plan", "visibility": "list",
                "client_id": client_id, "subject": subject, "requires_key": False,
            }]

        argv = ["image-diagnostic", "--client-id", "client-a", "--subject", "subject-a", "--model", "model-a"]
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(chatgpt_plan_cli.Sessions, "access", return_value="synthetic-oauth-token"), \
             patch("scripts.ai.providers.chatgpt_plan_image_diagnostic.secrets.randbelow", return_value=384):
            code = chatgpt_plan_cli.run(
                argv, store_factory=lambda: store, authority_factory=object, output=output,
                config_dir=directory, image_diagnostic_pilot=True,
                image_diagnostic_transport=fake_transport, image_diagnostic_catalog=fake_catalog,
            )
        self.assertEqual(code, 0)
        self.assertEqual(len(calls), 1)
        self.assertEqual(catalog_calls, [("synthetic-oauth-token", "client-a", "subject-a")])
        url, headers, body = calls[0]
        self.assertEqual(url, RESPONSES_URL)
        self.assertEqual(headers["Authorization"], "Bearer synthetic-oauth-token")
        self.assertEqual(body["model"], "model-a")
        self.assertNotIn("tools", body)
        self.assertFalse(body["store"])
        self.assertTrue(body["stream"])
        card = base64.b64decode(body["input"][0]["content"][1]["image_url"].split(",", 1)[1])
        self.assertTrue(card.startswith(b"\x89PNG\r\n\x1a\n"))
        result = json.loads(output.getvalue())
        self.assertEqual(result["state"], "image_diagnostic_result")
        self.assertEqual(result["status"], "verified")
        self.assertEqual((result["client_id"], result["subject"], result["model"]),
                         ("client-a", "subject-a", "model-a"))
        self.assertEqual(result["route"], RESPONSES_URL)
        self.assertGreater(result["expires_at"], 0)
        self.assertTrue(response.closed)

    def test_image_diagnostic_rejects_wrong_account_catalog_entry_before_inference(self):
        output = io.StringIO()
        diagnostic_calls = []
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(chatgpt_plan_cli.Sessions, "access", return_value="synthetic-token"):
            code = chatgpt_plan_cli.run(
                ["image-diagnostic", "--client-id", "client-a", "--subject", "subject-a", "--model", "model-b"],
                store_factory=lambda: FakeStore({("client-a", "subject-a"): {"expires_at": 9999999999}}),
                authority_factory=object, output=output, config_dir=directory,
                image_diagnostic_pilot=True,
                image_diagnostic_catalog=lambda *_args: [{
                    "model": "model-b", "provider": "chatgpt_plan", "visibility": "list",
                    "client_id": "client-b", "subject": "subject-b", "requires_key": False,
                }],
                image_diagnostic_transport=lambda *args: diagnostic_calls.append(args),
            )
        self.assertEqual(code, 0)
        result = json.loads(output.getvalue())
        self.assertEqual(result["state"], "image_diagnostic_unavailable")
        self.assertEqual(diagnostic_calls, [])

    def test_image_diagnostic_rejects_arbitrary_or_missing_slug_without_inference(self):
        identity = ("client-a", "subject-a")
        store = FakeStore({identity: {"expires_at": 9999999999}})
        catalog_calls = []
        diagnostic_calls = []

        def catalog(token, client_id, subject):
            catalog_calls.append((token, client_id, subject))
            return [{
                "model": "listed-model", "provider": "chatgpt_plan", "visibility": "list",
                "client_id": client_id, "subject": subject, "requires_key": False,
            }]

        for slug in ("arbitrary-model", ""):
            output = io.StringIO()
            with tempfile.TemporaryDirectory() as directory, \
                 patch.object(chatgpt_plan_cli.Sessions, "access", return_value="synthetic-token"):
                code = chatgpt_plan_cli.run(
                    ["image-diagnostic", "--client-id", identity[0], "--subject", identity[1], "--model", slug],
                    store_factory=lambda: store, authority_factory=object, output=output,
                    config_dir=directory, image_diagnostic_pilot=True,
                    image_diagnostic_catalog=catalog,
                    image_diagnostic_transport=lambda *args: diagnostic_calls.append(args),
                )
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(output.getvalue())["state"], "image_diagnostic_unavailable")
        self.assertEqual(len(catalog_calls), 2)
        self.assertEqual(diagnostic_calls, [])

    def test_image_diagnostic_missing_model_argument_stops_before_catalog_or_transport(self):
        output = io.StringIO()
        catalog_calls = []
        diagnostic_calls = []
        with self.assertRaises(SystemExit), \
             patch.object(chatgpt_plan_cli.Sessions, "access", side_effect=AssertionError("must not resolve token")):
            chatgpt_plan_cli.run(
                ["image-diagnostic", "--client-id", "client-a", "--subject", "subject-a"],
                store_factory=lambda: self.fail("argparse rejects before store access"),
                authority_factory=object, output=output, image_diagnostic_pilot=True,
                image_diagnostic_catalog=lambda *_args: catalog_calls.append(_args),
                image_diagnostic_transport=lambda *args: diagnostic_calls.append(args),
            )
        self.assertEqual(catalog_calls, [])
        self.assertEqual(diagnostic_calls, [])

    def test_image_diagnostic_wrong_selected_account_rejects_before_catalog_or_inference(self):
        output = io.StringIO()
        catalog_calls = []
        diagnostic_calls = []
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(chatgpt_plan_cli.Sessions, "access", side_effect=AssertionError("wrong account must not resolve")):
            code = chatgpt_plan_cli.run(
                ["image-diagnostic", "--client-id", "client-b", "--subject", "subject-b", "--model", "model-b"],
                store_factory=lambda: FakeStore({("client-a", "subject-a"): {"expires_at": 9999999999}}),
                authority_factory=object, output=output, config_dir=directory,
                image_diagnostic_pilot=True,
                image_diagnostic_catalog=lambda *_args: catalog_calls.append(_args),
                image_diagnostic_transport=lambda *args: diagnostic_calls.append(args),
            )
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(output.getvalue())["state"], "image_diagnostic_unavailable")
        self.assertEqual(catalog_calls, [])
        self.assertEqual(diagnostic_calls, [])
