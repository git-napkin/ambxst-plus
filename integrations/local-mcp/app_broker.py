"""App-owned local consent relay for one named-output capture request.

The Quickshell owner starts this process and exchanges consent events over its
stdio. External stdio MCP servers connect to a private Unix seqpacket socket.
Peer credentials are session labels only; every request still needs visible
approval from the owning app.
"""
import argparse
import base64
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
import uuid


MAX_FRAME = 4096
MAX_IMAGE_BYTES = 4 * 1024 * 1024
IMAGE_CHUNK_BYTES = 48 * 1024
APPROVAL_SECONDS = 30
OWNER_CONFIRM_SECONDS = 5
SOCKET_DIRECTORY = "ambxst+-mcp"
SOCKET_NAME = "capture-consent.sock"
OUTPUT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
SESSION_ID = re.compile(r"[0-9a-f]{32}\Z")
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


def _live_connection(connection):
    poller = select.poll()
    poller.register(connection, select.POLLIN | select.POLLHUP | select.POLLERR | select.POLLRDHUP)
    events = poller.poll(0)
    return not events


def _owner_message(stdin, connection, handle, expected_type, deadline):
    selector = select.poll()
    selector.register(connection, select.POLLIN | select.POLLHUP | select.POLLERR | select.POLLRDHUP)
    selector.register(stdin.fileno(), select.POLLIN | select.POLLHUP | select.POLLERR)
    while not STOP:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        events = selector.poll(max(1, min(remaining, 0.1) * 1000))
        for fd, flags in events:
            if fd == connection.fileno():
                return None  # Unexpected second frame or a closed connection.
            elif fd == stdin.fileno():
                line = stdin.readline(MAX_FRAME + 1)
                if not line or len(line) > MAX_FRAME:
                    return None
                try:
                    command = json.loads(line, object_pairs_hook=_reject_duplicate_keys)
                except (ValueError, TypeError):
                    continue
                if command == {"type": "shutdown"}:
                    return None
                if (isinstance(command, dict) and command.get("type") == expected_type
                        and command.get("handle") == handle):
                    return command
    return None


def _valid_owner_binding(value, kind, handle, request, session):
    keys = {"type", "handle", "approved"}
    if not isinstance(value, dict) or value.get("type") != kind or value.get("handle") != handle:
        return False
    if value.get("approved") is False:
        return set(value) == keys
    expected = keys | {"sessionId", "generation", "target", "targetRevision", "width", "height"}
    return (value.get("approved") is True and set(value) == expected
            and value["sessionId"] == session["sessionId"]
            and type(value["generation"]) is int and value["generation"] == session["generation"]
            and value["target"] == request["target"]
            and type(value["targetRevision"]) is int and value["targetRevision"] >= 0
            and type(value["width"]) is int and 0 < value["width"] <= 8192
            and type(value["height"]) is int and 0 < value["height"] <= 8192
            and value["width"] * value["height"] <= 16777216)


def _backend_factory(target):
    # The backend is loaded and instantiated only in the app-owned broker, after
    # the UI approval and immediate pre-capture confirmation.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from server import Desktop
    return Desktop(target)


def _validated_png(image, width, height):
    if not isinstance(image, dict) or set(image) != {"type", "mimeType", "data"}:
        raise ValueError("invalid capture result")
    if image["type"] != "image" or image["mimeType"] != "image/png" or not isinstance(image["data"], str):
        raise ValueError("unsupported capture result")
    data = base64.b64decode(image["data"], validate=True)
    if (not data.startswith(b"\x89PNG\r\n\x1a\n") or len(data) < 24
            or data[12:16] != b"IHDR" or len(data) > MAX_IMAGE_BYTES):
        raise ValueError("invalid PNG capture")
    png_width, png_height = struct.unpack(">II", data[16:24])
    if (png_width != width or png_height != height or png_width <= 0 or png_height <= 0
            or png_width > 8192 or png_height > 8192 or png_width * png_height > 16777216):
        raise ValueError("capture dimensions changed")
    return data


def _send_image(connection, data, width, height):
    chunks = (len(data) + IMAGE_CHUNK_BYTES - 1) // IMAGE_CHUNK_BYTES
    _send_frame(connection, {"version": 1, "approved": True, "mimeType": "image/png",
                             "width": width, "height": height, "totalBytes": len(data),
                             "chunks": chunks})
    for offset in range(0, len(data), IMAGE_CHUNK_BYTES):
        connection.sendall(data[offset:offset + IMAGE_CHUNK_BYTES])


