from __future__ import annotations

import socket
from unittest.mock import MagicMock, patch

import pytest

from scripts.verify_mongo_cutover import (
    acceptance_complete,
    check_api_ready,
    check_mongo_capabilities,
    check_postgres_off,
    redact_uri,
)


def test_infrastructure_health_is_not_live_acceptance() -> None:
    """Verifies that infra health alone does not fulfill live acceptance."""
    report = {
        "mongo_capabilities": True,
        "postgres_off": True,
        "api_ready": True,
        "cloud_flow": False,
        "iot_flow": True,
        "restart_recovery": True,
        "sse_reconnect": True,
    }
    assert acceptance_complete(report) is False


def test_acceptance_complete_when_all_criteria_met() -> None:
    """Verifies that acceptance_complete requires all 7 operational criteria."""
    report = {
        "mongo_capabilities": True,
        "postgres_off": True,
        "api_ready": True,
        "cloud_flow": True,
        "iot_flow": True,
        "restart_recovery": True,
        "sse_reconnect": True,
    }
    assert acceptance_complete(report) is True


@pytest.mark.parametrize(
    "missing_field",
    [
        "mongo_capabilities",
        "postgres_off",
        "api_ready",
        "cloud_flow",
        "iot_flow",
        "restart_recovery",
        "sse_reconnect",
    ],
)
def test_acceptance_complete_fails_if_any_field_is_false_or_missing(missing_field: str) -> None:
    report = {
        "mongo_capabilities": True,
        "postgres_off": True,
        "api_ready": True,
        "cloud_flow": True,
        "iot_flow": True,
        "restart_recovery": True,
        "sse_reconnect": True,
    }
    report[missing_field] = False
    assert acceptance_complete(report) is False

    del report[missing_field]
    assert acceptance_complete(report) is False


def test_redact_uri_hides_credentials() -> None:
    uri = "mongodb://superuser:p@ssword123!@mongo-node1.internal:27017/aiops_its?authSource=admin"
    redacted = redact_uri(uri)
    assert "p@ssword123!" not in redacted
    assert "superuser" not in redacted
    assert redacted.startswith("mongodb://***:***@mongo-node1.internal:27017")


def test_check_postgres_off_when_port_is_closed() -> None:
    with patch("socket.socket") as mock_socket_cls:
        mock_sock = MagicMock()
        mock_sock.connect.side_effect = ConnectionRefusedError("Connection refused")
        mock_socket_cls.return_value = mock_sock

        result = check_postgres_off("127.0.0.1", 5432)
        assert result["postgres_off"] is True


def test_check_postgres_off_when_port_is_open() -> None:
    with patch("socket.socket") as mock_socket_cls:
        mock_sock = MagicMock()
        mock_sock.connect.return_value = None  # Connected successfully!
        mock_socket_cls.return_value = mock_sock

        result = check_postgres_off("127.0.0.1", 5432)
        assert result["postgres_off"] is False


def test_mongo_ping_succeeds_but_standalone_fails_replica_requirements() -> None:
    with patch("pymongo.MongoClient") as mock_client_cls:
        mock_client = MagicMock()
        mock_admin = MagicMock()
        # Ping succeeds
        mock_admin.command.side_effect = [
            {"ok": 1.0},  # ping
            {"setName": None, "ismaster": True},  # hello (standalone, no replica set)
        ]
        mock_client.admin = mock_admin
        mock_client_cls.return_value = mock_client

        result = check_mongo_capabilities("mongodb://127.0.0.1:27017/db")
        assert result["ping"] is True
        assert result["replica_set"] is False
        assert result["transactions"] is False
        assert result["watch"] is False
        assert result["mongo_capabilities"] is False
        assert "replica set is required" in result["error"]


def test_check_api_ready_handles_connection_failure() -> None:
    with patch("urllib.request.urlopen") as mock_urlopen:
        mock_urlopen.side_effect = OSError("Connection refused")
        result = check_api_ready("http://localhost:8000")
        assert result["api_ready"] is False
        assert "Connection refused" in str(result["error"])
