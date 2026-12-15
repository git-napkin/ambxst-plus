"""ChatGPT plan Responses route. OAuth access tokens only, with no API-key fallback."""
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request

from ..chatgpt_responses import open_no_redirect
from .base import Provider

MODELS_URL = "https://api.openai.com/v1/models"
RESPONSES_URL = "https://api.openai.com/v1/responses"


def normalize_plan_model(item, client_id, subject):
    """Preserve account binding and conservative capabilities on picker entries."""
    modalities = item.get("input_modalities")
    accepts_images = isinstance(modalities, list) and "image" in modalities
    return {
        "model": item["slug"],
        "name": item["display_name"],
        "provider": "chatgpt_plan",
        "visibility": item.get("visibility", ""),
        "client_id": client_id,
        "subject": subject,
        # Never infer vision from a model name or display label. Only an
        # explicit image modality from the authenticated catalog enables it.
        "accepts_images": accepts_images,
        "requires_key": False,
    }


def list_account_models(access_token, client_id, subject, transport=None):
    request = Request(MODELS_URL, headers={"Authorization": "Bearer " + access_token})
    response = (transport or open_no_redirect)(request, timeout=30)
    try:
        data = json.loads(response.read().decode("utf-8"))
    finally:
        response.close()
    items = data.get("models", [])
    return [normalize_plan_model(item, client_id, subject)
            for item in items if item.get("visibility") == "list"
            and item.get("slug") and item.get("display_name")]


def get_plan_access_token(model, sessions):
    client_id = (model or {}).get("client_id") or ""
    subject = (model or {}).get("subject") or ""
    if not client_id or not subject:
        raise ValueError("Select a signed-in ChatGPT plan model.")
    return sessions.access((client_id, subject))


class ChatGPTPlanProvider(Provider):
    name = "chatgpt_plan"

    def __init__(self, transport=None):
        self.transport = transport or self._post

    @staticmethod
    def _post(url, headers, body):
        request = Request(url, data=json.dumps(body).encode(),
                          headers=headers, method="POST")
        return open_no_redirect(request, timeout=90)

    def stream_chat(self, messages, tools, temperature, max_tokens, model, api_key, endpoint=""):
        if not api_key:
            yield {"type": "error", "error": "ChatGPT plan session is unavailable. Sign in again."}
            return
        computer_use = bool(tools)
        if computer_use:
            try:
                from .chatgpt_plan_computer_use import namespaced_tools, responses_input
                mapped_tools = namespaced_tools(tools, model)
                computer_use_inputs = responses_input(messages, model)
            except ValueError as exc:
                yield {"type": "error", "error": str(exc)}
                return
        else:
            mapped_tools, computer_use_inputs = [], []
        instructions, inputs = [], list(computer_use_inputs)
        if computer_use:
            for message in messages or []:
                if message.get("role") in ("system", "developer"):
                    instructions.append(message.get("content") or "")
        else:
            for message in messages or []:
                role = message.get("role", "user")
                if role in ("system", "developer"):
                    instructions.append(message.get("content") or "")
                    continue
                if role not in ("user", "assistant") or message.get("attachments") or message.get("tool_calls"):
                    yield {"type": "error", "error": "This ChatGPT plan route supports text messages only."}
                    return
                inputs.append({"role": role, "content": message.get("content") or ""})
        body = {"model": model.get("model") or model.get("slug"), "instructions": "\n\n".join(instructions),
                "input": inputs, "store": False, "stream": True}
        if mapped_tools:
            body["tools"] = mapped_tools
        try:
            response = self.transport(RESPONSES_URL, {
                "Authorization": "Bearer " + api_key,
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
            }, body)
            completed = False
            try:
                event_name, payload_lines = "", []
                for raw in response:
                    line = raw.decode("utf-8").rstrip("\r\n") if isinstance(raw, bytes) else raw.rstrip("\r\n")
                    if not line:
                        if payload_lines:
                            payload = json.loads("\n".join(payload_lines))
                            if event_name == "response.output_text.delta":
                                yield {"type": "token", "text": payload.get("delta", "")}
                            elif event_name == "response.completed":
                                completed = True
                                if computer_use:
                                    from .chatgpt_plan_computer_use import completed_function_calls
                                    for call in completed_function_calls(payload):
                                        yield call
                            elif event_name in ("response.failed", "error"):
                                yield {"type": "error", "error": payload.get("error", "Responses request failed")}
                                return
                        event_name, payload_lines = "", []
                    elif line.startswith("event:"):
                        event_name = line[6:].strip()
                    elif line.startswith("data:"):
                        payload_lines.append(line[5:].lstrip())
                if payload_lines:
                    payload = json.loads("\n".join(payload_lines))
                    if event_name == "response.completed":
                        completed = True
                        if computer_use:
                            from .chatgpt_plan_computer_use import completed_function_calls
                            for call in completed_function_calls(payload):
                                yield call
                if not completed:
                    yield {"type": "error", "error": "Responses stream ended before completion"}
            finally:
                response.close()
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            yield {"type": "error", "error": str(exc)}
