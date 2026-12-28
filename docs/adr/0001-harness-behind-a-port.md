# The harness is behind a port

A Trader's sessions need an agent loop with tools. Claude Code provides one, and is the only harness in v1, but keelx must not depend on it. The core therefore only knows a `Harness` port: run one session with a working directory, an input message, MCP servers and a timeout, and return its outcome and a transcript in keelx's own format.

## Consequences

- Each harness adapter converts its output to the keelx transcript format. Dreams and session totals read only that format; the raw output is kept for debugging.
- Traders get keelx's own tools, their Alarms, over MCP rather than through a harness-specific plugin.
- Needs such as isolating Traders from each other are not met with Claude Code's own settings. They belong in an adapter, for example one that runs sessions in a container. Until then, Traders are not isolated from each other or from the host.
