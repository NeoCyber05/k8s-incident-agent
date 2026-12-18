"""Runbook knowledge-base admin API: list, inspect, upload and delete runbooks.

Guarded by the integrations admin token, like the log-format wizard. Pure
filesystem backed: runbooks are markdown files with YAML frontmatter under
``docs/runbooks`` (see ``k8s_incident_agent.agent.tools.runbooks`` for the parser
shared with ``SearchRunbooksTool``, and ``default_runbooks_dir`` for the
directory-resolution logic both sides share).
"""

from __future__ import annotations

from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, Response, UploadFile, status
import yaml

from k8s_incident_agent.agent.tools.runbooks import RunbookDocument, default_runbooks_dir, get_runbook_registry
from k8s_incident_agent.integrations.api import authenticate_integrations_admin
from k8s_incident_agent.runbooks.schemas import RunbookContentUpdate, RunbookDetail, RunbookListItem, detail_view, list_item_view

runbooks_router = APIRouter(
    prefix="/api/v1/runbooks",
    tags=["runbooks"],
    dependencies=[Depends(authenticate_integrations_admin)],
)

# ~256KB is generous for a Markdown SOP; keeps a careless/malicious upload
# from writing an enormous file into the runbooks directory.
MAX_UPLOAD_BYTES = 256 * 1024

_FRONTMATTER_RE = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)


def get_runbooks_dir() -> Path:
    """FastAPI dependency wrapping ``default_runbooks_dir`` so tests can override it."""
    return default_runbooks_dir()


def _load_all(directory: Path) -> list[RunbookDocument]:
    return get_runbook_registry(directory).get_all()


def _find_by_id(directory: Path, runbook_id: str) -> Optional[RunbookDocument]:
    return get_runbook_registry(directory).get_by_id(runbook_id)


def _slugify(value: str) -> str:
    """Lowercase, [^a-z0-9_-] -> '_'. Deterministic so client filenames are never trusted."""
    return re.sub(r"[^a-z0-9_-]", "_", value.strip().lower())


def _extract_frontmatter_id(text: str) -> Optional[str]:
    match = _FRONTMATTER_RE.match(text)
    if not match:
        return None
    try:
        meta = yaml.safe_load(match.group(1)) or {}
    except Exception:
        return None
    raw_id = str(meta.get("id") or "").strip()
    return raw_id or None


@runbooks_router.get("")
async def list_runbooks(directory: Path = Depends(get_runbooks_dir)) -> dict:
    return {"items": [list_item_view(doc) for doc in _load_all(directory)]}


@runbooks_router.get("/{runbook_id}")
async def get_runbook(runbook_id: str, directory: Path = Depends(get_runbooks_dir)) -> RunbookDetail:
    doc = _find_by_id(directory, runbook_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy runbook {runbook_id!r}")
    return detail_view(doc)


@runbooks_router.post("/upload", status_code=status.HTTP_201_CREATED)
async def upload_runbook(
    request: Request,
    file: UploadFile = File(...),
    overwrite: Optional[bool] = Form(None),
    directory: Path = Depends(get_runbooks_dir),
) -> RunbookDetail:
    raw = await file.read()
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=422,
            detail=f"Tệp runbook vượt quá giới hạn {MAX_UPLOAD_BYTES} bytes",
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail="Tệp runbook phải là văn bản UTF-8") from exc

    runbook_id = _extract_frontmatter_id(text)
    if not runbook_id:
        raise HTTPException(
            status_code=422,
            detail="Tệp runbook phải có frontmatter YAML với trường 'id' không rỗng",
        )

    slug = _slugify(runbook_id)
    if not slug:
        raise HTTPException(status_code=422, detail=f"id runbook {runbook_id!r} không hợp lệ sau khi chuẩn hoá")

    if overwrite is None:
        overwrite = request.query_params.get("overwrite", "false").strip().lower() == "true"

    directory.mkdir(parents=True, exist_ok=True)
    existing = _find_by_id(directory, runbook_id)
    if existing is not None and not overwrite:
        raise HTTPException(
            status_code=409,
            detail=f"Runbook {runbook_id!r} đã tồn tại; gửi lại với overwrite=true để ghi đè",
        )

    target_path = directory / f"{slug}.md"
    resolved_dir = directory.resolve()
    resolved_target = target_path.resolve()
    if resolved_target.parent != resolved_dir:
        # Defense in depth: _slugify already strips path separators, so this
        # should be unreachable, but never trust a client-derived path blindly.
        raise HTTPException(status_code=422, detail=f"id runbook {runbook_id!r} không hợp lệ")

    target_path.write_text(text, encoding="utf-8")
    if existing is not None and existing.filepath.resolve() != resolved_target:
        # Overwriting a runbook whose on-disk filename doesn't match the
        # current slug (e.g. a pre-existing hand-named file): move the
        # content to the deterministic path and drop the stale duplicate.
        try:
            existing.filepath.unlink()
        except OSError:
            pass

    doc = RunbookDocument.from_file(target_path)
    assert doc is not None  # we just wrote valid, parseable text
    return detail_view(doc)


@runbooks_router.patch("/{runbook_id}")
async def update_runbook(
    runbook_id: str,
    body: RunbookContentUpdate,
    directory: Path = Depends(get_runbooks_dir),
) -> RunbookDetail:
    doc = _find_by_id(directory, runbook_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy runbook {runbook_id!r}")
    path = doc.filepath.resolve()
    if not path.is_relative_to(directory.resolve()):
        raise HTTPException(status_code=422, detail="Đường dẫn runbook không hợp lệ")
    original = path.read_text(encoding="utf-8")
    current = RunbookDocument.from_text(original, doc.filepath)
    if current.content != body.expected_content:
        raise HTTPException(status_code=409, detail="Runbook đã thay đổi. Tải lại trang để xem bản mới trước khi lưu.")
    content = body.content.strip()
    if not content:
        raise HTTPException(status_code=422, detail="Nội dung runbook không được để trống")
    match = _FRONTMATTER_RE.match(original)
    if match:
        header = original[:match.start(2)]
    else:
        metadata = list_item_view(current).model_dump(exclude_none=True)
        header = "---\n" + yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False) + "---\n"
    text = header + content + "\n"
    if len(text.encode("utf-8")) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=422, detail=f"Runbook vượt quá giới hạn {MAX_UPLOAD_BYTES} bytes")
    # Replace only after the complete file is written, so a failed write preserves the original.
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as temp:
        temp_path = Path(temp.name)
        try:
            temp.write(text)
        except OSError:
            temp.close()
            temp_path.unlink(missing_ok=True)
            raise
    try:
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)
    get_runbook_registry(directory).invalidate()
    return detail_view(RunbookDocument.from_text(text, doc.filepath))


@runbooks_router.delete("/{runbook_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_runbook(runbook_id: str, directory: Path = Depends(get_runbooks_dir)) -> Response:
    doc = _find_by_id(directory, runbook_id)
    if doc is None:
        raise HTTPException(status_code=404, detail=f"Không tìm thấy runbook {runbook_id!r}")
    doc.filepath.unlink()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
