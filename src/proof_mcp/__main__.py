"""``python -m proof_mcp`` entry point."""
from __future__ import annotations

import os
import sys


def main() -> int:
    args = sys.argv[1:]
    if args[:1] == ["serve"] and "--http" not in args:
        from .server import ProofServer, serve_stdio

        serve_stdio(ProofServer(os.environ.get("PROOF_MCP_HOME")))
        return 0
    from .cli import main as cli_main

    return cli_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
