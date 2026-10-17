"""Publish incident investigation progress and approval proposals without a chat prompt."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

from pymongo import ReturnDocument
from pydantic import ValidationError

from aiops_its.actions.domain import ActionProposalSource, ActionRisk, TargetRef
from aiops_its.actions.registry import ActionNotRegistered
from aiops_its.agent.tools import build_system_tool_registry
from aiops_its.chat_sessions.proactive_events import append_agent_event_once
from aiops_its.its.topology import load_configured_topology
from aiops_its.platform_kernel.observability import get_logger
from aiops_its.rca.action_mapper import ActionMapper
from aiops_its.rca.evidence import redact_sensitive_text
from aiops_its.telegram_chat.action_integration import build_runtime_action_service

logger = get_logger("aiops_its.chat_sessions.incident_assistant")
_TERMINAL = {"COMPLETED", "FAILED", "INSUFFICIENT_DATA"}


class _IncidentActionService:
    """Keep the existing proposal tools, binding every proposal to its incident."""

    def __init__(self, db: Any, session: dict, incident: dict, run: dict) -> None:
        self.db = db
        self.service = build_runtime_action_service(db)
        self.session_id = session["_id"]
        self.incident_id = incident["_id"]
        self.run = run

    async def propose(self, **kwargs: Any) -> Any:
        if not await _can_propose(self.db, self.session_id, self.incident_id, self.run["alert_id"]):
            raise ValueError("Incident or alert recovered before proposal creation")
        target = kwargs["target"]
        key = f"incident:{self.session_id}:{self.run['_id']}:{kwargs['action_name']}:{target.resource_name}"
        existing = await self.db.action_requests.find_one({"idempotency_key": key})
        if existing is not None:
            request = await self.service.get(existing["_id"])
            await self.service.repository.transition_recorder.record(self.db, request)
            return request
        kwargs.update(
            source=ActionProposalSource.RCA_REPORT,
            source_correlation_ids={
                "session_id": self.session_id,
                "incident_id": self.incident_id,
                "alert_id": self.run["alert_id"],
                "rca_run_id": self.run["_id"],
            },
            idempotency_key=key,
        )
        return await self.service.propose(**kwargs)


async def _can_propose(db: Any, session_id: str, incident_id: str, alert_id: str) -> bool:
    if not await db.chat_sessions.find_one({"_id": session_id, "status": "ACTIVE"}, {"_id": 1}):
        return False
    incident = await db.incidents.find_one({"_id": incident_id, "status": "OPEN"})
    if incident is None:
        return False
    role = (((incident.get("context_snapshot") or {}).get("its") or {}).get("roles") or {}).get(alert_id) or {}
    if role.get("role") == "symptom":
        return False
    alert = await db.alerts.find_one({"_id": alert_id, "status": "FIRING"}, {"_id": 1})
    link = await db.incident_alerts.find_one({"incident_id": incident_id, "alert_id": alert_id, "resolved_at": None})
    return alert is not None and link is not None


class IncidentAssistantPublisher:
    def __init__(self, db: Any, *, tool_registry_factory: Any = None, now_fn: Any = None) -> None:
        self.db = db
        self.tool_registry_factory = tool_registry_factory or build_system_tool_registry
        self.now = now_fn or (lambda: datetime.now(timezone.utc))

    async def process_once(self, limit: int = 10) -> int:
        """Lease a bounded, fair batch; a failed publication remains retryable."""
        changed = 0
        visited: list[str] = []
        for _ in range(max(0, min(limit, 100))):
            now = self.now()
            token = str(uuid4())
            session = await self.db.chat_sessions.find_one_and_update(
                {
                    "kind": "INCIDENT", "status": "ACTIVE", "_id": {"$nin": visited},
                    "$or": [
                        {"incident_assistant_lease_until": None},
                        {"incident_assistant_lease_until": {"$lte": now}},
                    ],
                },
                {"$set": {"incident_assistant_token": token, "incident_assistant_lease_until": now + timedelta(minutes=5)}},
                sort=[("incident_assistant_checked_at", 1), ("_id", 1)],
                return_document=ReturnDocument.AFTER,
            )
            if session is None:
                break
            visited.append(session["_id"])
            try:
                changed += await self._process_session(session)
            except Exception:
                logger.exception("Incident assistant publication failed for session %s", session["_id"])
            finally:
                await self.db.chat_sessions.update_one(
                    {"_id": session["_id"], "incident_assistant_token": token},
                    {"$set": {"incident_assistant_checked_at": self.now(), "incident_assistant_lease_until": None},
                     "$unset": {"incident_assistant_token": ""}},
                )
        return changed

    async def _process_session(self, session: dict) -> int:
        incident = await self.db.incidents.find_one({"_id": session.get("incident_id"), "status": {"$in": ["OPEN", "RECOVERY_PENDING"]}})
        if incident is None:
            return 0
        notice = (
            f"Tôi đã tiếp nhận sự cố **{incident['title']}** và đang theo dõi kết quả điều tra tự động. "
            "Tôi sẽ cập nhật bằng chứng, nguyên nhân và đề xuất xử lý tại đây; mọi hành động thay đổi hệ thống đều cần bạn phê duyệt."
        )
        count = int(await self._message(session, "incident:received", notice))
        cursor = await self.db.incident_alerts.aggregate([
            {"$match": {"incident_id": incident["_id"]}},
            {"$lookup": {"from": "rca_runs", "let": {"alert": "$alert_id", "attached": "$attached_at"}, "pipeline": [
                {"$match": {"$expr": {"$and": [
                    {"$eq": ["$alert_id", "$$alert"]}, {"$gte": ["$started_at", "$$attached"]},
                ]}}},
                {"$sort": {"analysis_version": -1, "started_at": -1, "_id": -1}},
                {"$limit": 1},
            ], "as": "run"}},
            {"$unwind": "$run"},
            {"$sort": {"run.started_at": -1, "run._id": -1}},
            {"$limit": 1},
        ])
        linked = await cursor.to_list(length=1)
        if not linked or linked[0]["run"]["state"] not in _TERMINAL:
            return count
        run = linked[0]["run"]
        report = run.get("report") or {}
        content = await self._report_content(run, report)
        count += int(await self._message(session, f"rca:{run['_id']}", content, run["_id"]))
        if session.get("incident_assistant_action_run_id") == run["_id"]:
            return count
        # Proposals still need human approval, so missing data no longer blocks them;
        # _propose only drops HIGH-risk actions while evidence is incomplete.
        if run["state"] != "COMPLETED" or not report:
            return count
        if not await _can_propose(self.db, session["_id"], incident["_id"], run["alert_id"]):
            return count
        alert = await self.db.alerts.find_one({"_id": run["alert_id"]})
        service = _IncidentActionService(self.db, session, incident, run)
        complete = await self._propose(alert, service, report)
        if complete:
            await self.db.chat_sessions.update_one(
                {"_id": session["_id"], "incident_assistant_token": session["incident_assistant_token"]},
                {"$set": {"incident_assistant_action_run_id": run["_id"]}},
            )
        return count

    async def _message(self, session: dict, key: str, content: str, run_id: str | None = None) -> bool:
        return await append_agent_event_once(
            self.db, session_id=session["_id"], event_key=key, event_type="agent_message",
            payload={"content": content, "proactive": True}, content=content, run_id=run_id, now=self.now(),
        )

    async def _report_content(self, run: dict, report: dict) -> str:
        lines = ["**Kết quả điều tra tự động**", report.get("summary") or "Chưa có kết luận nguyên nhân."]
        if run["state"] != "COMPLETED":
            lines.append("Điều tra chưa hoàn tất hoặc chưa đủ bằng chứng; tôi chưa đề xuất hành động thay đổi hệ thống.")
            if run.get("error_code"):
                lines.append(f"Trạng thái điều tra: {run['error_code']}")
        evidence = self.db.rca_evidence.find({"run_id": run["_id"]}).limit(5)
        excerpts = [f"- [{doc['_id']}] {doc.get('redacted_excerpt') or doc.get('type', '')}" async for doc in evidence]
        if excerpts:
            lines.extend(["**Bằng chứng**", *excerpts])
        for cause in report.get("root_causes", [])[:5]:
            if isinstance(cause, dict):
                lines.append(f"- **{cause.get('title') or 'Nguyên nhân nghi vấn'}**: {cause.get('explanation') or ''}")
                if cause.get("evidence_ids"):
                    lines.append(f"Bằng chứng tham chiếu: {', '.join(map(str, cause['evidence_ids']))}")
        actions = [str(a.get("action") or a.get("reason") or "") for a in report.get("suggested_actions", [])[:5] if isinstance(a, dict)]
        if any(actions):
            lines.extend(["**Hướng xử lý đề xuất**", *[f"- {a}" for a in actions if a]])
        missing = report.get("missing_data") or ([] if run["state"] == "COMPLETED" else ["Cần thu thập hoặc kiểm tra lại dữ liệu đo lường và nhật ký trước khi xử lý."])
        if missing:
            lines.extend(["**Bằng chứng còn thiếu**", *[f"- {item}" for item in missing[:10]]])
        lines.append("Đề xuất có thể thực hiện sẽ xuất hiện dưới dạng yêu cầu phê duyệt; tôi không tự thực thi.")
        return redact_sensitive_text("\n\n".join(lines))

    async def _propose(self, alert: dict, service: _IncidentActionService, report: dict) -> bool:
        if str((alert.get("labels") or {}).get("domain", "")).lower() == "its":
            topology = load_configured_topology()
            node = topology.node_for_labels(alert.get("labels") or {})
            if node is None:
                return True
            registry = self.tool_registry_factory(action_service=service)
            result = await registry.execute("locate_its_upstream_failure", node_id=node.id)
            if result.status != "success":
                return False
            recommendation = (result.data or {}).get("recommended_action")
            if not recommendation:
                return True
            tool = registry.get(recommendation.get("tool"))
            if tool is None or tool.name not in {"its_reset_poe_port", "its_reboot_device", "its_create_field_work_order"}:
                return True
            args = {key: value for key, value in recommendation.items() if key in tool.args_schema.model_fields}
            field = "summary" if tool.name == "its_create_field_work_order" else "reason"
            args[field] = redact_sensitive_text(result.summary)[:512]
            proposed = await tool.safe_execute(**args)
            return proposed.status != "error"
        labels = alert.get("labels") or {}
        mapper = ActionMapper(service.service.registry)
        context = {"namespace": labels.get("namespace"), "workload": labels.get("service")}
        for suggestion in report.get("suggested_actions", [])[:5]:
            if not isinstance(suggestion, dict):
                continue
            if not suggestion.get("executable_action") and isinstance(suggestion.get("tool"), dict):
                suggestion = mapper.map(suggestion, context)
            action = suggestion.get("executable_action")
            if not isinstance(action, dict) or str(action.get("name", "")).startswith("its_"):
                continue
            target = action.get("target")
            if not isinstance(target, dict) or not all(isinstance(target.get(key), str) and target[key].strip() and target[key] != "unknown" for key in ("cluster", "namespace", "resource_kind", "resource_name")):
                continue
            try:
                definition = service.service.registry.get(action["name"], action.get("version") or "1")
                arguments = definition.arguments_schema.model_validate(action.get("arguments") or {}).model_dump()
                reference = TargetRef.model_validate(target)
            except (KeyError, ActionNotRegistered, ValidationError):
                continue
            if definition.risk == ActionRisk.HIGH and report.get("missing_data"):
                continue
            await service.propose(
                action_name=definition.name, action_version=definition.version,
                target=reference, arguments=arguments,
                reason=redact_sensitive_text(str(suggestion.get("reason") or suggestion.get("action") or report["summary"]))[:512],
            )
        return True
