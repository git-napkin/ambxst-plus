# Ambxst[+] local MCP

Run `python3 /absolute/path/to/integrations/local-mcp/server.py` as a local MCP stdio child. By default the only tool reads the checkout version file. The existing `--output DP-1 --allow-capture` option enables its direct capture tool; that legacy CLI enrollment does not go through the app approval card and is not protected by the consent scaffold described below. Closing the transport revokes that CLI enrollment. Screen content cannot authorize a tool or expand its scope.

Requires Linux and Python 3.9+. Capture enrollment requires a matching Wayland display and Hyprland instance, plus `hyprctl` and `grim`. Capture has no coordinate or crop input. Brightness remains unavailable because the existing QML endpoint is monitor-scoped but a CLI-launched session cannot establish the shell's own user-consent identity. Computer-use input remains unavailable pending a small QML bridge into the existing approval flow. It must not create a parallel input path.

Run fixture tests with `python3 -m unittest discover -s integrations/local-mcp -p test_server.py`. The official MCP client interoperability test requires the MCP Python SDK and runs with `python3 integrations/local-mcp/test_stdio_client.py`.

## Consent handoff status

The adapter does not expose computer-use actions. `RequestComputerUseTool.execute` starts the singleton `ComputerUse.qml` flow after agent-tool approval and stores `computer_use_approved` in the agent context. The QML `gate(action, summary)` checks app session, lock, and user-control state, but accepts no grant token and has no local MCP request path. Existing `ApprovalCard.qml → Ai.approveTool(call_id)` resolves agent calls only.

The lifecycle model in `scripts/ai/computer_use/consent_grant.py` is disabled by default and test-only. Its `caller` value is a logical label supplied by its caller; it is not an OS-authenticated identity and must not be wired to a socket request or treated as a trusted-binary allowlist.

## Test-only local session boundary

`session_boundary_fixture.py` tests the local-peer model with a real AF_UNIX `SOCK_SEQPACKET` listener and synthetic child processes. The kernel-observed UID/PID identifies the connected process session only. The approval label is explicitly `Local process session (UID …, PID …)`; it does not claim to identify the executable, MCP client, or its owner. Any same-UID process that can reach a future socket could ask for approval, so every request must show a fresh visible prompt and denial must have no side effect.

The fixture accepts one bounded, typed request per connection and performs only one fake brightness action after approval. The prompt binds to app-owned session, target and target revision, expiry, and backend generation. It rechecks those values and connection liveness after approval. New connections get no reused approval. Tests cover observed child PID/UID, a denied second connection, target change while approval is open, and malformed/unsupported requests. The listener is created only by tests; it is not a production daemon or network listener.

## App integration boundary

Current `Ai.qml` starts `scripts/ai/agent.py` as its own stdio child. An external MCP client starts `integrations/local-mcp/server.py` separately. QML does not currently receive MCP grant-request events, and the existing approval card cannot approve them. A secure production route therefore needs an app-owned local broker process plus a distinct visible approval surface that displays the kernel-observed session label, requested operation, target, and expiry. The app must own the active session and pass an approval result back only to that one live connection.

The broker path should be default-off, local Unix-socket only, private to the user runtime directory, and one action per connection. It may authenticate the peer UID and display the kernel PID as an honest session label; it must never claim that PID/UID proves a client binary identity. There is no persistent “always allow” grant. Stop, app lock, target change, connection death, expiry, and denial invalidate the pending request. Do not bridge to `ComputerUse.gate`, desktop input, capture, shell commands, or filesystem/network capabilities until the app-owned request and approval path exists and is independently reviewed.

The #33 base establishes and tests that protocol boundary only. It does not start a listener from Ambxst, mutate a real display, or authorize computer use. `broker_fixture.py` remains a separate test contract for an app-owned inherited channel and fake backend; it is not imported by the MCP server or shell.

## App approval card prototype

The stacked approval-card draft adds a separate `LocalMcpConsent` state namespace and `LocalMcpApprovalCard`. A fake broker request flows through the card's Approve once/Reject handlers; the only approved effect in the QML test is a fake brightness recorder. The handle is kept separate from agent `call_id`s, consumed once, and checked with the current app session/target/revision. Reject, popup dismissal, timeout, stale context, and connection close deny the fake action. The card displays a kernel-session UID/PID label without claiming executable identity.

The singleton defaults off, and no production process currently calls `receiveBrokerRequest`; this is a UI/consent boundary prototype, not an enabled local MCP control path. The app context must explicitly report `locked: false`; lock transitions invalidate any pending request, and a disabled controller denies pending consent. QML tests run headless with theme/component stubs so no desktop or display backend is touched.

## Named-output capture consent scaffold

The approval controller and card can represent the bounded `fake.capture_named_output` request. It has no crop/path arguments, binds the request to one named output and target revision, checks the app-provided capture dimensions with `MonitorGeometry.captureDimensionsMatch`, and caps dimensions at 8192 by 8192 and 16,777,216 pixels. The only QML consumer in tests is a fake recorder returning a sentinel; no screen bytes are read.

This remains a scaffold. `Ai.qml` owns only the `agent.py` stdio process; external MCP clients launch `server.py` themselves. The shell has no app-owned MCP child launch or authenticated channel that can deliver the fixture's peer identity and request to `LocalMcpConsent`. The inherited `SOCK_SEQPACKET` code in `broker_fixture.py` is test-only and is not imported by production. Do not route `fakeCaptureApproved` to `Screenshot.captureSilent` until an app-owned launcher/channel is implemented and reviewed. The existing CLI `--allow-capture` path is separate from this approval boundary.
