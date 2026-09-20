"""Action transition recording protocol and implementations."""

from __future__ import annotations

from typing import Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.actions.domain import ActionRequest


class ActionTransitionRecorder(Protocol):
    """Protocol for recording or scheduling side-effects of action state transitions."""

    async def record(self, session: AsyncSession, request: ActionRequest) -> None:
        raise NotImplementedError


class NoopActionTransitionRecorder:
    """Default no-op implementation of ActionTransitionRecorder."""

    async def record(self, session: AsyncSession, request: ActionRequest) -> None:
        return None
