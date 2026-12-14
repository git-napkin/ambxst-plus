import unittest
from urllib.parse import parse_qs, urlsplit

from scripts.ai.chatgpt_authorization import AuthorizationAttempt


class AuthorizationTests(unittest.TestCase):
    def setUp(self):
        self.attempt = AuthorizationAttempt(51234, "urn:uuid:test")
        self.callback = "/auth/callback?state=" + self.attempt.state

    def test_registration(self):
        url = urlsplit(self.attempt.browser_url())
        self.assertEqual((url.scheme, url.netloc, url.path),
                         ("https", "auth.openai.com", "/api/accounts/authorize"))
        fields = parse_qs(url.query)
        self.assertEqual(fields["client_id"], ["dynamic_agent_client"])
        self.assertNotIn(self.attempt.verifier, url.query)
        grant = self.attempt.exchange_fields(self.callback + "&code=test&client_id=oaiapp_test")
        self.assertEqual(grant["redirect_uri"], fields["redirect_uri"][0])
        self.assertEqual(grant["code_verifier"], self.attempt.verifier)

    def test_invalid_callback(self):
        for target in [self.callback, self.callback + "&error=access_denied",
                       self.callback + "&state=x&code=test&client_id=id",
                       "/auth/callback?state=x&code=test&client_id=id"]:
            with self.subTest(target=target), self.assertRaises(ValueError):
                self.attempt.exchange_fields(target)

    def test_returning_client(self):
        attempt = AuthorizationAttempt(51234, self.attempt.host_id, "oaiapp_known")
        target = "/auth/callback?state=" + attempt.state + "&code=test"
        self.assertEqual(attempt.exchange_fields(target)["client_id"], attempt.client_id)
        with self.assertRaises(ValueError):
            attempt.exchange_fields(target + "&client_id=oaiapp_another")
