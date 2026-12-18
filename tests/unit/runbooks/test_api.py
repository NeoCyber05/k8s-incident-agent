from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest

from k8s_incident_agent.platform_kernel.config import settings
from k8s_incident_agent.platform_kernel.errors import AuthenticationError
from k8s_incident_agent.runbooks import api as runbooks_api

TOKEN = "runbooks-test-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
BASE = "/api/v1/runbooks"

VALID_MD = """---
id: rb-test-crash
title: Crash Loop Test
service: payment-service
symptoms:
  - CrashLoopBackOff
tags:
  - k8s
severity: high
verified_date: "2026-01-01"
author: sre-team
---
## Steps

1. Check pod logs.
2. Restart the deployment.
"""

NO_ID_MD = """---
title: Missing Id
service: "*"
---
Body without an id.
"""


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATIONS_ADMIN_TOKEN", TOKEN)

    app = FastAPI()

    @app.exception_handler(AuthenticationError)
    async def unauthorized(_request, exc: AuthenticationError):
        return JSONResponse(status_code=401, content={"detail": exc.message})

    app.include_router(runbooks_api.runbooks_router)
    app.dependency_overrides[runbooks_api.get_runbooks_dir] = lambda: tmp_path
    with TestClient(app) as http:
        yield http


def _seed(tmp_path: Path, filename: str, text: str) -> Path:
    path = tmp_path / filename
    path.write_text(text, encoding="utf-8")
    return path


def test_requires_admin_token(client):
    assert client.get(BASE).status_code == 401


def test_list_empty_dir(client):
    response = client.get(BASE, headers=AUTH)
    assert response.status_code == 200
    assert response.json() == {"items": []}


def test_list_with_seeded_file(client, tmp_path):
    _seed(tmp_path, "rb_test_crash.md", VALID_MD)
    response = client.get(BASE, headers=AUTH)
    assert response.status_code == 200
    items = response.json()["items"]
    assert len(items) == 1
    item = items[0]
    assert item["id"] == "rb-test-crash"
    assert item["title"] == "Crash Loop Test"
    assert item["service"] == "payment-service"
    assert item["severity"] == "high"
    assert "content" not in item


def test_get_by_id_found(client, tmp_path):
    _seed(tmp_path, "rb_test_crash.md", VALID_MD)
    response = client.get(f"{BASE}/rb-test-crash", headers=AUTH)
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == "rb-test-crash"
    assert "Restart the deployment" in body["content"]


def test_get_by_id_not_found(client):
    response = client.get(f"{BASE}/does-not-exist", headers=AUTH)
    assert response.status_code == 404
    assert "does-not-exist" in response.json()["detail"]


