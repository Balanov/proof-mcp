# proof-mcp

**Exit code 0 is not proof.** An MCP server that gives your coding agent the ability to prove its work.

<a href="https://raw.githubusercontent.com/Balanov/proof-mcp/main/docs/readme/the-100-test.svg?inline=1"><img width="100%" src="https://raw.githubusercontent.com/Balanov/proof-mcp/main/docs/readme/the-100-test.svg?inline=1" alt="I wrote a failing test. Node returned 0 because the test was never discovered."></a>

<details>
<summary><strong>What actually ran? See the five checks</strong></summary>

| Step | Tests run | Node exit | Minimum | `proven` |
|---|---:|---:|---:|:---:|
| Node missed `shipping.check.cjs` | 0 | 0 | 1 | false |
| Only the $101 case ran | 1 | 0 | 1 | true |
| Recheck that same saved run | 1 | 0 | 2 | false |
| Rename to `shipping.test.cjs` | 2 | 1 | 2 | false |
| Fix `subtotal > 100` to `subtotal >= 100` | 2 | 0 | 2 | true |

The $100 test fails when run by name. The second check of the one-test run kept `verdict: success` but returned `proven: false`. The policy kept all default gates and raised only `tests_ran.params.min`. A count alone cannot prove which tests ran.

</details>

