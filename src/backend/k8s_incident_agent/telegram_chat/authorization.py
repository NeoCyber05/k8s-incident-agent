"""Authorization boundaries for Telegram operator actions."""

from __future__ import annotations

from collections.abc import Set


class TelegramOperatorAuthorizer:
    """Authorizes Telegram users for action approvals.

    Authority is strictly determined by configured approver IDs.
    Does not infer authority from usernames, admin status, chat membership,
    or general allowed-user status.
    """

    def __init__(self, approver_user_ids: Set[int] | frozenset[int]) -> None:
        self._approver_user_ids = frozenset(approver_user_ids)

    @property
    def approver_user_ids(self) -> frozenset[int]:
        return self._approver_user_ids

    def can_approve(self, user_id: int) -> bool:
        return user_id in self._approver_user_ids

    def actor_id(self, user_id: int) -> str:
        return f"telegram:{user_id}"
