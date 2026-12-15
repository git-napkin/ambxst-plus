# Ambxst[+] local MCP

Run `python3 /absolute/path/to/integrations/local-mcp/server.py` as a local MCP stdio child. By default the only tool reads the checkout version file. The existing `--output DP-1 --allow-capture` option is a separate legacy direct-capture enrollment and does not use the app consent UI. The new `--app-consent` mode instead connects to the app-owned local socket and requires a fresh approval in the Ambxst assistant popup for each named-output request. It currently stops after approval with a clear backend-disabled error; it does not capture real screen pixels.

Requires Linux and Python 3.9+. Capture enrollment requires a matching Wayland display and Hyprland instance, plus `hyprctl` and `grim`. Capture has no coordinate or crop input. Brightness remains unavailable because the existing QML endpoint is monitor-scoped but a CLI-launched session cannot establish the shell's own user-consent identity. Computer-use input remains unavailable pending a small QML bridge into the existing approval flow. It must not create a parallel input path.

Run fixture tests with `python3 -m unittest discover -s integrations/local-mcp -p test_server.py`. The official MCP client interoperability test requires the MCP Python SDK and runs with `python3 integrations/local-mcp/test_stdio_client.py`.

## Consent handoff status

The adapter does not expose computer-use actions. `RequestComputerUseTool.execute` starts the singleton `ComputerUse.qml` flow after agent-tool approval and stores `computer_use_approved` in the agent context. The QML `gate(action, summary)` checks app session, lock, and user-control state, but accepts no grant token and has no local MCP request path. Existing `ApprovalCard.qml → Ai.approveTool(call_id)` resolves agent calls only.

The lifecycle model in `scripts/ai/computer_use/consent_grant.py` is disabled by default and test-only. Its `caller` value is a logical label supplied by its caller; it is not an OS-authenticated identity and must not be wired to a socket request or treated as a trusted-binary allowlist.

## Test-only local session boundary

`session_boundary_fixture.py` tests the local-peer model with a real AF_UNIX `SOCK_SEQPACKET` listener and synthetic child processes. The kernel-observed UID/PID identifies the connected process session only. The approval label is explicitly `Local process session (UID …, PID …)`; it does not claim to identify the executable, MCP client, or its owner. Any same-UID process that can reach a future socket could ask for approval, so every request must show a fresh visible prompt and denial must have no side effect.

The fixture accepts one bounded, typed request per connection and performs only one fake brightness action after approval. The prompt binds to app-owned session, target and target revision, expiry, and backend generation. It rechecks those values and connection liveness after approval. New connections get no reused approval. Tests cover observed child PID/UID, a denied second connection, target change while approval is open, and malformed/unsupported requests. The listener is created only by tests; it is not a production daemon or network listener.

## App-owned consent session

The path is default-off. In the Ambxst assistant popup, choose **Start session**, then configure the external MCP host to launch `python3 /absolute/path/to/integrations/local-mcp/server.py --app-consent` over stdio. The app starts `app_broker.py` only for that session. It creates a private `SOCK_SEQPACKET` socket under `$XDG_RUNTIME_DIR/ambxst+-mcp/`, mode 0600, and removes it when stopped. The app process clears the broker's inherited environment and passes only `PATH` and `XDG_RUNTIME_DIR`; no provider credentials or cookies are sent to it.

Each named-output request is one bounded typed message on one connection. The UI shows the kernel-observed UID/PID as a local process-session label, plus the requested output and expiry. This identifies the connected process session only; it does not authenticate a client binary. Approval is single-use. Stop, app lock, expiry, denial, and client disconnect fail closed. There is no persistent “always allow” grant, network listener, shell passthrough, or computer-use input route. The capture backend remains disabled, so approval currently exercises the consent handoff and returns a backend-disabled MCP error rather than reading the screen.

## App approval card prototype

The stacked approval-card draft adds a separate `LocalMcpConsent` state namespace and `LocalMcpApprovalCard`. A fake broker request flows through the card's Approve once/Reject handlers; the only approved effect in the QML test is a fake brightness recorder. The handle is kept separate from agent `call_id`s, consumed once, and checked with the current app session/target/revision. Reject, popup dismissal, timeout, stale context, and connection close deny the fake action. The card displays a kernel-session UID/PID label without claiming executable identity.

The singleton defaults off, and no production process currently calls `receiveBrokerRequest`; this is a UI/consent boundary prototype, not an enabled local MCP control path. The app context must explicitly report `locked: false`; lock transitions invalidate any pending request, and a disabled controller denies pending consent. QML tests run headless with theme/component stubs so no desktop or display backend is touched.

The app broker and shell consent state have a narrow request/decision handoff. Tests use a fake capture provider only; production `--app-consent` does not read pixels. The direct legacy `--allow-capture` path remains separate from the app-owned consent session.
