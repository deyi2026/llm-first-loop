"""Attachment admission aligned with the DeepSeek Harness durable attachment contract.

Owned facts:

- Images are admitted from decoded bytes; a display name or declared media type never
  decides what the durable object is.
- One message is admitted all-or-nothing: every member is validated before any write.
- Every failure carries a stable machine-routable code, and the caller-correctable
  admission subset is recognizable at runtime.

DeepSeek Harness reference: ``docs/subsystems/attachment.md`` (``ctx.attachments``,
``ImageAttachmentLimits``, ``admitPromptContent``). Deviations are documented in
``docs/design/DESIGN-20261219-attachment-dsh-alignment.md``.
"""

from __future__ import annotations

import io
import os
from collections.abc import Sequence
from dataclasses import dataclass

# Stable machine-routable failure codes; adapters map their own wording onto these.
ATTACHMENT_ERROR_CODES = (
    "attachment_invalid_request",
    "attachment_too_large",
    "attachment_unsupported_type",
    "attachment_type_mismatch",
    "attachment_corrupt",
    "attachment_limit_exceeded",
    "attachment_not_found",
    "attachment_integrity_failed",
    "attachment_write_failed",
    "attachment_read_failed",
)

# The subset a caller can correct by changing the proposed content or batch.
ATTACHMENT_ADMISSION_ERROR_CODES = frozenset(
    {
        "attachment_invalid_request",
        "attachment_too_large",
        "attachment_unsupported_type",
        "attachment_type_mismatch",
        "attachment_corrupt",
        "attachment_limit_exceeded",
    }
)

# Raster formats admitted on the durable image path. The first four are the DeepSeek
# Harness ``ImageMediaType`` set; BMP stays admitted because the existing LFL vision
# chain already accepts it, and admission here never claims a provider image block.
SUPPORTED_IMAGE_MEDIA_TYPES = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
    "GIF": "image/gif",
    "BMP": "image/bmp",
}

DEFAULT_MAX_IMAGE_BYTES = 50 * 1024 * 1024
DEFAULT_MAX_IMAGES_PER_MESSAGE = 20
DEFAULT_MAX_MESSAGE_IMAGE_BYTES = 200 * 1024 * 1024
DEFAULT_MAX_IMAGE_PIXELS = 64_000_000
DEFAULT_MAX_IMAGE_DIMENSION = 65_535
DEFAULT_MAX_FILE_BYTES = 200 * 1024 * 1024

ENV_MAX_IMAGE_BYTES = "WEB_ATTACHMENT_MAX_IMAGE_BYTES"
ENV_MAX_IMAGES_PER_MESSAGE = "WEB_ATTACHMENT_MAX_IMAGES_PER_MESSAGE"
ENV_MAX_MESSAGE_IMAGE_BYTES = "WEB_ATTACHMENT_MAX_MESSAGE_IMAGE_BYTES"
ENV_MAX_IMAGE_PIXELS = "WEB_ATTACHMENT_MAX_IMAGE_PIXELS"
ENV_MAX_IMAGE_DIMENSION = "WEB_ATTACHMENT_MAX_IMAGE_DIMENSION"
ENV_MAX_FILE_BYTES = "WEB_ATTACHMENT_MAX_FILE_BYTES"

_EXIF_ORIENTATION_TAG = 0x0112
_MAX_DISPLAY_NAME_CHARS = 255


class AttachmentAdmissionError(Exception):
    """One refused attachment or batch, carrying a stable code."""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    @property
    def caller_correctable(self) -> bool:
        return self.code in ATTACHMENT_ADMISSION_ERROR_CODES


@dataclass(frozen=True)
class AttachmentLimits:
    """Deployment-resolved admission limits (DeepSeek Harness ``ImageAttachmentLimits``)."""

    max_image_bytes: int = DEFAULT_MAX_IMAGE_BYTES
    max_images_per_message: int = DEFAULT_MAX_IMAGES_PER_MESSAGE
    max_message_image_bytes: int = DEFAULT_MAX_MESSAGE_IMAGE_BYTES
    max_image_pixels: int = DEFAULT_MAX_IMAGE_PIXELS
    max_image_dimension: int = DEFAULT_MAX_IMAGE_DIMENSION
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES


@dataclass(frozen=True)
class AdmittedImage:
    """Verified facts about one admitted image, read from its decoded bytes."""

    media_type: str
    image_format: str
    width: int
    height: int
    exif_orientation: int
    display_width: int
    display_height: int
    bytes: int


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value >= minimum else default


