"""Typed boundary between RCA/notification code and installed providers.

The gateway owns binding resolution and provider error normalization.  Callers
never need to know whether an invocation is handled by the in-process test
double, the internal runner protocol, or a provider subprocess.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping, Protocol, TYPE_CHECKING
from k8s_incident_agent.platform_kernel.mongo import open_db

from k8s_incident_agent.providers.contracts import (
    InvocationContext,
    ProviderCapability,
    ProviderError,
    ProviderErrorCode,
    ProviderResult,
)

if TYPE_CHECKING:
    from k8s_incident_agent.rca.evidence import EvidenceBundle


@dataclass(frozen=True)
class ResolvedProviderBinding:
    provider_id: str
    connection_id: str
    enabled: bool = True
    installed: bool = True


class ProviderInvoker(Protocol):
    async def invoke(
        self,
        provider_id: str,
        capability: str,
        operation: str,
        input: Mapping[str, Any],
        context: InvocationContext,
    ) -> ProviderResult[Any]: ...


BindingResolver = Callable[
    [ProviderCapability],
    Awaitable[ResolvedProviderBinding | Mapping[str, Any] | None]
    | ResolvedProviderBinding
    | Mapping[str, Any]
    | None,
]


class ProviderGateway:
    """Invoke one active, bound provider through a stable typed interface."""

    def __init__(
        self,
        *,
        runner: ProviderInvoker,
        binding_resolver: BindingResolver,
    ) -> None:
        self.runner = runner
        self.binding_resolver = binding_resolver

    async def invoke(
        self,
        capability: ProviderCapability | str,
        operation: str,
        input: Mapping[str, Any],
        context: InvocationContext,
    ) -> ProviderResult[Any]:
        try:
            capability_value = (
                capability
                if isinstance(capability, ProviderCapability)
                else ProviderCapability(str(capability))
            )
        except ValueError as exc:
            raise ProviderError(
                provider_id="provider-gateway",
                code=ProviderErrorCode.INVALID_CONFIG,
                message="unsupported provider capability",
                metadata={"capability": str(capability)},
            ) from exc

        if not operation or not operation.strip():
            raise ProviderError(
                provider_id="provider-gateway",
                code=ProviderErrorCode.INVALID_CONFIG,
                message="provider operation must not be empty",
            )
        resolved = self.binding_resolver(capability_value)
        if inspect.isawaitable(resolved):
            resolved = await resolved
        binding = self._binding(resolved, capability_value)
        if not binding.installed:
            raise ProviderError(
                provider_id=binding.provider_id,
                code=ProviderErrorCode.NOT_INSTALLED,
                message="provider is not installed",
                metadata={"connection_id": binding.connection_id},
            )
        if not binding.enabled:
            raise ProviderError(
                provider_id=binding.provider_id,
                code=ProviderErrorCode.DISABLED,
                message="provider binding or connection is disabled",
                metadata={"connection_id": binding.connection_id},
            )

        try:
            result = self.runner.invoke(
                binding.provider_id,
                capability_value.value,
                operation,
                dict(input),
                context,
            )
            if inspect.isawaitable(result):
                result = await result
            if not isinstance(result, ProviderResult):
                raise TypeError("provider runner returned an invalid result")
            return result
        except ProviderError:
            raise
        except TimeoutError as exc:
            raise ProviderError(
                provider_id=binding.provider_id,
                code=ProviderErrorCode.TIMEOUT,
                message="provider invocation timed out",
                retryable=True,
            ) from exc
        except Exception as exc:
            raise ProviderError(
                provider_id=binding.provider_id,
                code=ProviderErrorCode.INTERNAL,
                message="provider invocation failed",
                metadata={"error_type": type(exc).__name__},
            ) from exc

    @staticmethod
    def _binding(
        value: ResolvedProviderBinding | Mapping[str, Any] | None,
        capability: ProviderCapability,
    ) -> ResolvedProviderBinding:
        if value is None:
            raise ProviderError(
                provider_id="provider-gateway",
                code=ProviderErrorCode.NOT_INSTALLED,
                message="no active provider binding exists",
                metadata={"capability": capability.value},
            )
        if isinstance(value, ResolvedProviderBinding):
            return value
        try:
            provider_id = str(value["provider_id"])
            connection_id = str(value["connection_id"])
        except (KeyError, TypeError) as exc:
            raise ProviderError(
                provider_id="provider-gateway",
                code=ProviderErrorCode.INVALID_CONFIG,
                message="provider binding is malformed",
            ) from exc
        if not provider_id or not connection_id:
            raise ProviderError(
                provider_id="provider-gateway",
                code=ProviderErrorCode.INVALID_CONFIG,
                message="provider binding is incomplete",
            )
        return ResolvedProviderBinding(
            provider_id=provider_id,
            connection_id=connection_id,
            enabled=bool(value.get("enabled", True)),
            installed=bool(value.get("installed", True)),
        )


class EvidenceGateway(Protocol):
    """Provider-neutral evidence collection boundary used by RCA."""

    async def collect(self, input: Any, plan: Any) -> "EvidenceBundle": ...


class DatabaseBindingResolver:
    """Resolve only active, enabled bindings from the control plane."""

    def __init__(self, session_factory: Any) -> None:
        self.session_factory = session_factory

    async def __call__(self, capability: ProviderCapability) -> ResolvedProviderBinding | None:
        from k8s_incident_agent.integrations.models import (
            ProviderConnectionModel,
            ProviderInstallationModel,
        )
        from k8s_incident_agent.integrations.repository import BindingRepository

        async with open_db(self.session_factory) as session:
            binding = await BindingRepository(session).get_active(capability.value)
            if binding is None:
                return None
            connection = await session.get(ProviderConnectionModel, binding.connection_id)
            installation = await session.get(ProviderInstallationModel, binding.provider_id)
            if connection is None or installation is None:
                return ResolvedProviderBinding(
                    provider_id=binding.provider_id,
                    connection_id=binding.connection_id,
                    installed=False,
                )
            return ResolvedProviderBinding(
                provider_id=binding.provider_id,
                connection_id=binding.connection_id,
                enabled=bool(binding.active and connection.enabled and installation.enabled),
                installed=installation.status == "INSTALLED",
            )

