# One in-process server with a single worker

keelx must run on Linux, on Windows or in the cloud, started by hand, with one thing to run. The Scheduler, the Watcher, weekly Dreams and the session runner therefore live inside the web server's process and start and stop with it, rather than in a separate worker, a task queue or an OS service such as systemd.

## Consequences

- A second worker process would fire every Alarm twice, so keelx refuses to start with more than one. It does not detect a second keelx started on the same data folder: running only one is the operator's responsibility.
- Nothing runs while keelx is stopped. At startup it catches up: missed Alarms fire with their original times, and each Trader gets them in one Wake.
- keelx scales by running more sessions at once (`KEELX_MAX_CONCURRENT_SESSIONS`), not by adding processes.
