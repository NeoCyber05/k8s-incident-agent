import pytest
from pydantic import ValidationError

from k8s_incident_agent.platform_kernel.config import Settings


def test_telegram_allowlists_accept_numeric_ids_and_reject_invalid_entries():
    configured = Settings(
        _env_file=None,
        TELEGRAM_ALLOWED_CHAT_IDS="123,-100456",
        TELEGRAM_ALLOWED_USER_IDS="789",
    )
    assert configured.telegram_allowed_chat_ids == frozenset({123, -100456})
    assert configured.telegram_allowed_user_ids == frozenset({789})

    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_ALLOWED_CHAT_IDS="123,not-an-id")


def test_telegram_webhook_secret_and_worker_limits_fail_fast():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_WEBHOOK_SECRET="secret with spaces")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_CHAT_MAX_ATTEMPTS=0)


def test_telegram_approver_ids_are_separate_from_chat_ids():
    configured = Settings(
        _env_file=None,
        TELEGRAM_ALLOWED_CHAT_IDS="2001",
        TELEGRAM_ALLOWED_USER_IDS="3001,3002",
        TELEGRAM_ACTION_APPROVER_USER_IDS="3002",
    )
    assert configured.telegram_action_approver_user_ids == frozenset({3002})


def test_telegram_action_card_and_worker_bounds():
    configured = Settings(
        _env_file=None,
        TELEGRAM_ACTION_CARD_LEASE_SECONDS=120,
        TELEGRAM_ACTION_CARD_POLL_INTERVAL_SECONDS=2.5,
        TELEGRAM_ACTION_CARD_MAX_ATTEMPTS=10,
        TELEGRAM_WORKER_METRICS_PORT=9103,
    )
    assert configured.TELEGRAM_ACTION_CARD_LEASE_SECONDS == 120
    assert configured.TELEGRAM_ACTION_CARD_POLL_INTERVAL_SECONDS == 2.5
    assert configured.TELEGRAM_ACTION_CARD_MAX_ATTEMPTS == 10
    assert configured.TELEGRAM_WORKER_METRICS_PORT == 9103

    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_ACTION_APPROVER_USER_IDS="not-a-number")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_ACTION_CARD_LEASE_SECONDS=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_ACTION_CARD_LEASE_SECONDS=3601)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_ACTION_CARD_POLL_INTERVAL_SECONDS=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_ACTION_CARD_POLL_INTERVAL_SECONDS=61)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_ACTION_CARD_MAX_ATTEMPTS=0)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_ACTION_CARD_MAX_ATTEMPTS=21)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_WORKER_METRICS_PORT=1023)
    with pytest.raises(ValidationError):
        Settings(_env_file=None, TELEGRAM_WORKER_METRICS_PORT=65536)

