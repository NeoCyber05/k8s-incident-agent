from dataclasses import replace
from pathlib import Path
from datetime import datetime
import yaml

from .models import CloudScope, CloudKey, CloudNode, CloudEdge, ProviderBatch, SourceStatus

RELATIONS = {'calls', 'depends_on', 'runs_on', 'redundant_with', 'observes'}


class CloudCatalog:
    def __init__(self, services, topology, application_catalog=None):
        self.applications = services.get('applications', {})
        self.topology = topology
        self.application_catalog = application_catalog
        self._scopes = []
        self._services = {}
        self._routing = {}
        descriptors = {a.application_id: a for a in application_catalog.list_applications()} if application_catalog else {}
        for app_id, app in self.applications.items():
            descriptor = descriptors.get(app_id)
            for env, env_data in app.get('environments', {}).items():
                for ns in env_data.get('namespaces', []):
                    binding = topology.get('scopes', {}).get(app_id, {}).get('environments', {}).get(env, {}).get(ns, {})
                    supported = bool(descriptor and descriptor.namespace == ns and descriptor.enabled)
                    source = binding.get('source_id') or (descriptor.telemetry_source if supported else 'unavailable')
                    scope = CloudScope(app_id, env, ns, source)
                    self._scopes.append(scope)
                    endpoint = application_catalog.telemetry_sources.get(source).trace_endpoints.get(ns) if supported else None
                    self._routing[scope] = dict(binding) if binding else {'runtime': 'aiopslab' if supported else 'unavailable', 'calls_provider': endpoint.backend if endpoint else 'unavailable'}
                    items = {name: dict(data or {}) for name, data in app.get('services', {}).items()}
                    if supported:
                        for service in descriptor.services:
                            entry = items.setdefault(service.service_id, {})
                            entry['aliases'] = list(set(entry.get('aliases', []) + list(service.aliases)))
                    self._services[scope] = items
        for app_id, relations in topology.get('relations', {}).items():
            scopes = [s for s in self._scopes if s.application_id == app_id]
            if not scopes:
                raise ValueError(f'unknown relation application {app_id}')
            for edge in relations:
                if edge.get('relation') not in RELATIONS or not edge.get('evidence_ref'):
                    raise ValueError('typed relations require evidence')
                for scope in scopes:
                    if edge.get('source') not in self._services[scope] or edge.get('target') not in self._services[scope]:
                        raise ValueError('dangling configured relation')
        for link in topology.get('field_links', []):
            if link.get('relation') not in ('observes', 'depends_on') or not link.get('evidence_ref') or not link.get('node_id'):
                raise ValueError('invalid field link')
            scope = self.resolve_scope(link['application_id'], link['environment'], link['namespace'])
            if link.get('service') not in self._services[scope]:
                raise ValueError('unknown field observer')

    @classmethod
    def from_files(cls, service_path: Path, topology_path: Path, application_catalog=None):
        services = yaml.safe_load(Path(service_path).read_text(encoding='utf-8'))
        topology = yaml.safe_load(Path(topology_path).read_text(encoding='utf-8'))
        if not isinstance(services, dict) or not isinstance(topology, dict):
            raise ValueError('cloud catalog must be a mapping')
        return cls(services, topology, application_catalog)

    def list_scopes(self):
        return tuple(sorted(self._scopes))

    def resolve_scope(self, application_id, environment, namespace):
        if application_id not in self.applications:
            raise KeyError(application_id)
        for s in self._scopes:
            if (s.application_id, s.environment, s.namespace) == (application_id, environment, namespace):
                return s
        raise ValueError('environment/namespace is not in application scope')

    def routing(self, scope):
        return dict(self._routing[scope])

    def metadata(self, scope, name):
        return dict(self._services[scope].get(name, {}).get('cloud', {}))

    def resolve_name(self, scope, name):
        candidate = name.strip().casefold()
        matches = [n for n, d in self._services[scope].items() if candidate in {n.casefold(), *(a.casefold() for a in d.get('aliases', []))}]
        return matches[0] if len(matches) == 1 else None

    def nodes(self, scope):
        return tuple(CloudNode(CloudKey(scope, name), data.get('kind', 'service'), data.get('cloud', {}).get('display_name', name)) for name, data in sorted(self._services[scope].items()))

    async def collect(self, scope, start: datetime, end: datetime):
        edges = tuple(CloudEdge(CloudKey(scope, e['source']), CloudKey(scope, e['target']), e['relation'], 'configured', 'catalog', None, 'configured', bool(e.get('propagates_failure', False)), False, (e['evidence_ref'],), {}) for e in self.topology.get('relations', {}).get(scope.application_id, []))
        return ProviderBatch(self.nodes(scope), edges, SourceStatus('catalog', 'available', observed_at=None))


def load_cloud_catalog():
    from aiops_its.lab.application_catalog import load_configured_application_catalog
    root = Path(__file__).resolve().parents[4] / 'config'
    return CloudCatalog.from_files(root / 'service_catalog.yaml', root / 'cloud_topology.yaml', load_configured_application_catalog())
