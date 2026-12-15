import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from ai.computer_use.consent_grant import GrantLifecycle


class FakeConsumer:
    def __init__(self, grants):
        self.grants = grants
        self.events = []

    def perform(self, token, caller, action, target, target_revision, session_id):
        if not self.grants.authorize(
            token, caller, action, target, target_revision, session_id
        ):
            return False
        self.events.append((caller, action, target, target_revision, session_id))
        return True


class GrantLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.grants = GrantLifecycle(
            enabled=True, trusted_callers={"local-client:demo"}, clock=lambda: self.now
        )
        self.consumer = FakeConsumer(self.grants)

    def grant(self, ttl=30):
        token = self.grants.request(
            "local-client:demo", {"capture"}, "output:DP-1/window:0xabc",
            target_revision=7, session_id="session-abc", ttl_seconds=ttl
        )
        self.assertIsNotNone(token)
        self.assertTrue(self.grants.approve(
            token, "local-client:demo", {"capture"}, "output:DP-1/window:0xabc",
            target_revision=7, session_id="session-abc"
        ))
        return token

    def test_default_disabled_and_requires_explicit_approval(self):
        disabled = GrantLifecycle()
        self.assertIsNone(disabled.request("client", {"capture"}, "DP-1", 1, "session"))
        self.assertEqual(disabled.state, "revoked")
        token = self.grants.request(
            "local-client:demo", {"capture"}, "DP-1", 1, "session-abc"
        )
        self.assertEqual(self.grants.state, "pending")
        self.assertFalse(self.consumer.perform(token, "client", "capture", "DP-1", 1, "session-abc"))
        self.assertEqual(self.consumer.events, [])

    def test_binds_exact_caller_scope_and_target(self):
        token = self.grant()
        self.assertTrue(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-1/window:0xabc",
            7, "session-abc"
        ))
        self.assertFalse(self.consumer.perform(
            token, "other-client", "capture", "output:DP-1/window:0xabc",
            7, "session-abc"
        ))
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "input", "output:DP-1/window:0xabc",
            7, "session-abc"
        ))
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-2/window:0xabc",
            7, "session-abc"
        ))
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-1/window:0xabc",
            8, "session-abc"
        ))
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-1/window:0xabc",
            7, "session-other"
        ))
        self.assertEqual(len(self.consumer.events), 1)

    def test_untrusted_caller_and_stale_target_cannot_request(self):
        self.assertIsNone(self.grants.request(
            "unknown-client", {"capture"}, "DP-1", 1, "session-abc"
        ))
        self.assertIsNone(self.grants.request(
            "local-client:demo", {"capture"}, "DP-1", -1, "session-abc"
        ))

    def test_wrong_scope_does_not_expand_or_destroy_pending_grant(self):
        token = self.grants.request(
            "local-client:demo", {"capture"}, "DP-1", 1, "session-abc"
        )
        self.assertFalse(self.grants.approve(
            token, "local-client:demo", {"input"}, "DP-1", 1, "session-abc"
        ))
        self.assertEqual(self.grants.state, "pending")
        self.assertTrue(self.grants.approve(
            token, "local-client:demo", {"capture"}, "DP-1", 1, "session-abc"
        ))

    def test_unauthenticated_attempts_do_not_revoke_pending_or_approved_grants(self):
        token = self.grants.request(
            "local-client:demo", {"capture"}, "DP-1", 1, "session-abc"
        )
        self.assertIsNone(self.grants.request(
            "intruder", {"input"}, "DP-2", 2, "session-other"
        ))
        self.assertEqual(self.grants.state, "pending")
        self.assertFalse(self.grants.approve(
            "wrong-token", "local-client:demo", {"capture"}, "DP-1", 1, "session-abc"
        ))
        self.assertEqual(self.grants.state, "pending")
        self.assertTrue(self.grants.approve(
            token, "local-client:demo", {"capture"}, "DP-1", 1, "session-abc"
        ))
        self.assertFalse(self.consumer.perform(
            "wrong-token", "local-client:demo", "capture", "DP-1", 1, "session-abc"
        ))
        self.assertFalse(self.consumer.perform(
            token, "intruder", "capture", "DP-1", 1, "session-abc"
        ))
        self.assertEqual(self.grants.state, "approved")
        self.assertTrue(self.consumer.perform(
            token, "local-client:demo", "capture", "DP-1", 1, "session-abc"
        ))

    def test_authenticated_stale_target_or_session_revokes_grant(self):
        token = self.grant()
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-1/window:0xabc",
            8, "session-abc"
        ))
        self.assertEqual(self.grants.state, "revoked")
        token = self.grant()
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-1/window:0xabc",
            7, "session-changed"
        ))
        self.assertEqual(self.grants.state, "revoked")

    def test_boolean_target_revision_is_not_accepted_as_integer(self):
        token = self.grants.request(
            "local-client:demo", {"capture"}, "DP-1", 1, "session-abc"
        )
        self.assertFalse(self.grants.approve(
            token, "local-client:demo", {"capture"}, "DP-1", True, "session-abc"
        ))
        self.assertEqual(self.grants.state, "revoked")

    def test_pending_request_expires_before_approval(self):
        token = self.grants.request(
            "local-client:demo", {"capture"}, "DP-1", 1, "session-abc", ttl_seconds=2
        )
        self.now += 2
        self.assertEqual(self.grants.state, "expired")
        self.assertFalse(self.grants.approve(
            token, "local-client:demo", {"capture"}, "DP-1", 1, "session-abc"
        ))
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "capture", "DP-1", 1, "session-abc"
        ))

    def test_expiry_revocation_and_generation_invalidate_token(self):
        token = self.grant(ttl=5)
        self.now += 5
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-1/window:0xabc",
            7, "session-abc"
        ))
        self.assertEqual(self.grants.state, "expired")
        token = self.grant()
        generation = self.grants._generation
        self.grants.revoke()
        self.assertGreater(self.grants._generation, generation)
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-1/window:0xabc",
            7, "session-abc"
        ))

    def test_new_request_revokes_previous_grant(self):
        token = self.grant()
        self.grants.request(
            "local-client:demo", {"capture"}, "DP-2", 8, "session-abc"
        )
        self.assertFalse(self.consumer.perform(
            token, "local-client:demo", "capture", "output:DP-1/window:0xabc",
            7, "session-abc"
        ))
        self.assertEqual(self.grants.state, "pending")

    def test_invalid_ttl_fails_closed(self):
        for ttl in (0, -1, 301, True, "5"):
            with self.subTest(ttl=ttl):
                self.assertIsNone(self.grants.request(
                    "local-client:demo", {"capture"}, "DP-1", 1, "session-abc", ttl
                ))


if __name__ == "__main__":
    unittest.main()
