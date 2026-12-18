"""AIOpsLab-only adapter and protocol boundary.

Nothing in this package is imported by the production RCA graph. The adapter
speaks the benchmark's ``get_action(observation)`` protocol and keeps
benchmark-write capabilities separate from production-read capabilities.
"""

from k8s_incident_agent.agent.benchmark.adapter import AiopsItsBenchmarkAgent
from k8s_incident_agent.agent.benchmark.protocol import (
    ActionCapability,
    BenchmarkAction,
    BenchmarkActionClassification,
    BenchmarkCapabilities,
    BenchmarkProtocolError,
    classify_benchmark_action,
    format_fenced_action,
    parse_fenced_action,
)

__all__ = [
    "ActionCapability",
    "BenchmarkAction",
    "BenchmarkActionClassification",
    "BenchmarkCapabilities",
    "BenchmarkProtocolError",
    "AiopsItsBenchmarkAgent",
    "classify_benchmark_action",
    "format_fenced_action",
    "parse_fenced_action",
]