def attachment_limits() -> AttachmentLimits:
    """Resolve deployment limits from the environment.

    Every field keeps its documented default when the variable is absent or unparsable;
    an operator can only widen or narrow a limit explicitly.
    """
    return AttachmentLimits(
        max_image_bytes=_env_int(ENV_MAX_IMAGE_BYTES, DEFAULT_MAX_IMAGE_BYTES),
        max_images_per_message=_env_int(
            ENV_MAX_IMAGES_PER_MESSAGE, DEFAULT_MAX_IMAGES_PER_MESSAGE
        ),
        max_message_image_bytes=_env_int(
            ENV_MAX_MESSAGE_IMAGE_BYTES, DEFAULT_MAX_MESSAGE_IMAGE_BYTES
        ),
        max_image_pixels=_env_int(ENV_MAX_IMAGE_PIXELS, DEFAULT_MAX_IMAGE_PIXELS),
        max_image_dimension=_env_int(ENV_MAX_IMAGE_DIMENSION, DEFAULT_MAX_IMAGE_DIMENSION),
        max_file_bytes=_env_int(ENV_MAX_FILE_BYTES, DEFAULT_MAX_FILE_BYTES),
    )


def sanitize_display_name(name: str) -> str:
    """Return a display name that can never be read as a path.

    Directory components, control characters and surrounding whitespace are removed; the
    result is bounded and falls back to a neutral name when nothing usable remains.
    """
    candidate = str(name or "").replace("\\", "/").rsplit("/", 1)[-1]
    candidate = "".join(ch for ch in candidate if ch.isprintable()).strip()
    if not candidate or candidate in {".", ".."}:
        return "attachment"
    return candidate[:_MAX_DISPLAY_NAME_CHARS]


_IMAGE_MAGIC_PREFIXES = (
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"GIF87a",
    b"GIF89a",
)

# BMP carries no signature beyond the two ASCII bytes "BM", which ordinary text can also
# start with. Routing on those two bytes alone would send a plain document into image
# admission, where it can never be admitted and is therefore permanently refused. The
# reserved header fields plus a known DIB header size make the signature strong enough to
# route on; a caller that declares ``image/bmp`` is still routed by the declared type.
_BMP_DIB_HEADER_SIZES = frozenset({12, 40, 52, 56, 64, 108, 124})


def _looks_like_bmp(head: bytes) -> bool:
    if len(head) < 18 or head[:2] != b"BM":
        return False
    if head[6:10] != b"\x00\x00\x00\x00":
        return False
    return int.from_bytes(head[14:18], "little") in _BMP_DIB_HEADER_SIZES


def looks_like_image(head: bytes) -> bool:
    """Whether a leading byte window carries a supported raster signature.

    This only routes an upload to the image admission path; the authoritative decision is
    always made by :func:`admit_image` on the fully decoded bytes. A two-byte prefix is
    never sufficient on its own: ``BM`` additionally needs a plausible BMP header.
    """
    if not head:
        return False
    if any(head.startswith(prefix) for prefix in _IMAGE_MAGIC_PREFIXES):
        return True
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return True
    return _looks_like_bmp(head)


def _exif_orientation(image) -> int:
    try:
        value = int(image.getexif().get(_EXIF_ORIENTATION_TAG, 1))
    except Exception:  # noqa: BLE001 - unreadable EXIF is not an admission failure
        return 1
    return value if 1 <= value <= 8 else 1


