# Sign in with ChatGPT for Ambxst[+]

## Settings and billing

Offer **Continue with ChatGPT** as a separate connection. After the user grants plan usage, show the verified account and **Using ChatGPT plan** beside the model picker. Link **Manage usage** to OpenAI's ChatGPT usage settings. A limit error ends that turn and offers the same link. The user must explicitly choose a separately billed API-key provider to start a turn on that provider. Do not display Codex quota figures as the allowance for this app.

## Local OAuth connection

A local helper owns the browser callback and credentials. Generate and persist a host-specific UUIDv4 URI before first use. Bind an ephemeral port on 127.0.0.1 before opening the system browser. Use the documented dynamic registration value and Ambxst[+] name on first use. Generate fresh state, nonce and an S256 PKCE verifier per attempt. Accept one callback at the registered path, validate state even on errors, time out abandoned attempts, and suppress request logging. Bind the exchange to the exact callback URI and the issued client ID.

Use OIDC signature verification with OpenAI's JWKS and check issuer, audience, expiration, nonce and subject. For returning connections match the saved client ID and verified subject. Check the token response's granted scopes before enabling inference. Store the entire credential record in the OS secret service, keyed by client ID and verified subject. Serialize refreshes per connection and atomically replace rotating credentials. A locked keyring, declined consent, invalid grant, or account mismatch must surface as a connection state. Never pass tokens through QML, process arguments, app logs or a configurable provider URL.

## Inference and desktop permissions

Fetch the account-specific catalog from GET https://api.openai.com/v1/models and display visible entries in server order. Use the selected slug and fixed POST https://api.openai.com/v1/responses. Send full turn history as input items with stream true and store false. Use instructions for system guidance. Parse SSE through response.completed and treat incomplete streams as failures. Map only documented, namespaced function calls to registered Ambxst tools. Preserve call IDs and tool results across turns. Request screenshots only after local desktop permission and only for models accepting image input. Recheck the existing session grant on every action, including cancellation or revocation between model output and dispatch. Never dispatch partial streamed arguments.

The plan preview excludes OpenAI's native computer tool. Label the local implementation as Ambxst desktop controls. Native computer use requires a separately selected, eligible API-key integration. Existing OpenAI-compatible chat completions cannot stand in for the plan Responses route.

## Offline acceptance tests

Use a fake OAuth authority and SSE transport with generated signing keys, a fake keyring, and a fake desktop bridge. Cover cancelled or forged callbacks, duplicate fields, wrong issuer/audience/signature/nonce/subject, consent without plan scope, keyring failures, concurrent token rotation, model changes on account switch, incomplete streams, quota errors, and grant withdrawal before dispatch. Verify no test invokes a browser, production endpoint, user keyring or desktop command.

## Official references

- [OSS registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [Accounts and sessions](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)
- [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [UI and usage guidelines](https://developers.openai.com/siwc/ui-ux-guidelines)

The callback listener binds an ephemeral IPv4 loopback port and returns the
matching authorization attempt. Run its request loop on a worker thread, then
exchange the single accepted callback with the session layer. The Responses
client is mock tested and still needs binding to the app's turn manager.
