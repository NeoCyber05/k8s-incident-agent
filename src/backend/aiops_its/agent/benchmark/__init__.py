"""AIOpsLab-only adapter and protocol boundary.

Nothing in this package is imported by the production RCA graph. The adapter
speaks the benchmark's ``get_action(observation)`` protocol and keeps
benchmark-write capabilities separate from production-read capabilities.
"""

from aiops_its.agent.benchmark.adapter import AiopsItsBenchmarkAgent
from aiops_its.agent.benchmark.protocol import (
    ActionCapability,
    BenchmarkAction,
    BenchmarkCapabilities,
    BenchmarkProtocolError,
    format_fenced_action,
    parse_fenced_action,
)

__all__ = [
    "ActionCapability",
    "BenchmarkAction",
    "BenchmarkCapabilities",
    "BenchmarkProtocolError",
    "AiopsItsBenchmarkAgent",
    "format_fenced_action",
    "parse_fenced_action",
]
