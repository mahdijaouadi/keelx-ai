# Glossary

**Trader**
One autonomous trading strategy: its own folder of instructions and memory, and its own brokerage account. A Trader can be paused, which holds its pending work until it is resumed.

**Session**
One run of a Trader. Every Session is either a Wake or a Dream, and a Trader runs one Session at a time. A Session ends succeeded, failed or timed out.

**Wake**
A Session that delivers everything pending for its Trader: the Nudges and Firings that arrived since its last Wake, together, oldest first. Its wait is measured from when the oldest of them arrived.

**Dream**
A Session that turns what the Trader marked as salient since its last Dream, with what happened since then, into the Trader's long-term memory (its wiki). A Dream neither trades nor sets Alarms.

**Nudge**
A human message to a Trader. It waits, pending, until a Wake delivers it.

**Alarm**
A condition a Trader sets to wake itself: a time, or a price level crossed up or down. An Alarm fires once and has no expiry.

**Firing**
An Alarm whose condition was met, with the time it was met. Like a Nudge, it waits, pending, until a Wake delivers it.

**Session totals**
What a finished Session used and did: its input, output, cache-write and cache-read tokens, its turns, its tool calls, the skills it used, and its trades (the orders placed in its Trader's account while it ran, when that can be told). A Session cut off before it finished has no totals.
