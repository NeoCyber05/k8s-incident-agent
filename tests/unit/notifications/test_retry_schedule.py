from datetime import datetime, timedelta, timezone
import pytest

from k8s_incident_agent.notifications.domain import (
    NotificationAttempt,
    NotificationChannel,
    NotificationPhase,
    NotificationState,
    compute_retry_at,
    compute_scheduled_retry,
    telegram_retry_after,
)
from k8s_incident_agent.notifications.service import sanitize_error
from k8s_incident_agent.platform_kernel.config import settings


@pytest.fixture
def fixed_now():
    return datetime(2026, 9, 13, 12, 0, 0, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# 1. Table-driven tests for compute_retry_at (Capped Exponential Backoff)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "attempt, base, cap, jitter, expected_delay",
    [
        (1, 2.0, 60.0, 0.0, 2.0),
        (2, 2.0, 60.0, 0.0, 4.0),
        (3, 2.0, 60.0, 0.0, 8.0),
        (4, 2.0, 60.0, 0.0, 16.0),
        (5, 2.0, 60.0, 0.0, 32.0),
        (6, 2.0, 60.0, 0.0, 60.0),  # 2 * 2^5 = 64 -> capped at 60.0
        (7, 2.0, 60.0, 0.0, 60.0),  # capped at 60.0
        (0, 2.0, 60.0, 0.0, 2.0),   # max(0, 0-1) = 0 -> 2.0
        (-1, 2.0, 60.0, 0.0, 2.0),  # max(0, -1-1) = 0 -> 2.0
        # Custom base and cap
        (1, 5.0, 30.0, 0.0, 5.0),
        (2, 5.0, 30.0, 0.0, 10.0),
        (3, 5.0, 30.0, 0.0, 20.0),
        (4, 5.0, 30.0, 0.0, 30.0),  # 5 * 2^3 = 40 -> capped at 30.0
        # Jitter effects
        (1, 2.0, 60.0, 1.5, 3.5),
        (1, 2.0, 60.0, -0.5, 1.5),
        (1, 2.0, 60.0, -5.0, 0.0),  # Non-negative lower bound
    ],
)
def test_compute_retry_at_table(fixed_now, attempt, base, cap, jitter, expected_delay):
    expected_dt = fixed_now + timedelta(seconds=expected_delay)
    result = compute_retry_at(fixed_now, attempt=attempt, base=base, cap=cap, jitter=jitter)
    assert result == expected_dt


def test_compute_retry_at_spec_examples(fixed_now):
    """Verify exact examples specified in the architecture document."""
    assert compute_retry_at(fixed_now, attempt=1, base=2, cap=60, jitter=0) == fixed_now + timedelta(seconds=2)
    assert compute_retry_at(fixed_now, attempt=6, base=2, cap=60, jitter=0) == fixed_now + timedelta(seconds=60)


# ---------------------------------------------------------------------------
# 2. Tests for telegram_retry_after
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "retry_after_seconds, expected_seconds",
    [
        (17.0, 17.0),
        (0.0, 0.0),
        (120.5, 120.5),
        (-5.0, 0.0),  # non-negative
    ],
)
def test_telegram_retry_after(fixed_now, retry_after_seconds, expected_seconds):
    expected_dt = fixed_now + timedelta(seconds=expected_seconds)
    assert telegram_retry_after(fixed_now, retry_after_seconds) == expected_dt


def test_telegram_retry_after_spec_example(fixed_now):
    assert telegram_retry_after(fixed_now, 17) == fixed_now + timedelta(seconds=17)


# ---------------------------------------------------------------------------
# 3. Tests for compute_scheduled_retry (Provider override vs. calculated)
# ---------------------------------------------------------------------------


def test_compute_scheduled_retry_no_provider_override(fixed_now):
    """When retry_after is None, use calculated exponential backoff."""
    res = compute_scheduled_retry(fixed_now, attempt=1, retry_after=None, base=2.0, cap=60.0, jitter=0.0)
    assert res == fixed_now + timedelta(seconds=2.0)


