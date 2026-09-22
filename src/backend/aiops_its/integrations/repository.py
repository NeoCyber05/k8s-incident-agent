"""Persistence repositories and the Task 3 provider-operation queue seam."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from aiops_its.integrations.models import (
    ProviderAuditEventModel,
    ProviderBindingModel,
    ProviderCatalogEntryModel,
    ProviderConnectionModel,
    ProviderInstallationModel,
    ProviderOperationModel,
)
from aiops_its.integrations.schemas import OperationStatus, OperationType
from aiops_its.platform_kernel.errors import ConflictError, NotFoundError
from aiops_its.providers.contracts import redact_provider_metadata
from aiops_its.providers.schemas import ProviderManifest


class CatalogRepository:
    """Stores manifests only after an upstream verifier has accepted them."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def store_verified_manifest(self, manifest: ProviderManifest) -> ProviderCatalogEntryModel:
        key = {"provider_id": manifest.provider_id, "version": manifest.version}
        model = await self.session.get(ProviderCatalogEntryModel, key)
        now = datetime.now(timezone.utc)
        values = {
            "display_name": manifest.display_name,
            "protocol_version": manifest.protocol_version,
            "artifact_digest": manifest.artifact_digest,
            "artifact_signature": manifest.artifact_signature,
            "dependency_lock": dict(manifest.dependency_lock),
            "capabilities": sorted(item.value for item in manifest.capabilities),
            "configuration_schema": manifest.configuration_schema,
            "secret_fields": sorted(manifest.secret_fields),
            "updated_at": now,
        }
        if model is None:
            model = ProviderCatalogEntryModel(
                provider_id=manifest.provider_id,
                version=manifest.version,
                created_at=now,
                **values,
            )
            self.session.add(model)
        else:
            for field, value in values.items():
                setattr(model, field, value)
        return model

    async def get(self, provider_id: str, version: str) -> ProviderCatalogEntryModel | None:
        return await self.session.get(
            ProviderCatalogEntryModel,
            {"provider_id": provider_id, "version": version},
        )

    async def list(self) -> list[ProviderCatalogEntryModel]:
        result = await self.session.execute(
            select(ProviderCatalogEntryModel).order_by(
                ProviderCatalogEntryModel.display_name,
                ProviderCatalogEntryModel.provider_id,
                ProviderCatalogEntryModel.version,
            )
        )
        return list(result.scalars().all())


class InstallationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, provider_id: str, *, for_update: bool = False) -> ProviderInstallationModel | None:
        statement = select(ProviderInstallationModel).where(
            ProviderInstallationModel.provider_id == provider_id
        )
        if for_update:
            statement = statement.with_for_update()
        return (await self.session.execute(statement)).scalar_one_or_none()


class ConnectionRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, connection_id: str, *, for_update: bool = False) -> ProviderConnectionModel | None:
        statement = select(ProviderConnectionModel).where(ProviderConnectionModel.id == connection_id)
        if for_update:
            statement = statement.with_for_update()
        return (await self.session.execute(statement)).scalar_one_or_none()

    async def list(self) -> list[ProviderConnectionModel]:
        result = await self.session.execute(
            select(ProviderConnectionModel).order_by(
                ProviderConnectionModel.provider_id,
                ProviderConnectionModel.display_name,
                ProviderConnectionModel.id,
            )
        )
        return list(result.scalars().all())


class BindingRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_active(self, capability: str, *, for_update: bool = False) -> ProviderBindingModel | None:
        statement = select(ProviderBindingModel).where(
            ProviderBindingModel.capability == capability,
            ProviderBindingModel.active.is_(True),
        )
        if for_update:
            statement = statement.with_for_update()
        return (await self.session.execute(statement)).scalar_one_or_none()

    async def list_active(self) -> list[ProviderBindingModel]:
        result = await self.session.execute(
            select(ProviderBindingModel)
            .where(ProviderBindingModel.active.is_(True))
            .order_by(ProviderBindingModel.capability)
        )
        return list(result.scalars().all())


class ProviderOperationRepository:
    """Durable queue boundary consumed by the Task 3 operation executor."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get(self, operation_id: str) -> ProviderOperationModel | None:
        return await self.session.get(ProviderOperationModel, operation_id)

    async def get_idempotent(
        self,
        operation_type: OperationType,
        resource_key: str,
        idempotency_key: str,
    ) -> ProviderOperationModel | None:
        result = await self.session.execute(
            select(ProviderOperationModel).where(
                ProviderOperationModel.operation_type == operation_type.value,
                ProviderOperationModel.resource_key == resource_key,
                ProviderOperationModel.idempotency_key == idempotency_key,
            )
        )
        return result.scalar_one_or_none()

    async def claim_next(self) -> ProviderOperationModel | None:
        """Claim one queued operation; provider execution remains outside this module."""
        result = await self.session.execute(
            select(ProviderOperationModel)
            .where(ProviderOperationModel.status == OperationStatus.QUEUED.value)
            .order_by(ProviderOperationModel.created_at, ProviderOperationModel.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        operation = result.scalar_one_or_none()
        if operation is None:
            return None
        now = datetime.now(timezone.utc)
        operation.status = OperationStatus.RUNNING.value
        operation.started_at = now
        operation.updated_at = now
        await self.session.commit()
        return operation

    async def finish(
        self,
        operation_id: str,
        *,
        succeeded: bool,
        result_metadata: dict | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> ProviderOperationModel:
        operation = await self.session.get(ProviderOperationModel, operation_id)
        if operation is None:
            raise NotFoundError("provider operation not found")
        if operation.status != OperationStatus.RUNNING.value:
            raise ConflictError("only a running provider operation can be completed")
        now = datetime.now(timezone.utc)
        operation.status = (
            OperationStatus.SUCCEEDED.value if succeeded else OperationStatus.FAILED.value
        )
        operation.result_metadata = redact_provider_metadata(result_metadata or {})
        operation.error_code = error_code
        operation.error_message = error_message
        operation.completed_at = now
        operation.updated_at = now
        await self.session.commit()
        return operation


class AuditRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list(self, limit: int = 100) -> tuple[list[ProviderAuditEventModel], int]:
        total = await self.session.scalar(select(func.count(ProviderAuditEventModel.id))) or 0
        result = await self.session.execute(
            select(ProviderAuditEventModel)
            .order_by(ProviderAuditEventModel.created_at.desc(), ProviderAuditEventModel.id.desc())
            .limit(limit)
        )
        return list(result.scalars().all()), total
