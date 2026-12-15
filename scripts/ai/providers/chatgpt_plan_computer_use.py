"""Safe Responses transport mapping for app-owned computer-use functions.

This intentionally maps only the app's consent and desktop-action tools. It
does not enable OpenAI's native computer-use tool, MCP, or arbitrary functions.
"""

import base64
import json


NAMESPACE = "local_computer"
ALLOWED_FUNCTIONS = frozenset(("request_computer_use", "use_computer"))


class UnsupportedPlanComputerUse(ValueError):
    """The plan route cannot safely represent this model/tool/history."""


def model_accepts_images(model):
    """Require explicit image-input evidence on the selected account model."""
    return isinstance(model, dict) and model.get("accepts_images") is True


def namespaced_tools(tools, model):
    mapped = []
    for tool in tools or []:
        name = tool.get("name")
        if name not in ALLOWED_FUNCTIONS:
            raise UnsupportedPlanComputerUse(
                "This ChatGPT plan route does not support local tools other than app-owned computer-use functions."
            )
        schema = tool.get("schema") or {}
        mapped.append({
            "type": "function",
            "name": name,
            "description": schema.get("description") or tool.get("description") or "",
            "parameters": schema.get("parameters") or tool.get("parameters") or {
                "type": "object", "properties": {}, "additionalProperties": False
            },
        })
    if mapped and not model_accepts_images(model):
        raise UnsupportedPlanComputerUse(
            "Selected ChatGPT plan model has no verified image-input capability."
        )
    if not mapped:
        return []
    return [{"type": "namespace", "name": NAMESPACE,
             "description": "App-owned local computer use, subject to the user's local consent settings.",
             "tools": mapped}]


def _image_item(attachment):
    if attachment.get("type") != "image":
        raise UnsupportedPlanComputerUse("ChatGPT plan supports image attachments only for computer-use screenshots.")
    data = attachment.get("base64") or ""
    try:
        decoded = base64.b64decode(data, validate=True)
    except (ValueError, TypeError) as exc:
        raise UnsupportedPlanComputerUse("Screenshot attachment is not valid base64.") from exc
    if not decoded:
        raise UnsupportedPlanComputerUse("Screenshot attachment is empty.")
    mime = attachment.get("mimeType") or "image/png"
    if not mime.startswith("image/"):
        raise UnsupportedPlanComputerUse("Screenshot attachment must use an image MIME type.")
    return {"type": "input_image", "image_url": "data:%s;base64,%s" % (mime, data), "detail": "auto"}


def responses_input(messages, model):
    """Convert app transcript to ordered Responses input items."""
    has_images = any(msg.get("attachments") for msg in messages or [])
    if has_images and not model_accepts_images(model):
        raise UnsupportedPlanComputerUse(
            "Selected ChatGPT plan model has no verified image-input capability."
        )
    result = []
    for msg in messages or []:
        role = msg.get("role", "user")
        if role in ("system", "developer"):
            continue
        if role in ("user", "assistant"):
            content = []
            text = msg.get("content") or ""
            if text:
                content.append({"type": "input_text", "text": text})
            content.extend(_image_item(att) for att in (msg.get("attachments") or []))
            if content:
                result.append({"role": role, "content": content})
            if msg.get("tool_calls"):
                for call in msg["tool_calls"]:
                    fn = (call.get("function") or {})
                    name = fn.get("name")
                    call_id = call.get("id")
                    if name not in ALLOWED_FUNCTIONS or not call_id:
                        raise UnsupportedPlanComputerUse("Unsupported or incomplete computer-use function call history.")
                    result.append({"type": "function_call", "call_id": call_id,
                                   "name": name, "arguments": fn.get("arguments") or "{}"})
            continue
        if role == "tool":
            name = msg.get("name")
            call_id = msg.get("tool_call_id")
            if name not in ALLOWED_FUNCTIONS or not call_id:
                raise UnsupportedPlanComputerUse("Unsupported or incomplete computer-use function result.")
            result.append({"type": "function_call_output", "call_id": call_id,
                           "output": msg.get("content") or ""})
            # Keep the screenshot immediately after its matching tool result.
            if msg.get("attachments"):
                result.append({"role": "user", "content": [
                    {"type": "input_text", "text": "Current local desktop screenshot."},
                    *(_image_item(att) for att in msg["attachments"]),
                ]})
            continue
        raise UnsupportedPlanComputerUse("Unsupported message type in ChatGPT plan computer-use history.")
    return result


def completed_function_calls(payload):
    """Extract only the supported app-local function calls from a final event."""
    calls = []
    output = (payload.get("response") or {}).get("output") or payload.get("output") or []
    for item in output:
        if item.get("type") != "function_call":
            continue
        name = item.get("name")
        call_id = item.get("call_id")
        if name not in ALLOWED_FUNCTIONS or not call_id:
            raise UnsupportedPlanComputerUse("Responses returned an unsupported local computer-use function.")
        try:
            args = json.loads(item.get("arguments") or "{}")
        except (TypeError, json.JSONDecodeError) as exc:
            raise UnsupportedPlanComputerUse("Responses returned invalid computer-use function arguments.") from exc
        if not isinstance(args, dict):
            raise UnsupportedPlanComputerUse("Responses returned non-object computer-use arguments.")
        calls.append({"type": "tool_call", "id": call_id, "name": name, "args": args})
    return calls
