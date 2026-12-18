"""Persistence repositories and the Task 3 provider-operation queue seam."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from pymongo import ReturnDocument
from pymongo.asynchronous.database import AsyncDatabase
from k8s_incident_agent.platform_kernel.mongo import commit_unit
func = select = None
AsyncSession = Any
from k8s_incident_agent.integrations.models import (
    ProviderAuditEventModel,
    ProviderBindingModel,
    ProviderCatalogEntryModel,
    ProviderConnectionModel,
    ProviderInstallationModel,
    ProviderOperationModel,
)

from k8s_incident_agent.integrations.documents import (
    ProviderAuditEventDTO,
    ProviderBindingDTO,
    ProviderCatalogEntryDTO,
    ProviderConnectionDTO,
    ProviderInstallationDTO,
    ProviderOperationDTO,
    audit_event_from_document,
    audit_event_to_document,
    binding_from_document,
    binding_to_document,
    catalog_from_document,
    catalog_key,
    catalog_to_document,
    connection_from_document,
    connection_to_document,
    installation_from_document,
    installation_to_document,
    operation_from_document,
    operation_to_document,
)
from k8s_incident_agent.integrations.schema import PROVIDER_CATALOG_ENTRIES_COLLECTION
from k8s_incident_agent.integrations.schemas import OperationStatus, OperationType
from k8s_incident_agent.platform_kernel.errors import ConflictError, NotFoundError
from k8s_incident_agent.providers.contracts import redact_provider_metadata
from k8s_incident_agent.providers.schemas import ProviderManifest


class CatalogRepository:
    """Stores manifests only after an upstream verifier has accepted them."""

    def __init__(self, session: AsyncSession | AsyncDatabase) -> None:
        self.session = session

    @property
    def is_mongo(self) -> bool:
        return isinstance(self.session, AsyncDatabase)

    async def store_verified_manifest(
        self, manifest: ProviderManifest
    ) -> ProviderCatalogEntryDTO | ProviderCatalogEntryModel:
        now = datetime.now(timezone.utc)
        if self.is_mongo:
            doc = catalog_to_document(
                provider_id=manifest.provider_id,
                version=manifest.version,
                display_name=manifest.display_name,
                protocol_version=manifest.protocol_version,
                artifact_digest=manifest.artifact_digest,
                artifact_signature=manifest.artifact_signature,
                dependency_lock=dict(manifest.dependency_lock),
                capabilities=sorted(item.value for item in manifest.capabilities),
                configuration_schema=manifest.configuration_schema,
                secret_fields=sorted(manifest.secret_fields),
                created_at=now,
                updated_at=now,
            )
            key = catalog_key(manifest.provider_id, manifest.version)
            await self.session[PROVIDER_CATALOG_ENTRIES_COLLECTION].replace_one({"_id": key}, doc, upsert=True)
            return catalog_from_document(doc)

        key_dict = {"provider_id": manifest.provider_id, "version": manifest.version}
        model = await self.session.get(ProviderCatalogEntryModel, key_dict)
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

    async def get(
        self, provider_id: str, version: str
    ) -> ProviderCatalogEntryDTO | ProviderCatalogEntryModel | None:
        if self.is_mongo:
            doc = await self.session[PROVIDER_CATALOG_ENTRIES_COLLECTION].find_one(
                {"_id": catalog_key(provider_id, version)}
            )
            return catalog_from_document(doc) if doc else None
        return await self.session.get(
            ProviderCatalogEntryModel,
            {"provider_id": provider_id, "version": version},
        )

    async def list(self) -> list[ProviderCatalogEntryDTO | ProviderCatalogEntryModel]:
        if self.is_mongo:
            cursor = self.session[PROVIDER_CATALOG_ENTRIES_COLLECTION].find({}).sort(
                [("display_name", 1), ("provider_id", 1), ("version", 1)]
            )
            return [catalog_from_document(doc) async for doc in cursor]
        result = await self.session.execute(
            select(ProviderCatalogEntryModel).order_by(
                ProviderCatalogEntryModel.display_name,
                ProviderCatalogEntryModel.provider_id,
                ProviderCatalogEntryModel.version,
            )
        )
        return list(result.scalars().all())


class InstallationRepository:
    def __init__(self, session: AsyncSession | AsyncDatabase) -> None:
        self.session = session

    @property
    def is_mongo(self) -> bool:
        return isinstance(self.session, AsyncDatabase)

    async def get(
        self, provider_id: str, *, for_update: bool = False
    ) -> ProviderInstallationDTO | ProviderInstallationModel | None:
        if self.is_mongo:
            doc = await self.session["provider_installations"].find_one({"_id": str(provider_id)})
            return installation_from_document(doc) if doc else None
        statement = select(ProviderInstallationModel).where(
            ProviderInstallationModel.provider_id == provider_id
        )
        if for_update:
            statement = statement.with_for_update()
        return (await self.session.execute(statement)).scalar_one_or_none()

    async def save(self, installation: ProviderInstallationDTO | ProviderInstallationModel) -> None:
        if self.is_mongo:
            doc = installation_to_document(
                provider_id=installation.provider_id,
                installed_version=installation.installed_version,
                desired_version=installation.desired_version,
                previous_version=installation.previous_version,
                status=installation.status,
                enabled=installation.enabled,
                last_error_code=installation.last_error_code,
                last_error_message=installation.last_error_message,
                created_at=installation.created_at,
                updated_at=installation.updated_at,
            )
            await self.session["provider_installations"].replace_one(
                {"_id": str(installation.provider_id)}, doc, upsert=True
            )
        else:
            self.session.add(installation)


class ConnectionRepository:
    def __init__(self, session: AsyncSession | AsyncDatabase) -> None:
        self.session = session

    @property
    def is_mongo(self) -> bool:
        return isinstance(self.session, AsyncDatabase)

    async def get(
        self, connection_id: str, *, for_update: bool = False
    ) -> ProviderConnectionDTO | ProviderConnectionModel | None:
        if self.is_mongo:
            doc = await self.session["provider_connections"].find_one({"_id": str(connection_id)})
            return connection_from_document(doc) if doc else None
        statement = select(ProviderConnectionModel).where(ProviderConnectionModel.id == connection_id)
        if for_update:
            statement = statement.with_for_update()
        return (await self.session.execute(statement)).scalar_one_or_none()

    async def list(self) -> list[ProviderConnectionDTO | ProviderConnectionModel]:
        if self.is_mongo:
            cursor = self.session["provider_connections"].find({}).sort(
                [("provider_id", 1), ("display_name", 1), ("_id", 1)]
            )
            return [connection_from_document(doc) async for doc in cursor]
        result = await self.session.execute(
            select(ProviderConnectionModel).order_by(
                ProviderConnectionModel.provider_id,
                ProviderConnectionModel.display_name,
                ProviderConnectionModel.id,
            )
        )
        return list(result.scalars().all())

    async def save(self, connection: ProviderConnectionDTO | ProviderConnectionModel) -> None:
        if self.is_mongo:
            doc = connection_to_document(
                id=connection.id,
                provider_id=connection.provider_id,
                display_name=connection.display_name,
                enabled=connection.enabled,
                status=connection.status,
                parameters=connection.parameters,
                encrypted_secrets=connection.encrypted_secrets,
                secret_metadata=connection.secret_metadata,
                last_tested_at=connection.last_tested_at,
                created_at=connection.created_at,
                updated_at=connection.updated_at,
            )
            await self.session["provider_connections"].replace_one(
                {"_id": str(connection.id)}, doc, upsert=True
            )
        else:
            self.session.add(connection)

    async def delete(self, connection: ProviderConnectionDTO | ProviderConnectionModel) -> None:
        if self.is_mongo:
            await self.session["provider_connections"].delete_one({"_id": str(connection.id)})
        else:
            await self.session.delete(connection)


class BindingRepository:
    def __init__(self, session: AsyncSession | AsyncDatabase) -> None:
        self.session = session

    @property
    def is_mongo(self) -> bool:
        return isinstance(self.session, AsyncDatabase)

    async def get_active(
        self, capability: str, *, for_update: bool = False
    ) -> ProviderBindingDTO | ProviderBindingModel | None:
        if self.is_mongo:
            doc = await self.session["provider_bindings"].find_one(
                {"capability": str(capability), "active": True}
            )
            return binding_from_document(doc) if doc else None
        statement = select(ProviderBindingModel).where(
            ProviderBindingModel.capability == capability,
            ProviderBindingModel.active.is_(True),
        )
        if for_update:
            statement = statement.with_for_update()
        return (await self.session.execute(statement)).scalar_one_or_none()

    async def list_active(self) -> list[ProviderBindingDTO | ProviderBindingModel]:
        if self.is_mongo:
            cursor = self.session["provider_bindings"].find({"active": True}).sort("capability", 1)
            return [binding_from_document(doc) async for doc in cursor]
        result = await self.session.execute(
            select(ProviderBindingModel)
            .where(ProviderBindingModel.active.is_(True))
            .order_by(ProviderBindingModel.capability)
        )
        return list(result.scalars().all())

    async def save(self, binding: ProviderBindingDTO | ProviderBindingModel) -> None:
        if self.is_mongo:
            doc = binding_to_document(
                id=binding.id,
                capability=binding.capability,
                provider_id=binding.provider_id,
                connection_id=binding.connection_id,
                active=binding.active,
                created_at=binding.created_at,
                updated_at=binding.updated_at,
            )
            await self.session["provider_bindings"].replace_one(
                {"_id": str(binding.id)}, doc, upsert=True
            )
        else:
            self.session.add(binding)


class ProviderOperationRepository:
    """Durable queue boundary consumed by the Task 3 operation executor."""

    def __init__(self, session: AsyncSession | AsyncDatabase) -> None:
        self.session = session

    @property
    def is_mongo(self) -> bool:
        return isinstance(self.session, AsyncDatabase)

    async def get(self, operation_id: str) -> ProviderOperationDTO | ProviderOperationModel | None:
        if self.is_mongo:
            doc = await self.session["provider_operations"].find_one({"_id": str(operation_id)})
            return operation_from_document(doc) if doc else None
        return await self.session.get(ProviderOperationModel, operation_id)

    async def get_idempotent(
        self,
        operation_type: OperationType | str,
        resource_key: str,
        idempotency_key: str,
    ) -> ProviderOperationDTO | ProviderOperationModel | None:
        op_val = operation_type.value if hasattr(operation_type, "value") else str(operation_type)
        if self.is_mongo:
            doc = await self.session["provider_operations"].find_one({
                "operation_type": op_val,
                "resource_key": str(resource_key),
                "idempotency_key": str(idempotency_key),
            })
            return operation_from_document(doc) if doc else None
        result = await self.session.execute(
            select(ProviderOperationModel).where(
                ProviderOperationModel.operation_type == op_val,
                ProviderOperationModel.resource_key == resource_key,
                ProviderOperationModel.idempotency_key == idempotency_key,
            )
        )
        return result.scalar_one_or_none()

    async def save(self, operation: ProviderOperationDTO | ProviderOperationModel) -> None:
        if self.is_mongo:
            doc = operation_to_document(
                id=operation.id,
                operation_type=operation.operation_type,
                resource_key=operation.resource_key,
                provider_id=operation.provider_id,
                connection_id=operation.connection_id,
                target_version=operation.target_version,
                idempotency_key=operation.idempotency_key,
                status=operation.status,
                request_payload=operation.request_payload,
                result_metadata=operation.result_metadata,
                error_code=operation.error_code,
                error_message=operation.error_message,
                created_at=operation.created_at,
                updated_at=operation.updated_at,
                started_at=operation.started_at,
                completed_at=operation.completed_at,
            )
            await self.session["provider_operations"].replace_one(
                {"_id": str(operation.id)}, doc, upsert=True
            )
        else:
            self.session.add(operation)

    async def claim_next(self) -> ProviderOperationDTO | ProviderOperationModel | None:
        """Claim one queued operation; provider execution remains outside this module."""
        now = datetime.now(timezone.utc)
        if self.is_mongo:
            doc = await self.session["provider_operations"].find_one_and_update(
                {"status": OperationStatus.QUEUED.value},
                {"$set": {
                    "status": OperationStatus.RUNNING.value,
                    "started_at": now,
                    "updated_at": now,
                }},
                sort=[("created_at", 1), ("_id", 1)],
                return_document=ReturnDocument.AFTER,
            )
            return operation_from_document(doc) if doc else None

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
        operation.status = OperationStatus.RUNNING.value
        operation.started_at = now
        operation.updated_at = now
        await commit_unit(self.session)
        return operation

    async def finish(
        self,
        operation_id: str,
        *,
        succeeded: bool,
        result_metadata: dict | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> ProviderOperationDTO | ProviderOperationModel:
        now = datetime.now(timezone.utc)
        status_val = OperationStatus.SUCCEEDED.value if succeeded else OperationStatus.FAILED.value
        redacted_meta = redact_provider_metadata(result_metadata or {})

        if self.is_mongo:
            doc = await self.session["provider_operations"].find_one({"_id": str(operation_id)})
            if doc is None:
                raise NotFoundError("provider operation not found")
            if doc.get("status") != OperationStatus.RUNNING.value:
                raise ConflictError("only a running provider operation can be completed")
            updated_doc = await self.session["provider_operations"].find_one_and_update(
                {"_id": str(operation_id)},
                {"$set": {
                    "status": status_val,
                    "result_metadata": redacted_meta,
                    "error_code": error_code,
                    "error_message": error_message,
                    "completed_at": now,
                    "updated_at": now,
                }},
                return_document=ReturnDocument.AFTER,
            )
            return operation_from_document(updated_doc)

        operation = await self.session.get(ProviderOperationModel, operation_id)
        if operation is None:
            raise NotFoundError("provider operation not found")
        if operation.status != OperationStatus.RUNNING.value:
            raise ConflictError("only a running provider operation can be completed")
        operation.status = status_val
        operation.result_metadata = redacted_meta
        operation.error_code = error_code
        operation.error_message = error_message
        operation.completed_at = now
        operation.updated_at = now
        await commit_unit(self.session)
        return operation


class AuditRepository:
    def __init__(self, session: AsyncSession | AsyncDatabase) -> None:
        self.session = session

    @property
    def is_mongo(self) -> bool:
        return isinstance(self.session, AsyncDatabase)

    async def record(self, audit: ProviderAuditEventDTO | ProviderAuditEventModel) -> None:
        if self.is_mongo:
            doc = audit_event_to_document(
                id=audit.id,
                actor=audit.actor,
                action=audit.action,
                resource_type=audit.resource_type,
                resource_id=audit.resource_id,
                outcome=audit.outcome,
                details=audit.details,
                operation_id=audit.operation_id,
                created_at=audit.created_at,
            )
            await self.session["provider_audit_events"].replace_one(
                {"_id": str(audit.id)}, doc, upsert=True
            )
        else:
            self.session.add(audit)

    async def list(self, limit: int = 100) -> tuple[list[ProviderAuditEventDTO | ProviderAuditEventModel], int]:
        if self.is_mongo:
            total = await self.session["provider_audit_events"].count_documents({})
            cursor = self.session["provider_audit_events"].find({}).sort(
                [("created_at", -1), ("_id", -1)]
            ).limit(limit)
            items = [audit_event_from_document(doc) async for doc in cursor]
            return items, total

        total = await self.session.scalar(select(func.count(ProviderAuditEventModel.id))) or 0
        result = await self.session.execute(
            select(ProviderAuditEventModel)
            .order_by(ProviderAuditEventModel.created_at.desc(), ProviderAuditEventModel.id.desc())
            .limit(limit)
        )
        return list(result.scalars().all()), total
