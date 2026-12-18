"""Integration marketplace control-plane persistence and HTTP contracts."""

try:
    from k8s_incident_agent.integrations.models import (
        ProviderAuditEventModel,
        ProviderBindingModel,
        ProviderCatalogEntryModel,
        ProviderConnectionModel,
        ProviderInstallationModel,
        ProviderOperationModel,
    )
except ImportError:
    ProviderAuditEventModel = None
    ProviderBindingModel = None
    ProviderCatalogEntryModel = None
    ProviderConnectionModel = None
    ProviderInstallationModel = None
    ProviderOperationModel = None

try:
    from k8s_incident_agent.integrations.service import IntegrationService
except ImportError:
    IntegrationService = None

__all__ = [
    "IntegrationService",
    "ProviderAuditEventModel",
    "ProviderBindingModel",
    "ProviderCatalogEntryModel",
    "ProviderConnectionModel",
    "ProviderInstallationModel",
    "ProviderOperationModel",
]
