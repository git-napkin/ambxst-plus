import time
import unittest

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from scripts.ai.chatgpt_authorization import AuthorizationAttempt
from scripts.ai.chatgpt_session import Sessions, CredentialError, ISSUER


class FakeIssuer:
    def __init__(self, nonce):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.claims = dict(iss=ISSUER, aud="client", sub="subject", iat=int(time.time()),
                           exp=int(time.time()) + 120, nonce=nonce)
        self.reply = dict(access_token="access", refresh_token="refresh", expires_in=120,
                          scope="resource.invoke chatgpt.tokens.use.direct", token_type="Bearer")
        self.revoked = []

    def exchange(self, fields):
        if fields["grant_type"] == "authorization_code":
            return dict(self.reply, id_token=jwt.encode(self.claims, self.key, algorithm="RS256"))
        return dict(self.reply, access_token="replacement")

    def signing_key(self, token):
        return self.key.public_key()

    def revoke(self, client, token):
        self.revoked.append((client, token))


class SessionTests(unittest.TestCase):
    def setUp(self):
        from tempfile import TemporaryDirectory
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.a = AuthorizationAttempt(51334, "host")
        self.authority = FakeIssuer(self.a.nonce)
        self.store = {}
        self.sessions = Sessions(self.store, self.authority, directory.name)
        self.callback = "/auth/callback?state=" + self.a.state + "&code=fake&client_id=client"

    def test_session_lifecycle(self):
        identity = self.sessions.complete(self.a, self.callback)
        self.assertEqual(identity, ("client", "subject"))
        self.assertEqual(self.sessions.access(identity), "access")
        self.store[identity]["expires_at"] = 0
        self.assertEqual(self.sessions.access(identity), "replacement")
        self.assertTrue(self.sessions.sign_out(identity))
        self.assertEqual(self.authority.revoked, [("client", "refresh")])
        self.assertNotIn(identity, self.store)

    def test_invalid_claims(self):
        for claim, value in [("iss", "other"), ("aud", "other"), ("exp", 1), ("nonce", "other")]:
            with self.subTest(claim=claim):
                old = self.authority.claims[claim]
                self.authority.claims[claim] = value
                with self.assertRaises(CredentialError):
                    self.sessions.complete(self.a, self.callback)
                self.authority.claims[claim] = old
        self.assertFalse(self.store)

    def test_multiple_audiences_require_matching_authorized_party(self):
        self.authority.claims["aud"] = ["client", "another-resource"]
        with self.assertRaises(CredentialError):
            self.sessions.complete(self.a, self.callback)
        self.assertFalse(self.store)

        self.authority.claims["azp"] = "client"
        identity = self.sessions.complete(self.a, self.callback)
        self.assertEqual(identity, ("client", "subject"))

        self.authority.claims["azp"] = "another-client"
        with self.assertRaises(CredentialError):
            self.sessions.complete(self.a, self.callback)

    def test_scope_denied(self):
        self.authority.reply["scope"] = "openid"
        with self.assertRaises(CredentialError):
            self.sessions.complete(self.a, self.callback)
        self.assertFalse(self.store)