def test_compute_scheduled_retry_provider_longer_wins(fixed_now):
    """Provider retry_after wins when it is longer than the calculated delay."""
    # attempt 1 has calculated delay = 2s, but provider asks for 17s
    res = compute_scheduled_retry(fixed_now, attempt=1, retry_after=17.0, base=2.0, cap=60.0, jitter=0.0)
    assert res == fixed_now + timedelta(seconds=17.0)


def test_compute_scheduled_retry_calculated_longer_wins(fixed_now):
    """Calculated delay wins when provider retry_after is shorter."""
    # attempt 3 has calculated delay = 8s, provider asks for 3s -> 8s wins
    res = compute_scheduled_retry(fixed_now, attempt=3, retry_after=3.0, base=2.0, cap=60.0, jitter=0.0)
    assert res == fixed_now + timedelta(seconds=8.0)


def test_compute_scheduled_retry_with_jitter(fixed_now):
    """Calculated delay with jitter is compared against provider retry_after."""
    # attempt 1: base 2.0 + jitter 5.0 = 7.0s vs provider 4.0s -> 7.0s wins
    res = compute_scheduled_retry(fixed_now, attempt=1, retry_after=4.0, base=2.0, cap=60.0, jitter=5.0)
    assert res == fixed_now + timedelta(seconds=7.0)

    # attempt 1: base 2.0 + jitter 1.0 = 3.0s vs provider 10.0s -> 10.0s wins
    res = compute_scheduled_retry(fixed_now, attempt=1, retry_after=10.0, base=2.0, cap=60.0, jitter=1.0)
    assert res == fixed_now + timedelta(seconds=10.0)


# ---------------------------------------------------------------------------
# 4. Domain entity NotificationAttempt.mark_retrying
# ---------------------------------------------------------------------------


def test_notification_attempt_mark_retrying(fixed_now):
    attempt = NotificationAttempt(
        id="attempt-test-1",
        channel=NotificationChannel.TELEGRAM,
        alert_id="alert-1",
        run_id="run-1",
        dedup_key="TELEGRAM:alert-1:run-1:INITIAL:1:v1",
        state=NotificationState.SENDING,
        attempt=1,
        claim_token="token-abc",
        claimed_by="worker-1",
        claimed_at=fixed_now - timedelta(seconds=5),
        lease_expires_at=fixed_now + timedelta(seconds=55),
    )

    next_available = fixed_now + timedelta(seconds=8)
    attempt.mark_retrying("503 Service Unavailable", available_at=next_available)

    assert attempt.state == NotificationState.RETRYING
    assert attempt.attempt == 2
    assert attempt.last_error == "503 Service Unavailable"
    assert attempt.available_at == next_available
    assert attempt.claim_token is None
    assert attempt.claimed_by is None
    assert attempt.claimed_at is None
    assert attempt.lease_expires_at is None
    assert attempt.updated_at is not None


# ---------------------------------------------------------------------------
# 5. Tests for sanitize_error (Redaction and bounding)
# ---------------------------------------------------------------------------


def test_sanitize_error_redacts_bot_token(monkeypatch):
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", "secret-token-12345")
    err = "HTTP 400: Telegram API token secret-token-12345 is invalid"
    sanitized = sanitize_error(err)
    assert "secret-token-12345" not in sanitized
    assert "[REDACTED]" in sanitized


def test_sanitize_error_redacts_bearer_token():
    err = "Authorization failed with Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.xyz"
    sanitized = sanitize_error(err)
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.xyz" not in sanitized


def test_sanitize_error_bounds_length():
    huge_err = "Error: " + ("x" * 2000)
    sanitized = sanitize_error(huge_err)
    assert len(sanitized) <= 1000


def test_sanitize_error_none_and_empty():
    assert sanitize_error(None) is None
    assert sanitize_error("") == ""
