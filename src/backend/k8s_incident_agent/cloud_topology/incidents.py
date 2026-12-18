from dataclasses import replace
from datetime import datetime, timezone
from pymongo.asynchronous.database import AsyncDatabase

from k8s_incident_agent.platform_kernel.mongo import open_db
select = or_ = None
AlertRecordModel = IncidentCaseModel = IncidentAlertModel = RcaRunModel = None

from k8s_incident_agent.platform_kernel.mongo import get_mongo_database
from .models import CloudKey, IncidentReference, ProviderBatch, SourceStatus


def match_alert_key(labels, scope, known_services):
    expected = {'environment': scope.environment, 'namespace': scope.namespace}
    if any(labels.get(k) != v for k, v in expected.items()):
        return None
    app = labels.get('application_id') or labels.get('application')
    if app != scope.application_id:
        return None
    source = labels.get('telemetry_source') or labels.get('source_id')
    if source and source != scope.source_id:
        return None
    name = labels.get('service')
    return CloudKey(scope, name) if name in known_services else None


class IncidentCloudReader:
    def __init__(self, session_factory, catalog):
        self.session_factory, self.catalog = session_factory, catalog

    def _labels(self, alert, scope):
        labels = dict(alert.labels or {})
        labels.setdefault('service', alert.service)
        labels.setdefault('environment', alert.environment)
        if self.catalog.routing(scope).get('runtime') == 'local':
            meta = self.catalog.metadata(scope, labels['service'])
            if meta.get('job') == labels.get('job') and meta.get('instance') == labels.get('instance') and meta.get('job'):
                labels.setdefault('application_id', scope.application_id)
                labels.setdefault('namespace', scope.namespace)
                labels.setdefault('telemetry_source', scope.source_id)
        return labels

    async def read(self, scope, service_names):
        try:
            async with open_db(self.session_factory) as db:
                return await self._read_mongo(db, scope, service_names)
        except Exception:
            return ProviderBatch((), (), SourceStatus('incidents', 'unavailable', 'Incident repository could not be read'))

    async def _read_mongo(self, db: AsyncDatabase, scope, service_names):
        alerts_cur = db.alerts.find({
            "environment": scope.environment,
            "service": {"$in": list(service_names)},
        })
        alerts = [d async for d in alerts_cur]
        if not alerts:
            return ProviderBatch((), (), SourceStatus('incidents', 'available', None, datetime.now(timezone.utc)), False)

        alert_map = {a["_id"]: a for a in alerts}
        links_cur = db.incident_alerts.find({"alert_id": {"$in": list(alert_map.keys())}})
        links = [d async for d in links_cur]
        if not links:
            return ProviderBatch((), (), SourceStatus('incidents', 'available', None, datetime.now(timezone.utc)), False)

        inc_ids = list({l["incident_id"] for l in links})
        incs_cur = db.incidents.find({
            "_id": {"$in": inc_ids},
            "status": {"$in": ["OPEN", "RECOVERY_PENDING"]},
        }).sort([("updated_at", -1), ("_id", 1)]).limit(501)
        inc_map = {d["_id"]: d async for d in incs_cur}

        matching = []
        for l in links:
            inc = inc_map.get(l["incident_id"])
            alert = alert_map.get(l["alert_id"])
            if inc is not None and alert is not None:
                labels = dict(alert.get("labels") or {})
                labels.setdefault('service', alert.get("service"))
                labels.setdefault('environment', alert.get("environment"))
                if self.catalog.routing(scope).get('runtime') == 'local':
                    meta = self.catalog.metadata(scope, labels['service'])
                    if meta.get('job') == labels.get('job') and meta.get('instance') == labels.get('instance') and meta.get('job'):
                        labels.setdefault('application_id', scope.application_id)
                        labels.setdefault('namespace', scope.namespace)
                        labels.setdefault('telemetry_source', scope.source_id)
                if match_alert_key(labels, scope, frozenset(service_names)):
                    matching.append((inc, l, alert, labels))

        truncated = len(matching) > 100
        matching = matching[:100]
        alert_ids = [a["_id"] for _, _, a, _ in matching]
        run_by_alert = {}
        if alert_ids:
            runs_cur = db.rca_runs.find({"alert_id": {"$in": alert_ids}}).sort([("analysis_version", -1)]).limit(500)
            async for r in runs_cur:
                run_by_alert.setdefault(r["alert_id"], r["_id"])

        references = {}
        for inc, link, alert, labels in matching:
            key = match_alert_key(labels, scope, frozenset(service_names))
            is_open = inc.get("status") == "OPEN"
            is_unresolved = link.get("resolved_at") is None
            is_firing = alert.get("status") == "FIRING"
            severity = alert.get("severity") if is_open and is_unresolved and is_firing else "unknown"
            ref = IncidentReference(
                inc["_id"], inc.get("title", ""), inc.get("status", "OPEN"), severity, run_by_alert.get(alert["_id"])
            )
            references.setdefault(key, {})[inc["_id"]] = ref

        nodes = tuple(
            replace(n, incidents=tuple(references[n.key].values()))
            for n in self.catalog.nodes(scope)
            if n.key in references
        )
        return ProviderBatch(
            nodes,
            (),
            SourceStatus(
                'incidents',
                'partial' if truncated else 'available',
                'Incident reference budget exceeded' if truncated else None,
                datetime.now(timezone.utc),
            ),
            truncated,
        )
