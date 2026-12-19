"""DSH 对齐的流式附件上传与批量准入端点（零真实 API 调用）.

覆盖：verbatim 通用文件（无类型白名单）/ 去重 / 文件名净化 / 稳定错误码 /
图片按解码字节准入（类型不一致、损坏、像素上限）/ 批量全有或全无。
"""

from __future__ import annotations

import io

from fastapi.testclient import TestClient

from llm_loop.web import build_app
from llm_loop.web.attachments import AttachmentStore, workspace_scope


def _client(engine) -> TestClient:
    return TestClient(build_app(engine=engine))


def _scope(engine) -> str:
    return workspace_scope(getattr(engine, "workspace_root", "") or None)


def _store(fake_settings) -> AttachmentStore:
    return AttachmentStore(fake_settings.data_dir)


def _png(width: int = 8, height: int = 4) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (10, 20, 30)).save(buffer, format="PNG")
    return buffer.getvalue()


def _jpeg(width: int = 8, height: int = 4) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (10, 20, 30)).save(buffer, format="JPEG")
    return buffer.getvalue()


def _upload(client: TestClient, filename: str, data: bytes, content_type: str = "application/octet-stream"):
    return client.post("/api/v1/upload/file", files={"file": (filename, data, content_type)})


def test_verbatim_binary_file_is_stored_without_whitelist(build_test_engine, fake_settings) -> None:
    engine, _ = build_test_engine([])
    client = _client(engine)
    payload = b"PK\x03\x04binary-archive-bytes\x00\xff"

    resp = _upload(client, "archive.zip", payload)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["attachment_ref"].startswith("attachment://")
    assert body["size_bytes"] == len(payload)
    assert body["content_type"] == "file"
    assert body["deduplicated"] is False
    assert "path" not in body

    store = _store(fake_settings)
    stored = store.original_path(body["attachment_ref"], workspace_scope=_scope(engine)).read_bytes()
    assert stored == payload


def test_identical_bytes_and_name_deduplicate(build_test_engine, fake_settings) -> None:
    engine, _ = build_test_engine([])
    client = _client(engine)
    payload = b"same-bytes-same-name"

    first = _upload(client, "report.bin", payload).json()
    second = _upload(client, "report.bin", payload).json()

    assert second["attachment_ref"] == first["attachment_ref"]
    assert second["deduplicated"] is True
    assert len(_store(fake_settings).list_recent(workspace_scope=_scope(engine))) == 1


def test_display_name_is_sanitized(build_test_engine, fake_settings) -> None:
    engine, _ = build_test_engine([])
    client = _client(engine)

    body = _upload(client, "../../etc/passwd", b"not-a-real-path").json()

    store = _store(fake_settings)
    record = store.resolve(body["attachment_ref"], workspace_scope=_scope(engine))
    assert record.filename == "passwd"


def test_oversized_file_is_refused_with_stable_code(
    build_test_engine, fake_settings, monkeypatch
) -> None:
    monkeypatch.setenv("WEB_ATTACHMENT_MAX_FILE_BYTES", "16")
    engine, _ = build_test_engine([])
    client = _client(engine)

    resp = _upload(client, "big.bin", b"x" * 32)

    assert resp.status_code == 413, resp.text
    body = resp.json()
    assert body["error_code"] == "attachment_too_large"
    assert _store(fake_settings).list_recent(workspace_scope=_scope(engine)) == ()


def test_image_upload_records_verified_geometry(build_test_engine, fake_settings) -> None:
    engine, _ = build_test_engine([])
    client = _client(engine)

    resp = _upload(client, "shot.png", _png(8, 4), "image/png")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] in {"ok", "degraded"}
    assert body["image_width"] == 8
    assert body["image_height"] == 4
    assert body["image_format"] == "PNG"
    assert body["media_type"] == "image/png"

    record = _store(fake_settings).resolve(body["attachment_ref"], workspace_scope=_scope(engine))
    assert (record.image_width, record.image_height) == (8, 4)


