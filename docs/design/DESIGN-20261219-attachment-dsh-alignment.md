# 附件上传能力对齐 DeepSeek Harness（2026-12-19）

lane: `lane-42c2e29a`（分支 `feat/attachment-dsh-alignment-20261219`，基线 main `07bb3562d`）
goal: `GOAL-20261219-a0d4e989`

## 0. 结论摘要

本批把 LFL 的「上传文件 / 上传图片」从**base64 JSON + 扩展名白名单 + 10MB 上限**改为
**流式 multipart + 无类型白名单 + 图片按解码字节准入 + 批量全有或全无 + 稳定错误码**，
并让前端改走流式上传（XHR，带进度）。旧端点 `POST /api/v1/upload` 原样保留（向后兼容）。

**未做**（需要单独决策，不在本批授权内）：把图片作为图像块直送多模态模型、session 级上传
receipt 绑定、保留期 GC。理由见 §4。

## 1. 事实来源

DeepSeek Harness（GitHub master，2026-12-19 抓取）：

- `docs/subsystems/attachment.md`：`ctx.attachments`（`saveImage`/`saveImages`/
  `admitPromptContent`/`saveFile`/`saveFileStream`/`readFileStream`/`readImageRequest`）与
  `ctx.fileUploads`（`upload`/`uploadStream`/`uploadImageStream`/`resolve`/`bindPrompt`/
  `retirePrompt`）。
- `packages/client/file-upload/README.md`：浏览器 Blob 走专用 Worker 内的 XHR（进度），
  `ReadableStream` 走 Fetch 增量；`AbortSignal` 取消；receipt 绑定到接收 Agent 的确切 Session。
- `packages/attachment/README.md`（master 已改为 package-group 地图）。
- 本机已安装 `dsh 0.2.1-rc.2` 的 `dsh-attachment` 类型定义（`ImageAttachmentLimits`、
  `ImageAttachmentRef`、`FileAttachmentRef`、错误码表）用于交叉核对。

LFL 改前现状（main `07bb3562d`）：

- `src/llm_loop/web/upload_handlers.py`：`validate_upload` 扩展名白名单 + 10MB；图片返回
  `pending`，由 `routes.py` 调 `describe_image` 转成文本。
- `src/llm_loop/memory/attachments.py`：workspace 作用域、uuid4 id、sha256 读回校验、
  `extracted.txt` + `read_attachment` 水合。
- `webui/src/components/conversation/Composer.tsx`：`FileReader.readAsDataURL` → base64 →
  `POST /api/v1/upload`；前端 10MB 预判。

## 2. 差距表

| 能力 | DSH master | LFL（改前） | 本批 |
|---|---|---|---|
| 传输 | 流式（`uploadStream`/`uploadImageStream`），XHR 进度 + 取消 | base64 JSON，整文件进内存 | ✅ `POST /api/v1/upload/file`（multipart 流式）+ 前端 XHR 进度 |
| 通用文件 | 无类型白名单、无大小上限、逐字节原样保存 | 扩展名白名单（文本/docx/pdf/图片），10MB | ✅ 无白名单；上限默认 200MiB（env 可调，见 §4 差异） |
| 图片准入 | 按**解码字节**校验类型；单图 50MiB / 64MP / 单边 65535；每条消息 ≤20 张、≤200MiB | 只看扩展名；无像素/单边/数量/总量限制 | ✅ `attachment_admission.admit_image` + `enforce_message_limits` |
| 批量 | `saveImages` 全有或全无，拒绝则零写入 | 无 | ✅ `POST /api/v1/upload/batch`（先全量准入再提交；失败回滚本次新建记录） |
| 错误 | 稳定 code + 可纠正子集 | 中文文案，无稳定码 | ✅ `error_code`（`attachment_*`），保留 `error`/`detail` |
| 读回校验 | id/格式/字节数/宽高 | 大小 + sha256 | ✅ 追加图片宽高校验（记录了宽高的记录） |
| 模型侧读文件 | handle 行（名称/字节数/摘要前缀/只读路径），按需用文件工具读 | 只有文本水合；二进制直接失败 | ✅ `read_attachment` 对无文本表示者返回 handle + 只读路径 |
| 内容寻址 | `sha256:<digest>` | uuid4 | ➖ 保留 uuid4（id 格式是既有契约），改为**同工作区同字节同名去重** |
| 图片直送模型 | 归一化后按路由目标尺寸生成请求变体并直送 | 仅 vision 转录成文本 | ❌ 未做（§4.1） |
| session 级 receipt | `ctx.fileUploads` 绑定到确切 Session | 工作区级 ref + 校验 | ❌ 未做（§4.2） |
| 保留期 | 永不自动删除，GC 延后 | 无删除 | ➖ 维持 |

## 3. 本批实现

后端：

- `src/llm_loop/web/attachment_admission.py`（新）：稳定错误码表与可纠正子集、
  `AttachmentLimits`（env 解析）、`sanitize_display_name`、`looks_like_image`、
  `admit_image`（完整解码 + 类型/单边/像素/字节上限 + EXIF 方向事实）、
  `enforce_message_limits`、`orientation_applied_bytes`（仅用于识别输入）。
