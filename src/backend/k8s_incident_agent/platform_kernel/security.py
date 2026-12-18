import hmac


def verify_bearer_token(provided_token: str, expected_token: str) -> bool:
    """Verify secret using constant-time comparison."""
    if not provided_token or not expected_token:
        return False
    return hmac.compare_digest(provided_token.encode("utf-8"), expected_token.encode("utf-8"))
