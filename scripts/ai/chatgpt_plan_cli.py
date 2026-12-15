"""Backend CLI for local Sign in with ChatGPT account sessions."""
import argparse
import json
import os
import sys
import time
import uuid
from pathlib import Path

PLAN_IMAGE_DIAGNOSTIC_PILOT_ENABLED = False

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


def validate_image_diagnostic_model(catalog, identity, selected_slug):
    """Accept only a listed plan slug bound to the same authenticated account."""
    if not isinstance(selected_slug, str) or not selected_slug:
        raise CredentialError("Select a model from the signed-in ChatGPT account catalog.")
    client_id, subject = identity
    for model in catalog or []:
        if not isinstance(model, dict):
            continue
        if (model.get("provider") == "chatgpt_plan"
                and model.get("model") == selected_slug
                and model.get("visibility") == "list"
                and model.get("client_id") == client_id
                and model.get("subject") == subject
                and model.get("requires_key") is False):
            return model
    raise CredentialError("Selected model is not listed for this signed-in ChatGPT account.")


def run(argv=None, *, store_factory=SecretService, authority_factory=Authority,
        listener_factory=create_loopback_listener, output=None, config_dir=None,
        monotonic=time.monotonic, signin_timeout=300,
        image_diagnostic_pilot=PLAN_IMAGE_DIAGNOSTIC_PILOT_ENABLED,
        image_diagnostic_transport=None, image_diagnostic_catalog=None,
        image_diagnostic_catalog_transport=None):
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
    image_check = commands.add_parser("image-diagnostic")
    image_check.add_argument("--client-id", required=True)
    image_check.add_argument("--subject", required=True)
    image_check.add_argument("--model", required=True)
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
        elif args.command == "signout":
            identity = (args.client_id, args.subject)
            revoked = sessions.sign_out(identity)
            result = {"state": "signed_out", "remote_revocation_confirmed": revoked}
        else:
            identity = (args.client_id, args.subject)
            result = {"state": "image_diagnostic_disabled"}
            if image_diagnostic_pilot:
                if __package__ in (None, ""):
                    from ai.chatgpt_responses import Responses
                    from ai.providers.chatgpt_plan import list_account_models
                    from ai.providers.chatgpt_plan_image_diagnostic import DiagnosticScope, check_image_input
                else:
                    from .chatgpt_responses import Responses
                    from .providers.chatgpt_plan import list_account_models
                    from .providers.chatgpt_plan_image_diagnostic import DiagnosticScope, check_image_input
                if identity not in store:
                    result = {"state": "image_diagnostic_unavailable",
                              "error": "Selected ChatGPT plan account is not signed in."}
                else:
                    try:
                        access_token = sessions.access(identity)
                        catalog = (image_diagnostic_catalog(access_token, args.client_id, args.subject)
                                   if image_diagnostic_catalog else
                                   list_account_models(access_token, args.client_id, args.subject,
                                                       transport=image_diagnostic_catalog_transport))
                        selected = validate_image_diagnostic_model(catalog, identity, args.model)
                        scope = DiagnosticScope(args.client_id, args.subject, selected["model"],
                                                identity_verified=True)
                        transport = image_diagnostic_transport or Responses._post
                        checked = check_image_input(
                            scope, lambda requested: access_token if requested == identity else "",
                            transport, user_initiated=True,
                        )
                        result = {
                            "state": "image_diagnostic_result",
                            "status": checked.status,
                            "detail": checked.detail,
                            "client_id": checked.scope.client_id,
                            "subject": checked.scope.subject,
                            "model": checked.scope.model_slug,
                            "route": checked.scope.route,
                            "expires_at": checked.expires_at,
                        }
                    except (CredentialError, OSError, ValueError, ImportError):
                        result = {"state": "image_diagnostic_unavailable",
                                  "error": "Selected model could not be verified for this ChatGPT account."}
        print(json.dumps(result), file=output)
        return 0
    except (CredentialError, OSError, KeyError, ImportError) as exc:
        print(json.dumps({"state": "unconfigured", "error": str(exc)}), file=output)
        return 2


if __name__ == "__main__":
    raise SystemExit(run())