def test_upload_success(client, tmp_path):
    response = client.post(
        f"{BASE}/upload",
        headers=AUTH,
        files={"file": ("whatever-the-client-calls-it.md", VALID_MD, "text/markdown")},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["id"] == "rb-test-crash"
    assert (tmp_path / "rb-test-crash.md").exists()


def test_upload_missing_id_is_422(client):
    response = client.post(
        f"{BASE}/upload",
        headers=AUTH,
        files={"file": ("noid.md", NO_ID_MD, "text/markdown")},
    )
    assert response.status_code == 422
    assert "id" in response.json()["detail"]


def test_upload_duplicate_id_is_409(client):
    first = client.post(
        f"{BASE}/upload", headers=AUTH, files={"file": ("a.md", VALID_MD, "text/markdown")}
    )
    assert first.status_code == 201
    second = client.post(
        f"{BASE}/upload", headers=AUTH, files={"file": ("b.md", VALID_MD, "text/markdown")}
    )
    assert second.status_code == 409


def test_upload_duplicate_with_overwrite_is_201(client, tmp_path):
    first = client.post(
        f"{BASE}/upload", headers=AUTH, files={"file": ("a.md", VALID_MD, "text/markdown")}
    )
    assert first.status_code == 201

    updated = VALID_MD.replace("Crash Loop Test", "Crash Loop Test Updated")
    second = client.post(
        f"{BASE}/upload?overwrite=true",
        headers=AUTH,
        files={"file": ("b.md", updated, "text/markdown")},
    )
    assert second.status_code == 201, second.text
    assert second.json()["title"] == "Crash Loop Test Updated"
    # No stray duplicate file left behind.
    assert list(tmp_path.glob("*.md")) == [tmp_path / "rb-test-crash.md"]


def test_upload_oversized_is_422(client):
    huge = VALID_MD + ("x" * (runbooks_api.MAX_UPLOAD_BYTES + 1))
    response = client.post(
        f"{BASE}/upload", headers=AUTH, files={"file": ("big.md", huge, "text/markdown")}
    )
    assert response.status_code == 422


def test_delete_success(client, tmp_path):
    _seed(tmp_path, "rb_test_crash.md", VALID_MD)
    response = client.delete(f"{BASE}/rb-test-crash", headers=AUTH)
    assert response.status_code == 204
    assert not (tmp_path / "rb_test_crash.md").exists()


def test_delete_not_found(client):
    response = client.delete(f"{BASE}/does-not-exist", headers=AUTH)
    assert response.status_code == 404


def test_update_content_preserves_metadata_and_filename(client, tmp_path):
    path = _seed(tmp_path, "hand-named.md", VALID_MD.replace("title:", "custom_field: keep-me\ntitle:"))
    original = path.read_text(encoding="utf-8")
    old = client.get(f"{BASE}/rb-test-crash", headers=AUTH).json()
    response = client.patch(f"{BASE}/rb-test-crash", headers=AUTH, json={
        "content": "## Các bước\n\n1. Kiểm tra kết nối.", "expected_content": old["content"],
    })
    assert response.status_code == 200, response.text
    assert response.json()["title"] == "Crash Loop Test"
    assert response.json()["content"] == "## Các bước\n\n1. Kiểm tra kết nối."
    assert path.read_text(encoding="utf-8").split("## Các bước")[0] == original.split("## Steps")[0]
    assert len(list(tmp_path.glob("*.md"))) == 1
    assert client.get(f"{BASE}/rb-test-crash", headers=AUTH).json()["content"] == response.json()["content"]


@pytest.mark.parametrize("content", ["", "  \n", "x" * (256 * 1024 + 1)], ids=["empty", "blank", "oversized"])
def test_update_rejects_invalid_content_without_changing_file(client, tmp_path, content):
    path = _seed(tmp_path, "rb.md", VALID_MD)
    original = path.read_bytes()
    old = client.get(f"{BASE}/rb-test-crash", headers=AUTH).json()["content"]
    response = client.patch(f"{BASE}/rb-test-crash", headers=AUTH, json={"content": content, "expected_content": old})
    assert response.status_code == 422
    assert path.read_bytes() == original


def test_update_rejects_stale_content(client, tmp_path):
    path = _seed(tmp_path, "rb.md", VALID_MD)
    response = client.patch(f"{BASE}/rb-test-crash", headers=AUTH, json={"content": "New steps", "expected_content": "Old version"})
    assert response.status_code == 409
    assert path.read_text(encoding="utf-8") == VALID_MD


def test_update_requires_admin_token(client, tmp_path):
    path = _seed(tmp_path, "rb.md", VALID_MD)
    assert client.patch(f"{BASE}/rb-test-crash", json={"content": "New steps", "expected_content": ""}).status_code == 401
    assert path.read_text(encoding="utf-8") == VALID_MD


def test_update_missing_runbook(client):
    assert client.patch(f"{BASE}/missing", headers=AUTH, json={"content": "Steps", "expected_content": ""}).status_code == 404


def test_update_plain_markdown_keeps_identity(client, tmp_path):
    _seed(tmp_path, "plain_steps.md", "Original steps")
    response = client.patch(f"{BASE}/plain_steps", headers=AUTH, json={
        "content": "---\nid: another-id\n---\nSteps", "expected_content": "Original steps",
    })
    assert response.status_code == 200, response.text
    assert response.json()["id"] == "plain_steps"
    assert response.json()["title"] == "Plain Steps"
    assert response.json()["content"] == "---\nid: another-id\n---\nSteps"


def test_update_failed_replace_preserves_original(client, tmp_path, monkeypatch):
    path = _seed(tmp_path, "rb.md", VALID_MD)
    old = client.get(f"{BASE}/rb-test-crash", headers=AUTH).json()["content"]

    def fail_replace(*args):
        raise OSError("disk unavailable")

    monkeypatch.setattr(Path, "replace", fail_replace)
    with pytest.raises(OSError, match="disk unavailable"):
        client.patch(f"{BASE}/rb-test-crash", headers=AUTH, json={"content": "New steps", "expected_content": old})
    assert path.read_text(encoding="utf-8") == VALID_MD
    assert list(tmp_path.iterdir()) == [path]


def test_upload_path_traversal_id_stays_inside_directory(client, tmp_path):
    traversal_md = VALID_MD.replace("id: rb-test-crash", "id: ../../evil")
    response = client.post(
        f"{BASE}/upload",
        headers=AUTH,
        files={"file": ("x.md", traversal_md, "text/markdown")},
    )
    # Either rejected outright, or accepted but confined to the runbooks dir.
    if response.status_code == 201:
        for path in tmp_path.rglob("*.md"):
            assert path.resolve().parent == tmp_path.resolve()
        assert not (tmp_path.parent / "evil.md").exists()
        assert not (tmp_path.parent.parent / "evil.md").exists()
    else:
        assert response.status_code == 422
