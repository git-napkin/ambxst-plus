import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError
from unittest.mock import patch

from scripts.ai.providers import get_provider
from scripts.ai.providers.chatgpt_plan import (
    ChatGPTPlanProvider, MODELS_URL, RESPONSES_URL, list_account_models,
)


class FakeStream:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.closed = False

    def __iter__(self):
        return self.rows

    def close(self):
        self.closed = True


class ProviderTests(unittest.TestCase):
    def test_authenticated_catalog_and_responses_requests_do_not_follow_redirects(self):
        first_seen, target_seen = [], []

        class TargetHandler(BaseHTTPRequestHandler):
            def _capture(self):
                target_seen.append((self.command, self.path, self.headers.get("Authorization")))
                self.send_response(200)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = _capture
            do_POST = _capture

            def log_message(self, *_args):
                pass

        target = HTTPServer(("127.0.0.1", 0), TargetHandler)
        target_url = "http://127.0.0.1:%d/redirect-target" % target.server_port

        class RedirectHandler(BaseHTTPRequestHandler):
            def _redirect(self):
                first_seen.append((self.command, self.path, self.headers.get("Authorization")))
                self.send_response(302)
                self.send_header("Location", target_url)
                self.send_header("Content-Length", "0")
                self.end_headers()

            do_GET = _redirect
            do_POST = _redirect

            def log_message(self, *_args):
                pass

        redirect = HTTPServer(("127.0.0.1", 0), RedirectHandler)
        redirect_url = "http://127.0.0.1:%d/models" % redirect.server_port
        threads = [threading.Thread(target=server.serve_forever, daemon=True)
                   for server in (target, redirect)]
        for thread in threads:
            thread.start()
        try:
            with patch("scripts.ai.providers.chatgpt_plan.MODELS_URL", redirect_url):
                with self.assertRaises(HTTPError) as catalog_error:
                    list_account_models("synthetic-bearer", "client", "subject")
            self.assertEqual(catalog_error.exception.code, 302)
            catalog_error.exception.close()

            with self.assertRaises(HTTPError) as response_error:
                ChatGPTPlanProvider._post(redirect_url, {
                    "Authorization": "Bearer synthetic-bearer",
                    "Content-Type": "application/json",
                }, {"model": "synthetic-model"})
            self.assertEqual(response_error.exception.code, 302)
            response_error.exception.close()
        finally:
            for server in (redirect, target):
                server.shutdown()
                server.server_close()
            for thread in threads:
                thread.join(timeout=2)

        self.assertEqual(first_seen, [
            ("GET", "/models", "Bearer synthetic-bearer"),
            ("POST", "/models", "Bearer synthetic-bearer"),
        ])
        self.assertEqual(target_seen, [])

    def test_account_catalog_filters_to_visible_models_and_binds_account(self):
        class Reply:
            def read(self):
                return json.dumps({"models": [
                    {"slug": "gpt-plan", "display_name": "Plan model", "visibility": "list"},
                    {"slug": "hidden", "display_name": "Hidden", "visibility": "hidden"},
                ]}).encode()

            def close(self):
                pass

        captured = []

        def transport(request, timeout):
            captured.append((request.full_url, request.get_header("Authorization"), timeout))
            return Reply()

        models = list_account_models("oauth-token", "client-a", "subject-a", transport)
        self.assertEqual(captured[0][0], MODELS_URL)
        self.assertEqual(captured[0][1], "Bearer oauth-token")
        self.assertEqual([model["model"] for model in models], ["gpt-plan"])
        self.assertEqual(models[0]["client_id"], "client-a")
        self.assertEqual(models[0]["subject"], "subject-a")

    def test_responses_route_uses_plan_bearer_and_required_request_fields(self):
        stream = FakeStream([
            b"event: response.output_text.delta\n",
            b"data: {\"delta\":\"Hello\"}\n",
            b"\n",
            b"event: response.completed\n",
            b"data: {\"type\":\"response.completed\"}\n",
            b"\n",
        ])
        captured = {}

        def transport(url, headers, body):
            captured.update(url=url, headers=headers, body=body)
            return stream

        provider = ChatGPTPlanProvider(transport)
        events = list(provider.stream_chat(
            [{"role": "system", "content": "Be concise"},
             {"role": "user", "content": "Hi"}],
            [], 0.5, 20, {"model": "gpt-plan"}, "oauth-token"))
        self.assertEqual(captured["url"], RESPONSES_URL)
        self.assertEqual(captured["headers"]["Authorization"], "Bearer oauth-token")
        self.assertTrue(captured["body"]["stream"])
        self.assertFalse(captured["body"]["store"])
        self.assertEqual(captured["body"]["instructions"], "Be concise")
        self.assertEqual(captured["body"]["input"], [{"role": "user", "content": "Hi"}])
        self.assertEqual(events, [{"type": "token", "text": "Hello"}])
        self.assertTrue(stream.closed)

    def test_plan_route_fails_without_oauth_and_never_uses_tools_or_images(self):
        provider = ChatGPTPlanProvider(lambda *_: self.fail("transport must not run"))
        for token, tools, messages, expected in [
            ("", [], [{"role": "user", "content": "Hi"}], "session is unavailable"),
            ("oauth", [{"name": "run_shell_command"}], [{"role": "user", "content": "Hi"}],
             "does not support local tools"),
            ("oauth", [], [{"role": "user", "content": "Hi", "attachments": [{"type": "image"}]}],
             "text messages only"),
        ]:
            event = list(provider.stream_chat(messages, tools, None, None,
                                               {"model": "gpt-plan"}, token))[0]
            self.assertEqual(event["type"], "error")
            self.assertIn(expected, event["error"])

    def test_provider_selection_keeps_plan_route_separate(self):
        self.assertIsInstance(get_provider({"provider": "chatgpt_plan"}), ChatGPTPlanProvider)
        self.assertEqual(get_provider({"provider": "openai"}).name, "openai")
        self.assertIsInstance(
            get_provider({"provider": "chatgpt_plan", "endpoint": "https://custom.example/v1"}),
            ChatGPTPlanProvider)

    def test_normalized_plan_model_hits_production_computer_use_vision_gate(self):
        import io
        from scripts.ai.agent import Agent
        from scripts.ai.models import model_supports_vision

        catalog_model = list_account_models(
            "fake-catalog-token", "client-text", "subject-text",
            lambda *_args, **_kwargs: type("Reply", (), {
                "read": lambda self: json.dumps({"models": [{
                    "slug": "gpt-text-only", "display_name": "Text model", "visibility": "list"
                }]}).encode(),
                "close": lambda self: None,
            })(),
        )[0]
        normalized = {
            "model": catalog_model["model"],
            "provider": catalog_model["provider"],
            "client_id": catalog_model["client_id"],
            "subject": catalog_model["subject"],
            "accepts_images": catalog_model["accepts_images"],
        }
        self.assertTrue(normalized["model"])
        self.assertFalse(model_supports_vision(normalized))

        agent = Agent(stdin=io.StringIO(), stdout=io.StringIO())
        events = []
        agent.emit = events.append
        agent._apply_sampling = lambda _payload: None
        agent.computer_use_approved = True
        agent.ctx.computer_use_approved = True
        agent.ctx._chat_model = dict(normalized)
        agent.ctx.model = dict(normalized)
        agent.ctx.computer_use_model = {}
        agent._clear_computer_use = lambda: setattr(agent, "computer_use_approved", False)

        agent.handle_command({"cmd": "set_model", "model": normalized})

        self.assertFalse(agent.computer_use_approved)
        self.assertEqual(events[0]["type"], "error")
        self.assertIn("requires a vision-capable model", events[0]["error"])
        self.assertEqual(agent._tool_schemas(), [])

    def test_agent_plan_model_never_falls_back_to_keystore_api_key(self):
        from scripts.ai.agent import Agent
        class KeySpy:
            def get_key(self, _provider):
                self.fail("plan route must never read API-key storage")

        agent = object.__new__(Agent)
        agent.model = {"provider": "chatgpt_plan", "model": "gpt-plan"}
        agent.ctx = KeySpy()
        with self.assertRaisesRegex(Exception, "signed-in ChatGPT plan model"):
            agent._api_key()

    def test_normalized_duplicate_slug_retains_account_binding_to_transport(self):
        responses = [
            {"slug": "shared", "display_name": "Shared", "visibility": "list"}
        ]

        class Reply:
            def read(self):
                return json.dumps({"models": responses}).encode()

            def close(self):
                pass

        def catalog_transport(_request, timeout):
            return Reply()

        first = list_account_models("catalog-token-a", "client-a", "subject-a",
                                    catalog_transport)[0]
        second = list_account_models("catalog-token-b", "client-b", "subject-b",
                                     catalog_transport)[0]
        self.assertEqual(first["model"], "shared")
        self.assertEqual(second["model"], "shared")
        self.assertFalse(first["accepts_images"])
        self.assertFalse(first["requires_key"])
        self.assertNotEqual(
            (first["client_id"], first["subject"]),
            (second["client_id"], second["subject"]),
        )

        class AccountSessions:
            def access(self, identity):
                return {"client-a": "oauth-a", "client-b": "oauth-b"}[identity[0]]

        from scripts.ai.providers.chatgpt_plan import get_plan_access_token
        selected_token = get_plan_access_token(second, AccountSessions())
        stream = FakeStream([
            b"event: response.completed\n",
            b"data: {\"type\":\"response.completed\"}\n",
            b"\n",
        ])
        captured = {}

        def inference_transport(url, headers, body):
            captured.update(headers=headers, body=body)
            return stream

        events = list(ChatGPTPlanProvider(inference_transport).stream_chat(
            [{"role": "user", "content": "Account B"}], [], None, None, second, selected_token))
        self.assertEqual(captured["headers"]["Authorization"], "Bearer oauth-b")
        self.assertEqual(captured["body"]["model"], "shared")
        self.assertEqual(events, [])

    def test_qml_model_normalization_and_deduplication_preserve_account_identity(self):
        from pathlib import Path
        source = Path("modules/services/Ai.qml").read_text()
        self.assertIn('client_id: item.client_id || ""', source)
        self.assertIn('subject: item.subject || ""', source)
        self.assertIn('accepts_images: item.accepts_images !== false', source)
        self.assertIn('model.client_id || "", model.subject || ""', source)
        self.assertIn('String(a.client_id || "") === String(b.client_id || "")', source)
        self.assertIn('String(a.subject || "") === String(b.subject || "")', source)
        self.assertIn('if (root.isSameModel(updated[j], m))', source)
