"""Resolve one credential-bearing LLM connection for a single invocation run."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.llm.contracts import LlmExecutionSnapshot, LlmPurpose, LlmSelection, ResolvedLlm
from k8s_incident_agent.llm.models import LLM_SETTINGS_ROW_ID, LlmBindingModel, LlmConnectionModel, LlmSettingsModel
from k8s_incident_agent.llm.repository import LlmConnectionDTO, LlmRepository
from k8s_incident_agent.llm.runtime import LlmConnection, environment_connection
from k8s_incident_agent.llm.secrets import decrypt_api_key
from k8s_incident_agent.platform_kernel.errors import DomainError, NotFoundError

LEGACY_CONNECTION_ID = "00000000-0000-4000-8000-000000000001"
_NAMES = {"assistant": "Trợ lý AI", "rca": "RCA", "agent": "Agent", "default": "Mặc định"}


async def resolve_llm_for_purpose(
    purpose: LlmPurpose,
    *,
    session_selection: LlmSelection | dict | None = None,
    session_revision: int | None = None,
    db: Any | None = None,
) -> ResolvedLlm:
    """Resolve selection -> purpose binding -> default -> legacy row -> environment."""
    if db is None:
        from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
        db = get_mongo_database()

    return await _resolve_with_repo(
        purpose,
        repo=LlmRepository(db),
        session_selection=session_selection,
        session_revision=session_revision,
    )


async def _resolve_with_repo(
    purpose: LlmPurpose,
    *,
    repo: LlmRepository,
    session_selection: LlmSelection | dict | None = None,
    session_revision: int | None = None,
) -> ResolvedLlm:
    if session_selection is not None and purpose == "assistant":
        selection = session_selection if isinstance(session_selection, LlmSelection) else LlmSelection.model_validate(session_selection)
        profile = await repo.get_connection(selection.connection_id)
        if profile is None:
            raise NotFoundError("Kết nối AI được chọn không còn tồn tại")
        resolved = _from_profile(profile, selection.model, purpose, "session")
        return _with_session_revision(resolved, session_revision)

    purpose_binding = await repo.get_binding(purpose)
    if purpose_binding and purpose_binding.connection_id:
        profile = await repo.get_connection(purpose_binding.connection_id)
        if profile is None:
            raise DomainError(f"Kết nối cho chức năng {purpose} không còn tồn tại", 503)
        source = "legacy" if profile.id == LEGACY_CONNECTION_ID else "purpose"
        return _from_profile(profile, purpose_binding.model, purpose, source, purpose_binding.revision)

    if purpose != "default":
        default_binding = await repo.get_binding("default")
        if default_binding and default_binding.connection_id:
            profile = await repo.get_connection(default_binding.connection_id)
            if profile is None:
                raise DomainError("Kết nối mặc định không còn tồn tại", 503)
            source = "legacy" if profile.id == LEGACY_CONNECTION_ID else "default"
            return _from_profile(profile, default_binding.model, purpose, source, default_binding.revision)

    legacy = await repo.get_settings()
    if legacy is not None:
        try:
            key = decrypt_api_key(legacy.encrypted_api_key) if legacy.encrypted_api_key else None
        except Exception as exc:
            raise DomainError("Không thể giải mã khóa của cấu hình LLM cũ", 503) from exc
        connection = LlmConnection(
            provider=legacy.provider, model=legacy.model, api_key=key,
            base_url=legacy.base_url, timeout_seconds=float(legacy.timeout_seconds), source="database",
        )
        return _snapshot(connection, purpose, "legacy", None, int(legacy.revision), None, "AI Gateway")

    connection = environment_connection()
    return _snapshot(connection, purpose, "environment", None, None, None, "Môi trường")



def _with_session_revision(resolved: ResolvedLlm, revision: int | None) -> ResolvedLlm:
    if revision is None:
        return resolved
    return ResolvedLlm(
        connection=resolved.connection,
        snapshot=resolved.snapshot.model_copy(update={"session_revision": revision}),
    )


def _from_profile(
    profile: LlmConnectionModel | LlmConnectionDTO,
    model: str | None,
    purpose: LlmPurpose,
    source: Literal["session", "purpose", "default", "legacy"],
    binding_revision: int | None = None,
) -> ResolvedLlm:
    if not profile.enabled:
        raise DomainError("Kết nối AI được chọn đang bị tắt", 409)
    if not profile.encrypted_api_key:
        raise DomainError("Kết nối AI chưa có API key", 409)
    try:
        key = decrypt_api_key(profile.encrypted_api_key)
    except Exception as exc:
        raise DomainError("Không thể giải mã API key của kết nối AI", 503) from exc
    connection = LlmConnection(
        provider=profile.provider, model=model or profile.model, api_key=key,
        base_url=profile.base_url, timeout_seconds=float(profile.timeout_seconds), source="database",
    )
    return _snapshot(connection, purpose, source, profile.id, int(profile.revision), binding_revision, profile.name)


def _snapshot(
    connection: LlmConnection,
    purpose: LlmPurpose,
    source: Literal["session", "purpose", "default", "legacy", "environment"],
    connection_id: str | None,
    connection_revision: int | None,
    binding_revision: int | None,
    connection_name: str,
) -> ResolvedLlm:
    snapshot = LlmExecutionSnapshot(
        purpose=purpose,
        connection_id=connection_id,
        connection_name=connection_name or _NAMES[purpose],
        provider=connection.provider,
        requested_model=connection.model,
        selection_source=source,
        connection_revision=connection_revision,
        binding_revision=binding_revision,
        resolved_at=datetime.now(timezone.utc),
        invocation_status="not_called",
    )
    return ResolvedLlm(connection, snapshot)
