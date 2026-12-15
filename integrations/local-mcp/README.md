# Ambxst[+] local MCP

Run `python3 /absolute/path/to/integrations/local-mcp/server.py` as a local MCP stdio child. By default the only tool reads the checkout version file. For a supervised capture session, add `--output DP-1 --allow-capture` using the exact output name. Closing the transport revokes enrollment. A new child requires its own launch configuration. Screen content cannot authorize a tool or expand its scope.

Requires Linux and Python 3.9+. Capture enrollment requires a matching Wayland display and Hyprland instance, plus `hyprctl` and `grim`. Capture has no coordinate or crop input. Brightness remains unavailable because the existing QML endpoint is monitor-scoped but a CLI-launched session cannot establish the shell's own user-consent identity. Computer-use input remains unavailable pending a small QML bridge into the existing approval flow. It must not create a parallel input path.

Run fixture tests with `python3 -m unittest discover -s integrations/local-mcp -p test_server.py`. The official MCP client interoperability test requires the MCP Python SDK and runs with `python3 integrations/local-mcp/test_stdio_client.py`.
