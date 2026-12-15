"""Test-only contract for an app-owned, one-action local consent session.

This is not started by Ambxst and has no production caller. It deliberately
identifies a connected local process session by kernel-observed UID/PID; that
label does not claim to identify or authenticate a client binary.
"""
from dataclasses import dataclass
import json
import os
import select
import socket
import struct
import time


MAX_PACKET = 4096
ALLOWED_ACTION = "set_brightness"


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate request field")
        result[key] = value
    return result


@dataclass(frozen=True)
class ObservedPeer:
    uid: int
    pid: int

    @property
    def display_identity(self):
        return f"Local process session (UID {self.uid}, PID {self.pid})"


@dataclass(frozen=True)
class ConsentPrompt:
    peer: ObservedPeer
    app_session_id: str
    target: str
    target_revision: int
    action: str
    scope: frozenset
    value: int
    expires_at: float


def _peer_credentials(connection):
    if not hasattr(socket, "SO_PEERCRED"):
        raise PermissionError("kernel peer credentials are unavailable")
    raw = connection.getsockopt(
        socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
    )
    pid, uid, _gid = struct.unpack("3i", raw)
    if pid <= 0 or uid < 0:
        raise PermissionError("invalid kernel peer credentials")
    return ObservedPeer(uid=uid, pid=pid)


def _decode_request(packet):
    if not packet or len(packet) > MAX_PACKET:
        raise ValueError("invalid packet size")
    request = json.loads(
        packet,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()),
    )
    if (not isinstance(request, dict)
            or set(request) != {"version", "action", "value"}
            or type(request.get("version")) is not int
            or request["version"] != 1
            or request["action"] != ALLOWED_ACTION
            or type(request["value"]) is not int
            or not 10 <= request["value"] <= 100):
        raise ValueError("unsupported local request")
    return request


def _channel_is_single_request(connection):
    poller = select.poll()
    poller.register(connection, select.POLLHUP | select.POLLERR | select.POLLRDHUP)
    if poller.poll(0):
        return False
    previous_timeout = connection.gettimeout()
    connection.setblocking(False)
    try:
        extra = connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
    except BlockingIOError:
        return True
    except OSError:
        return False
    finally:
        connection.settimeout(previous_timeout)
    return not extra


def serve_one(connection, app_context, approve, backend, clock=time.monotonic):
    """Handle exactly one request on one accepted Unix seqpacket connection."""
    response = {"ok": False}
    try:
        if (connection.family != socket.AF_UNIX
                or connection.type & 0xF != socket.SOCK_SEQPACKET):
            raise PermissionError("expected a local seqpacket connection")
        connection.settimeout(2.0)
        peer = _peer_credentials(connection)
        if peer.uid != os.getuid():
            raise PermissionError("local peer UID is not the app UID")
        packet = connection.recv(MAX_PACKET + 1)
        request = _decode_request(packet)
        if not _channel_is_single_request(connection):
            raise PermissionError("peer closed or sent more than one request")

        context = app_context()
        if not isinstance(context["scope"], (set, frozenset)):
            raise PermissionError("invalid app consent scope")
        consent_scope = frozenset(context["scope"])
        if (request["action"] not in consent_scope
                or not consent_scope
                or any(not isinstance(action, str) or not action for action in consent_scope)
                or type(context["expires_at"]) not in (int, float)
                or clock() >= context["expires_at"]):
            raise PermissionError("app session expired")
        backend_generation = backend.generation
        prompt = ConsentPrompt(
            peer=peer,
            app_session_id=context["session_id"],
            target=context["target"],
            target_revision=context["target_revision"],
            action=request["action"],
            scope=frozenset({request["action"]}),
            value=request["value"],
            expires_at=context["expires_at"],
        )
        if approve(prompt) is not True:
            raise PermissionError("operator denied request")

        fresh = app_context()
        fresh_scope = fresh.get("scope")
        if (fresh["session_id"] != context["session_id"]
                or fresh["target"] != context["target"]
                or type(fresh["target_revision"]) is not int
                or fresh["target_revision"] != context["target_revision"]
                or fresh["generation"] != context["generation"]
                or not isinstance(fresh_scope, (set, frozenset))
                or frozenset(fresh_scope) != consent_scope
                or request["action"] not in fresh_scope
                or fresh["expires_at"] != context["expires_at"]
                or clock() >= fresh["expires_at"]):
            raise PermissionError("app session or target changed")
        if backend.generation != backend_generation:
            raise PermissionError("backend restarted")
        if not _channel_is_single_request(connection):
            raise PermissionError("local peer session ended or changed")

        # This action exists only on the fake backend used by this fixture.
        backend.set_brightness(request["value"])
        response = {"ok": True}
    except Exception:
        response = {"ok": False}
    finally:
        try:
            connection.send(json.dumps(response, separators=(",", ":")).encode())
        except OSError:
            response = {"ok": False}
        try:
            connection.close()
        except OSError:
            pass
    return response
