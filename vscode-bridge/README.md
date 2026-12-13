# Sierra Development Bridge

This extension connects an explicitly authorized, trusted local VS Code folder to Sierra through an authenticated Unix socket. Install the VSIX with **Extensions → Install from VSIX**. In a Sierra terminal, run `python -m core.vscode_actions authorize /absolute/path/to/project`. Use the VS Code window containing that exact folder and run **Sierra: Start Development Bridge** from the Command Palette. In Sierra Command Input, enter `/vscode status`.

Use **Sierra: Stop Development Bridge** or `/vscode disconnect` to close the session. The listener also closes after the configured idle period. Reloading an active window can resume the session for up to 30 seconds within its remaining idle time. Explicit stop and idle expiry require a new Start command. Check the authorized path in Sierra's offline status message when multiple VS Code windows are open.

See `docs/vscode-phase1.md` in Sierra for commands, process recipes, permissions, and troubleshooting.
