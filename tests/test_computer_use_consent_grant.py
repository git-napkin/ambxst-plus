import unittest

from ai.computer_use.consent_grant import GrantLifecycle


class FakeConsumer:
    def __init__(self, grants):
        self.grants = grants
        self.events = []

    def perform(self, token, caller, action, target):
        if not self.grants.authorize(token, caller, action, target):
            return False
        self.events.append((caller, action, target))
        return True


class GrantLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.grants = GrantLifecycle(enabled=True, clock=lambda: self.now)
        self.consumer = FakeConsumer(self.grants)

    def grant(self, ttl=30):
        token = self.grants.request(
            "local-client:demo", {"capture"}, "output:DP-1/window:0xabc", ttl
        )
        self.assertIsNotNone(token)
        self.assertTrue(self.grants.approve(
            token, "local-client:demo", {"capture"}, "output:DP-1/window:0xabc"
        ))
        return token

    def test_default_disabled_and_requires_explicit_approval(self):
        disabled = GrantLifecycle()
        self.assertIsNone(disabled.request("client", {"capture"}, "DP-1"))
        self.assertEqual(disabled.state, "revoked")
        token = self.grants.request("client", {"capture"}, "DP-1")
        self.assertEqual(self.grants.state, "pending")
        self.assertFalse(self.consumer.perform(token, "client", "capture", "DP-1"))
        self.assertEqual(self.consumer.events, [])

    def test_binds_exact_caller_scope_and_target(self):
        token = self.grant()
        self.assertTrue(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-1/window:0xabc"
        ))
        self.assertFalse(self.consumer.perform(
            token, "other-client", "capture", "output:DP-1/window:0xabc"
        ))
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "input", "output:DP-1/window:0xabc"
        ))
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-2/window:0xabc"
        ))
        self.assertEqual(len(self.consumer.events), 1)

    def test_approval_must_match_pending_request(self):
        token = self.grants.request("client", {"capture"}, "DP-1")
        self.assertFalse(self.grants.approve(token, "client", {"input"}, "DP-1"))
        self.assertFalse(self.consumer.perform(token, "client", "capture", "DP-1"))

    def test_pending_request_expires_before_approval(self):
        token = self.grants.request("client", {"capture"}, "DP-1", ttl_seconds=2)
        self.now += 2
        self.assertEqual(self.grants.state, "expired")
        self.assertFalse(self.grants.approve(token, "client", {"capture"}, "DP-1"))
        self.assertFalse(self.consumer.perform(token, "client", "capture", "DP-1"))

    def test_expiry_revocation_and_generation_invalidate_token(self):
        token = self.grant(ttl=5)
        self.now += 5
        self.assertFalse(self.consumer.perform(token, "local-client:demo", "capture",
                                               "output:DP-1/window:0xabc"))
        self.assertEqual(self.grants.state, "expired")
        token = self.grant()
        generation = self.grants._generation
        self.grants.revoke()
        self.assertGreater(self.grants._generation, generation)
        self.assertFalse(self.consumer.perform(token, "local-client:demo", "capture",
                                               "output:DP-1/window:0xabc"))

    def test_new_request_revokes_previous_grant(self):
        token = self.grant()
        self.grants.request("second-client", {"capture"}, "DP-2")
        self.assertFalse(self.consumer.perform(token, "local-client:demo", "capture",
                                               "output:DP-1/window:0xabc"))
        self.assertEqual(self.grants.state, "pending")

    def test_invalid_ttl_fails_closed(self):
        for ttl in (0, -1, 301, True, "5"):
            with self.subTest(ttl=ttl):
                self.assertIsNone(self.grants.request("client", {"capture"}, "DP-1", ttl))


if __name__ == "__main__":
    unittest.main()
