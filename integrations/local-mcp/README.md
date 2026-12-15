# Ambxst[+] local MCP

Run `python3 /absolute/path/to/integrations/local-mcp/server.py` as a local MCP stdio child. By default the only tool reads the checkout version file. The existing `--output DP-1 --allow-capture` option is a separate legacy direct-capture enrollment and does not use the app consent UI. The new `--app-consent` mode connects to the app-owned local socket. Its MCP process cannot capture directly: after fresh visible approval, the app-owned broker rechecks the shell binding and geometry, then runs the named-output backend itself and returns a bounded PNG only on the accepted socket connection.

Requires Linux and Python 3.9+. Capture enrollment requires a matching Wayland display and Hyprland instance, plus `hyprctl` and `grim`. Capture has no coordinate or crop input. Brightness mutation is available only through the app-owned consent session and only for uniquely mapped external DDC monitors. Computer-use input remains unavailable pending a bridge into the existing approval flow; it must not create a parallel input path.

Run fixtures with `python3 -m unittest discover -s integrations/local-mcp -p 'test_server.py'` and `python3 -m unittest discover -s integrations/local-mcp -p 'test_app_broker.py'`. The official MCP client interoperability test requires the MCP Python SDK and runs with `python3 integrations/local-mcp/test_stdio_client.py`.

## Consent handoff status

The local MCP adapter does not expose computer-use actions or inject input. `RequestComputerUseTool.execute` and `ComputerUse.qml` remain the separate agent computer-use path. Local MCP capture uses its own request handle and app-owned broker; it does not reuse `Ai.approveTool(call_id)` or `ComputerUse.gate`.

The lifecycle model in `scripts/ai/computer_use/consent_grant.py` is disabled by default and test-only. Its `caller` value is a logical label supplied by its caller; it is not an OS-authenticated identity and must not be wired to a socket request or treated as a trusted-binary allowlist.

## Test-only local session boundary

`session_boundary_fixture.py` is a separate protocol fixture with a real AF_UNIX `SOCK_SEQPACKET` listener and synthetic child processes. The kernel-observed UID/PID identifies the connected process session only; it does not identify the executable, MCP client, or its owner. The app-owned capture broker has the same UID limitation: any same-UID process can request a prompt. Review each prompt as a request for the app to disclose the named output to that connection.

The fixture accepts one bounded, typed request per connection and performs only one fake brightness action after approval. The prompt binds to app-owned session, target and target revision, expiry, and backend generation. It rechecks those values and connection liveness after approval. New connections get no reused approval. Tests cover observed child PID/UID, a denied second connection, target change while approval is open, and malformed/unsupported requests. The listener is created only by tests; it is not a production daemon or network listener.

## App-owned consent session

The path is default-off. In the Ambxst assistant popup, choose **Start session**, then configure the external MCP host to launch `python3 /absolute/path/to/integrations/local-mcp/server.py --app-consent` over stdio. The app starts `app_broker.py` only for that session. It creates a private `SOCK_SEQPACKET` socket under `$XDG_RUNTIME_DIR/ambxst+-mcp/`, mode 0600, and removes it when stopped. The app clears the broker's inherited environment and passes only `PATH`, `XDG_RUNTIME_DIR`, `WAYLAND_DISPLAY`, and `HYPRLAND_INSTANCE_SIGNATURE`; no provider credentials or cookies are sent to it.

Each named-output request is one bounded typed message on one connection. The UI shows the kernel-observed UID/PID as a local process-session label, plus the requested output and expiry. It does not authenticate a client binary. Any process running as the same user may be able to connect and prompt; the private directory and socket mode do not isolate mutually untrusted same-UID processes. A visible approval authorizes the app to capture the named output and deliver a bounded PNG to that one accepted connection. Only the app-owned broker instantiates the capture backend for `--app-consent`; it checks current session/generation/unlocked state and output geometry before capture and rechecks the binding before returning the result. Lock and stop send a per-request cancellation while helper processes and image transfer are in progress. Transfer uses bounded chunks with per-chunk acknowledgements; cancellation closes an incomplete transfer, which the MCP client rejects. Bytes already delivered cannot be recalled. Stop, app lock, expiry, denial, stale geometry, and client disconnect fail closed. There is no persistent “always allow” grant, network listener, shell passthrough, crop/path input, or computer-use input route.

## App approval card

`LocalMcpConsent` and `LocalMcpApprovalCard` use a separate namespace from agent `call_id`s. Approval is single-use and bound to the current app session, generation, target, target revision, output geometry and live connection. Reject, popup dismissal, timeout, stale context, lock, or connection close deny the capture. The card shows a kernel-session UID/PID label without claiming executable identity.

The app-consent stdio server also offers a typed `set_brightness` tool with a 1–100 percentage. The approval card names the exact output and percentage. Dispatch is limited to a display whose model maps uniquely to one detected DDC bus and one shell screen; internal `brightnessctl` class-wide writes and ambiguous or fallback bus assignments are unavailable. The app rechecks the model/bus identity and session binding immediately before the delayed DDC write. This mapping has only synthetic coverage in this environment; monitor enumeration and physical DDC behavior were not validated against hardware.

The session defaults off and starts only from the assistant UI. The broker requires a session binding from its owner process. Each request is reconfirmed by the owner immediately before capture and before sending the result. QML tests run headless with theme/component stubs; Python end-to-end fixtures inject a synthetic image backend and do not invoke the live capture command.

The direct legacy `--allow-capture` path remains separate from the app-owned consent session.

After an approved capture completes and the MCP client acknowledges every image chunk, the app retains a random capture reference and only its session, output identity, target revision, dimensions, and expiry metadata in memory for 15 seconds. A new capture attempt clears the prior reference immediately, even if the replacement is denied or fails. Stop, lock, session invalidation, expiry, or a changed output identity/revision/geometry clears it as well. The reference is not returned by any tool, persisted, or connected to input dispatch; it is only a capture-side prerequisite for future work. If transfer is cancelled or any chunk is unacknowledged, the broker reports failure and no reference is recorded.
