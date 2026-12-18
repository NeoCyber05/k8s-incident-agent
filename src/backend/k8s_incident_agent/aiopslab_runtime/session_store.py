"""Kubernetes Lease and ConfigMap mutation receipt storage for durable sessions."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import json
import logging
from typing import Any

from k8s_incident_agent.aiopslab_runtime.session_models import (
    TERMINAL_SESSION_PHASES,
    SessionPhase,
    SessionReceipt,
)

logger = logging.getLogger("k8s_incident_agent.session_store")

DEFAULT_LEASE_NAME = "k8s-incident-agent-experiment-lock"
DEFAULT_LEASE_TTL_SECONDS = 60


class SessionLeaseConflict(RuntimeError):
    """Raised when an active lease is held by another lab run."""


class ReceiptConflictError(RuntimeError):
    """Raised when a compare-and-swap update on the receipt fails."""


class SessionNotFoundError(KeyError):
    """Raised when the session receipt is not found."""


class SessionReceiptStore:
    """Manages namespace Lease and ConfigMap receipt with compare-and-swap semantics."""

    def __init__(
        self,
        *,
        in_memory: bool = True,
        coordination_api: Any | None = None,
        core_api: Any | None = None,
    ) -> None:
        self.in_memory = in_memory
        self.coordination_api = coordination_api
        self.core_api = core_api
        self._lock = asyncio.Lock()

        # In-memory storage structures:
        # namespace -> {"holder": lab_run_id, "expires_at": datetime, "lease_name": str}
        self._leases: dict[str, dict[str, Any]] = {}
        # lab_run_id -> SessionReceipt
        self._receipts: dict[str, SessionReceipt] = {}
        self._version_counter: int = 1

    def seed(self, receipt: SessionReceipt) -> None:
        """Seed a receipt directly for testing scenarios."""
        self._receipts[receipt.lab_run_id] = receipt
        self._leases[receipt.namespace] = {
            "holder": receipt.lab_run_id,
            "expires_at": receipt.lease_expires_at,
            "lease_name": receipt.lease_name,
        }

    async def acquire(
        self,
        application_id: str,
        namespace: str,
        lab_run_id: str,
        ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS,
        target_generation: str | None = None,
    ) -> SessionReceipt:
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=ttl_seconds)

        async with self._lock:
            # Check existing lease on namespace
            current_lease = self._leases.get(namespace)
            if current_lease is not None:
                current_holder = current_lease["holder"]
                current_expires = current_lease["expires_at"]
                if current_expires > now and current_holder != lab_run_id:
                    raise SessionLeaseConflict(
                        f"Active lease owned by {current_holder} on namespace {namespace}"
                    )

            # Assign or renew lease
            self._leases[namespace] = {
                "holder": lab_run_id,
                "expires_at": expires_at,
                "lease_name": DEFAULT_LEASE_NAME,
            }

            self._version_counter += 1
            receipt = SessionReceipt(
                lab_run_id=lab_run_id,
                application_id=application_id,
                namespace=namespace,
                phase=SessionPhase.ACQUIRING_LEASE.value,
                workload_name=None,
                mutation_attempted=False,
                mutation_confirmed=False,
                recovery_status="NOT_REQUIRED",
                lease_expires_at=expires_at,
                updated_at=now,
                target_generation=target_generation,
                lease_name=DEFAULT_LEASE_NAME,
                receipt_name=f"k8s-incident-agent-session-{lab_run_id}",
                resource_version=str(self._version_counter),
            )
            self._receipts[lab_run_id] = receipt
            return receipt

    async def renew(
        self,
        lab_run_id: str,
        ttl_seconds: int = DEFAULT_LEASE_TTL_SECONDS,
    ) -> SessionReceipt:
        now = datetime.now(timezone.utc)
        expires_at = now + timedelta(seconds=ttl_seconds)

        async with self._lock:
            receipt = self._receipts.get(lab_run_id)
            if receipt is None:
                raise SessionNotFoundError(f"Session {lab_run_id} not found")

            # Check if lease was stolen
            current_lease = self._leases.get(receipt.namespace)
            if current_lease and current_lease["holder"] != lab_run_id and current_lease["expires_at"] > now:
                raise SessionLeaseConflict(
                    f"Lease on namespace {receipt.namespace} was acquired by {current_lease['holder']}"
                )

            self._leases[receipt.namespace] = {
                "holder": lab_run_id,
                "expires_at": expires_at,
                "lease_name": receipt.lease_name,
            }

            self._version_counter += 1
            updated = SessionReceipt(
                lab_run_id=receipt.lab_run_id,
                application_id=receipt.application_id,
                namespace=receipt.namespace,
                phase=receipt.phase,
                workload_name=receipt.workload_name,
                mutation_attempted=receipt.mutation_attempted,
                mutation_confirmed=receipt.mutation_confirmed,
                recovery_status=receipt.recovery_status,
                lease_expires_at=expires_at,
                updated_at=now,
                target_generation=receipt.target_generation,
                lease_name=receipt.lease_name,
                receipt_name=receipt.receipt_name,
                resource_version=str(self._version_counter),
                failure_code=receipt.failure_code,
            )
            self._receipts[lab_run_id] = updated
            return updated

    async def record_phase(
        self,
        lab_run_id: str,
        phase: str,
        mutation_attempted: bool | None = None,
        mutation_confirmed: bool | None = None,
        recovery_status: str | None = None,
        failure_code: str | None = None,
        workload_name: str | None = None,
        expected_resource_version: str | None = None,
    ) -> SessionReceipt:
        now = datetime.now(timezone.utc)

        async with self._lock:
            receipt = self._receipts.get(lab_run_id)
            if receipt is None:
                raise SessionNotFoundError(f"Session {lab_run_id} not found")

            if expected_resource_version and receipt.resource_version != expected_resource_version:
                raise ReceiptConflictError(
                    f"Receipt conflict on {lab_run_id}: expected {expected_resource_version} but got {receipt.resource_version}"
                )

            self._version_counter += 1
            updated = SessionReceipt(
                lab_run_id=receipt.lab_run_id,
                application_id=receipt.application_id,
                namespace=receipt.namespace,
                phase=phase,
                workload_name=workload_name if workload_name is not None else receipt.workload_name,
                mutation_attempted=(
                    mutation_attempted if mutation_attempted is not None else receipt.mutation_attempted
                ),
                mutation_confirmed=(
                    mutation_confirmed if mutation_confirmed is not None else receipt.mutation_confirmed
                ),
                recovery_status=(
                    recovery_status if recovery_status is not None else receipt.recovery_status
                ),
                lease_expires_at=receipt.lease_expires_at,
                updated_at=now,
                target_generation=receipt.target_generation,
                lease_name=receipt.lease_name,
                receipt_name=receipt.receipt_name,
                resource_version=str(self._version_counter),
                failure_code=failure_code if failure_code is not None else receipt.failure_code,
            )
            self._receipts[lab_run_id] = updated
            return updated

    async def release(self, lab_run_id: str) -> None:
        now = datetime.now(timezone.utc)
        async with self._lock:
            receipt = self._receipts.get(lab_run_id)
            if receipt is None:
                return

            current_lease = self._leases.get(receipt.namespace)
            if current_lease and current_lease["holder"] == lab_run_id:
                # Release namespace lease
                del self._leases[receipt.namespace]

            self._version_counter += 1
            updated = SessionReceipt(
                lab_run_id=receipt.lab_run_id,
                application_id=receipt.application_id,
                namespace=receipt.namespace,
                phase=receipt.phase,
                workload_name=receipt.workload_name,
                mutation_attempted=receipt.mutation_attempted,
                mutation_confirmed=receipt.mutation_confirmed,
                recovery_status=receipt.recovery_status,
                lease_expires_at=now,
                updated_at=now,
                target_generation=receipt.target_generation,
                lease_name=receipt.lease_name,
                receipt_name=receipt.receipt_name,
                resource_version=str(self._version_counter),
                failure_code=receipt.failure_code,
            )
            self._receipts[lab_run_id] = updated

    async def get(self, lab_run_id: str) -> SessionReceipt | None:
        async with self._lock:
            return self._receipts.get(lab_run_id)

    async def list_orphans(self, now: datetime | None = None) -> tuple[SessionReceipt, ...]:
        current_time = now or datetime.now(timezone.utc)
        async with self._lock:
            orphans: list[SessionReceipt] = []
            for receipt in self._receipts.values():
                if receipt.phase in TERMINAL_SESSION_PHASES:
                    continue
                # Orphan condition: lease has expired and receipt is not terminal
                if receipt.lease_expires_at <= current_time:
                    orphans.append(receipt)

            # Sort ascending by updated_at for deterministic recovery ordering
            orphans.sort(key=lambda r: r.updated_at)
            return tuple(orphans)