def admit_image(
    data: bytes,
    *,
    declared_media_type: str = "",
    limits: AttachmentLimits | None = None,
) -> AdmittedImage:
    """Validate one image completely without persisting it.

    The raster is fully decoded, so truncated or mislabeled bytes are refused here rather
    than surfacing later as a wrong object. A declared media type is only enforced when it
    names a supported image type; an opaque declaration (``application/octet-stream``) is
    resolved from the bytes.
    """
    resolved = limits or attachment_limits()
    if not data:
        raise AttachmentAdmissionError("attachment_corrupt", "图片内容为空。")
    if len(data) > resolved.max_image_bytes:
        raise AttachmentAdmissionError(
            "attachment_too_large",
            f"图片超过 {resolved.max_image_bytes} 字节上限（{len(data)} 字节）。",
            status_code=413,
        )
    try:
        from PIL import Image
    except Exception as exc:  # noqa: BLE001 - admission cannot be verified without a decoder
        raise AttachmentAdmissionError(
            "attachment_read_failed",
            "图片校验不可用（缺少解码依赖）。",
            status_code=500,
        ) from exc
    try:
        with Image.open(io.BytesIO(data)) as image:
            image_format = (image.format or "").upper()
            width, height = int(image.width), int(image.height)
            orientation = _exif_orientation(image)
            media_type = SUPPORTED_IMAGE_MEDIA_TYPES.get(image_format)
            if media_type is None:
                raise AttachmentAdmissionError(
                    "attachment_unsupported_type",
                    f"不支持的图片格式（{image_format or '未知'}）。支持：PNG/JPEG/WebP/GIF/BMP。",
                )
            declared = str(declared_media_type or "").split(";", 1)[0].strip().lower()
            supported = set(SUPPORTED_IMAGE_MEDIA_TYPES.values())
            if declared and declared in supported and declared != media_type:
                raise AttachmentAdmissionError(
                    "attachment_type_mismatch",
                    f"图片声明类型 {declared} 与实际字节类型 {media_type} 不一致。",
                )
            # Header facts are complete before a single pixel is decoded: refuse an
            # oversized raster here, so a small file with huge dimensions can never be
            # decompressed into memory before the caps are applied.
            if width > resolved.max_image_dimension or height > resolved.max_image_dimension:
                raise AttachmentAdmissionError(
                    "attachment_limit_exceeded",
                    f"图片单边 {max(width, height)} 像素超过 {resolved.max_image_dimension} 像素上限。",
                )
            if width * height > resolved.max_image_pixels:
                raise AttachmentAdmissionError(
                    "attachment_limit_exceeded",
                    f"图片 {width}×{height} 像素超过 {resolved.max_image_pixels} 像素总量上限。",
                )
            image.load()
    except AttachmentAdmissionError:
        raise
    except Exception as exc:  # noqa: BLE001 - undecodable bytes are caller-correctable
        if isinstance(exc, Image.DecompressionBombError):
            raise AttachmentAdmissionError(
                "attachment_limit_exceeded",
                "图片像素总量超过解码安全上限。",
            ) from exc
        raise AttachmentAdmissionError(
            "attachment_corrupt", f"图片字节无法解码（{type(exc).__name__}）。"
        ) from exc
    if orientation in (5, 6, 7, 8):
        display_width, display_height = height, width
    else:
        display_width, display_height = width, height
    return AdmittedImage(
        media_type=media_type,
        image_format=image_format,
        width=width,
        height=height,
        exif_orientation=orientation,
        display_width=display_width,
        display_height=display_height,
        bytes=len(data),
    )


def enforce_message_limits(
    images: Sequence[AdmittedImage], limits: AttachmentLimits | None = None
) -> None:
    """Refuse a batch that exceeds the per-message image count or aggregate byte budget."""
    resolved = limits or attachment_limits()
    if len(images) > resolved.max_images_per_message:
        raise AttachmentAdmissionError(
            "attachment_limit_exceeded",
            f"单条消息图片数 {len(images)} 超过 {resolved.max_images_per_message} 张上限。",
        )
    total = sum(image.bytes for image in images)
    if total > resolved.max_message_image_bytes:
        raise AttachmentAdmissionError(
            "attachment_limit_exceeded",
            f"单条消息图片总量 {total} 字节超过 {resolved.max_message_image_bytes} 字节上限。",
            status_code=413,
        )


def orientation_applied_bytes(data: bytes, admitted: AdmittedImage) -> bytes:
    """Return image bytes with the EXIF orientation applied, for downstream recognition.

    The durable object keeps the submitted bytes verbatim; this re-encoding exists only so
    a rotated photo is recognized the way a viewer shows it. Images without an orientation
    tag are returned unchanged.
    """
    if admitted.exif_orientation == 1:
        return data
    try:
        from PIL import Image, ImageOps
    except Exception:  # noqa: BLE001 - caller keeps the original bytes
        return data
    try:
        with Image.open(io.BytesIO(data)) as image:
            transposed = ImageOps.exif_transpose(image)
            buffer = io.BytesIO()
            if admitted.image_format == "JPEG":
                transposed.convert("RGB").save(buffer, format="JPEG", quality=92)
            else:
                transposed.save(buffer, format="PNG")
            return buffer.getvalue()
    except Exception:  # noqa: BLE001 - recognition falls back to the submitted bytes
        return data
