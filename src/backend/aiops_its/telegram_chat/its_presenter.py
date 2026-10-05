"""Pure Telegram presenters for the ITS field view of the Guided Command Center."""

from __future__ import annotations

from dataclasses import dataclass, field
import html
from typing import Any, Mapping, Sequence

from aiops_its.telegram_chat.menu_presenter import TelegramView

HEALTH_ICON = {"online": "🟢", "degraded": "🟡", "critical": "🟠", "offline": "🔴", "unknown": "⚪"}
_HEALTH_RANK = {"online": 0, "unknown": 1, "degraded": 2, "critical": 3, "offline": 4}
KIND_LABEL = {"cabinet": "tủ kỹ thuật", "switch": "switch PoE", "uplink": "uplink", "device": "thiết bị"}
MAX_NODE_BUTTONS = 6

ITS_MENU_CALLBACK = "menu:its"
ITS_NODE_CALLBACK_PREFIX = "nav:its:"
ITS_ASK_CALLBACK_PREFIX = "nav:itsask:"


@dataclass(frozen=True)
class ItsSiteRow:
    site_id: str
    name: str
    devices_online: int
    devices_total: int
    health: str


@dataclass(frozen=True)
class ItsNodeRow:
    node_id: str
    kind: str
    site_name: str
    health: str
    reasons: Sequence[str] = field(default_factory=tuple)
    label: str | None = None


def worst_health(values: Sequence[str]) -> str:
    return max(values, key=lambda value: _HEALTH_RANK.get(value, 1), default="unknown")


def _node_label(node: ItsNodeRow) -> str:
    return node.label or KIND_LABEL.get(node.kind, node.kind)


def _back_row() -> list[dict[str, str]]:
    return [
        {"text": "🔄 Làm mới", "callback_data": ITS_MENU_CALLBACK},
        {"text": "« Quay lại", "callback_data": "menu:center"},
    ]


def render_its_overview(
    *,
    available: bool,
    sites: Sequence[ItsSiteRow],
    problems: Sequence[ItsNodeRow],
    incidents: Sequence[Mapping[str, Any]],
) -> TelegramView:
    """Field summary: per-intersection health, open ITS incidents, failing nodes."""
    lines = ["📡 <b>Tình trạng ITS</b>", ""]
    if not available:
        lines.append("⚠️ Không đọc được telemetry thiết bị (Prometheus/collector). Trạng thái thiết bị chưa xác định.")
    for site in sites:
        lines.append(
            f"{HEALTH_ICON.get(site.health, '⚪')} <b>{html.escape(site.name)}</b> · "
            f"{site.devices_online}/{site.devices_total} thiết bị hoạt động"
        )

    lines.append("")
    if incidents:
        lines.append(f"🚨 Sự cố ITS đang mở: <b>{len(incidents)}</b>")
        for incident in incidents[:3]:
            roots = ", ".join(incident.get("root_nodes") or []) or "?"
            devices = len(((incident.get("blast_radius") or {}).get("devices")) or [])
            lines.append(
                f"  • {html.escape(str(incident.get('title') or incident.get('incident_id')))}"
                f" — gốc <code>{html.escape(roots)}</code> · ảnh hưởng {devices} thiết bị"
            )
    else:
        lines.append("✅ Không có sự cố ITS đang mở.")

    if problems:
        lines.append("")
        lines.append("⚠️ <b>Nút đang lỗi</b> (bấm để agent truy vết nguyên nhân):")
        for node in problems[:10]:
            reason = f" — {html.escape('; '.join(node.reasons))}" if node.reasons else ""
            lines.append(
                f"  {HEALTH_ICON.get(node.health, '⚪')} <code>{html.escape(node.node_id)}</code>"
                f" ({html.escape(_node_label(node))}, {html.escape(node.site_name)}){reason}"
            )
    elif available:
        lines.append("Mọi tủ, switch, uplink và thiết bị đều hoạt động bình thường.")

    keyboard: list[list[dict[str, str]]] = []
    buttons = [
        {
            "text": f"{HEALTH_ICON.get(node.health, '⚪')} {node.node_id}",
            "callback_data": f"{ITS_NODE_CALLBACK_PREFIX}{node.node_id}",
        }
        for node in problems[:MAX_NODE_BUTTONS]
    ]
    for index in range(0, len(buttons), 3):
        keyboard.append(buttons[index : index + 3])
    keyboard.append(_back_row())
    return TelegramView(text="\n".join(lines), reply_markup={"inline_keyboard": keyboard})


def _recommendation(action: Mapping[str, Any] | None) -> str | None:
    if not action:
        return None
    if action.get("tool") == "its_reset_poe_port":
        where = (
            f"cổng {action['switch_port']} của switch {action['switch_id']}"
            if action.get("switch_id") and action.get("switch_port")
            else "cổng PoE"
        )
        return f"Reset {where} cho {action.get('device_id')} (cần phê duyệt)"
    category = f" ({action['category']})" if action.get("category") else ""
    return f"Phiếu sửa chữa cho {action.get('node_id')}{category}"


def render_its_node(node: ItsNodeRow, assessment: Mapping[str, Any]) -> TelegramView:
    """The agent's topology verdict for one node, with a button to ask the AI."""
    lines = [
        f"🔎 <b>{html.escape(node.node_id)}</b> · {html.escape(_node_label(node))} · {html.escape(node.site_name)}",
        f"Trạng thái: {HEALTH_ICON.get(node.health, '⚪')} {html.escape(node.health)}"
        + (f" — {html.escape('; '.join(node.reasons))}" if node.reasons else ""),
        "",
        "🧭 <b>Agent truy vết topology</b>",
    ]
    if not assessment.get("available"):
        lines.append("Không truy vết được: telemetry thiết bị không khả dụng.")
    elif not assessment.get("suspected_root"):
        lines.append(f"Không thấy lỗi trên đường phụ thuộc của {html.escape(node.node_id)}.")
    else:
        root = assessment["suspected_root"]
        role = (
            "chính thiết bị này"
            if root.get("node_id") == node.node_id
            else f"{html.escape(node.node_id)} chỉ là triệu chứng"
        )
        lines.append(
            f"Patient-0: <code>{html.escape(str(root.get('node_id')))}</code> "
            f"({html.escape(str(root.get('reason')))}) — {role}"
        )
        healthy = assessment.get("healthy_upstream") or []
        if healthy:
            lines.append(f"Phía trên vẫn tốt: {html.escape(', '.join(healthy))}")
        devices = list(((assessment.get("blast_radius") or {}).get("devices")) or [])
        if devices:
            lines.append(f"Vùng ảnh hưởng: {len(devices)} thiết bị ({html.escape(', '.join(devices[:8]))})")
        recommendation = _recommendation(assessment.get("recommended_action"))
        if recommendation:
            lines.append(f"Đề xuất: {html.escape(recommendation)}")

    keyboard = [
        [{"text": "🤖 Hỏi AI & đề xuất xử lý", "callback_data": f"{ITS_ASK_CALLBACK_PREFIX}{node.node_id}"}],
        [{"text": "« Tình trạng ITS", "callback_data": ITS_MENU_CALLBACK}],
    ]
    return TelegramView(text="\n".join(lines), reply_markup={"inline_keyboard": keyboard})


def its_question_for(node_id: str) -> str:
    """Operator question the "ask AI" button sends to the chat graph."""
    return f"Tại sao {node_id} đang lỗi? Xác định nguyên nhân gốc và đề xuất xử lý."
