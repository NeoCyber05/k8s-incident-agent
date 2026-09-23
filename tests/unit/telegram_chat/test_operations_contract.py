from pathlib import Path


def test_runbook_contains_required_safety_and_live_acceptance_steps():
    runbook_path = Path("docs/operations/telegram-guided-command-center.md")
    assert runbook_path.exists(), "docs/operations/telegram-guided-command-center.md must exist"
    text = runbook_path.read_text("utf-8")
    for phrase in (
        "TELEGRAM_ACTION_APPROVER_USER_IDS",
        "first approval click does not mutate",
        "at-least-once",
        "replay",
        "real telemetry",
        "individual approval",
    ):
        assert phrase in text, f"Missing required safety/acceptance phrase: {phrase}"
