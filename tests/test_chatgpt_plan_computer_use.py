import base64
import json
import unittest

from scripts.ai.providers.chatgpt_plan import ChatGPTPlanProvider, list_account_models
from scripts.ai.providers.chatgpt_plan_computer_use import (
    UnsupportedPlanComputerUse,
    completed_function_calls,
    namespaced_tools,
    responses_input,
)


class FakeStream:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.closed = False

    def __iter__(self):
        return self.rows

    def close(self):
        self.closed = True


def event(name, payload):
    return ["event: %s\n" % name, "data: %s\n" % json.dumps(payload), "\n"]


class PlanComputerUseTransportTests(unittest.TestCase):
    def test_image_capability_requires_explicit_authenticated_catalog_modality(self):
        models = list_account_models("token", "client", "subject", lambda *_a, **_k: type("Reply", (), {
            "read": lambda self: json.dumps({"models": [
                {"slug": "text", "display_name": "Text", "visibility": "list"},
                {"slug": "vision", "display_name": "Vision", "visibility": "list",
                 "input_modalities": ["text", "image"]},
            ]}).encode(),
            "close": lambda self: None,
        })())
        self.assertFalse(models[0]["accepts_images"])
        self.assertTrue(models[1]["accepts_images"])
        tool = {"name": "use_computer", "parameters": {"type": "object", "properties": {}}}
        with self.assertRaisesRegex(UnsupportedPlanComputerUse, "no verified image-input"):
            namespaced_tools([tool], models[0])

    def test_only_namespaced_app_computer_use_tools_are_advertised(self):
        model = {"accepts_images": True}
        tools = namespaced_tools([
            {"name": "request_computer_use", "description": "Ask local consent", "parameters": {"type": "object"}},
            {"name": "use_computer", "description": "Perform local action", "parameters": {"type": "object"}},
        ], model)
        self.assertEqual(tools[0]["type"], "namespace")
        self.assertEqual(tools[0]["name"], "local_computer")
        self.assertEqual([item["name"] for item in tools[0]["tools"]],
                         ["request_computer_use", "use_computer"])
        for forbidden in ("run_shell_command", "computer_use", "tool_search"):
            with self.assertRaises(UnsupportedPlanComputerUse):
                namespaced_tools([{"name": forbidden}], model)

    def test_agent_advertises_only_gated_computer_use_tools_for_vision_model(self):
        import io
        from scripts.ai.agent import Agent
        from scripts.ai.execution_profile import NEVER

        agent = Agent(stdin=io.StringIO(), stdout=io.StringIO())
        agent.model = {"provider": "chatgpt_plan", "model": "image-model", "accepts_images": True}
        agent.ctx.profile.computer_use = "AlwaysAsk"
        tools = agent._tool_schemas()
        self.assertEqual({tool["name"] for tool in tools}, {"request_computer_use", "use_computer"})
        agent.ctx.profile.computer_use = NEVER
        self.assertEqual(agent._tool_schemas(), [])
        agent.model["accepts_images"] = False
        agent.ctx.profile.computer_use = "AlwaysAsk"
        self.assertEqual(agent._tool_schemas(), [])

    def test_responses_input_keeps_function_call_output_and_screenshot_order(self):
        fake_jpeg = base64.b64encode(b"synthetic jpeg bytes").decode("ascii")
        items = responses_input([
            {"role": "system", "content": "Use local tools only."},
            {"role": "user", "content": "Read this screen."},
            {"role": "assistant", "content": "I will request desktop access.", "tool_calls": [{
                "id": "call_request_1", "type": "function",
                "function": {"name": "request_computer_use", "arguments": "{\"task_summary\":\"Read screen\"}"},
            }]},
            {"role": "tool", "tool_call_id": "call_request_1", "name": "request_computer_use",
             "content": "consent granted"},
            {"role": "assistant", "content": "", "tool_calls": [{
                "id": "call_screen_2", "type": "function",
                "function": {"name": "use_computer", "arguments": "{\"action\":\"screenshot\"}"},
            }]},
            {"role": "tool", "tool_call_id": "call_screen_2", "name": "use_computer",
             "content": "screenshot captured", "attachments": [{
                 "type": "image", "base64": fake_jpeg, "mimeType": "image/jpeg",
             }]},
        ], {"accepts_images": True})
        self.assertEqual([item.get("call_id") for item in items if item.get("type") == "function_call"],
                         ["call_request_1", "call_screen_2"])
        first_call_index = next(i for i, item in enumerate(items)
                                if item.get("type") == "function_call" and item["call_id"] == "call_request_1")
        self.assertEqual(items[first_call_index - 1]["content"][0]["text"],
                         "I will request desktop access.")
        output_index = next(i for i, item in enumerate(items)
                            if item.get("type") == "function_call_output" and item["call_id"] == "call_screen_2")
        image_index = next(i for i, item in enumerate(items)
                           if item.get("role") == "user" and any(part.get("type") == "input_image"
                                                                   for part in item.get("content", [])))
        self.assertEqual(image_index, output_index + 1)
        image = items[image_index]["content"][1]
        self.assertEqual(image["type"], "input_image")
        self.assertEqual(image["image_url"], "data:image/jpeg;base64," + fake_jpeg)

    def test_screenshot_is_rejected_without_explicit_image_capability(self):
        with self.assertRaisesRegex(UnsupportedPlanComputerUse, "no verified image-input"):
            responses_input([{"role": "user", "content": "Look", "attachments": [{
                "type": "image", "base64": base64.b64encode(b"x").decode(),
            }]}], {"accepts_images": False})

    def test_provider_uses_plan_bearer_and_returns_the_original_function_call_id(self):
        stream = FakeStream(event("response.completed", {"response": {"output": [{
            "type": "function_call", "call_id": "call_original_42",
            "name": "use_computer", "arguments": "{\"action\":\"snapshot\"}",
        }]}}))
        captured = {}

        def transport(url, headers, body):
            captured.update(url=url, headers=headers, body=body)
            return stream

        events = list(ChatGPTPlanProvider(transport).stream_chat(
            [{"role": "user", "content": "Read the current screen."}],
            [{"name": "use_computer", "parameters": {"type": "object", "properties": {}}}],
            None, None, {"model": "verified-image-model", "accepts_images": True}, "oauth-plan-token"))
        self.assertEqual(captured["headers"]["Authorization"], "Bearer oauth-plan-token")
        self.assertEqual(captured["body"]["tools"][0]["type"], "namespace")
        self.assertEqual(captured["body"]["input"][0]["content"][0]["type"], "input_text")
        self.assertEqual(events, [{"type": "tool_call", "id": "call_original_42",
                                   "name": "use_computer", "args": {"action": "snapshot"}}])
        self.assertTrue(stream.closed)

    def test_completed_response_rejects_unsupported_or_malformed_call(self):
        with self.assertRaises(UnsupportedPlanComputerUse):
            completed_function_calls({"output": [{"type": "function_call", "name": "run_shell_command",
                                                    "call_id": "call_bad", "arguments": "{}"}]})
        with self.assertRaises(UnsupportedPlanComputerUse):
            completed_function_calls({"output": [{"type": "function_call", "name": "use_computer",
                                                    "call_id": "call_bad", "arguments": "[]"}]})


if __name__ == "__main__":
    unittest.main()
