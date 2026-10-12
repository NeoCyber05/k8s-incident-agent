"""Integration marketplace control-plane persistence and HTTP contracts."""

try:
    from aiops_its.integrations.models import (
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
    from aiops_its.integrations.service import IntegrationService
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
