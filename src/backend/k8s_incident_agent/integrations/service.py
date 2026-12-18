"""Application service for integration catalogue, configuration, and operations."""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from typing import Any
from k8s_incident_agent.platform_kernel.mongo import commit_unit

func = select = None
AsyncSession = Any
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.integrations.documents import (
    ProviderAuditEventDTO,
    ProviderBindingDTO,
    ProviderConnectionDTO,
    ProviderInstallationDTO,
    ProviderOperationDTO,
)
from k8s_incident_agent.integrations.models import (
    ProviderAuditEventModel,
    ProviderBindingModel,
    ProviderConnectionModel,
    ProviderInstallationModel,
    ProviderOperationModel,
)
from k8s_incident_agent.integrations.repository import (
    AuditRepository,
    BindingRepository,
    CatalogRepository,
    ConnectionRepository,
    InstallationRepository,
    ProviderOperationRepository,
)
from k8s_incident_agent.integrations.schemas import (
    AuditEventResponse,
    BindingResponse,
    CatalogEntryResponse,
    ConnectionCreateRequest,
    ConnectionResponse,
    ConnectionUpdateRequest,
    HealthResponse,
    OperationAcceptedResponse,
    OperationResponse,
    OperationStatus,
    OperationType,
)
from k8s_incident_agent.platform_kernel.errors import ConflictError, DomainError, NotFoundError
from k8s_incident_agent.providers.contracts import ProviderCapability, redact_provider_metadata


_PENDING_INSTALLATION_STATUS = {
    OperationType.INSTALL: "PENDING_INSTALL",
    OperationType.UPGRADE: "PENDING_UPGRADE",
    OperationType.ROLLBACK: "PENDING_ROLLBACK",
    OperationType.DISABLE: "PENDING_DISABLE",
}


