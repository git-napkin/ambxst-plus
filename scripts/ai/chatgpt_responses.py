"""Small client for the documented ChatGPT-plan Responses HTTP route."""
import json
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

ENDPOINT = "https://api.openai.com/v1/responses"


class InferenceError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_no_redirect(request, timeout):
    """Open an authenticated plan request without following any redirect."""
    return build_opener(NoRedirect).open(request, timeout=timeout)


class Responses:
    def __init__(self, transport=None):
        self.transport = transport or self._post

    @staticmethod
    def _post(url, headers, body):
        request = Request(url, data=json.dumps(body).encode(),
                          headers=headers, method="POST")
        return open_no_redirect(request, timeout=60)

    def stream(self, access_token, model, input_items, instructions="", tools=()):
        body = {"model": model, "input": input_items, "instructions": instructions,
                "store": False, "stream": True}
        if tools:
            body["tools"] = list(tools)
        response = self.transport(ENDPOINT, {
            "Authorization": "Bearer " + access_token,
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        }, body)
        completed = False
        event_name, data_lines = "", []

        def decode():
            if not data_lines:
                return None
            return event_name, json.loads("\n".join(data_lines))

        try:
            for raw in response:
                line = raw.decode("utf-8").rstrip("\r\n") if isinstance(raw, bytes) else raw.rstrip("\r\n")
                if not line:
                    event = decode()
                    if event:
                        name, payload = event
                        if name == "response.completed":
                            completed = True
                        if name in ("response.failed", "error"):
                            raise InferenceError(payload.get("error", payload))
                        yield name, payload
                    event_name, data_lines = "", []
                elif line.startswith("event:"):
                    event_name = line[6:].strip()
                elif line.startswith("data:"):
                    data_lines.append(line[5:].lstrip())
            event = decode()
            if event:
                name, payload = event
                if name == "response.completed":
                    completed = True
                if name in ("response.failed", "error"):
                    raise InferenceError(payload.get("error", payload))
                yield name, payload
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise InferenceError(str(exc)) from exc
        finally:
            close = getattr(response, "close", None)
            if close:
                close()
        if not completed:
            raise InferenceError("Response stream ended before completion")
