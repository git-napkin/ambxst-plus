"""Private local SIWC session operations; no GUI, desktop actions, or inference."""
import fcntl
import hashlib
import json
import os
import secrets
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

import jwt

from .chatgpt_authorization import RESOURCE

ISSUER = "https://auth.openai.com"
PLAN = "chatgpt.tokens.use.direct"


class CredentialError(Exception):
    pass


class InvalidGrant(CredentialError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Authority:
    def __init__(self):
        self.http = build_opener(NoRedirect)
        self.keys = jwt.PyJWKClient(ISSUER + "/.well-known/jwks.json", timeout=5)

    def signing_key(self, token):
        return self.keys.get_signing_key_from_jwt(token).key

    def request(self, url, fields=None):
        data = urlencode(fields).encode() if fields is not None else None
        try:
            with self.http.open(Request(url, data=data), timeout=10) as reply:
                body = reply.read(262145)
                if len(body) > 262144:
                    raise CredentialError("Oversized issuer response")
                return json.loads(body) if body else None
        except HTTPError as exc:
            if exc.code == 400:
                try:
                    invalid = json.loads(exc.read(8192)).get("error") == "invalid_grant"
                except (ValueError, AttributeError):
                    invalid = False
                if invalid:
                    raise InvalidGrant("Sign in again") from None
            raise

    def exchange(self, fields):
        return self.request(ISSUER + "/api/accounts/oauth/token", fields)

    def revoke(self, client, token):
        metadata = self.request(ISSUER + "/.well-known/openid-configuration")
        url = metadata["revocation_endpoint"]
        parts = urlsplit(url)
        if metadata.get("issuer") != ISSUER or (parts.scheme, parts.netloc) != ("https", "auth.openai.com"):
            raise CredentialError("Unexpected revocation endpoint")
        self.request(url, dict(client_id=client, token=token, token_type_hint="refresh_token"))


class SecretService:
    """Explicit Linux Secret Service collection. A locked or missing backend raises."""
    def __init__(self):
        import secretstorage
        self.collection = secretstorage.get_default_collection(secretstorage.dbus_init())
        if self.collection.is_locked():
            raise CredentialError("Unlock the operating system keyring")

    def attributes(self, identity):
        client, subject = identity
        return dict(application="ambxst-plus-chatgpt", client=client, subject=subject)

    def item(self, identity):
        items = list(self.collection.search_items(self.attributes(identity)))
        if not items:
            raise KeyError(identity)
        if len(items) != 1 or items[0].is_locked():
            raise CredentialError("Credential record unavailable")
        return items[0]

    def identities(self):
        items = self.collection.search_items({"application": "ambxst-plus-chatgpt"})
        return [(item.get_attributes()["client"], item.get_attributes()["subject"])
                for item in items]

    def __getitem__(self, identity):
        return json.loads(self.item(identity).get_secret())

    def __setitem__(self, identity, value):
        self.collection.create_item("Ambxst[+] ChatGPT", self.attributes(identity),
                                    json.dumps(value).encode(), replace=True)

    def __delitem__(self, identity):
        self.item(identity).delete()


class Sessions:
    def __init__(self, store, authority, lock_dir):
        self.store = store
        self.authority = authority
        self.lock_dir = Path(lock_dir)
        self.lock_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        info = self.lock_dir.lstat()
        if self.lock_dir.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise CredentialError("A private lock directory is required")

    @contextmanager
    def locked(self, identity):
        name = hashlib.sha256(json.dumps(identity).encode()).hexdigest()
        fd = os.open(self.lock_dir / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def identity(self, token, client, nonce=None):
        try:
            claims = jwt.decode(token, self.authority.signing_key(token), algorithms=["RS256"],
                                issuer=ISSUER, audience=client,
                                options={"require": ["iss", "aud", "exp", "iat", "sub"]})
            if nonce is not None and not secrets.compare_digest(claims.get("nonce", ""), nonce):
                raise CredentialError("Identity nonce mismatch")
            audiences = claims.get("aud")
            authorized_party = claims.get("azp")
            if ((isinstance(audiences, list) and len(audiences) > 1 and authorized_party != client)
                    or (authorized_party is not None and authorized_party != client)
                    or not claims["sub"]):
                raise CredentialError("Unexpected authorized identity")
            return client, claims["sub"]
        except (jwt.PyJWTError, TypeError) as exc:
            raise CredentialError("Invalid signed identity") from exc

    def record(self, reply, old=None):
        old = old or {}
        scope = reply.get("scope", old.get("scope", ""))
        refresh = reply.get("refresh_token", old.get("refresh_token"))
        if (PLAN not in scope.split() or reply.get("token_type", "").lower() != "bearer"
                or not reply.get("access_token") or not refresh or not reply.get("expires_in", 0) > 0):
            raise CredentialError("Invalid credential or missing ChatGPT plan permission")
        return dict(access_token=reply["access_token"], refresh_token=refresh, scope=scope,
                    id_token=reply.get("id_token", old.get("id_token")),
                    expires_at=time.time() + reply["expires_in"])

    def complete(self, attempt, target, selected=None):
        if attempt.client_id and (not selected or selected[0] != attempt.client_id):
            raise CredentialError("Select the registered account")
        fields = attempt.exchange_fields(target)
        reply = self.authority.exchange(fields)
        identity = self.identity(reply["id_token"], fields["client_id"], attempt.nonce)
        if selected is not None and identity != selected:
            raise CredentialError("Selected account mismatch")
        record = self.record(reply)
        with self.locked(identity):
            self.store[identity] = record
        return identity

    def access(self, identity):
        with self.locked(identity):
            old = self.store[identity]
            if old["expires_at"] > time.time() + 60:
                return old["access_token"]
            try:
                reply = self.authority.exchange(dict(grant_type="refresh_token", client_id=identity[0],
                                                     refresh_token=old["refresh_token"], resource=RESOURCE))
                if "id_token" in reply and self.identity(reply["id_token"], identity[0]) != identity:
                    raise CredentialError("Refresh identity mismatch")
                record = self.record(reply, old)
            except CredentialError:
                del self.store[identity]
                raise
            self.store[identity] = record
            return record["access_token"]

    def sign_out(self, identity):
        with self.locked(identity):
            token = self.store[identity]["refresh_token"]
            try:
                for attempt in range(3):
                    try:
                        self.authority.revoke(identity[0], token)
                        return True
                    except (HTTPError, URLError, TimeoutError) as exc:
                        if isinstance(exc, HTTPError) and exc.code < 500:
                            return False
                        if attempt < 2:
                            time.sleep(0.25 * 2**attempt)
                return False
            finally:
                del self.store[identity]
