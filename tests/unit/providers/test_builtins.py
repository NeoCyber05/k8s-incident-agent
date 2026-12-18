from k8s_incident_agent.providers.builtins import BUILTIN_PROVIDER_IDS, builtin_manifests
from k8s_incident_agent.providers.contracts import ProviderCapability


def test_builtin_catalogue_covers_all_v1_provider_capabilities():
    manifests = {manifest.provider_id: manifest for manifest in builtin_manifests()}

    assert tuple(manifests) == BUILTIN_PROVIDER_IDS
    assert ProviderCapability.METRICS_QUERY_RANGE in manifests["prometheus"].capabilities
    assert ProviderCapability.LOGS_QUERY_RANGE in manifests["loki"].capabilities
    assert ProviderCapability.NOTIFY_TELEGRAM_SEND in manifests["telegram"].capabilities
    assert ProviderCapability.NOTIFY_ONCALL_SEND in manifests["oncall-webhook"].capabilities
    assert manifests["telegram"].secret_fields == frozenset({"bot_token"})
