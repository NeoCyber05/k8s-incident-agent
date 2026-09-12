import pytest
from pydantic import ValidationError

from aiops_its.platform_kernel.config import Settings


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
