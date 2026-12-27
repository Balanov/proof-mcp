# Security

## What proof-mcp executes

`proof_run` starts a command with your permissions, in the working directory you give it, with your environment. It does not sandbox anything. Anyone who can call `proof_run` can run what you can run.

## Transports

- **stdio** (the default). The server is a child process of the client. Whoever starts the client already has your shell.
- **Streamable HTTP**. The server binds `127.0.0.1` by default. Listening on any other address requires a bearer token (`--token`, or `PROOF_MCP_TOKEN`); the server refuses to start without one. The token is compared in constant time. There are no sessions and no server-initiated streams.

## Command handling

- No shell unless you pass `shell: true`. The command string is split with POSIX rules; pass `argv` when a path contains backslashes.
- The child gets no stdin.
- A timeout kills the whole process tree.
- Captured output is bounded to 2 MB per stream in memory; the size of the full output is recorded.

## Evidence and secrets

- `.proof/` holds the raw output of every run. It can contain secrets that your commands print. The directory is in `.gitignore`; keep it out of repositories and backups you do not control.
- `proof_export` redacts known secret patterns by default. Pass `redact: false` only when the recipient may see them.
- The chain is a hash chain, not a signature. Without `PROOF_MCP_KEY` it shows tampering; with a key it also shows authorship. Anyone who can write to `.proof/` and knows the key can rewrite the chain.

## Network

proof-mcp makes no network requests. The verdict model and the rules run locally.

## Reporting

Report a vulnerability through [GitHub Security Advisories](https://github.com/Balanov/proof-mcp/security/advisories/new) or by email to the maintainer.