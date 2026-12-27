# Changelog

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
