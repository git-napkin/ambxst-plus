"""App-owned local consent relay for one named-output capture request.

The Quickshell owner starts this process and exchanges consent events over its
stdio. External stdio MCP servers connect to a private Unix seqpacket socket.
Peer credentials are session labels only; every request still needs visible
approval from the owning app.
"""
import argparse
import base64
import json
import math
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
MAX_OWNER_EVENT_BYTES = 6 * 1024 * 1024
MAX_IMAGE_BYTES = 4 * 1024 * 1024
IMAGE_CHUNK_BYTES = 48 * 1024
APPROVAL_SECONDS = 30
OWNER_CONFIRM_SECONDS = 5
CAPTURE_REFERENCE_SECONDS = 15
SOCKET_DIRECTORY = "ambxst+-mcp"
SOCKET_NAME = "capture-consent.sock"
OUTPUT_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}\Z")
SESSION_ID = re.compile(r"[0-9a-f]{32}\Z")
CAPTURE_ID = re.compile(r"[0-9a-f]{32}\Z")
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
    if (not isinstance(request, dict) or type(request.get("version")) is not int
            or request["version"] != 1):
        raise ValueError("unsupported local-control request")
    if request.get("action") == "capture_named_output":
        valid = (set(request) == {"version", "action", "target"}
                 and isinstance(request["target"], str)
                 and OUTPUT_NAME.fullmatch(request["target"]))
    elif request.get("action") == "set_monitor_brightness":
        valid = (set(request) == {"version", "action", "target", "value"}
                 and isinstance(request["target"], str)
                 and OUTPUT_NAME.fullmatch(request["target"])
                 and type(request["value"]) is int and 1 <= request["value"] <= 100)
    elif request.get("action") == "click_named_output":
        valid = (set(request) == {"version", "action", "capture_id", "x", "y"}
                 and isinstance(request["capture_id"], str)
                 and CAPTURE_ID.fullmatch(request["capture_id"])
                 and type(request["x"]) is int and 0 <= request["x"] < 8192
                 and type(request["y"]) is int and 0 <= request["y"] < 8192)
    else:
        valid = False
    if not valid:
        raise ValueError("unsupported local-control request")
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
    return uid, pid, _process_start_time(pid)


def _process_start_time(pid):
    raw = Path(f"/proc/{pid}/stat").read_text(encoding="ascii")
    fields = raw.rsplit(") ", 1)[1].split()
    if len(fields) <= 19 or not fields[19].isdigit():
        raise PermissionError("peer process identity is unavailable")
    return int(fields[19])


def _live_connection(connection):
    poller = select.poll()
    poller.register(connection, select.POLLIN | select.POLLHUP | select.POLLERR | select.POLLRDHUP)
    events = poller.poll(0)
    return not events


