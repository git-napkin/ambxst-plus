"""Test-only one-connection consent broker fixture.

This module is deliberately not imported by the MCP server or application. It
models the checks an app-owned broker would need when it launches one adapter.
"""
from dataclasses import dataclass
import json
import os
import select
import socket
import struct
import time


MAX_REQUEST_BYTES = 4096
ALLOWED_ACTIONS = frozenset({"set_brightness"})


@dataclass(frozen=True)
class Peer:
    pid: int
    uid: int
    gid: int


@dataclass(frozen=True)
class ConsentRequest:
    peer: Peer
    session_id: str
    target: str
    target_revision: int
    action: str
    scope: frozenset
    value: int
    expires_at: float


def _receive_request(connection):
    connection.setsockopt(socket.SOL_SOCKET, socket.SO_PASSCRED, 1)
    data, ancillary, flags, _address = connection.recvmsg(
        MAX_REQUEST_BYTES + 1, socket.CMSG_SPACE(struct.calcsize("3i"))
    )
    if flags & (socket.MSG_TRUNC | socket.MSG_CTRUNC) or len(data) > MAX_REQUEST_BYTES:
        raise ValueError("request exceeds size limit")
    credentials = [
        Peer(*struct.unpack("3i", payload[:struct.calcsize("3i")]))
        for level, kind, payload in ancillary
        if level == socket.SOL_SOCKET and kind == socket.SCM_CREDENTIALS
        and len(payload) >= struct.calcsize("3i")
    ]
    if len(credentials) != 1:
        raise PermissionError("missing or ambiguous kernel peer credentials")
    return data, credentials[0]


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate request field")
        result[key] = value
    return result


def _read_request(data):
    request = json.loads(
        data,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()),
    )
    if not isinstance(request, dict) or set(request) != {
        "version", "session_id", "target", "target_revision", "action", "value"
    }:
        raise ValueError("invalid request fields")
    if request["version"] != 1 or type(request["target_revision"]) is not int:
        raise ValueError("invalid request version or target revision")
    if request["action"] not in ALLOWED_ACTIONS:
        raise ValueError("unsupported action")
    if type(request["value"]) is not int or not 10 <= request["value"] <= 100:
        raise ValueError("invalid brightness value")
    if not all(isinstance(request[field], str) and request[field] for field in
               ("session_id", "target")):
        raise ValueError("invalid binding")
    return request


def _channel_open(connection, pidfd):
    poller = select.poll()
    poller.register(connection, select.POLLHUP | select.POLLERR | select.POLLRDHUP)
    if poller.poll(0):
        return False
    if pidfd is not None:
        process = select.poll()
        process.register(pidfd, select.POLLIN)
        if process.poll(0):
            return False
    return True


def serve_one(connection, expected_peer_pid, app_context, approve, backend,
              clock=time.monotonic, close_fd=os.close):
    """Accept one local connection, request visible approval, then call a fake backend.

    expected_peer_pid must come from the app's own child-process handle, never
    from the request. app_context is an app-owned snapshot supplier returning
    session_id, target, target_revision, scope, expires_at, and generation.
    """
    pidfd = None
    response = {"ok": False}
    try:
        if connection.family != socket.AF_UNIX or connection.type & 0xF != socket.SOCK_SEQPACKET:
            raise PermissionError("expected private Unix seqpacket channel")
        connection.settimeout(2.0)
        packet, peer = _receive_request(connection)
        if peer.pid != expected_peer_pid or peer.uid != os.getuid():
            raise PermissionError("unexpected local peer")
        if hasattr(os, "pidfd_open"):
            pidfd = os.pidfd_open(peer.pid)
        request = _read_request(packet)
        context = app_context()
        if not isinstance(context["scope"], (set, frozenset)):
            raise PermissionError("invalid app consent scope")
        consent_scope = frozenset(context["scope"])
        if (type(context["expires_at"]) not in (int, float)
                or not consent_scope
                or any(not isinstance(action, str) or not action for action in consent_scope)):
            raise PermissionError("invalid app consent bounds")
        backend_generation = backend.generation
        _check_binding(request, context, clock())
        if request["action"] not in consent_scope or clock() >= context["expires_at"]:
            raise PermissionError("consent scope unavailable")

        consent = ConsentRequest(
            peer=peer,
            session_id=context["session_id"],
            target=context["target"],
            target_revision=context["target_revision"],
            action=request["action"],
            scope=frozenset({request["action"]}),
            value=request["value"],
            expires_at=context["expires_at"],
        )
        if approve(consent) is not True:
            raise PermissionError("operator denied request")

        fresh_context = app_context()
        fresh_scope = fresh_context.get("scope")
        _check_binding(request, fresh_context, clock())
        if (fresh_context["generation"] != context["generation"]
                or not isinstance(fresh_scope, (set, frozenset))
                or frozenset(fresh_scope) != consent_scope
                or request["action"] not in fresh_scope
                or fresh_context["expires_at"] != context["expires_at"]
                or clock() >= fresh_context["expires_at"]):
            raise PermissionError("app grant changed")
        if backend.generation != backend_generation:
            raise PermissionError("backend restarted")
        if not _channel_open(connection, pidfd):
            raise PermissionError("adapter channel closed")

        if request["action"] == "set_brightness":
            backend.set_brightness(request["value"])
        response = {"ok": True}
    except Exception:
        # Approval callbacks and backend adapters are outside this fixture's
        # control. Any failure must deny the request and still release handles.
        response = {"ok": False}
    finally:
        try:
            connection.send(json.dumps(response, separators=(",", ":")).encode())
        except OSError:
            response = {"ok": False}
        if pidfd is not None:
            try:
                close_fd(pidfd)
            except OSError:
                pass
        try:
            connection.close()
        except OSError:
            pass
    return response


def _check_binding(request, context, now):
    if now >= context["expires_at"]:
        raise PermissionError("app grant expired")
    if (request["session_id"] != context["session_id"]
            or request["target"] != context["target"]
            or request["target_revision"] != context["target_revision"]):
        raise PermissionError("app target or session changed")
