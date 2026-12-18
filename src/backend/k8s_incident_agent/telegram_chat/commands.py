"""Native command definitions and callback-safe target tokens."""

from __future__ import annotations

import hashlib
import hmac

TELEGRAM_COMMANDS = (
    {"command": "start", "description": "Giới thiệu trợ lý vận hành"},
    {"command": "menu", "description": "Mở trung tâm vận hành"},
    {"command": "targets", "description": "Chọn mục tiêu vận hành"},
    {"command": "incidents", "description": "Xem sự cố đang mở"},
    {"command": "pending", "description": "Xem hành động chờ duyệt"},
    {"command": "its", "description": "Tình trạng ITS: camera, tủ, switch"},
    {"command": "new", "description": "Tạo phiên trao đổi mới"},
    {"command": "help", "description": "Xem hướng dẫn sử dụng"},
)


def target_callback_token(target_id: str) -> str:
    return hashlib.sha256(target_id.encode("utf-8")).hexdigest()[:16]


def matches_target_callback(target_id: str, token: str) -> bool:
    return hmac.compare_digest(target_callback_token(target_id), token)
