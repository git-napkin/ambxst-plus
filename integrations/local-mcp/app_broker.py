"""App-owned local consent relay for one named-output capture request.

The Quickshell owner starts this process and exchanges consent events over its
stdio. External stdio MCP servers connect to a private Unix seqpacket socket.
Peer credentials are session labels only; every request still needs visible
approval from the owning app.
"""
import argparse
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import stat
import struct
import sys
import time
import uuid


MAX_FRAME = 4096
APPROVAL_SECONDS = 30
SOCKET_DIRECTORY = "ambxst+-mcp"
SOCKET_NAME = "capture-consent.sock"
OUTPUT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
STOP = False


def _stop(_signum, _frame):
    global STOP
    STOP = True


def runtime_socket_path(runtime_dir=None):
    runtime_dir = runtime_dir or os.environ.get("XDG_RUNTIME_DIR", "")
    if not os.path.isabs(runtime_dir):
        raise ValueError("XDG_RUNTIME_DIR must be absolute")
    return str(Path(runtime_dir) / SOCKET_DIRECTORY / SOCKET_NAME)


def _private_directory(path):
    runtime_dir = Path(path).parent.parent
    runtime_info = runtime_dir.lstat()
    if (not stat.S_ISDIR(runtime_info.st_mode) or runtime_info.st_uid != os.getuid()
            or stat.S_IMODE(runtime_info.st_mode) & 0o077):
        raise PermissionError("runtime directory must be private to the app user")
    directory = Path(path).parent
    try:
        directory.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = directory.lstat()
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
            or stat.S_IMODE(info.st_mode) & 0o077):
        raise PermissionError("consent socket directory is not private")


def _prepare_stale_socket(path):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
        raise PermissionError("refusing to replace a non-owned socket path")
    probe = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    try:
        probe.settimeout(0.15)
        probe.connect(path)
    except OSError:
        os.unlink(path)
    else:
        raise RuntimeError("an app-owned consent broker is already active")
    finally:
        probe.close()


def _reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate request field")
        result[key] = value
    return result


def _decode_request(frame):
    if not frame or len(frame) > MAX_FRAME:
        raise ValueError("invalid request size")
    request = json.loads(
        frame,
        object_pairs_hook=_reject_duplicate_keys,
        parse_constant=lambda _value: (_ for _ in ()).throw(ValueError()),
    )
    if (not isinstance(request, dict)
            or set(request) != {"version", "action", "target"}
            or type(request["version"]) is not int or request["version"] != 1
            or request["action"] != "capture_named_output"
            or not isinstance(request["target"], str)
            or not OUTPUT_NAME.fullmatch(request["target"])):
        raise ValueError("unsupported capture request")
    return request


def _send_frame(connection, value):
    frame = json.dumps(value, separators=(",", ":")).encode("utf-8")
    if len(frame) > MAX_FRAME:
        raise ValueError("response exceeds size limit")
    connection.sendall(frame)


def _read_one(connection):
    connection.settimeout(2.0)
    frame, _ancillary, flags, _address = connection.recvmsg(MAX_FRAME + 1)
    if flags & socket.MSG_TRUNC or len(frame) > MAX_FRAME:
        raise ValueError("request exceeds size limit")
    request = _decode_request(frame)
    connection.setblocking(False)
    try:
        extra = connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
    except BlockingIOError:
        return request
    except OSError:
        raise ConnectionError("request connection closed")
    if extra:
        raise ValueError("one request per connection")
    raise ConnectionError("request connection closed")


def _peer_credentials(connection):
    if not hasattr(socket, "SO_PEERCRED"):
        raise PermissionError("kernel peer credentials are unavailable")
    raw = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    pid, uid, _gid = struct.unpack("3i", raw)
    if pid <= 0 or uid != os.getuid():
        raise PermissionError("peer is outside the app user's local session")
    return uid, pid


