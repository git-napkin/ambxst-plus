import base64
import json
import struct
import unittest
import zlib

from scripts.ai.providers.chatgpt_plan_image_diagnostic import (
    DiagnosticError,
    DiagnosticResult,
    DiagnosticResultCache,
    DiagnosticScope,
    RESULT_TTL_SECONDS,
    RESPONSES_URL,
    check_image_input,
    diagnostic_request,
    make_test_card_png,
)


def scope(client="client-a", subject="verified-subject-a", model="model-one", route=RESPONSES_URL):
    return DiagnosticScope(client, subject, model, route, identity_verified=True)


def sse(event_name, payload):
    return ["event: %s\n" % event_name, "data: %s\n" % json.dumps(payload), "\n"]


class FakeResponse:
    def __init__(self, rows):
        self.rows = iter(rows)
        self.closed = False

    def __iter__(self):
        return self.rows

    def close(self):
        self.closed = True


class PlanImageDiagnosticTests(unittest.TestCase):
    def test_catalog_capability_absence_requires_diagnostic_not_name_guess(self):
        with self.assertRaisesRegex(DiagnosticError, "identity is not verified"):
            DiagnosticScope("client-a", "subject-a", "image-model")
        with self.assertRaisesRegex(DiagnosticError, "public Responses"):
            diagnostic_request(scope(route="https://example.invalid/v1/responses"), "0384")

    def test_test_card_is_small_valid_png_and_contains_only_generated_code(self):
        image = make_test_card_png("0384")
        self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"))
        width, height, depth, color_type = struct.unpack(">IIBB", image[16:26])
        self.assertLessEqual(width * height, 3000)
        self.assertEqual((depth, color_type), (8, 2))
        pos = 8
        compressed = bytearray()
        while pos < len(image):
            length = struct.unpack(">I", image[pos:pos + 4])[0]
            kind = image[pos + 4:pos + 8]
            payload = image[pos + 8:pos + 8 + length]
            if kind == b"IDAT":
                compressed.extend(payload)
            pos += 12 + length
        self.assertEqual(len(zlib.decompress(compressed)), height * (1 + width * 3))
        with self.assertRaises(DiagnosticError):
            make_test_card_png("bad")

    def test_request_contains_only_generated_image_with_private_no_store_streaming_fields(self):
        request = diagnostic_request(scope(), "0384")
        self.assertEqual(request["url"], RESPONSES_URL)
        body = request["body"]
        self.assertEqual(body["model"], "model-one")
        self.assertFalse(body["store"])
        self.assertTrue(body["stream"])
        self.assertNotIn("tools", body)
        self.assertEqual(len(body["input"]), 1)
        content = body["input"][0]["content"]
        self.assertEqual([item["type"] for item in content], ["input_text", "input_image"])
        self.assertTrue(content[1]["image_url"].startswith("data:image/png;base64,"))
        image = base64.b64decode(content[1]["image_url"].split(",", 1)[1])
        self.assertTrue(image.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_user_initiated_fake_transport_confirms_exact_model_account_and_oauth_only(self):
        response = FakeResponse(sse("response.output_text.delta", {"delta": "0384"}) +
                                sse("response.completed", {"response": {}}))
        captured = {}

        def fake_transport(url, headers, body):
            captured.update(url=url, headers=headers, body=body)
            return response

        resolved_identities = []
        result = check_image_input(scope(), lambda identity: resolved_identities.append(identity) or
                                   "synthetic-oauth-bearer", fake_transport,
                                   user_initiated=True, code_factory=lambda: "0384", clock=lambda: 1000)
        self.assertEqual(result.status, "verified")
        self.assertEqual(result.expires_at, 1000 + RESULT_TTL_SECONDS)
        self.assertEqual(result.scope, scope())
        self.assertEqual(resolved_identities, [("client-a", "verified-subject-a")])
        self.assertEqual(captured["url"], RESPONSES_URL)
        self.assertEqual(captured["headers"]["Authorization"], "Bearer synthetic-oauth-bearer")
        self.assertFalse(captured["body"]["store"])
        self.assertTrue(captured["body"]["stream"])
        self.assertNotIn("tools", captured["body"])
        self.assertTrue(response.closed)

    def test_no_user_action_never_calls_transport_and_wrong_answer_is_not_verified(self):
        def forbidden(*_args):
            self.fail("A diagnostic must not run automatically")

        with self.assertRaisesRegex(DiagnosticError, "explicit user action"):
            check_image_input(scope(), forbidden, forbidden, code_factory=lambda: "0384")

        response = FakeResponse(sse("response.output_text.delta", {"delta": "0000"}) +
                                sse("response.completed", {"response": {}}))
        result = check_image_input(scope(), lambda _identity: "token", lambda *_args: response,
                                   user_initiated=True, code_factory=lambda: "0384")
        self.assertEqual(result.status, "not_verified")
        self.assertNotIn("unsupported", result.detail.lower())

    def test_only_exact_code_answer_verifies_whitespace_is_the_only_normalization(self):
        for answer in (
            "I cannot read the image; it is not 0384",
            "The code is 0384",
            "0384, but I am not sure",
            "03840",
        ):
            response = FakeResponse(sse("response.output_text.delta", {"delta": answer}) +
                                    sse("response.completed", {"response": {}}))
            result = check_image_input(scope(), lambda _identity: "token", lambda *_args: response,
                                       user_initiated=True, code_factory=lambda: "0384")
            self.assertEqual(result.status, "not_verified", answer)

        response = FakeResponse(sse("response.output_text.delta", {"delta": " \t03\n84  "}) +
                                sse("response.completed", {"response": {}}))
        result = check_image_input(scope(), lambda _identity: "token", lambda *_args: response,
                                   user_initiated=True, code_factory=lambda: "0384")
        self.assertEqual(result.status, "verified")

    def test_live_transport_is_never_selected_implicitly(self):
        with self.assertRaisesRegex(DiagnosticError, "No diagnostic transport"):
            check_image_input(scope(), lambda _identity: "synthetic-token", None,
                              user_initiated=True, code_factory=lambda: "0384")

    def test_transport_failure_does_not_claim_model_is_unsupported(self):
        result = check_image_input(scope(), lambda _identity: "token",
                                   lambda *_args: (_ for _ in ()).throw(RuntimeError("secret")),
                                   user_initiated=True, code_factory=lambda: "0384")
        self.assertEqual(result.status, "not_verified")
        self.assertNotIn("secret", result.detail)
        self.assertNotIn("unsupported", result.detail.lower())

    def test_cache_result_is_bound_to_identity_model_and_route_and_invalidated_on_change(self):
        cache = DiagnosticResultCache(clock=lambda: 1000)
        first = scope()
        result = DiagnosticResult(first, "verified", "matched", expires_at=1010)
        cache.save(result)
        self.assertEqual(cache.current(first), result)
        for changed in (
            scope(client="client-b"),
            scope(subject="verified-subject-b"),
            scope(model="model-two"),
            scope(route="https://example.invalid/v1/responses"),
        ):
            self.assertIsNone(cache.current(changed))
        self.assertIsNone(cache.current(first))

    def test_cache_expires_and_never_caches_non_verified_results(self):
        now = [1000]
        cache = DiagnosticResultCache(clock=lambda: now[0])
        selected = scope()
        verified = DiagnosticResult(selected, "verified", "matched", expires_at=1010)
        cache.save(verified)
        self.assertEqual(cache.current(selected), verified)
        now[0] = 1010
        self.assertIsNone(cache.current(selected))
        cache.save(DiagnosticResult(selected, "not_verified", "not matched", expires_at=9999))
        self.assertIsNone(cache.current(selected))


if __name__ == "__main__":
    unittest.main()
