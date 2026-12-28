"""proof-mcp: exit code 0 is not proof."""
from .classify import Classification, classify
from .gates import Gate, GateResult, default_gates, evaluate_gates, proven
from .runner import RunResult, run_command
from .store import ProofStore

__all__ = [
    "Classification",
    "Gate",
    "GateResult",
    "ProofStore",
    "RunResult",
    "classify",
    "default_gates",
    "evaluate_gates",
    "proven",
    "run_command",
]
__version__ = "0.2.1"
