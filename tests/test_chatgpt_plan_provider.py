import json
import unittest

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

    def test_plan_model_is_marked_text_only_for_computer_use_gate(self):
        from scripts.ai.models import model_supports_vision
        self.assertFalse(model_supports_vision({
            "provider": "chatgpt_plan", "accepts_images": False,
        }))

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