class RequestCancellation:
    """Observe app revoke commands and socket closure during blocking work."""

    def __init__(self, connection, owner_stdin, handle, deadline):
        self.connection = connection
        self.owner_stdin = owner_stdin
        self.handle = handle
        self.deadline = deadline
        self.cancelled = False

    def _consume_owner_control(self):
        line = self.owner_stdin.readline(MAX_FRAME + 1)
        if not line or len(line) > MAX_FRAME:
            self.cancelled = True
            return
        try:
            command = json.loads(line, object_pairs_hook=_reject_duplicate_keys)
        except (ValueError, TypeError):
            self.cancelled = True
            return
        if command != {"type": "cancel", "handle": self.handle} and command != {"type": "shutdown"}:
            self.cancelled = True
            return
        self.cancelled = True

    def check(self, allow_client_data=False):
        if self.cancelled:
            return True
        if time.monotonic() >= self.deadline:
            self.cancelled = True
            return True
        selector = select.poll()
        selector.register(self.connection, select.POLLIN | select.POLLHUP
                          | select.POLLERR | select.POLLRDHUP)
        selector.register(self.owner_stdin.fileno(), select.POLLIN | select.POLLHUP
                          | select.POLLERR)
        for fd, flags in selector.poll(0):
            if fd == self.connection.fileno():
                if flags & (select.POLLHUP | select.POLLERR | select.POLLRDHUP) and not (
                        allow_client_data and flags & select.POLLIN):
                    self.cancelled = True
                elif flags & select.POLLIN and not allow_client_data:
                    self.cancelled = True
                continue
            if fd == self.owner_stdin.fileno():
                self._consume_owner_control()
        return self.cancelled

    def wait_for_chunk_ack(self, index, timeout=5):
        deadline = min(self.deadline, time.monotonic() + timeout)
        while not self.check(allow_client_data=True):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                self.cancelled = True
                return False
            selector = select.poll()
            selector.register(self.connection, select.POLLIN | select.POLLHUP
                              | select.POLLERR | select.POLLRDHUP)
            selector.register(self.owner_stdin.fileno(), select.POLLIN | select.POLLHUP
                              | select.POLLERR)
            events = selector.poll(max(1, min(remaining, 0.1) * 1000))
            for fd, flags in events:
                if fd == self.owner_stdin.fileno():
                    self._consume_owner_control()
                    break
                if fd == self.connection.fileno():
                    if flags & select.POLLIN:
                        try:
                            ack = json.loads(self.connection.recv(65),
                                             object_pairs_hook=_reject_duplicate_keys)
                        except (OSError, ValueError, TypeError):
                            self.cancelled = True
                            break
                        if ack != {"ack": index}:
                            self.cancelled = True
                        else:
                            return True
                    elif flags & (select.POLLHUP | select.POLLERR | select.POLLRDHUP):
                        self.cancelled = True
                        break
        return False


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
                if command == {"type": "cancel", "handle": handle}:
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
    common = {"sessionId", "generation", "target", "targetRevision"}
    action_fields = ({"captureId", "width", "height"}
                     if request["action"] == "capture_named_output"
                     else ({"monitorIdentity", "value"}
                           if request["action"] == "set_monitor_brightness"
                           else {"captureId", "x", "y", "grantId"}))
    expected = keys | common | action_fields
    if request["action"] == "capture_named_output":
        action_valid = (value.get("captureId") == request.get("captureId")
                        and type(value.get("width")) is int and 0 < value["width"] <= 8192
                        and type(value.get("height")) is int and 0 < value["height"] <= 8192
                        and value["width"] * value["height"] <= 16777216)
    elif request["action"] == "set_monitor_brightness":
        action_valid = (isinstance(value.get("monitorIdentity"), str)
                        and 1 <= len(value["monitorIdentity"]) <= 256
                        and type(value.get("value")) is int
                        and value["value"] == request["value"])
    else:
        action_valid = (value.get("captureId") == request.get("captureId")
                        and type(value.get("targetRevision")) is int
                        and value.get("targetRevision") == request.get("targetRevision")
                        and type(value.get("x")) is int and value["x"] == request["x"]
                        and type(value.get("y")) is int and value["y"] == request["y"]
                        and isinstance(value.get("grantId"), str)
                        and CAPTURE_ID.fullmatch(value["grantId"]))
    return (value.get("approved") is True and set(value) == expected
            and value["sessionId"] == session["sessionId"]
            and type(value["generation"]) is int and value["generation"] == session["generation"]
            and value["target"] == request["target"]
            and type(value["targetRevision"]) is int and value["targetRevision"] >= 0
            and action_valid)


def _backend_factory(target, cancel_check):
    # The backend is loaded and instantiated only in the app-owned broker, after
    # the UI approval and immediate pre-capture confirmation.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from server import Desktop
    return Desktop(target, cancel_check=cancel_check, require_assistant_hidden=True)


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


def _capture_reference_live(record, session, now):
    return (isinstance(record, dict) and now < record.get("expiresAt", 0)
            and record.get("sessionId") == session.get("sessionId")
            and record.get("generation") == session.get("generation")
            and isinstance(record.get("imageData"), bytes)
            and 24 <= len(record["imageData"]) <= MAX_IMAGE_BYTES
            and type(record.get("width")) is int and 0 < record["width"] <= 8192
            and type(record.get("height")) is int and 0 < record["height"] <= 8192
            and record["width"] * record["height"] <= 16777216)


def _send_image(connection, data, width, height, capture_id, cancellation, on_transfer_start):
    if cancellation.check():
        raise InterruptedError("capture request was revoked")
    chunks = (len(data) + IMAGE_CHUNK_BYTES - 1) // IMAGE_CHUNK_BYTES
    _send_frame(connection, {"version": 1, "approved": True, "mimeType": "image/png",
                             "width": width, "height": height, "totalBytes": len(data),
                             "chunks": chunks, "captureId": capture_id})
    on_transfer_start()
    for index, offset in enumerate(range(0, len(data), IMAGE_CHUNK_BYTES)):
        if cancellation.check():
            raise InterruptedError("capture request was revoked during transfer")
        connection.sendall(data[offset:offset + IMAGE_CHUNK_BYTES])
        if not cancellation.wait_for_chunk_ack(index):
            raise InterruptedError("capture result acknowledgement was revoked")


