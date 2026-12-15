"""In-memory model for a future app-issued, narrowly scoped local consent grant.

This module has no desktop, IPC, network, persistence, or process control. Its
consumer in the tests is deliberately fake. Production callers must bind
trusted_caller from an app-verified local identity and call approve only from
the existing human approval route.
"""
from dataclasses import dataclass
import secrets
import time


@dataclass(frozen=True)
class Grant:
    token: str
    caller: str
    scope: frozenset
    target: str
    target_revision: int
    session_id: str
    expires_at: float
    generation: int


class GrantLifecycle:
    """Fail-closed grant state with one active pending/approved request."""

    MAX_TTL_SECONDS = 300

    def __init__(self, enabled=False, trusted_callers=(), clock=time.monotonic):
        self.enabled = enabled is True
        self._trusted_callers = frozenset(
            caller for caller in trusted_callers if isinstance(caller, str) and caller
        )
        self._clock = clock
        self._generation = 0
        self._pending = None
        self._approved = None
        self._status = "revoked"

    @property
    def state(self):
        if self._status == "approved" and self._clock() >= self._approved.expires_at:
            self._generation += 1
            self._approved = None
            self._status = "expired"
        if self._status == "pending" and self._clock() >= self._pending.expires_at:
            self._generation += 1
            self._pending = None
            self._status = "expired"
        return self._status

    def request(self, caller, scope, target, target_revision, session_id, ttl_seconds=60):
        self.revoke()
        if not self.enabled:
            return None
        if (caller not in self._trusted_callers or not isinstance(target, str) or not target
                or type(target_revision) is not int or target_revision < 0
                or not isinstance(session_id, str) or not session_id):
            return None
        if not isinstance(scope, (set, frozenset)) or not scope:
            return None
        if any(not isinstance(action, str) or not action for action in scope):
            return None
        if type(ttl_seconds) not in (int, float) or not 0 < ttl_seconds <= self.MAX_TTL_SECONDS:
            return None
        self._pending = Grant(
            token=secrets.token_urlsafe(32),
            caller=caller,
            scope=frozenset(scope),
            target=target,
            target_revision=target_revision,
            session_id=session_id,
            expires_at=self._clock() + ttl_seconds,
            generation=self._generation,
        )
        self._status = "pending"
        return self._pending.token

    def approve(self, token, caller, scope, target, target_revision, session_id):
        pending = self._pending
        self._pending = None
        if not self.enabled or pending is None:
            self._status = "revoked"
            return False
        if self._clock() >= pending.expires_at:
            self._generation += 1
            self._status = "expired"
            return False
        if not isinstance(scope, (set, frozenset)):
            self._status = "revoked"
            return False
        if (not isinstance(token, str)
                or not secrets.compare_digest(token, pending.token)
                or caller != pending.caller
                or frozenset(scope) != pending.scope
                or target != pending.target
                or target_revision != pending.target_revision
                or session_id != pending.session_id):
            self._status = "revoked"
            return False
        self._approved = pending
        self._status = "approved"
        return True

    def authorize(self, token, caller, action, target, target_revision, session_id):
        status = self.state
        grant = self._approved
        if not self.enabled or status != "approved" or grant is None or self._generation != grant.generation:
            return False
        if (not isinstance(caller, str) or not isinstance(action, str)
                or not isinstance(target, str) or type(target_revision) is not int
                or not isinstance(session_id, str)):
            return False
        return (
            isinstance(token, str)
            and secrets.compare_digest(token, grant.token)
            and caller == grant.caller
            and caller in self._trusted_callers
            and action in grant.scope
            and target == grant.target
            and target_revision == grant.target_revision
            and session_id == grant.session_id
        )

    def revoke(self):
        self._generation += 1
        self._pending = None
        self._approved = None
        self._status = "revoked"
