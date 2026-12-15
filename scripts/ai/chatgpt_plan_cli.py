"""Backend CLI for local Sign in with ChatGPT account sessions."""
import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from ai.chatgpt_authorization import create_loopback_listener
    from ai.chatgpt_session import Authority, CredentialError, SecretService, Sessions
else:
    from .chatgpt_authorization import create_loopback_listener
    from .chatgpt_session import Authority, CredentialError, SecretService, Sessions


def host_id(config_dir):
    path = Path(config_dir) / "chatgpt-host-id"
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        return path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        value = "urn:uuid:" + str(uuid.uuid4())
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as output:
            output.write(value)
        return value


def status(sessions, identity=None):
    if identity is None:
        return {"state": "signed_out"}
    try:
        record = sessions.store[identity]
    except KeyError:
        return {"state": "signed_out"}
    if record.get("expires_at", 0) <= time.time():
        return {"state": "expired", "client_id": identity[0], "subject": identity[1]}
    return {"state": "connected", "client_id": identity[0], "subject": identity[1],
            "plan_enabled": "chatgpt.tokens.use.direct" in record.get("scope", "").split()}


def run(argv=None, *, store_factory=SecretService, authority_factory=Authority,
        listener_factory=create_loopback_listener, output=None, config_dir=None,
        monotonic=time.monotonic, signin_timeout=300):
    output = output or sys.stdout
    config_dir = Path(config_dir or os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config")))
    config_dir = config_dir / "ambxst-plus"
    parser = argparse.ArgumentParser(prog="ambxst-chatgpt")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    commands.add_parser("signin")
    signout = commands.add_parser("signout")
    signout.add_argument("--client-id", required=True)
    signout.add_argument("--subject", required=True)
    args = parser.parse_args(argv)

    try:
        store = store_factory()
        sessions = Sessions(store, authority_factory(), config_dir / "locks")
        if args.command == "status":
            identities = store.identities() if hasattr(store, "identities") else []
            result = status(sessions, identities[0] if identities else None)
        elif args.command == "signin":
            server = listener_factory(host_id(config_dir), timeout=signin_timeout, monotonic=monotonic)
            with server:
                deadline = monotonic() + signin_timeout
                server.deadline = deadline
                print(json.dumps({"state": "waiting_for_authorization",
                                  "authorization_url": server.attempt.browser_url(),
                                  "redirect_uri": server.attempt.redirect_uri}), file=output, flush=True)
                while not server.callback_received.is_set():
                    remaining = deadline - monotonic()
                    if remaining <= 0:
                        raise CredentialError("Sign-in timed out")
                    server.timeout = min(1, remaining)
                    server.handle_request()
                identity = sessions.complete(server.attempt, server.callback_target)
            result = {"state": "connected", "client_id": identity[0], "subject": identity[1],
                      "plan_enabled": True}
        else:
            identity = (args.client_id, args.subject)
            revoked = sessions.sign_out(identity)
            result = {"state": "signed_out", "remote_revocation_confirmed": revoked}
        print(json.dumps(result), file=output)
        return 0
    except (CredentialError, OSError, KeyError, ImportError) as exc:
        print(json.dumps({"state": "unconfigured", "error": str(exc)}), file=output)
        return 2


if __name__ == "__main__":
    raise SystemExit(run())
