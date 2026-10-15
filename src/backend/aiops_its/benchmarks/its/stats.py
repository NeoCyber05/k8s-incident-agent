"""Case-level bootstrap confidence intervals for benchmark summaries."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
import random
from typing import Any, TypeVar

from aiops_its.benchmarks.its.metrics import percentile

T = TypeVar("T")


def bootstrap_ci(
    items: Sequence[T], statistic: Callable[[Sequence[T]], float | None], *,
    iters: int = 1000, seed: int = 0, alpha: float = 0.05,
) -> tuple[float | None, float | None]:
    items = list(items)
    if not items:
        return None, None
    rng = random.Random(seed)
    values = []
    for _ in range(iters):
        value = statistic([items[rng.randrange(len(items))] for _ in items])
        if value is not None:
            values.append(value)
    if not values:
        return None, None
    return percentile(values, 100 * alpha / 2), percentile(values, 100 * (1 - alpha / 2))


def paired_delta(a: Mapping[str, float], b: Mapping[str, float], *, iters: int = 1000, seed: int = 0) -> dict[str, Any]:
    """Mean per-case difference a−b over shared case ids, with a bootstrap CI."""
    diffs = [a[key] - b[key] for key in sorted(set(a) & set(b))]
    lo, hi = bootstrap_ci(diffs, lambda xs: sum(xs) / len(xs), iters=iters, seed=seed)
    return {"delta": sum(diffs) / len(diffs) if diffs else None, "n": len(diffs), "ci95": [lo, hi]}