def _set_request_live(connection, stdin, owner_stdout, handle, expected_type,
                      request, session, binding, approval_deadline):
    if time.monotonic() >= approval_deadline or not _live_connection(connection):
        return False
    command = {"type": expected_type, "handle": handle}
    if expected_type in ("before_click", "before_click_commit", "before_click_final"):
        command.update({key: binding[key] for key in
                        ("captureId", "targetRevision", "target", "x", "y", "grantId")})
    owner_stdout.write(json.dumps(command, separators=(",", ":")) + "\n")
    owner_stdout.flush()
    command = _owner_message(stdin, connection, handle, expected_type + "_result",
                             time.monotonic() + OWNER_CONFIRM_SECONDS)
    return (_valid_owner_binding(command, expected_type + "_result", handle, request, session)
            and command["approved"] is True
            and all(command.get(key) == binding[key] for key in binding)
            and time.monotonic() < approval_deadline and _live_connection(connection))


def _capture_pixel_to_logical(x, y, geometry):
    if not isinstance(geometry, tuple) or len(geometry) < 8:
        raise ValueError("captured output geometry is unavailable")
    _output_id, _serial, width, height, origin_x, origin_y, scale, transform = geometry[:8]
    if (type(width) is not int or type(height) is not int
            or type(origin_x) is not int or type(origin_y) is not int
            or not 0 <= x < width or not 0 <= y < height
            or type(scale) not in (int, float) or not math.isfinite(scale)
            or scale <= 0 or type(transform) is not int or transform != 0):
        raise ValueError("click target geometry is stale or unsupported")
    return (int(origin_x + math.floor((x + 0.5) / scale)),
            int(origin_y + math.floor((y + 0.5) / scale)))


def _click_dispatch(target, x, y, cancel_check=None, pre_button_check=None):
    if cancel_check and cancel_check():
        raise InterruptedError("click request was revoked")
    if not callable(pre_button_check):
        raise PermissionError("click dispatch requires a final app and compositor check")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts" / "ai"))
    from computer_use import input as cu_input
    cu_input.movecursor(x, y)
    if ((cancel_check and cancel_check()) or pre_button_check() is not True
            or (cancel_check and cancel_check())):
        raise InterruptedError("click request was revoked")
    if cu_input.cursor_position() != (int(x), int(y)):
        raise PermissionError("cursor moved away from the approved click point")
    if cancel_check and cancel_check():
        raise InterruptedError("click request was revoked")
    cu_input.click("left", 1)


