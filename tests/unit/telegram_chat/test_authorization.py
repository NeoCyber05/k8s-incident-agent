from __future__ import annotations

from k8s_incident_agent.telegram_chat.authorization import TelegramOperatorAuthorizer


def test_allowed_chat_user_is_not_automatically_an_approver():
    authorizer = TelegramOperatorAuthorizer(approver_user_ids=frozenset({3002}))
    assert authorizer.can_approve(3001) is False
    assert authorizer.can_approve(3002) is True
    assert authorizer.actor_id(3002) == "telegram:3002"


def test_authorizer_handles_empty_approvers():
    authorizer = TelegramOperatorAuthorizer(approver_user_ids=frozenset())
    assert authorizer.can_approve(3001) is False
    assert authorizer.can_approve(3002) is False
    assert authorizer.actor_id(3001) == "telegram:3001"