def _decision_from_owner(stdin, connection, handle, deadline):
    selector = select.poll()
    selector.register(connection, select.POLLHUP | select.POLLERR | select.POLLRDHUP)
    selector.register(stdin.fileno(), select.POLLIN | select.POLLHUP | select.POLLERR)
    while not STOP:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        events = selector.poll(max(1, min(remaining, 0.1) * 1000))
        for fd, flags in events:
            if fd == connection.fileno():
                if flags & (select.POLLHUP | select.POLLERR | select.POLLRDHUP):
                    return None
                try:
                    if not connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT):
                        return None
                except BlockingIOError:
                    pass
                except OSError:
                    return None
            elif fd == stdin.fileno():
                line = stdin.readline(MAX_FRAME + 1)
                if not line or len(line) > MAX_FRAME:
                    return False
                try:
                    command = json.loads(line, object_pairs_hook=_reject_duplicate_keys)
                except (ValueError, TypeError):
                    continue
                if command == {"type": "shutdown"}:
                    return False
                if (isinstance(command, dict) and set(command) == {"type", "handle", "approved"}
                        and command["type"] == "decision" and command["handle"] == handle
                        and type(command["approved"]) is bool):
                    return command["approved"]
    return False


def serve_one(connection, owner_stdin, owner_stdout, approval_seconds=APPROVAL_SECONDS):
    """Relay one request and one decision; no capture backend exists here."""
    handle = None
    try:
        peer_uid, peer_pid = _peer_credentials(connection)
        request = _read_one(connection)
        handle = uuid.uuid4().hex + uuid.uuid4().hex[:11]
        expires_at = int(time.time() * 1000 + approval_seconds * 1000)
        owner_stdout.write(json.dumps({
            "type": "request",
            "handle": handle,
            "connectionId": uuid.uuid4().hex + uuid.uuid4().hex[:11],
            "peerUid": peer_uid,
            "peerPid": peer_pid,
            "action": request["action"],
            "target": request["target"],
            "expiresAt": expires_at,
        }, separators=(",", ":")) + "\n")
        owner_stdout.flush()
        decision = _decision_from_owner(
            owner_stdin, connection, handle, time.monotonic() + approval_seconds
        )
        if decision is None:
            owner_stdout.write(json.dumps({"type": "disconnected", "handle": handle}) + "\n")
            owner_stdout.flush()
            approved = False
        else:
            approved = decision is True
        _send_frame(connection, {"version": 1, "approved": approved})
    except (OSError, ValueError, TypeError, PermissionError, ConnectionError):
        try:
            _send_frame(connection, {"version": 1, "approved": False})
        except OSError:
            pass
    finally:
        connection.close()


def run(socket_path, owner_stdin=None, owner_stdout=None, approval_seconds=APPROVAL_SECONDS):
    owner_stdin = owner_stdin or sys.stdin
    owner_stdout = owner_stdout or sys.stdout
    if len(socket_path.encode()) >= 104:
        raise ValueError("consent socket path is too long")
    _private_directory(socket_path)
    _prepare_stale_socket(socket_path)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    listener.set_inheritable(False)
    listener.bind(socket_path)
    os.chmod(socket_path, 0o600)
    listener.listen(4)
    listener.setblocking(False)
    owner_stdout.write(json.dumps({"type": "ready"}, separators=(",", ":")) + "\n")
    owner_stdout.flush()
    poller = select.poll()
    poller.register(listener, select.POLLIN | select.POLLHUP | select.POLLERR)
    poller.register(owner_stdin.fileno(), select.POLLIN | select.POLLHUP | select.POLLERR)
    try:
        while not STOP:
            for fd, flags in poller.poll(100):
                if fd == owner_stdin.fileno():
                    line = owner_stdin.readline(MAX_FRAME + 1)
                    if not line or line == b'{"type":"shutdown"}\n' or line == '{"type":"shutdown"}\n':
                        return
                    continue
                if fd == listener.fileno() and flags & select.POLLIN:
                    connection, _address = listener.accept()
                    serve_one(connection, owner_stdin, owner_stdout, approval_seconds)
    finally:
        listener.close()
        try:
            info = os.lstat(socket_path)
            if stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid():
                os.unlink(socket_path)
        except OSError:
            pass


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--socket", default=None)
    options = parser.parse_args(argv)
    path = options.socket or runtime_socket_path()
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    run(path)


if __name__ == "__main__":
    main()
