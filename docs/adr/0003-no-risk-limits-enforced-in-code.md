# No risk limits enforced in code

A Trader gets the full toolset of the Alpaca MCP server, and nothing in keelx checks, limits or blocks its orders. Risk discipline is written in each Trader's persona. This is deliberate: each Trader is its own strategy with its own risk rules, and v1 trades only on paper accounts, so a mistake costs no real money.

## Consequences

- A Trader can ignore or misread its own rules. Documentation must never suggest that keelx enforces risk limits.
- This decision rests on paper trading. Supporting live accounts would mean revisiting it first.
