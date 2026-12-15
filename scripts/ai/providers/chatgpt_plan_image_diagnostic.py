"""Offline-first design for an explicitly requested plan image-input check.

No HTTP client is provided here. A future UI may supply a transport only after
the user starts the check and the selected account/model are revalidated.
"""

from __future__ import annotations

import base64
import re
import secrets
import struct
import time
import zlib
from dataclasses import dataclass


RESPONSES_URL = "https://api.openai.com/v1/responses"
RESULT_TTL_SECONDS = 15 * 60
_DIGITS = {
    "0": (7, 5, 5, 5, 7), "1": (2, 6, 2, 2, 7),
    "2": (7, 1, 7, 4, 7), "3": (7, 1, 7, 1, 7),
    "4": (5, 5, 7, 1, 1), "5": (7, 4, 7, 1, 7),
    "6": (7, 4, 7, 5, 7), "7": (7, 1, 2, 2, 2),
    "8": (7, 5, 7, 5, 7), "9": (7, 5, 7, 1, 7),
}
_FOUR_DIGITS = re.compile(r"\d{4}\Z")


class DiagnosticError(ValueError):
    pass


@dataclass(frozen=True)
class DiagnosticScope:
    """A result is bound to a verified account, exact model, and route."""

    client_id: str
    subject: str
    model_slug: str
    route: str = RESPONSES_URL
    identity_verified: bool = False

    def __post_init__(self):
        if not self.client_id or not self.subject or not self.model_slug:
            raise DiagnosticError("Select a signed-in account and model before checking image input.")
        if self.identity_verified is not True:
            raise DiagnosticError("The selected ChatGPT account identity is not verified.")


@dataclass(frozen=True)
class DiagnosticResult:
    scope: DiagnosticScope
    status: str  # "verified" or "not_verified"; neither asserts unsupported.
    detail: str
    expires_at: float = 0


def make_test_card_png(code: str) -> bytes:
    """Generate a tiny private synthetic code card without files or dependencies."""
    if not _FOUR_DIGITS.fullmatch(code or ""):
        raise DiagnosticError("Diagnostic code must contain four digits.")
    scale, margin, gap = 4, 4, 3
    width = margin * 2 + (4 * 3 + 3 * gap) * scale
    height = margin * 2 + 5 * scale
    pixels = bytearray([255] * width * height * 3)
    for digit_index, digit in enumerate(code):
        pattern = _DIGITS[digit]
        x0 = margin + digit_index * (3 + gap) * scale
        for y, row in enumerate(pattern):
            for x in range(3):
                if row & (1 << (2 - x)):
                    for dy in range(scale):
                        for dx in range(scale):
                            offset = ((margin + y * scale + dy) * width + x0 + x * scale + dx) * 3
                            pixels[offset:offset + 3] = b"\x00\x00\x00"
    raw = b"".join(b"\x00" + pixels[y * width * 3:(y + 1) * width * 3] for y in range(height))

    def chunk(kind, content):
        body = kind + content
        return struct.pack(">I", len(content)) + body + struct.pack(">I", zlib.crc32(body) & 0xffffffff)

    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, level=9)) + chunk(b"IEND", b""))


def diagnostic_request(scope: DiagnosticScope, code: str):
    """Build an OAuth plan Responses request with only the generated test image."""
    if scope.route != RESPONSES_URL:
        raise DiagnosticError("Image diagnostic is restricted to the public Responses endpoint.")
    png = make_test_card_png(code)
    return {
        "url": RESPONSES_URL,
        "body": {
            "model": scope.model_slug,
            "input": [{
                "role": "user",
                "content": [
                    {"type": "input_text", "text": (
                        "This is a synthetic app image-input check. Read the four-digit code in the image. "
                        "Reply with only those four digits. Do not infer or guess if you cannot read it."
                    )},
                    {"type": "input_image", "image_url": "data:image/png;base64," +
                     base64.b64encode(png).decode("ascii"), "detail": "low"},
                ],
            }],
            "store": False,
            "stream": True,
        },
    }


def _response_text(payload):
    response = payload.get("response") or payload
    pieces = []
    for item in response.get("output") or []:
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            if part.get("type") == "output_text":
                pieces.append(part.get("text") or "")
    return "".join(pieces)


def _is_exact_code_answer(text, code):
    """Allow whitespace formatting only; reject prose, disclaimers, and negation."""
    normalized = "".join((text or "").split())
    return normalized == code


def check_image_input(scope: DiagnosticScope, resolve_access_token, transport, *, user_initiated=False,
                      code_factory=None, clock=time.time) -> DiagnosticResult:
    """Run with a caller-supplied fake/approved transport; never performs implicit HTTP."""
    if user_initiated is not True:
        raise DiagnosticError("Image input check requires an explicit user action.")
    if not callable(resolve_access_token):
        raise DiagnosticError("A signed-in ChatGPT plan session is required.")
    if not callable(transport):
        raise DiagnosticError("No diagnostic transport is configured.")
    try:
        # Match the current selected model's verified identity through the
        # existing session broker; never ask for a generic/default token.
        access_token = resolve_access_token((scope.client_id, scope.subject))
    except Exception as exc:
        raise DiagnosticError("The selected ChatGPT plan session is unavailable.") from exc
    if not access_token:
        raise DiagnosticError("The selected ChatGPT plan session is unavailable.")
    code = (code_factory or (lambda: "%04d" % secrets.randbelow(10000)))()
    request = diagnostic_request(scope, code)
    headers = {
        "Authorization": "Bearer " + access_token,
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    chunks, completed = [], False
    response = None
    try:
        response = transport(request["url"], headers, request["body"])
        event_name, data_lines = "", []
        for raw in response:
            line = raw.decode("utf-8").rstrip("\r\n") if isinstance(raw, bytes) else raw.rstrip("\r\n")
            if not line:
                if data_lines:
                    import json
                    payload = json.loads("\n".join(data_lines))
                    if event_name == "response.output_text.delta":
                        chunks.append(payload.get("delta") or "")
                    elif event_name == "response.completed":
                        completed = True
                        if not chunks:
                            chunks.append(_response_text(payload))
                    elif event_name in ("response.failed", "error"):
                        return DiagnosticResult(scope, "not_verified", "The image check did not complete successfully.")
                event_name, data_lines = "", []
            elif line.startswith("event:"):
                event_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
    except Exception:
        # A diagnostic must not turn an error into a capability claim or leak
        # response bodies/token-bearing exception detail into the UI.
        return DiagnosticResult(scope, "not_verified", "The image check could not be completed.")
    finally:
        close = getattr(response, "close", None)
        if close:
            close()
    matched = completed and _is_exact_code_answer("".join(chunks), code)
    if matched:
        return DiagnosticResult(scope, "verified", "This account and model read the generated test image.",
                                clock() + RESULT_TTL_SECONDS)
    return DiagnosticResult(scope, "not_verified", "Image input was not verified for this account and model.")


class DiagnosticResultCache:
    """Ephemeral identity/model/route-scoped cache, invalidated on scope changes."""

    def __init__(self, clock=time.time):
        self.scope = None
        self.result = None
        self.clock = clock

    def select_scope(self, scope):
        if scope != self.scope:
            self.scope = scope
            self.result = None

    def save(self, result):
        self.select_scope(result.scope)
        self.result = result if result.status == "verified" and result.expires_at > self.clock() else None

    def current(self, scope):
        self.select_scope(scope)
        if self.result and self.result.expires_at <= self.clock():
            self.result = None
        return self.result
