# Tool reference

All tools return a result with `content` (the payload as JSON text) and `structuredContent`. A tool that cannot do its job returns `isError: true` with an `error` field; only protocol mistakes become JSON-RPC errors.

Every tool accepts `store`, the proof store directory. It defaults to `.proof` in the working directory, or `$PROOF_MCP_HOME`.

## proof_run

Runs a command, classifies the outcome, checks the gates, stores the evidence.

| Field | Type | Notes |
|---|---|---|
| `command` | string | Split into arguments without a shell. |
| `argv` | array of strings | Exact argument vector. Use this when a path contains spaces or backslashes. |
| `cwd` | string | Defaults to the server's directory. |
| `shell` | boolean | Default `false`. |
| `timeout_ms` | integer | Default 120000, maximum 600000. |
| `env` | object | Extra environment variables. |
| `gates` | array | Acceptance gates. Omit for the defaults. |

Either `command` or `argv` is required.

Response:

```json
{
  "run_id": "20261228T011500Z-3f9a1c2b",
  "command": "python -m pytest -q",
  "cwd": "/work/project",
  "exit_code": 0,
  "timed_out": false,
  "duration_ms": 412,
  "verdict": {
    "label": "unknown",
    "confidence": 1.0,
    "reasons": ["zero tests ran"],
    "source": "rules:zero-tests",
    "detail": "no test ran",
    "advisory": true
  },
  "gates": [
    { "id": "verdict-success", "kind": "verdict_is", "severity": "blocking", "passed": false, "detail": "verdict is unknown, expected one of ['success']" },
    { "id": "exit-zero", "kind": "exit_code_is", "severity": "blocking", "passed": true, "detail": "exit code is 0" },
    { "id": "output-not-empty", "kind": "output_not_empty", "severity": "blocking", "passed": true, "detail": "the command produced output" },
    { "id": "no-error-markers", "kind": "no_error_markers", "severity": "blocking", "passed": true, "detail": "no error markers in the output" },
    { "id": "no-server-errors", "kind": "no_server_errors", "severity": "blocking", "passed": true, "detail": "no server error status in the output" },
    { "id": "output-not-truncated", "kind": "output_not_truncated", "severity": "blocking", "passed": true, "detail": "the output is complete" },
    { "id": "tests-ran", "kind": "tests_ran", "severity": "blocking", "passed": false, "detail": "0 tests ran, expected at least 1" }
  ],
  "proven": false,
  "stdout_preview": "collected 0 items\n\nno tests ran in 0.01s",
  "stderr_preview": "",
  "stdout_bytes": 41,
  "stderr_bytes": 0,
  "truncated": { "stdout": false, "stderr": false },
  "receipt": { "id": "p000001", "hash": "9c1f…", "prev": "0000…", "signed": false },
  "store": ".proof"
}
```

## proof_check

Checks a stored run against gates without running anything again. The re-check is recorded in the chain.

| Field | Type | Notes |
|---|---|---|
| `run_id` | string | Required. |
| `gates` | array | Required. |

Response: `run_id`, `verdict`, `gates`, `proven`, `receipt`.

## proof_diff

Compares a run with an earlier run of the same command.

| Field | Type | Notes |
|---|---|---|
| `run_id` | string | Required. |
| `against` | string | Defaults to the previous run with the same command. |

Response: byte counts before and after for both streams, exit codes, verdicts, proof status, `stdout_identical`, and `output_shrank_without_verdict_change`.

## proof_history

| Field | Type | Notes |
|---|---|---|
| `limit` | integer | Default 20, maximum 1000. |
| `command_contains` | string | Case-insensitive filter. |

Response: `runs`, newest first, each with `run_id`, `ts`, `command`, `exit_code`, `verdict`, `proven`, `duration_ms`.

## proof_verify

Recomputes the hash chain, checks signatures when `PROOF_MCP_KEY` is set, and confirms that every stored artifact matches its hash.

Response: `ok`, `problems`, `records`, `signed`.

## proof_export

| Field | Type | Notes |
|---|---|---|
| `run_id` | string | Required. |
| `redact` | boolean | Default `true`. |

Response: a `proof-mcp-bundle` with `meta`, the chain `record`, `stdout`, `stderr`, and `redacted`.

## Gate kinds

| Kind | Parameters | Passes when |
|---|---|---|
| `verdict_is` | `labels` | The verdict is one of the labels. Default `["success"]`. |
| `exit_code_is` | `codes` | The exit code is one of the codes. Default `[0]`. |
| `output_contains` | `value`, `stream`, `ignore_case` | The text is in the output. |
| `output_not_contains` | `value`, `stream`, `ignore_case` | The text is not in the output. |
| `output_matches` | `pattern`, `stream`, `ignore_case` | The regular expression matches. |
| `output_not_empty` | none | There is output. |
| `tests_ran` | `min` | At least `min` tests ran, counted from the output. |
| `no_error_markers` | none | No traceback, panic, `ERROR` or `FATAL` line, segmentation fault or unhandled exception. |
| `no_server_errors` | none | No 5xx status in the output. |
| `output_not_truncated` | none | Neither the runner nor the command truncated the output. |
| `no_secrets` | none | No known secret pattern in the output. |
| `duration_ms_max` | `max_ms` | The run finished within the budget. |
| `stdout_bytes_min` | `min_bytes` | The output is at least this large. |
| `file_exists` | `path` | The file exists, relative to the run's directory. |

`stream` is `stdout`, `stderr` or `both` (the default). `severity` is `blocking` (the default) or `advisory`.