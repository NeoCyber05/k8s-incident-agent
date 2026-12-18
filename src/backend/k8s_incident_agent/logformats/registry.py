"""Process-wide log profile registry: YAML built-ins plus MongoDB custom profiles.

Readers call ``live_log_profiles()`` on every use and get an immutable
registry, so a reload never changes it mid-request. A watcher task reloads
on change-stream events; if the stream fails it polls a cheap change marker
and retries the stream later. A broken stored document keeps the previous
registry.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from pathlib import Path
import time
from typing import Any, Optional

from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import OperationFailure, PyMongoError

from k8s_incident_agent.logformats.store import LOG_PROFILES_COLLECTION, LogProfileStore, StoredProfile
from k8s_incident_agent.platform_kernel.observability import get_logger
from k8s_incident_agent.rca.log_profiles import (
    LogProfileConfigurationError,
    LogProfileRegistry,
    configured_log_profiles_path,
    load_log_profiles,
)

logger = get_logger("k8s_incident_agent.logformats.registry")

DEFAULT_POLL_INTERVAL_SECONDS = 60.0
DEFAULT_STREAM_RETRY_SECONDS = 300.0


def merge_custom(builtin: LogProfileRegistry, stored: Sequence[StoredProfile]) -> LogProfileRegistry:
    bindings: dict[str, str] = {}
    for item in stored:
        for service in item.services:
            bindings[service] = item.profile.log_type
    return LogProfileRegistry.merged(builtin, [item.profile for item in stored], bindings)


class RegistryHolder:
    def __init__(
        self,
        *,
        path_resolver: Callable[[], Path] = configured_log_profiles_path,
        poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
        stream_retry_interval: float = DEFAULT_STREAM_RETRY_SECONDS,
    ) -> None:
        self._path_resolver = path_resolver
        self.poll_interval = poll_interval
        self.stream_retry_interval = stream_retry_interval
        self._builtin: Optional[tuple[Path, LogProfileRegistry]] = None
        self._stored: tuple[StoredProfile, ...] = ()
        self._current: Optional[tuple[LogProfileRegistry, LogProfileRegistry]] = None
        self._marker: Any = None
        self._resume_token: Any = None
        self._task: Optional[asyncio.Task[None]] = None

    @property
    def builtin(self) -> LogProfileRegistry:
        """YAML profiles, reloaded when LOG_PROFILES_PATH changes. Invalid YAML raises."""
        path = self._path_resolver()
        if self._builtin is None or self._builtin[0] != path:
            self._builtin = (path, load_log_profiles(path))
        return self._builtin[1]

    def current(self) -> LogProfileRegistry:
        builtin = self.builtin
        if self._current is None or self._current[0] is not builtin:
            if not self._stored:
                merged = builtin
            else:
                try:
                    merged = merge_custom(builtin, self._stored)
                except LogProfileConfigurationError as exc:
                    logger.error(f"log_profile_merge_failed: {exc}")
                    merged = builtin
            self._current = (builtin, merged)
        return self._current[1]

    async def reload(self, db: AsyncDatabase) -> LogProfileRegistry:
        """Re-read MongoDB. PyMongoError propagates; a broken document keeps the previous registry."""
        store = LogProfileStore(db)
        builtin = self.builtin
        try:
            stored = tuple(await store.list())
            merged = merge_custom(builtin, stored)
        except LogProfileConfigurationError as exc:
            logger.error(f"log_profile_reload_rejected: {exc}")
            return self.current()
        self._marker = await store.change_marker()
        self._stored = stored
        self._current = (builtin, merged)
        return merged

    def start(self, db: AsyncDatabase) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(db), name="log-profile-watcher")

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # a broken watcher must not abort application shutdown
                logger.warning(f"log_profile_watcher_stop_failed: {type(exc).__name__}: {exc}")

    async def _safe_reload(self, db: AsyncDatabase) -> None:
        try:
            await self.reload(db)
        except PyMongoError as exc:
            logger.warning(f"log_profile_reload_unavailable: {type(exc).__name__}")

    async def _run(self, db: AsyncDatabase) -> None:
        await self._safe_reload(db)
        while True:
            try:
                await self._watch(db)
            except PyMongoError as exc:
                logger.warning(
                    f"log_profile_change_stream_unavailable: {type(exc).__name__}; "
                    f"polling every {self.poll_interval:g}s"
                )
                if isinstance(exc, OperationFailure):
                    self._resume_token = None
            await self._poll_until(db, time.monotonic() + self.stream_retry_interval)

    async def _watch(self, db: AsyncDatabase) -> None:
        collection = db[LOG_PROFILES_COLLECTION]
        async with await collection.watch(resume_after=self._resume_token) as stream:
            if self._resume_token is None:
                # Cover writes made before the stream opened.
                await self._safe_reload(db)
            async for _change in stream:
                self._resume_token = stream.resume_token
                await self._safe_reload(db)

    async def _poll_until(self, db: AsyncDatabase, deadline: float) -> None:
        while time.monotonic() < deadline:
            await asyncio.sleep(self.poll_interval)
            try:
                marker = await LogProfileStore(db).change_marker()
            except PyMongoError:
                continue
            if marker != self._marker:
                await self._safe_reload(db)


_holder = RegistryHolder()


def registry_holder() -> RegistryHolder:
    return _holder


def live_log_profiles() -> LogProfileRegistry:
    return _holder.current()
