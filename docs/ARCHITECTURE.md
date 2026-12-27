# Architecture

## Modules

| Module | Responsibility |
|---|---|
| `runner.py` | Start one command, capture stdout, stderr, exit code and duration, bound the capture, kill the process tree on timeout. |
| `classify.py` | The verdict: deterministic reasons, then a rule, then the model. |
| `outcome.py` | The rules that read a tool's own output. |
| `gates.py` | Gate definitions, the gate handlers, test counting, the defaults. |
| `store.py` | The proof store: run directories, the hash chain, verification, export. |
| `tools.py` | The six MCP tools: JSON Schemas and handlers. |
| `server.py` | JSON-RPC dispatch, independent of the transport. |
| `http.py` | Streamable HTTP transport and bearer authentication. |
| `cli.py` | The command line. |
| `bench.py` | The reproducible benchmark. |

Each module depends only on the ones above it in the table. The server layer never imports the document or model libraries at import time, so `tools/list` answers immediately.

## Flow

```text
proof_run(command)
   |
   v
runner.run_command        argv, no shell, no stdin, timeout, bounded capture
   |
   v
classify.classify         reasons (regex)
   |                      rules (outcome.decide)
   |                      model (verdict-tiny) for what the rules leave open
   v
gates.evaluate_gates      default gates or the caller's gates
   |
   v
store.save_run            meta.json, stdout.txt, stderr.txt, chain record
   |
   v
result                    verdict, gates, proven, receipt
```

## How the verdict is decided

1. `detect_reasons` lists what is visibly wrong: a non-zero exit, zero tests, no output, a 5xx status, an error marker on stderr, truncated output.
2. `outcome.decide` looks for an unambiguous statement in the output:
   - nothing ran (zero tests, nothing to do) or the output was truncated: `unknown`;
   - something is wrong (a mismatch, a 5xx, an error marker, reported failures): a negative outcome;
   - a test command with a positive test count and no failures, or an explicit success phrase, with exit code 0: `success`;
   - otherwise no rule applies.
3. A negative rule never chooses between `failure`, `blocked` and `unknown`. The model makes that call; the rule only vetoes `success`. When the model says `success` and the output contradicts it, the rule's label wins and the source reads `rules:<name>`. When the model chooses, the source reads `model+rules:<name>`.
4. With no rule, the model decides alone (`source: model`).
5. If the model cannot load, the verdict is `unknown` and nothing is proven.

The model is advisory by design. `proven` comes from the gates.

## Test counting

`count_tests` reads the number of tests a runner says it executed:

- pytest: `collected N items`, minus deselected and skipped;
- unittest: `Ran N tests`;
- Maven and Gradle: `Tests run: N`;
- Jest: the `Tests:` summary line, passed plus failed;
- .NET: `Failed: N, Passed: M`;
- RSpec: `N examples, M failures`;
- Go, verbose: `--- PASS:` and `--- FAIL:` lines;
- anything else: `N tests passed|run|completed|found`.

When it finds nothing, the `tests_ran` gate fails. That is deliberate: a test command that does not say how many tests ran has not proved anything.

## Evidence chain

`chain.jsonl` holds one record per run, in order:

```json
{
  "type": "proof",
  "id": "p000001",
  "prev": "0000000000000000000000000000000000000000000000000000000000000000",
  "body": {
    "run_id": "20261228T011500Z-3f9a1c2b",
    "ts": "2026-12-28T01:15:00.123456Z",
    "argv": ["python", "-m", "pytest", "-q"],
    "cwd": "/work/project",
    "exit_code": 0,
    "timed_out": false,
    "duration_ms": 412,
    "stdout_sha256": "…",
    "stderr_sha256": "…",
    "verdict": "unknown",
    "confidence": 1.0,
    "reasons": ["zero tests ran"],
    "gates": [{ "id": "verdict-success", "kind": "verdict_is", "severity": "blocking", "passed": false }],
    "proven": false
  },
  "hash": "…",
  "sig": "…"
}
```

`hash = sha256(prev + "|" + canonical(body))`, where `canonical` is JSON with sorted keys and no spaces. `sig` is present when a key is configured and is `HMAC-SHA256(key, hash)`. A re-check with `proof_check` appends a record of type `check` that carries the run id and the new gate results.

The primitives come from `mcp-attest` (`receipts` and `evidence`), so the two projects share one chain format.

`verify` walks the chain, recomputes every hash, compares signatures when a key is given, and hashes the stored artifacts against the record. A signed record without a key to check it counts as a problem.

## Protocol

- JSON-RPC 2.0, one message per line on stdio; nothing else is written to stdout.
- `initialize` negotiates `2026-07-28`, `2025-11-25` or `2025-06-18`, and falls back to the newest when the client asks for something else.
- The server also answers `tools/list` and `tools/call` without `initialize`, as the stateless revision requires.
- Streamable HTTP: `POST /mcp` with one JSON-RPC object; the answer is JSON, or `202` with no body for a notification. `GET` and `DELETE` return `405`. There are no sessions.
- Tool errors are results with `isError: true`. Unknown methods return `-32601`; unknown tools return `-32602`.

## Decisions worth knowing

- **No shell by default.** A command string is split with POSIX rules; `argv` is the exact form.
- **Bounded capture.** Two megabytes per stream are kept in memory, the head and the tail when there is more, and the full size is recorded.
- **Fail closed.** Unknown gate kinds, unparseable test counts, timeouts, an unknown verdict and a missing model all mean "not proven".
- **The store keeps raw output.** Redaction happens on export, not on disk, so the evidence stays what happened.