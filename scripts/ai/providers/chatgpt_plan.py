"""ChatGPT plan Responses route. OAuth access tokens only, with no API-key fallback."""
import json
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .base import Provider

MODELS_URL = "https://api.openai.com/v1/models"
RESPONSES_URL = "https://api.openai.com/v1/responses"


def normalize_plan_model(item, client_id, subject):
    """Preserve account binding and conservative capabilities on picker entries."""
    return {
        "model": item["slug"],
        "name": item["display_name"],
        "provider": "chatgpt_plan",
        "visibility": item.get("visibility", ""),
        "client_id": client_id,
        "subject": subject,
        "accepts_images": False,
        "requires_key": False,
    }


def list_account_models(access_token, client_id, subject, transport=None):
    request = Request(MODELS_URL, headers={"Authorization": "Bearer " + access_token})
    response = (transport or urlopen)(request, timeout=30)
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
        return urlopen(request, timeout=90)

    def stream_chat(self, messages, tools, temperature, max_tokens, model, api_key, endpoint=""):
        if not api_key:
            yield {"type": "error", "error": "ChatGPT plan session is unavailable. Sign in again."}
            return
        if tools:
            yield {"type": "error", "error": "This ChatGPT plan route does not support local tools yet."}
            return
        instructions, inputs = [], []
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
                            elif event_name in ("response.failed", "error"):
                                yield {"type": "error", "error": payload.get("error", "Responses request failed")}
                                return
                            elif event_name == "response.completed":
                                completed = True
                        event_name, payload_lines = "", []
                    elif line.startswith("event:"):
                        event_name = line[6:].strip()
                    elif line.startswith("data:"):
                        payload_lines.append(line[5:].lstrip())
                if payload_lines:
                    payload = json.loads("\n".join(payload_lines))
                    if event_name == "response.completed":
                        completed = True
                if not completed:
                    yield {"type": "error", "error": "Responses stream ended before completion"}
            finally:
                response.close()
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            yield {"type": "error", "error": str(exc)}