def _set_request_live(connection, stdin, owner_stdout, handle, expected_type,
                      request, session, binding, approval_deadline):
    if time.monotonic() >= approval_deadline or not _live_connection(connection):
        return False
    owner_stdout.write(json.dumps({"type": expected_type, "handle": handle}, separators=(",", ":")) + "\n")
    owner_stdout.flush()
    command = _owner_message(stdin, connection, handle, expected_type + "_result",
                             time.monotonic() + OWNER_CONFIRM_SECONDS)
    return (_valid_owner_binding(command, expected_type + "_result", handle, request, session)
            and command["approved"] is True
            and all(command[key] == binding[key] for key in ("sessionId", "generation", "target",
                "targetRevision", "width", "height"))
            and time.monotonic() < approval_deadline and _live_connection(connection))


def serve_one(connection, owner_stdin, owner_stdout, session,
              approval_seconds=APPROVAL_SECONDS, capture_backend_factory=None):
    """Route one explicit approval to the owner-side capture backend only."""
    handle = None
    completed = False
    try:
        peer_uid, peer_pid = _peer_credentials(connection)
        request = _read_one(connection)
        connection.setblocking(True)
        connection.settimeout(5.0)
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
        approval_deadline = time.monotonic() + approval_seconds
        decision = _owner_message(owner_stdin, connection, handle, "decision", approval_deadline)
        if decision is None:
            owner_stdout.write(json.dumps({"type": "disconnected", "handle": handle}) + "\n")
            owner_stdout.flush()
            _send_frame(connection, {"version": 1, "approved": False})
            return
        if not _valid_owner_binding(decision, "decision", handle, request, session):
            _send_frame(connection, {"version": 1, "approved": False})
            return
        if decision["approved"] is not True:
            _send_frame(connection, {"version": 1, "approved": False})
            return
        binding = {key: decision[key] for key in ("sessionId", "generation", "target",
                   "targetRevision", "width", "height")}
        action_deadline = time.monotonic() + 25
        if not _set_request_live(connection, owner_stdin, owner_stdout, handle,
                "before_capture", request, session, binding, action_deadline):
            _send_frame(connection, {"version": 1, "approved": False})
            return
        factory = capture_backend_factory or _backend_factory
        backend = factory(request["target"])
        geometry = getattr(backend, "geometry", None)
        if (not isinstance(geometry, tuple) or len(geometry) < 4
                or geometry[2] != binding["width"] or geometry[3] != binding["height"]):
            _send_frame(connection, {"version": 1, "approved": False})
            return
        if time.monotonic() >= action_deadline or not _live_connection(connection):
            _send_frame(connection, {"version": 1, "approved": False})
            return
        image = backend.capture()
        data = _validated_png(image, binding["width"], binding["height"])
        if not _set_request_live(connection, owner_stdin, owner_stdout, handle,
                "after_capture", request, session, binding, action_deadline):
            _send_frame(connection, {"version": 1, "approved": False})
            return
        _send_image(connection, data, binding["width"], binding["height"])
        completed = True
    except (OSError, ValueError, TypeError, PermissionError, ConnectionError,
            subprocess.SubprocessError, struct.error):
        try:
            _send_frame(connection, {"version": 1, "approved": False})
        except OSError:
            pass
    finally:
        if handle is not None:
            try:
                owner_stdout.write(json.dumps({"type": "complete", "handle": handle,
                                              "success": completed}, separators=(",", ":")) + "\n")
                owner_stdout.flush()
            except OSError:
                pass
        connection.close()


def _read_session(stdin):
    line = stdin.readline(MAX_FRAME + 1)
    if not line or len(line) > MAX_FRAME:
        raise ValueError("missing app-owned session binding")
    value = json.loads(line, object_pairs_hook=_reject_duplicate_keys)
    if (not isinstance(value, dict) or set(value) != {"type", "sessionId", "generation"}
            or value["type"] != "session" or not isinstance(value["sessionId"], str)
            or not SESSION_ID.fullmatch(value["sessionId"])
            or type(value["generation"]) is not int or value["generation"] <= 0):
        raise ValueError("invalid app-owned session binding")
    return {"sessionId": value["sessionId"], "generation": value["generation"]}


def run(socket_path, owner_stdin=None, owner_stdout=None, approval_seconds=APPROVAL_SECONDS,
        capture_backend_factory=None):
    owner_stdin = owner_stdin or sys.stdin
    owner_stdout = owner_stdout or sys.stdout
    if len(socket_path.encode()) >= 104:
        raise ValueError("consent socket path is too long")
    session = _read_session(owner_stdin)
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
                    serve_one(connection, owner_stdin, owner_stdout, session,
                              approval_seconds, capture_backend_factory)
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
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    run(path)


if __name__ == "__main__":
    main()