def test_declared_image_type_mismatch_is_refused(build_test_engine, fake_settings) -> None:
    engine, _ = build_test_engine([])
    client = _client(engine)

    resp = _upload(client, "mislabelled.png", _jpeg(), "image/png")

    assert resp.status_code == 400, resp.text
    assert resp.json()["error_code"] == "attachment_type_mismatch"
    assert _store(fake_settings).list_recent(workspace_scope=_scope(engine)) == ()


def test_corrupt_image_is_refused(build_test_engine, fake_settings) -> None:
    engine, _ = build_test_engine([])
    client = _client(engine)

    resp = _upload(client, "broken.png", b"not-an-image", "image/png")

    assert resp.status_code == 400, resp.text
    assert resp.json()["error_code"] == "attachment_corrupt"
    assert _store(fake_settings).list_recent(workspace_scope=_scope(engine)) == ()


def test_image_pixel_limit_is_refused(build_test_engine, fake_settings, monkeypatch) -> None:
    monkeypatch.setenv("WEB_ATTACHMENT_MAX_IMAGE_PIXELS", "10")
    engine, _ = build_test_engine([])
    client = _client(engine)

    resp = _upload(client, "large.png", _png(8, 4), "image/png")

    assert resp.status_code == 400, resp.text
    assert resp.json()["error_code"] == "attachment_limit_exceeded"
    assert _store(fake_settings).list_recent(workspace_scope=_scope(engine)) == ()


def test_batch_commits_every_member_in_order(build_test_engine, fake_settings) -> None:
    engine, _ = build_test_engine([])
    client = _client(engine)

    resp = client.post(
        "/api/v1/upload/batch",
        files=[
            ("files", ("a.png", _png(6, 3), "image/png")),
            ("files", ("notes.txt", b"hello batch", "text/plain")),
        ],
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["count"] == 2
    refs = [item["attachment_ref"] for item in body["attachments"]]
    assert len(set(refs)) == 2
    assert body["attachments"][0]["image_width"] == 6
    assert len(_store(fake_settings).list_recent(workspace_scope=_scope(engine))) == 2


def test_batch_is_all_or_nothing(build_test_engine, fake_settings) -> None:
    engine, _ = build_test_engine([])
    client = _client(engine)

    resp = client.post(
        "/api/v1/upload/batch",
        files=[
            ("files", ("good.png", _png(), "image/png")),
            ("files", ("bad.png", b"broken", "image/png")),
        ],
    )

    assert resp.status_code == 400, resp.text
    assert resp.json()["error_code"] == "attachment_corrupt"
    assert _store(fake_settings).list_recent(workspace_scope=_scope(engine)) == ()


def test_batch_image_count_limit_is_refused(
    build_test_engine, fake_settings, monkeypatch
) -> None:
    monkeypatch.setenv("WEB_ATTACHMENT_MAX_IMAGES_PER_MESSAGE", "1")
    engine, _ = build_test_engine([])
    client = _client(engine)

    resp = client.post(
        "/api/v1/upload/batch",
        files=[
            ("files", ("one.png", _png(4, 4), "image/png")),
            ("files", ("two.png", _png(5, 5), "image/png")),
        ],
    )

    assert resp.status_code == 400, resp.text
    assert resp.json()["error_code"] == "attachment_limit_exceeded"
    assert _store(fake_settings).list_recent(workspace_scope=_scope(engine)) == ()


def test_read_attachment_returns_handle_for_verbatim_binary(build_test_engine, fake_settings) -> None:
    from llm_loop.core.run_context import current_workspace_root
    from llm_loop.tools.builtin.read_attachment import ReadAttachmentTool

    engine, _ = build_test_engine([])
    client = _client(engine)
    body = _upload(client, "archive.zip", b"PK\x03\x04binary").json()

    scope = _scope(engine)
    token = current_workspace_root.set(scope)
    try:
        result = ReadAttachmentTool(_store(fake_settings)).execute(ref=body["attachment_ref"])
    finally:
        current_workspace_root.reset(token)

    assert result.status.name == "SUCCESS"
    assert "text_representation=none" in result.content
    assert "read_only_path=" in result.content