- `src/llm_loop/memory/attachments.py`：记录新增 `image_width/height/format/exif_orientation`
  与展示尺寸；`create` 支持图片事实与去重；新增 `create_from_stream`（流式落盘 + 边写边算
  sha256 + 超限即拒）、`find_by_sha256`、`discard`（批量回滚用）、`file_handle`、
  `attach_extraction`；`resolve` 追加图片宽高校验；新增
  `AttachmentTextUnavailableError` / `AttachmentTooLargeError`。
- `src/llm_loop/web/routes.py`：新增 `POST /api/v1/upload/file`、`POST /api/v1/upload/batch`
  及辅助函数；错误响应带 `error_code`。
- `src/llm_loop/web/schemas.py`：`UploadResponse` 追加可选事实字段。
- `src/llm_loop/tools/builtin/read_attachment.py`：无文本表示时返回 handle（只读路径）。

前端：

- `webui/src/core/upload.ts`（新）：XHR multipart 上传 + 进度 + 取消（不抛异常）。
- `Composer.tsx`：改用流式上传；移除前端 10MB 预判（服务端裁决）；图片预览改 object URL
  并在移除/卸载时回收；附件卡显示上传进度。
- `composerTypes.ts` / `core/types.ts`：追加 `progress` 与服务端新事实字段。

## 4. 有意保留的差异（及理由）

1. **图片不作为图像块直送模型**。DSH 把归一化图片按路由目标尺寸生成请求变体直送 provider；
   LFL 的 `Message.to_llm_dict()` 恒为字符串 content，改造涉及 provider 适配、缓存指纹、
   历史回放与压缩策略，属跨层架构变更，需单独决策与独立审查。本批仍走 vision 转录，
   但补齐了准入、几何事实与 EXIF 方向（识别输入按方向校正）。
2. **不做 session 级 receipt 绑定**。LFL 的「最近附件」面板允许跨会话复用工作区附件，
   改成 session 绑定会推翻既有产品行为；本批保留工作区作用域 + 读回校验。
3. **通用文件有大小上限**（默认 200MiB，`WEB_ATTACHMENT_MAX_FILE_BYTES` 可调）。
   DSH 无上限；LFL 需要磁盘安全边界，属显式收窄。
4. **BMP 仍准入**。DSH 的 `ImageMediaType` 只有 PNG/JPEG/WebP/GIF；LFL 既有 vision 链支持
   BMP，本批不收窄既有能力。
5. **id 仍为 uuid4**（不改成内容寻址 id）。`attachment://<32 hex>` 是既有契约；本批以
   「同工作区 + 同字节 + 同显示名」去重获得等价收益。
6. **旧端点保留**。`POST /api/v1/upload`（base64/白名单/10MB）不动，避免破坏既有调用方。

## 5. 配置

| env | 默认 | 说明 |
|---|---|---|
| `WEB_ATTACHMENT_MAX_IMAGE_BYTES` | 50MiB | 单张图片源字节上限（对齐 DSH 本地后端） |
| `WEB_ATTACHMENT_MAX_IMAGES_PER_MESSAGE` | 20 | 单条消息图片张数上限 |
| `WEB_ATTACHMENT_MAX_MESSAGE_IMAGE_BYTES` | 200MiB | 单条消息图片总字节上限 |
| `WEB_ATTACHMENT_MAX_IMAGE_PIXELS` | 64,000,000 | 单图像素总量上限 |
| `WEB_ATTACHMENT_MAX_IMAGE_DIMENSION` | 65,535 | 单边像素上限 |
| `WEB_ATTACHMENT_MAX_FILE_BYTES` | 200MiB | 单个通用文件字节上限（DSH 无上限，此为显式收窄） |

变量缺失或不可解析时一律取默认（fail-closed 到文档默认值）。

## 6. 验证

- `tests/web/test_upload_stream.py`（新，18 例）：verbatim 二进制无白名单、同字节同名去重、
  文件名净化、超限 413 + 稳定码、图片几何事实、声明类型不一致、损坏图片、像素上限、
  批量按序提交、批量全有或全无、批量张数上限、`read_attachment` handle；另含合并审查
  回归：图片字节跨 64KiB 头窗口逐字节保真、超大尺寸在解码前拒绝、`BM` 开头文本不被误
  路由、批量回滚不删他请求记录、批量上限在后续成员被读取前生效。
- 既有 `tests/web/test_upload.py`、`tests/web/test_attachment_refs.py`、
  `tests/unit/test_attachment_hydration.py` 等 108 例回归通过。
- 前端：`vitest run` 全量 91 文件 / 931 例通过；`tsc --noEmit` 通过。
- `ruff check`（改动文件）通过。
- 合并审查修复后本轮复跑：`tests/web` 全量 809 passed（修复前 804）。

## 7. 后续候选（未做）

- 图片直送多模态模型：评估见 `DESIGN-20261219-image-direct-multimodal-assessment.md`
  （结论：先做线上展开；实施前需外部核验 provider 图像限额、计费与前缀缓存）。
- 上传取消在前端 UI 的显式入口（本批已支持 `AbortSignal`，Composer 尚未暴露按钮）。
- 附件保留期与引用感知 GC。
- `read_attachment` handle 暴露的绝对路径尚未核验模型侧写工具的路径策略（合并审查 P2
  咨询项）：已知读回会重算 sha256 并 fail-closed，篡改可被发现；「只读」标签的强制力待补证。

