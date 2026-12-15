import json
import unittest
from scripts.ai.chatgpt_responses import Responses, InferenceError, ENDPOINT


class FakeResponse:
    def __init__(self, chunks):
        self.chunks = iter(chunks)
        self.closed = False

    def __iter__(self):
        return self.chunks

    def close(self):
        self.closed = True


class ResponseTests(unittest.TestCase):
    def test_stream_requirements_and_completion(self):
        response = FakeResponse([b"event: response.completed\n",
                                 b"data: {\"type\":\"response.completed\"}\n", b"\n"])
        captured = {}

        def transport(url, headers, body):
            captured.update(url=url, headers=headers, body=body)
            return response

        events = list(Responses(transport).stream("token", "model", [{"role": "user"}]))
        self.assertEqual(captured["url"], ENDPOINT)
        self.assertEqual(captured["headers"]["Authorization"], "Bearer token")
        self.assertTrue(captured["body"]["stream"])
        self.assertFalse(captured["body"]["store"])
        self.assertEqual(events[0][0], "response.completed")
        self.assertTrue(response.closed)

    def test_incomplete_stream_rejected(self):
        response = FakeResponse([b"event: response.created\n", b"data: {}\n", b"\n"])
        with self.assertRaises(InferenceError):
            list(Responses(lambda *_: response).stream("token", "m", []))
