# Changelog

## 0.2.2 - 2027-01-01

- Registry metadata for the MCP Registry: `server.json` and an `mcp-name` marker in the README.
- A `publish-mcp` workflow publishes the server to the MCP Registry from a version tag, after the PyPI release.

## 0.2.1 - 2026-12-28

- The real-tool benchmark passes file paths to `node --test`, counts only runs that are green on the host, and keeps a short output preview for every run. It now passes on the Linux and Windows runners.
- Test counting and failure detection read Node's TAP output as well as the spec reporter.

## 0.2.0 - 2026-12-28

- Real-tool benchmark (`proof-mcp bench --real`): real runs of Python's unittest, Node's test runner, the Go toolchain and a local HTTP server, compared against three alternative checks (exit code, grep, the model alone). proof-mcp refuses 9 of 9 green-but-broken runs with no false alarms on 8 clean runs; grep refuses 5 of 9 with 1 false alarm; the model alone refuses 5 of 9 with 3 false alarms.
- Test-runner detection accepts paths and `.exe`, `.cmd`, `.bat` extensions.
- Test counting reads Node's summary line and Go's `ok` lines.
- The real-tool benchmark runs in CI on Ubuntu, Windows and macOS.
- macOS CI runs one Python version; two macOS matrix jobs were cancelled in the queue.

## 0.1.1 - 2026-12-28

- Fixed a test that compared a temporary directory by full path and failed on Windows runners where the path uses a short name.
- The release workflow installs the package before running the tests.

## 0.1.0 - 2026-12-28

First release.

- Six MCP tools over stdio and Streamable HTTP: `proof_run`, `proof_check`, `proof_diff`, `proof_history`, `proof_verify`, `proof_export`.
- Outcome classification from deterministic rules plus the local verdict-tiny model, with reasons for every verdict.
- Fourteen gate kinds, six blocking defaults, fail-closed proof.
- Hash-chained evidence store with optional HMAC-SHA256 signatures, offline verification and redacted export.
- Command line: `serve`, `run`, `check`, `verify`, `history`, `diff`, `export`, `bench`.
- Reproducible benchmark: 96.9% on 192 held-out records, 17 of 17 green-but-broken runs refused, 0 of 10 clean runs refused.
