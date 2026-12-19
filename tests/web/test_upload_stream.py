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


def test_image_bytes_are_stored_verbatim_across_the_head_window(
    build_test_engine, fake_settings
) -> None:
    """Stored image bytes equal the uploaded bytes below and above the 64 KiB head window."""
    import hashlib
    import random

    from PIL import Image

    engine, _ = build_test_engine([])
    client = _client(engine)
    store = _store(fake_settings)

    large = io.BytesIO()
    noise = random.Random(20261219).randbytes(256 * 256 * 3)
    Image.frombytes("RGB", (256, 256), noise).save(large, format="PNG")
    large_bytes = large.getvalue()
    assert len(large_bytes) > 64 * 1024

    for filename, payload in (("small.png", _png(8, 4)), ("large.png", large_bytes)):
        resp = _upload(client, filename, payload, "image/png")

        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["size_bytes"] == len(payload)
        assert body["sha256"] == hashlib.sha256(payload).hexdigest()
        stored = store.original_path(body["attachment_ref"], workspace_scope=_scope(engine))
        assert stored.read_bytes() == payload


def test_huge_dimension_image_is_refused_before_decode(build_test_engine, fake_settings) -> None:
    """A tiny file with huge declared dimensions is refused from its header, never decoded."""
    import struct
    import zlib

    engine, _ = build_test_engine([])
    client = _client(engine)

    def _undecodable_png(width: int, height: int) -> bytes:
        """A structurally openable PNG whose pixel data is far too short to decode."""

        def chunk(kind: bytes, payload: bytes) -> bytes:
            body = kind + payload
            return (
                struct.pack(">I", len(payload))
                + body
                + struct.pack(">I", zlib.crc32(body) & 0xFFFFFFFF)
            )

        ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
        idat = zlib.compress(b"\x00" * 16)
        return (
            b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", idat)
            + chunk(b"IEND", b"")
        )

    over_pixels = _upload(client, "bomb.png", _undecodable_png(8001, 8001), "image/png")
    assert over_pixels.status_code == 400, over_pixels.text
    assert over_pixels.json()["error_code"] == "attachment_limit_exceeded"

    over_side = _upload(client, "wide.png", _undecodable_png(70000, 1), "image/png")
    assert over_side.status_code == 400, over_side.text
    assert over_side.json()["error_code"] == "attachment_limit_exceeded"

    assert _store(fake_settings).list_recent(workspace_scope=_scope(engine)) == ()


def test_bmp_lookalike_text_is_stored_verbatim(build_test_engine, fake_settings) -> None:
    """A document that merely starts with "BM" must not be routed into image admission."""
    engine, _ = build_test_engine([])
    client = _client(engine)
    payload = b"BMW is a car brand, not a bitmap.\n" * 8

    resp = _upload(client, "notes.txt", payload, "text/plain")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["content_type"] == "file"
    stored = _store(fake_settings).original_path(body["attachment_ref"], workspace_scope=_scope(engine))
    assert stored.read_bytes() == payload


def test_batch_rollback_keeps_records_this_request_did_not_create(
    build_test_engine, fake_settings, monkeypatch
) -> None:
    """A deduplicated member belongs to an earlier request and must survive a rollback."""
    engine, _ = build_test_engine([])
    client = _client(engine)
    store = _store(fake_settings)
    scope = _scope(engine)

    kept = _upload(client, "keep.bin", b"already-durable").json()

    monkeypatch.setenv("WEB_ATTACHMENT_MAX_FILE_BYTES", "16")
    resp = client.post(
        "/api/v1/upload/batch",
        files=[
            ("files", ("keep.bin", b"already-durable", "application/octet-stream")),
            ("files", ("big.bin", b"x" * 64, "application/octet-stream")),
        ],
    )

    assert resp.status_code == 413, resp.text
    assert resp.json()["error_code"] == "attachment_too_large"
    assert store.resolve(kept["attachment_ref"], workspace_scope=scope).filename == "keep.bin"


def test_store_tracks_only_records_it_creates(build_test_engine, fake_settings) -> None:
    """``track_created`` records a new ref once; a deduplicated hit appends nothing."""
    engine, _ = build_test_engine([])
    store = _store(fake_settings)
    scope = _scope(engine)

    created: list[str] = []
    first = store.create(
        workspace_scope=scope,
        filename="a.bin",
        data=b"bytes",
        content_type="file",
        dedup=True,
        track_created=created,
    )
    second = store.create(
        workspace_scope=scope,
        filename="a.bin",
        data=b"bytes",
        content_type="file",
        dedup=True,
        track_created=created,
    )

    assert second.ref == first.ref
    assert created == [first.ref]


def test_batch_limits_are_enforced_before_later_members_are_read(
    build_test_engine, fake_settings, monkeypatch
) -> None:
    """A count cap must refuse before a later member is examined, not after the whole batch."""
    monkeypatch.setenv("WEB_ATTACHMENT_MAX_IMAGES_PER_MESSAGE", "1")
    engine, _ = build_test_engine([])
    client = _client(engine)

    resp = client.post(
        "/api/v1/upload/batch",
        files=[
            ("files", ("one.png", _png(4, 4), "image/png")),
            ("files", ("two.png", _png(5, 5), "image/png")),
            ("files", ("broken.png", b"not-an-image", "image/png")),
        ],
    )

    assert resp.status_code == 400, resp.text
    assert resp.json()["error_code"] == "attachment_limit_exceeded"
    assert _store(fake_settings).list_recent(workspace_scope=_scope(engine)) == ()

