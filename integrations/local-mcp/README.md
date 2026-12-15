# Ambxst[+] local MCP

Run `python3 /absolute/path/to/integrations/local-mcp/server.py` as a local MCP stdio child. By default the only tool reads the checkout version file. For a supervised capture session, add `--output DP-1 --allow-capture` using the exact output name. Closing the transport revokes enrollment. A new child requires its own launch configuration. Screen content cannot authorize a tool or expand its scope.

Requires Linux and Python 3.9+. Capture enrollment requires a matching Wayland display and Hyprland instance, plus `hyprctl` and `grim`. Capture has no coordinate or crop input. Brightness remains unavailable because the existing QML endpoint is monitor-scoped but a CLI-launched session cannot establish the shell's own user-consent identity. Computer-use input remains unavailable pending a small QML bridge into the existing approval flow. It must not create a parallel input path.

Run fixture tests with `python3 -m unittest discover -s integrations/local-mcp -p test_server.py`. The official MCP client interoperability test requires the MCP Python SDK and runs with `python3 integrations/local-mcp/test_stdio_client.py`.

## Consent handoff status

The adapter does not expose computer-use actions. The current approval contract cannot be safely reused by a separate local MCP process. `RequestComputerUseTool.execute` begins a singleton `ComputerUse.qml` session after the agent's tool approval and stores approval as the agent context boolean `computer_use_approved`. `UseComputerTool.execute` and each `_one` action consult that context and the singleton gate. The QML `gate(action, summary)` validates session/lock/user-control state, but has no caller identity, capability token, expiry or per-client revocation.

A future narrow handoff needs an app-owned QML/native bridge that issues a random, short-lived grant only after the existing visible user approval. Bind it to the MCP child process identity, app session ID, exact output and optional stable window address, allowed operation set, and expiry. Validate and consume that grant at the existing gate before every action. Revoke it on app Stop/lock, child exit, target change, expiry, or explicit denial. Never let the MCP caller start or approve a session itself. The bridge can be tested with a fake caller and fake session for correct target/session matching, expiry and revocation before any desktop driver is invoked.

Those identity, issuance, and gate-validation hooks do not exist in this checkout. Adding a launcher-only token or forwarding arbitrary action arguments through the existing global IPC would bypass the app's per-call approval flow, so this adapter leaves computer-use unavailable until the QML/agent integration is designed and reviewed.
