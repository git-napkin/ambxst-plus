# Ambxst[+] local MCP

Run `python3 /absolute/path/to/integrations/local-mcp/server.py` as a local MCP stdio child. By default the only tool reads the checkout's version file. Launch arguments are trusted operator configuration. Keep the MCP client from changing its own launcher configuration.

For a supervised session, add `--output DP-1 --allow-capture` for PNG screenshots, or `--output DP-1 --brightness-shell-pid 12345` for brightness requests from 10 through 100 percent. Substitute the exact output and the PID of your Ambxst Quickshell process on that display. Combine both flags to enroll both capabilities. Close the transport or terminate the child to revoke enrollment. A new child needs its own launch configuration. Screen content cannot authorize a tool or expand its scope.

Requires Linux and Python 3.9+ (pidfd support for brightness). Enrollment requires a matching Wayland display and Hyprland instance in the launcher environment, plus hyprctl. Capture uses grim. Brightness uses the existing Quickshell brightness.set endpoint on the selected PID. A successful call confirms IPC dispatch only. Geometry changes require relaunch. Named-output capture has no coordinate or crop input and does not depend on PR #21, GPT session state, ydotool or the shared computer-use input driver.

Run fixture tests with `python3 -m unittest discover -s integrations/local-mcp -p test_server.py`.
