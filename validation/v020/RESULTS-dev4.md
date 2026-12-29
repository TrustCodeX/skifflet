# Linux 0.2.0-dev.4 · Image details and invocation history

Repeated the [two-phase trial](trial.py) in a new ledger on Debian 13
amd64, with the same image, process and network boundaries as
[dev.3](RESULTS-dev3.md). Registry access was removed before execution.
The second phase also selects offline worker mode to reject tag refresh
without waiting for a network timeout.

- The CLI read all three Bash descriptors in manifest order. The layers
  occupied 3,873,817, 2,952,553 and 333 compressed bytes, totaling 6,826,703.
  Corrupting the final layer blocked inspection. Removal made the tag
  unavailable.
- Inspection reported a reference for a running Alpine job across
  controller restart and a completed Bash job before cleanup. The latter
  reference cleared after cleanup.
- The API returned two history entries with an exclusive cursor. Five
  later starts left the original boundary intact. The CLI retrieved the
  remaining older entry. Limits of zero and 33 and an unknown cursor
  failed. Active inventory ended empty while history showed all eight
  cleaned attempts.
- The final audit recovered nineteen receipts, SQLite integrity OK, two
  images and no remaining trial workloads, services or timers. The
  temporary name map was removed and the firewall hash matched baseline.
  All 22 Linux Rust tests passed. No reboot or release.

Engine SHA-256 `866af43300cc693b61e6f99b758d610b299f2b3196d4c77300b0c78d0fe627ee`.
CLI SHA-256 `8085bb1222b905bea08328a5137168f416b7230b1dc97bce4be40f1a6fc94de2`.
