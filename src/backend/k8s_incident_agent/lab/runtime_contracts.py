"""The single async contract both the Cloud and IoT lab runtime drivers satisfy.

``LabRuntimeDriver`` lets the worker (Task 5) and runner (Task 7) drive either
domain without knowing which runtime backs a run. ``driver_for`` resolves a
``RuntimeKind`` through a fixed, in-process registry -- never a browser- or
request-supplied URL -- so the set of runtimes a lab run can ever talk to is
closed at deploy time.
"""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from k8s_incident_agent.lab.domain import LabScenario, ObservationSnapshot, ReadinessResult, RuntimeReceipt
from k8s_incident_agent.lab.models import LabRun


@runtime_checkable
class LabRuntimeDriver(Protocol):
    """Async operations a lab run needs from whichever runtime owns its domain."""

    async def check_readiness(self, scenario: LabScenario) -> ReadinessResult:
        """Whether the runtime and its dependencies are ready to run ``scenario``."""
        ...

    async def verify_baseline(self, run: LabRun) -> ObservationSnapshot:
        """Operational samples observed *before* any fault is injected."""
        ...

    async def start(self, run: LabRun) -> RuntimeReceipt:
        """Attempt the fault-injecting mutation for ``run``."""
        ...

    async def status(self, run: LabRun) -> RuntimeReceipt:
        """Current receipt for an already-started run."""
        ...

    async def recover(self, run: LabRun) -> RuntimeReceipt:
        """Attempt to recover the fault previously started for ``run``."""
        ...

    async def renew(self, run: LabRun) -> None:
        """Extend the runtime's lease/TTL on ``run`` without changing its phase."""
        ...

    async def release(self, run: LabRun) -> None:
        """Release the runtime's exclusive hold on ``run``'s target."""
        ...


class UnknownRuntimeKindError(ValueError):
    """Raised when ``driver_for`` is asked for a runtime kind with no registered driver."""
