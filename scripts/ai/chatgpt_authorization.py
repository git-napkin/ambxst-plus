"""Build and validate a single OSS Sign in with ChatGPT authorization attempt."""
import base64
import hashlib
import secrets
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlencode, urlsplit

RESOURCE = "https://api.openai.com/v1"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
REGISTER = "dynamic_agent_client"


@dataclass(frozen=True)
class AuthorizationAttempt:
    port: int
    host_id: str
    client_id: str = ""
    state: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    nonce: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(64), repr=False)

    @property
    def redirect_uri(self):
        return f"http://127.0.0.1:{self.port}/auth/callback"

    def browser_url(self):
        digest = hashlib.sha256(self.verifier.encode("ascii")).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
        params = dict(client_id=self.client_id or REGISTER, ext_agent_host_id=self.host_id,
                      response_type="code", redirect_uri=self.redirect_uri, scope=SCOPES,
                      resource=RESOURCE, state=self.state, nonce=self.nonce,
                      code_challenge_method="S256", code_challenge=challenge)
        if not self.client_id:
            params["agent_name_hint"] = "Ambxst[+]"
        return "https://auth.openai.com/api/accounts/authorize?" + urlencode(params)

    def exchange_fields(self, target):
        """Validate a loopback GET request target before constructing the token grant."""
        parsed = urlsplit(target)
        if parsed.scheme or parsed.netloc or parsed.fragment or parsed.path != "/auth/callback":
            raise ValueError("Invalid callback path")
        args = parse_qs(parsed.query, keep_blank_values=True, max_num_fields=20)
        if any(len(values) != 1 for values in args.values()):
            raise ValueError("Duplicate callback parameter")
        state = args.get("state", [""])[0].encode()
        if not secrets.compare_digest(state, self.state.encode()):
            raise ValueError("Invalid authorization state")
        if "error" in args:
            raise ValueError("Authorization declined or interrupted")
        issued = args.get("client_id", [self.client_id])[0]
        code = args.get("code", [""])[0]
        if not code or not issued or issued == REGISTER or (self.client_id and issued != self.client_id):
            raise ValueError("Incomplete or mismatched registration")
        return dict(grant_type="authorization_code", client_id=issued, code=code,
                    code_verifier=self.verifier, redirect_uri=self.redirect_uri, resource=RESOURCE)



def create_loopback_listener(host_id, client_id=""):
    """Create a bound callback server and matching authorization attempt."""
    from http.server import BaseHTTPRequestHandler, HTTPServer

    class CallbackServer(HTTPServer):
        allow_reuse_address = False

    class CallbackHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            try:
                self.server.attempt.exchange_fields(self.path)
                self.server.callback_target = self.path
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                self.server.callback_received.set()
                self.wfile.write(b"Sign-in complete. Return to Ambxst[+].")
            except ValueError:
                self.send_error(400)

        def log_message(self, *_args):
            pass

    server = CallbackServer(("127.0.0.1", 0), CallbackHandler)
    server.attempt = AuthorizationAttempt(server.server_port, host_id, client_id)
    server.callback_target = None
    from threading import Event
    server.callback_received = Event()
    return server