class IntegrationService:
    def __init__(self, session: AsyncSession | AsyncDatabase, *, actor: str = "integration-admin") -> None:
        self.session = session
        self.actor = actor
        self.catalog = CatalogRepository(session)
        self.installations = InstallationRepository(session)
        self.connections = ConnectionRepository(session)
        self.bindings = BindingRepository(session)
        self.operations = ProviderOperationRepository(session)
        self.audit = AuditRepository(session)
        self._pending_audits: list[ProviderAuditEventDTO] = []

    @property
    def is_mongo(self) -> bool:
        return isinstance(self.session, AsyncDatabase)

    async def _commit(self) -> None:
        if self.is_mongo:
            for audit_dto in self._pending_audits:
                await self.audit.record(audit_dto)
            self._pending_audits.clear()
        else:
            await commit_unit(self.session)

    async def list_catalog(self) -> list[CatalogEntryResponse]:
        return [self._catalog_response(model) for model in await self.catalog.list()]

    async def enqueue_installation(
        self,
        provider_id: str,
        operation_type: OperationType,
        *,
        version: str | None,
        idempotency_key: str,
    ) -> OperationAcceptedResponse:
        if operation_type not in _PENDING_INSTALLATION_STATUS:
            raise DomainError("unsupported installation operation")
        resource_key = f"provider:{provider_id}"
        replay = await self.operations.get_idempotent(operation_type, resource_key, idempotency_key)
        if replay is not None:
            if replay.target_version != version:
                raise ConflictError("idempotency key was already used with a different target version")
            return self._accepted_response(replay)

        if operation_type is not OperationType.DISABLE:
            if version is None or await self.catalog.get(provider_id, version) is None:
                raise NotFoundError("provider catalogue version not found")

        installation = await self.installations.get(provider_id, for_update=True)
        if operation_type is OperationType.INSTALL:
            if installation is None:
                now = datetime.now(timezone.utc)
                if self.is_mongo:
                    installation = ProviderInstallationDTO(
                        provider_id=provider_id,
                        installed_version=None,
                        desired_version=version,
                        previous_version=None,
                        status=_PENDING_INSTALLATION_STATUS[operation_type],
                        enabled=False,
                        created_at=now,
                        updated_at=now,
                    )
                else:
                    installation = ProviderInstallationModel(
                        provider_id=provider_id,
                        installed_version=None,
                        desired_version=version,
                        previous_version=None,
                        status=_PENDING_INSTALLATION_STATUS[operation_type],
                        enabled=False,
                        created_at=now,
                        updated_at=now,
                    )
                await self.installations.save(installation)
            elif installation.status == "INSTALLED" and installation.installed_version == version:
                raise ConflictError("provider version is already installed")
        elif installation is None or installation.installed_version is None:
            raise ConflictError("provider must be installed before this operation")

        now = datetime.now(timezone.utc)
        if operation_type is OperationType.UPGRADE:
            installation.previous_version = installation.installed_version
        installation.desired_version = version if version is not None else installation.installed_version
        installation.status = _PENDING_INSTALLATION_STATUS[operation_type]
        installation.updated_at = now
        await self.installations.save(installation)

        op_id = str(uuid.uuid4())
        if self.is_mongo:
            operation = ProviderOperationDTO(
                id=op_id,
                operation_type=operation_type.value,
                resource_key=resource_key,
                provider_id=provider_id,
                connection_id=None,
                target_version=version,
                idempotency_key=idempotency_key,
                status=OperationStatus.QUEUED.value,
                request_payload={"target_version": version} if version is not None else {},
                result_metadata={},
                created_at=now,
                updated_at=now,
            )
        else:
            operation = ProviderOperationModel(
                id=op_id,
                operation_type=operation_type.value,
                resource_key=resource_key,
                provider_id=provider_id,
                connection_id=None,
                target_version=version,
                idempotency_key=idempotency_key,
                status=OperationStatus.QUEUED.value,
                request_payload={"target_version": version} if version is not None else {},
                result_metadata={},
                created_at=now,
                updated_at=now,
            )
        await self.operations.save(operation)
        self._record_audit(
            action=f"provider.{operation_type.value.lower()}.queued",
            resource_type="provider",
            resource_id=provider_id,
            operation_id=operation.id,
            outcome="QUEUED",
            details={"target_version": version} if version is not None else {},
        )
        await self._commit()
        return self._accepted_response(operation)

    async def list_connections(self) -> list[ConnectionResponse]:
        return [self._connection_response(model) for model in await self.connections.list()]

    async def get_connection(self, connection_id: str) -> ConnectionResponse:
        model = await self.connections.get(connection_id)
        if model is None:
            raise NotFoundError("provider connection not found")
        return self._connection_response(model)

    async def create_connection(self, body: ConnectionCreateRequest) -> ConnectionResponse:
        if await self.connections.get(body.connection_id) is not None:
            raise ConflictError("provider connection already exists")
        await self._require_usable_installation(body.provider_id)
        now = datetime.now(timezone.utc)
        encrypted_secrets = {
            name: payload.model_dump(mode="json")
            for name, payload in body.encrypted_secrets.items()
        }
        secret_metadata = {
            name: payload.redacted_metadata()
            for name, payload in body.encrypted_secrets.items()
        }
        if self.is_mongo:
            model = ProviderConnectionDTO(
                id=body.connection_id,
                provider_id=body.provider_id,
                display_name=body.display_name,
                enabled=body.enabled,
                status="UNKNOWN" if body.enabled else "DISABLED",
                parameters=body.parameters,
                encrypted_secrets=encrypted_secrets,
                secret_metadata=secret_metadata,
                created_at=now,
                updated_at=now,
            )
        else:
            model = ProviderConnectionModel(
                id=body.connection_id,
                provider_id=body.provider_id,
                display_name=body.display_name,
                enabled=body.enabled,
                status="UNKNOWN" if body.enabled else "DISABLED",
                parameters=body.parameters,
                encrypted_secrets=encrypted_secrets,
                secret_metadata=secret_metadata,
                created_at=now,
                updated_at=now,
            )
        await self.connections.save(model)
        self._record_audit(
            action="connection.created",
            resource_type="connection",
            resource_id=model.id,
            outcome="SUCCEEDED",
            details={"provider_id": model.provider_id},
        )
        await self._commit()
        return self._connection_response(model)

    async def update_connection(
        self,
        connection_id: str,
        body: ConnectionUpdateRequest,
    ) -> ConnectionResponse:
        model = await self.connections.get(connection_id, for_update=True)
        if model is None:
            raise NotFoundError("provider connection not found")
        changed = body.model_fields_set
        if "display_name" in changed:
            model.display_name = body.display_name
        if "enabled" in changed:
            model.enabled = body.enabled
            model.status = "UNKNOWN" if body.enabled else "DISABLED"
        if "parameters" in changed:
            model.parameters = body.parameters or {}
        if "encrypted_secrets" in changed:
            secrets = body.encrypted_secrets or {}
            model.encrypted_secrets = {
                name: payload.model_dump(mode="json") for name, payload in secrets.items()
            }
            model.secret_metadata = {
                name: payload.redacted_metadata() for name, payload in secrets.items()
            }
        model.updated_at = datetime.now(timezone.utc)
        await self.connections.save(model)
        self._record_audit(
            action="connection.updated",
            resource_type="connection",
            resource_id=model.id,
            outcome="SUCCEEDED",
            details={"fields": sorted(changed)},
        )
        await self._commit()
        return self._connection_response(model)

    async def delete_connection(self, connection_id: str) -> None:
        model = await self.connections.get(connection_id, for_update=True)
        if model is None:
            raise NotFoundError("provider connection not found")
        if self.is_mongo:
            active_binding = await self.session["provider_bindings"].find_one(
                {"connection_id": connection_id, "active": True}
            )
        else:
            active_binding = await self.session.scalar(
                select(ProviderBindingModel.id).where(
                    ProviderBindingModel.connection_id == connection_id,
                    ProviderBindingModel.active.is_(True),
                ).limit(1)
            )
        if active_binding is not None:
            raise ConflictError("cannot delete a connection used by an active default binding")
        self._record_audit(
            action="connection.deleted",
            resource_type="connection",
            resource_id=model.id,
            outcome="SUCCEEDED",
            details={"provider_id": model.provider_id},
        )
        await self.connections.delete(model)
        await self._commit()

    async def enqueue_connection_test(
        self,
        connection_id: str,
        idempotency_key: str,
    ) -> OperationAcceptedResponse:
        connection = await self.connections.get(connection_id)
        if connection is None:
            raise NotFoundError("provider connection not found")
        resource_key = f"connection:{connection_id}"
        replay = await self.operations.get_idempotent(
            OperationType.TEST_CONNECTION,
            resource_key,
            idempotency_key,
        )
        if replay is not None:
            return self._accepted_response(replay)
        now = datetime.now(timezone.utc)
        op_id = str(uuid.uuid4())
        if self.is_mongo:
            operation = ProviderOperationDTO(
                id=op_id,
                operation_type=OperationType.TEST_CONNECTION.value,
                resource_key=resource_key,
                provider_id=connection.provider_id,
                connection_id=connection.id,
                target_version=None,
                idempotency_key=idempotency_key,
                status=OperationStatus.QUEUED.value,
                request_payload={},
                result_metadata={},
                created_at=now,
                updated_at=now,
            )
        else:
            operation = ProviderOperationModel(
                id=op_id,
                operation_type=OperationType.TEST_CONNECTION.value,
                resource_key=resource_key,
                provider_id=connection.provider_id,
                connection_id=connection.id,
                target_version=None,
                idempotency_key=idempotency_key,
                status=OperationStatus.QUEUED.value,
                request_payload={},
                result_metadata={},
                created_at=now,
                updated_at=now,
            )
        await self.operations.save(operation)
        self._record_audit(
            action="connection.test.queued",
            resource_type="connection",
            resource_id=connection.id,
            operation_id=operation.id,
            outcome="QUEUED",
            details={},
        )
        await self._commit()
        return self._accepted_response(operation)

    async def get_binding(self, capability: ProviderCapability) -> BindingResponse:
        model = await self.bindings.get_active(capability.value)
        if model is None:
            raise NotFoundError("provider capability binding not found")
        return self._binding_response(model)

    async def list_bindings(self) -> list[BindingResponse]:
        return [self._binding_response(model) for model in await self.bindings.list_active()]

    async def set_binding(
        self,
        capability: ProviderCapability,
        connection_id: str,
    ) -> BindingResponse:
        connection = await self.connections.get(connection_id)
        if connection is None or not connection.enabled:
            raise ConflictError("default binding requires an enabled provider connection")
        installation = await self._require_usable_installation(connection.provider_id)
        catalog = await self.catalog.get(connection.provider_id, installation.installed_version)
        if catalog is None or capability.value not in catalog.capabilities:
            raise ConflictError("provider connection does not support this capability")

        now = datetime.now(timezone.utc)
        current = await self.bindings.get_active(capability.value, for_update=True)
        if current is not None and current.connection_id == connection_id:
            current.updated_at = now
            binding = current
            await self.bindings.save(binding)
        else:
            if current is not None:
                current.active = False
                current.updated_at = now
                await self.bindings.save(current)
            bind_id = str(uuid.uuid4())
            if self.is_mongo:
                binding = ProviderBindingDTO(
                    id=bind_id,
                    capability=capability.value,
                    provider_id=connection.provider_id,
                    connection_id=connection.id,
                    active=True,
                    created_at=now,
                    updated_at=now,
                )
            else:
                binding = ProviderBindingModel(
                    id=bind_id,
                    capability=capability.value,
                    provider_id=connection.provider_id,
                    connection_id=connection.id,
                    active=True,
                    created_at=now,
                    updated_at=now,
                )
            await self.bindings.save(binding)
        self._record_audit(
            action="binding.default.updated",
            resource_type="capability",
            resource_id=capability.value,
            outcome="SUCCEEDED",
            details={"provider_id": connection.provider_id, "connection_id": connection.id},
        )
        await self._commit()
        return self._binding_response(binding)

    async def get_operation(self, operation_id: str) -> OperationResponse:
        operation = await self.operations.get(operation_id)
        if operation is None:
            raise NotFoundError("provider operation not found")
        return self._operation_response(operation)

    async def list_audit_events(self, limit: int) -> tuple[list[AuditEventResponse], int]:
        models, total = await self.audit.list(limit)
        return [self._audit_response(model) for model in models], total

    async def health(self) -> HealthResponse:
        if self.is_mongo:
            queued = await self.session["provider_operations"].count_documents(
                {"status": OperationStatus.QUEUED.value}
            )
            installed = await self.session["provider_installations"].count_documents(
                {"status": "INSTALLED", "enabled": True}
            )
            connections = await self.session["provider_connections"].count_documents(
                {"enabled": True}
            )
            return HealthResponse(
                status="ok",
                queued_operations=queued,
                installed_providers=installed,
                enabled_connections=connections,
            )
        queued = await self.session.scalar(
            select(func.count(ProviderOperationModel.id)).where(
                ProviderOperationModel.status == OperationStatus.QUEUED.value
            )
        ) or 0
        installed = await self.session.scalar(
            select(func.count(ProviderInstallationModel.provider_id)).where(
                ProviderInstallationModel.status == "INSTALLED",
                ProviderInstallationModel.enabled.is_(True),
            )
        ) or 0
        connections = await self.session.scalar(
            select(func.count(ProviderConnectionModel.id)).where(
                ProviderConnectionModel.enabled.is_(True)
            )
        ) or 0
        return HealthResponse(
            status="ok",
            queued_operations=queued,
            installed_providers=installed,
            enabled_connections=connections,
        )

    async def _require_usable_installation(self, provider_id: str) -> ProviderInstallationModel | ProviderInstallationDTO:
        installation = await self.installations.get(provider_id)
        if (
            installation is None
            or installation.status != "INSTALLED"
            or not installation.enabled
            or installation.installed_version is None
        ):
            raise ConflictError("provider must be installed and enabled")
        return installation

    def _record_audit(
        self,
        *,
        action: str,
        resource_type: str,
        resource_id: str,
        outcome: str,
        details: dict,
        operation_id: str | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        if self.is_mongo:
            self._pending_audits.append(
                ProviderAuditEventDTO(
                    id=str(uuid.uuid4()),
                    actor=self.actor,
                    action=action,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    operation_id=operation_id,
                    outcome=outcome,
                    details=redact_provider_metadata(details),
                    created_at=now,
                )
            )
        else:
            self.session.add(
                ProviderAuditEventModel(
                    id=str(uuid.uuid4()),
                    actor=self.actor,
                    action=action,
                    resource_type=resource_type,
                    resource_id=resource_id,
                    operation_id=operation_id,
                    outcome=outcome,
                    details=redact_provider_metadata(details),
                    created_at=now,
                )
            )

    @staticmethod
    def _catalog_response(model) -> CatalogEntryResponse:
        return CatalogEntryResponse(
            provider_id=model.provider_id,
            version=model.version,
            display_name=model.display_name,
            protocol_version=model.protocol_version,
            artifact_digest=model.artifact_digest,
            capabilities=model.capabilities,
            configuration_schema=model.configuration_schema,
            secret_fields=model.secret_fields,
        )

    @staticmethod
    def _connection_response(model: ProviderConnectionModel) -> ConnectionResponse:
        return ConnectionResponse(
            connection_id=model.id,
            provider_id=model.provider_id,
            display_name=model.display_name,
            enabled=model.enabled,
            status=model.status,
            parameters=redact_provider_metadata(model.parameters),
            secrets=model.secret_metadata,
            last_tested_at=model.last_tested_at,
            created_at=model.created_at,
            updated_at=model.updated_at,
        )

    @staticmethod
    def _binding_response(model: ProviderBindingModel) -> BindingResponse:
        return BindingResponse(
            capability=model.capability,
            provider_id=model.provider_id,
            connection_id=model.connection_id,
            active=model.active,
            updated_at=model.updated_at,
        )

    @staticmethod
    def _accepted_response(model: ProviderOperationModel) -> OperationAcceptedResponse:
        return OperationAcceptedResponse(
            operation_id=model.id,
            operation_type=model.operation_type,
            status=model.status,
        )

    @staticmethod
    def _operation_response(model: ProviderOperationModel) -> OperationResponse:
        return OperationResponse(
            operation_id=model.id,
            operation_type=model.operation_type,
            status=model.status,
            provider_id=model.provider_id,
            connection_id=model.connection_id,
            target_version=model.target_version,
            result_metadata=redact_provider_metadata(model.result_metadata),
            error_code=model.error_code,
            error_message=model.error_message,
            created_at=model.created_at,
            updated_at=model.updated_at,
            started_at=model.started_at,
            completed_at=model.completed_at,
        )

    @staticmethod
    def _audit_response(model: ProviderAuditEventModel) -> AuditEventResponse:
        return AuditEventResponse(
            event_id=model.id,
            actor=model.actor,
            action=model.action,
            resource_type=model.resource_type,
            resource_id=model.resource_id,
            operation_id=model.operation_id,
            outcome=model.outcome,
            details=redact_provider_metadata(model.details),
            created_at=model.created_at,
        )