def serve_one(connection, owner_stdin, owner_stdout, session,
              approval_seconds=APPROVAL_SECONDS, capture_backend_factory=None,
              capture_references=None, click_dispatcher=None,
              capture_reference_seconds=CAPTURE_REFERENCE_SECONDS):
    """Route one explicit approval to the owner-side capture backend only."""
    handle = None
    completed = False
    transfer_started = False
    capture_id = None
    click_grant_issued = False
    peer_pid = 0
    click_record = None
    try:
        peer_uid, peer_pid, peer_start = _peer_credentials(connection)
        request = _read_one(connection)
        connection.setblocking(True)
        connection.settimeout(5.0)
        handle = uuid.uuid4().hex + uuid.uuid4().hex[:11]
        if request["action"] == "capture_named_output":
            capture_id = uuid.uuid4().hex
            if capture_references is not None:
                capture_references.clear()
            request["captureId"] = capture_id
        elif request["action"] == "click_named_output":
            click_record = (capture_references or {}).get(request["capture_id"])
            if (not _capture_reference_live(click_record, session, time.monotonic())
                    or request["x"] >= click_record["width"]
                    or request["y"] >= click_record["height"]):
                _send_frame(connection, {"version": 1, "approved": False})
                return
            request["target"] = click_record["target"]
            request["targetRevision"] = click_record["targetRevision"]
            request["captureId"] = request["capture_id"]
        expires_at = int(time.time() * 1000 + approval_seconds * 1000)
        event = {
            "type": "request",
            "handle": handle,
            "connectionId": uuid.uuid4().hex + uuid.uuid4().hex[:11],
            "peerUid": peer_uid,
            "peerPid": peer_pid,
            "peerStart": peer_start,
            "action": request["action"],
            "target": request["target"],
            "expiresAt": expires_at,
            **({"value": request["value"]} if "value" in request else {}),
            **({"captureId": request["captureId"]} if "captureId" in request else {}),
            **({"targetRevision": request["targetRevision"]}
               if request["action"] == "click_named_output" else {}),
            **({"x": request["x"], "y": request["y"]}
               if request["action"] == "click_named_output" else {}),
            **({"previewData": base64.b64encode(click_record["imageData"]).decode("ascii")}
               if request["action"] == "click_named_output" else {}),
        }
        event_line = json.dumps(event, separators=(",", ":"))
        if len(event_line.encode("utf-8")) > MAX_OWNER_EVENT_BYTES:
            _send_frame(connection, {"version": 1, "approved": False})
            return
        owner_stdout.write(event_line + "\n")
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
        common = ("sessionId", "generation", "target", "targetRevision")
        action_fields = (("captureId", "width", "height")
                         if request["action"] == "capture_named_output"
                         else (("monitorIdentity", "value")
                               if request["action"] == "set_monitor_brightness"
                               else ("captureId", "x", "y", "grantId")))
        binding = {key: decision[key] for key in (*common, *action_fields)}
        if request["action"] == "click_named_output":
            click_grant_issued = True
        action_deadline = time.monotonic() + 25
        cancellation = RequestCancellation(connection, owner_stdin, handle, action_deadline)
        pre_action = ("before_capture" if request["action"] == "capture_named_output"
                      else ("before_brightness" if request["action"] == "set_monitor_brightness"
                            else "before_click"))
        if request["action"] != "click_named_output" and not _set_request_live(
                connection, owner_stdin, owner_stdout, handle,
                pre_action, request, session, binding, action_deadline):
            _send_frame(connection, {"version": 1, "approved": False})
            return
        if request["action"] == "set_monitor_brightness":
            owner_stdout.write(json.dumps({"type": "dispatch_brightness", "handle": handle,
                "target": request["target"], "value": request["value"]}, separators=(",", ":")) + "\n")
            owner_stdout.flush()
            dispatched = _owner_message(owner_stdin, connection, handle,
                "brightness_dispatched", action_deadline)
            if (not _valid_owner_binding(dispatched, "brightness_dispatched", handle,
                    request, session)
                    or dispatched["approved"] is not True
                    or any(dispatched.get(key) != binding[key] for key in binding)
                    or time.monotonic() >= action_deadline or not _live_connection(connection)):
                _send_frame(connection, {"version": 1, "approved": False})
                return
            _send_frame(connection, {"version": 1, "approved": True,
                "target": request["target"], "value": request["value"]})
            completed = True
            return
        if request["action"] == "click_named_output":
            backend_factory = capture_backend_factory or _backend_factory
            backend = backend_factory(request["target"], cancellation.check)
            if (getattr(backend, "geometry", None) != click_record["geometry"]
                    or getattr(backend, "identity", None) != click_record["identity"]):
                raise ValueError("click target changed since capture")
            backend.check()
            logical_x, logical_y = _capture_pixel_to_logical(
                request["x"], request["y"], click_record["geometry"])
            if not _set_request_live(connection, owner_stdin, owner_stdout, handle,
                    "before_click", request, session, binding, action_deadline):
                raise InterruptedError("click approval was revoked")
            backend.check()
            if (time.monotonic() >= action_deadline or cancellation.check()
                    or _process_start_time(peer_pid) != peer_start):
                raise InterruptedError("click request was revoked")
            def before_button():
                if (time.monotonic() >= action_deadline or cancellation.check()
                        or time.monotonic() >= click_record["expiresAt"]
                        or _process_start_time(peer_pid) != peer_start):
                    return False
                if not _set_request_live(connection, owner_stdin, owner_stdout, handle,
                        "before_click_commit", request, session, binding, action_deadline):
                    return False
                if cancellation.check() or _process_start_time(peer_pid) != peer_start:
                    return False
                if (getattr(backend, "geometry", None) != click_record["geometry"]
                        or getattr(backend, "identity", None) != click_record["identity"]):
                    raise ValueError("click target changed while moving the pointer")
                verify_target = getattr(backend, "verify_click_target", None)
                if not callable(verify_target):
                    raise PermissionError("compositor click target verification is unavailable")
                verify_target(logical_x, logical_y)
                matches_capture = getattr(backend, "matches_capture", None)
                if not callable(matches_capture):
                    raise PermissionError("fresh capture comparison is unavailable")
                if not matches_capture(click_record["imageData"]):
                    raise ValueError("captured screen content changed before click")
                if (time.monotonic() >= action_deadline or time.monotonic() >= click_record["expiresAt"]
                        or cancellation.check() or _process_start_time(peer_pid) != peer_start):
                    return False
                if (getattr(backend, "geometry", None) != click_record["geometry"]
                        or getattr(backend, "identity", None) != click_record["identity"]):
                    raise ValueError("click output changed during fresh capture")
                backend.check()
                verify_target(logical_x, logical_y)
                if not _set_request_live(connection, owner_stdin, owner_stdout, handle,
                        "before_click_final", request, session, binding, action_deadline):
                    return False
                verify_target(logical_x, logical_y)
                return (time.monotonic() < action_deadline
                        and time.monotonic() < click_record["expiresAt"]
                        and not cancellation.check()
                        and _process_start_time(peer_pid) == peer_start)

            dispatcher = click_dispatcher or _click_dispatch
            dispatcher(request["target"], logical_x, logical_y, cancellation.check,
                       before_button)
            if (time.monotonic() >= action_deadline or cancellation.check()
                    or not _live_connection(connection)):
                raise InterruptedError("click request was revoked")
            _send_frame(connection, {"version": 1, "approved": True,
                "target": request["target"], "x": request["x"], "y": request["y"]})
            completed = True
            return
        factory = capture_backend_factory or _backend_factory
        backend = factory(request["target"], cancellation.check)
        geometry = getattr(backend, "geometry", None)
        if (not isinstance(geometry, tuple) or len(geometry) < 4
                or geometry[2] != binding["width"] or geometry[3] != binding["height"]):
            _send_frame(connection, {"version": 1, "approved": False})
            return
        if time.monotonic() >= action_deadline or cancellation.check():
            _send_frame(connection, {"version": 1, "approved": False})
            return
        verify_capture_surface = getattr(backend, "verify_capture_surface", None)
        if not callable(verify_capture_surface):
            raise PermissionError("capture overlay verification is unavailable")
        backend.check()
        if cancellation.check():
            raise InterruptedError("capture request was revoked")
        verify_capture_surface()
        image = backend.capture()
        verify_capture_surface()
        data = _validated_png(image, binding["width"], binding["height"])
        if not _set_request_live(connection, owner_stdin, owner_stdout, handle,
                "after_capture", request, session, binding, action_deadline):
            _send_frame(connection, {"version": 1, "approved": False})
            return
        def mark_transfer_started():
            nonlocal transfer_started
            transfer_started = True

        _send_image(connection, data, binding["width"], binding["height"], capture_id,
                    cancellation, mark_transfer_started)
        completed = True
        if capture_references is not None:
            capture_references.clear()
            capture_references[capture_id] = {
                "captureId": capture_id, "sessionId": binding["sessionId"],
                "generation": binding["generation"], "target": binding["target"],
                "targetRevision": binding["targetRevision"],
                "width": binding["width"], "height": binding["height"],
                "geometry": tuple(backend.geometry), "identity": backend.identity,
                "imageData": bytes(data),
                "expiresAt": time.monotonic() + capture_reference_seconds,
            }
    except (OSError, ValueError, TypeError, PermissionError, ConnectionError, RuntimeError,
            subprocess.SubprocessError, struct.error):
        if not transfer_started:
            try:
                _send_frame(connection, {"version": 1, "approved": False})
            except OSError:
                pass
    finally:
        if handle is not None:
            try:
                complete_message = {"type": "complete", "handle": handle,
                                    "success": completed}
                if completed and capture_id:
                    complete_message["captureId"] = capture_id
                owner_stdout.write(json.dumps(complete_message, separators=(",", ":")) + "\n")
                owner_stdout.flush()
            except OSError:
                pass
        if click_grant_issued and capture_references is not None and click_record:
            capture_references.pop(click_record["captureId"], None)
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
        capture_backend_factory=None, click_dispatcher=None,
        capture_reference_seconds=CAPTURE_REFERENCE_SECONDS):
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
    capture_references = {}
    try:
        while not STOP:
            now = time.monotonic()
            for capture_id, reference in list(capture_references.items()):
                if now >= reference.get("expiresAt", 0):
                    capture_references.pop(capture_id, None)
            for fd, flags in poller.poll(100):
                if fd == owner_stdin.fileno():
                    line = owner_stdin.readline(MAX_FRAME + 1)
                    if not line or line == b'{"type":"shutdown"}\n' or line == '{"type":"shutdown"}\n':
                        return
                    continue
                if fd == listener.fileno() and flags & select.POLLIN:
                    connection, _address = listener.accept()
                    serve_one(connection, owner_stdin, owner_stdout, session,
                              approval_seconds, capture_backend_factory,
                              capture_references, click_dispatcher, capture_reference_seconds)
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