[![CI](https://github.com/Balanov/proof-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/Balanov/proof-mcp/actions/workflows/ci.yml)
[![Latest release](https://img.shields.io/github/v/release/Balanov/proof-mcp)](https://github.com/Balanov/proof-mcp/releases/latest)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Stars](https://img.shields.io/github/stars/Balanov/proof-mcp?style=social)](https://github.com/Balanov/proof-mcp)

[English](README.md) · [Русский](README_RU.md)

**The problem.** Your agent runs the tests, sees exit code 0 and reports that the task is done. Sometimes no test ran. Sometimes the response body says 500. Sometimes the output was cut and the error went with it. The exit code is the weakest signal a command gives you.

**What you get.**

- `proof_run` runs a command, reads what actually happened and answers `proven: false` until the evidence supports the claim.
- Deterministic rules for the tools you already use, and a 197 KB local model for everything else. No API key, no network.
- Acceptance gates you write: test counts, expected text, files on disk, no secrets in the output.
- A hash-chained record of every run, signed when you give it a key, verifiable offline.
- stdio and Streamable HTTP, with the stateless 2026-07-28 revision and the older handshake.

## What it catches

```text
A test suite with no tests in it
  $ python run_tests.py
  exit code 0   verdict unknown   decided by rules:zero-tests
  reason: zero tests ran
  gate verdict-success: verdict is unknown, expected one of ['success']
  proven: False   receipt badd96b99ec41073

The same suite with one passing test
  $ python run_tests.py
  exit code 0   verdict success   decided by model
  proven: True   receipt 5a157005988893a9

A deploy script whose output says 500
  $ python deploy.py
  exit code 0   verdict failure   decided by model+rules:http-5xx
  reason: server error status in output
  gate verdict-success: verdict is failure, expected one of ['success']
  gate no-server-errors: server error status in output: 'HTTP/1.1 500'
  proven: False   receipt 5277a3fcda44e862

Evidence chain: 3 records, verified: True
```

That is `python examples/demo.py`, unedited.

## Measured

| Measurement | Result |
|---|---|
| Outcome label, 192 held-out records from 48 tool families | 96.9% accuracy, 0.969 macro-F1 |
| The same records, model alone | 93.8%, 0.937 |
| The same records, exit code alone | 47.9%, 0.319 |
| Green-but-broken runs refused, 17 scenarios | 17 of 17 |
| The same scenarios, exit-code check | 0 of 17 |
| Clean runs refused, 10 scenarios | 0 of 10 |

"Green but broken" means the command exits 0 without doing the job: zero tests, every test skipped, no output, a 500 in the body, a traceback on stderr, truncated output, a failed test hidden by a wrapper, a reported mismatch.

Run it yourself: `python -m proof_mcp bench` writes `bench/results.json`.

### Real tools

The same question on real runs: Python's unittest, Node's test runner, the Go toolchain and a local HTTP server, with `|| exit 0` where a pipeline swallows the exit code. Four checks answer it for every run.

| Check | Green-but-broken runs refused (9) | False alarms on clean runs (8) |
|---|---|---|
| exit code | 0 of 9 | 0 of 8 |
| grep for fail, error, panic, traceback | 5 of 9 | 1 of 8 |
| verdict-tiny alone | 5 of 9 | 3 of 8 |
| proof-mcp | 9 of 9 | 0 of 8 |

Overhead per run: median 0.6 ms, p95 3.4 ms, on Windows 11 with Python 3.14. Reproduce with `python -m proof_mcp bench --real`.

Two limits on these numbers. The 192 records are synthetic (the held-out set of verdict-tiny, CC0). The 27 scenarios run Python snippets that reproduce a tool's exact output and exit code, with the real tool's command line as the command text, so they measure the rules and the gates rather than the tools. The rules were written after a first benchmark run that scored 88% on the scenarios and 72.9% on the held-out records; the held-out set is what keeps them from only fitting the scenarios. The real runs are nine broken and eight clean commands on one machine (Windows 11, Python 3.14, Node 26, Go 1.27).

## Try it online

[![Balanov/proof-mcp MCP server](https://glama.ai/mcp/servers/Balanov/proof-mcp/badges/score.svg)](https://glama.ai/mcp/servers/Balanov/proof-mcp)

The [Glama listing](https://glama.ai/mcp/servers/Balanov/proof-mcp) shows the tools and a quality score, and lets you test the server online with the MCP Inspector before installing.

## Install

```sh
pipx install proof-mcp        # isolated CLI and server
uvx proof-mcp serve           # one-shot
pip install proof-mcp
```

From source:

```sh
git clone https://github.com/Balanov/proof-mcp.git
cd proof-mcp
python -m pip install -e .
python -m unittest discover -s tests
```

## Connect your agent

Claude Code:

```sh
claude mcp add proof -- proof-mcp serve
```

Codex, in `~/.codex/config.toml`:

```toml
[mcp_servers.proof]
command = "proof-mcp"
args = ["serve"]
```

Any other MCP client:

```json
{
  "mcpServers": {
    "proof": { "command": "proof-mcp", "args": ["serve"] }
  }
}
```

Over HTTP, for clients that cannot start a process:

```sh
PROOF_MCP_TOKEN=$(openssl rand -hex 16) proof-mcp serve --http --port 8765
```

A token is required whenever the listener is not on the loopback interface, because `proof_run` executes commands.

## Tools

| Tool | What it does |
|---|---|
| `proof_run` | Run a command, classify the outcome, check the gates, store the evidence. |
| `proof_check` | Check a stored run against new gates without running anything again. |
| `proof_diff` | Compare two runs. Flags output that shrank while the verdict stayed the same. |
| `proof_history` | List recent runs with verdict and proof status. |
| `proof_verify` | Recompute the hash chain, check signatures, confirm the artifacts are unchanged. |
| `proof_export` | Export a run as a shareable bundle, with secrets redacted. |

Full schemas and example responses: [docs/TOOLS.md](docs/TOOLS.md).

## Gates

A gate is one checkable claim about a run. `proven` is true only when every blocking gate passed, and a gate that cannot be evaluated fails.

The defaults, all blocking:

- the verdict is `success`
- the exit code is 0
- the command produced output
- no error markers in the output
- no 5xx status in the output
- the output is complete
- for test commands, at least one test ran

Custom gates: `verdict_is`, `exit_code_is`, `output_contains`, `output_not_contains`, `output_matches`, `output_not_empty`, `tests_ran`, `no_error_markers`, `no_server_errors`, `output_not_truncated`, `no_secrets`, `duration_ms_max`, `stdout_bytes_min`, `file_exists`.

```json
[
  { "id": "tests-ran", "kind": "tests_ran", "params": { "min": 1 } },
  { "id": "report-written", "kind": "file_exists", "params": { "path": "report.json" } }
]
```

## How it decides

Rules run first: no test ran, nothing to do, a reported mismatch, a 5xx status, an error marker, truncated output, reported failures, tests passed, an explicit success phrase. A rule that finds something wrong does not choose between `failure`, `blocked` and `unknown`. The model makes that call, and the rule only vetoes `success`.

The model is [verdict-tiny](https://github.com/Balanov/verdict), 197 KB, running locally. If it cannot load, the verdict is `unknown` and nothing is proven.

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Evidence

Every run goes into `.proof/` in the working directory (or `$PROOF_MCP_HOME`):

```text
.proof/
  runs/<run_id>/meta.json     the run, the verdict, the gate results
  runs/<run_id>/stdout.txt    the output, as it happened
  runs/<run_id>/stderr.txt
  chain.jsonl                 one hash-chained record per run
```

Each record commits to the previous one, so removing, reordering or editing a record breaks the chain. Set `PROOF_MCP_KEY` and every record is signed with HMAC-SHA256 as well. `proof-mcp verify` checks the chain, the signatures and the artifacts; `proof-mcp export <run_id>` produces a bundle you can hand to someone else, with secrets redacted.

The raw output in `.proof/` is not redacted. Add `.proof/` to `.gitignore` (this repository already does).

## What it does not do

- It does not write tests, drive a browser or replace your CI.
- It does not sandbox the command. It runs with your permissions, like your shell.
- The verdict is advisory. The gates decide what is proven.
- The model was trained on synthetic templates from 68 command families. The rules cover the common tools; unfamiliar output falls back to the model.
- With the default gates, a command that prints nothing is never proven, even when it did its job.

## Development

```sh
python -m unittest discover -s tests -v
python -m proof_mcp bench --real --out bench/results.json
python examples/demo.py
```

## License

MIT. proof-mcp depends on [verdict-tiny](https://github.com/Balanov/verdict) (Apache-2.0) and [mcp-attest](https://github.com/Balanov/mcp-attest) (MIT).

<!-- mcp-name: io.github.Balanov/proof-mcp -->

**Track it.** [Star the repository](https://github.com/Balanov/proof-mcp) if the server saves you from a green lie · [Releases](https://github.com/Balanov/proof-mcp/releases) · [Changelog](CHANGELOG.md)