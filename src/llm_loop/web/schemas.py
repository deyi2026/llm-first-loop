"""Web 请求/响应 Pydantic 模型（M36 薄壳适配器）。

ChatResponse 六字段与 core.loop.LoopResult 六字段一一对应（如实透传）。
仅格式校验（Pydantic 类型约束），不新增业务校验。
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator


class ChatAttachmentRef(BaseModel):
    """客户端仅回传服务端签发的 opaque attachment ref。"""

    model_config = ConfigDict(extra="forbid")
    ref: str = Field(pattern=r"^attachment://[0-9a-f]{32}$", description="服务端上传接口签发的附件引用")


class ChatRequest(BaseModel):
    """对话请求（POST /api/v1/chat body）."""

    message: str = Field(default="", description="用户原始消息；纯附件消息可为空")
    attachments: list[ChatAttachmentRef] = Field(
        default_factory=list,
        max_length=20,
        description="服务端签发的附件引用；客户端不传 path/hash；单请求最多20个",
    )
    session_id: str | None = Field(default=None, description="会话 ID，可选；不传则新建会话")
    new_session: bool = Field(default=False, description="2026-08-18: true=强制新建会话（/new 语义——前端清 currentSessionId 但后端复用共享当前导致'新开不成功'）；与 session_id 互斥（同传时 new_session 优先）")
    model: str | None = Field(default=None, description="模型名，可选；不传用装配默认模型")
    model_change: bool = Field(
        default=False,
        description="true=本次是人类显式模型选择；false=payload.model 仅为客户端快照，不得覆盖既有会话模型 authority",
    )
    reasoning_effort: str | None = Field(
        default=None,
        description="本次请求的 canonical 推理等级（如 instant/low/medium/high/max/xhigh/pro）；实际可用档位由所选模型声明，不传则用模型/provider 默认",
    )
    reasoning_mode: Literal["auto", "off", "on"] = Field(
        default="auto",
        description="reasoning 模式：auto=尊重 provider/operator 默认，off/on=本请求显式关闭/开启",
    )
    resume: bool = Field(default=False, description="EVO 后台 run：true=不提交新 run，订阅已有 run（刷新/切回）")
    submission_id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$", description="Live submission correlation only; not authorization or an idempotency key")
    run_generation: str | None = Field(
        default=None,
        min_length=1,
        max_length=128,
        description="resume 的精确后台 run generation；防旧标签页订阅同 session 的后续 run",
    )
    queue_id: str | None = Field(
        default=None,
        description="排队派发标记：本次 run 承接该排队项，run 终态时回写队列状态（completed/failed）",
    )

    @model_validator(mode="after")
    def _require_human_payload(self) -> "ChatRequest":
        if not self.message and not self.attachments:
            raise ValueError("message 或 attachments 至少提供一项")
        if self.resume and self.attachments:
            raise ValueError("resume 仅用于恢复订阅，不能携带新的 attachments")
        if self.resume and not self.run_generation:
            raise ValueError("resume 必须携带精确 run_generation")
        return self


class ChatResponse(BaseModel):
    """对话响应（LoopResult 七字段如实透传, M51 增 model_used）."""
    session_id: str
    final_answer: str
    verification_note: str | None = None
    rounds: int = 0
    tool_calls: list[dict] = []
    truncated: bool = False  # Compatibility aggregate; use the independent facts below.
    history_compacted: bool = False
    provider_output_truncated: bool = False
    run_incomplete: bool = False
    projection_validator_failed: bool = False
    projection_rebuilt: bool = False
    projection_cannot_fit: bool = False
    model_used: str = ""  # M51: 实际生成回复的模型标签（provider/model）
    fallback_receipt: dict[str, str] | None = None  # user runtime fact; never prompt-visible history
    tokens_in: int = 0  # M52: 本轮 prompt tokens（0 = provider 未提供）
    tokens_out: int = 0  # M52: 本轮 completion tokens
    tokens_cache_hit: int = 0  # M58: 本轮前缀缓存命中 token（0=未提供/未命中）
    reasoning_content: str | None = None  # P1-1: 最终回答轮思考链透传（缺失/思考模式关闭为 None）
    reasoning_mode: str = "auto"
    reasoning_capable: bool = False
    reasoning_control: str = "unknown"
    reasoning_supported: bool = False
    reasoning_effective: bool = False
    reasoning_tokens: int | None = None
    continuation_notice: str | None = None  # 与本次 run 同会话/同目标/同代次的接续状态（独立展示）


class ChatCancelRequest(BaseModel):
    """停止请求（POST /api/v1/chat/cancel body，2026-08-23 停止按钮修复）."""

    session_id: str = Field(description="要停止的会话 ID（必填）")
    run_generation: str | None = Field(
        default=None, min_length=1, max_length=128,
        description="可选精确后台 run 代次；不匹配则拒绝取消，防止旧客户端误停新 run",
    )


class QueueEnqueueRequest(BaseModel):
    """排队入队（POST /api/v1/chat/queue body）：生成中 Cmd/Ctrl+Enter 插话."""

    session_id: str = Field(description="目标会话 ID（必填）")
    message: str = Field(default="", description="排队消息原文；纯附件可为空")
    attachments: list[ChatAttachmentRef] = Field(
        default_factory=list,
        max_length=20,
        description="服务端签发的附件引用（入队时冻结）",
    )
    model: str | None = Field(default=None, description="排队时的模型选择（冻结）")
    model_change: bool = Field(default=False, description="排队时是否为显式模型切换意图（冻结）")
    reasoning_effort: str | None = Field(default=None, description="排队时冻结的模型级推理等级")
    reasoning_mode: Literal["auto", "off", "on"] = Field(
        default="auto", description="排队时的 reasoning 模式（冻结）"
    )

    @model_validator(mode="after")
    def _require_payload(self) -> "QueueEnqueueRequest":
        if not self.message and not self.attachments:
            raise ValueError("message 或 attachments 至少提供一项")
        return self


class QueueCancelRequest(BaseModel):
    """取消排队项（DELETE /api/v1/chat/queue body）."""

    session_id: str = Field(description="目标会话 ID")
    queue_id: str = Field(description="要取消的排队项 ID")


class NotificationSettleRequest(BaseModel):
    """系统通知「已生效」（POST /api/v1/chat/queue/notification/settle body）.

    Owner 2026-12-12 03:08 P0（TASK-e45cd68b-008）：仅对 escalation_resume 类 queued
    通知，按真实执行回执机械对账（request approved + verify_receipts scope=merge PASS
    + lane head 可达 main，全在服务端账本/git 机械核验）后落 served 终态；不签发凭据、
    不启动 run、不重放、不消费一次性令牌、不删除任何事实（审计保留）。幂等键 =
    queue_id + origin_operation_id。
    """

    session_id: str = Field(description="目标会话 ID")
    queue_id: str = Field(description="要结算的系统通知 ID")


class ContinuationRecheckRequest(BaseModel):
    """接续项重新申请（POST /api/v1/chat/queue/continuation/recheck body）.

    幂等键 = ``handoff_id``（同一 handoff 重复请求不产生第二条接续、不重复结算）；
    仅把**终态 HOLD** 的接续项交回 bounded tick 按同一权威事实重判，不签发凭据、
    不重放、不启动 run、不绕过任何闸。
    """

    session_id: str = Field(description="目标会话 ID")
    queue_id: str = Field(description="接续项 ID")
    handoff_id: str = Field(min_length=1, description="接续项绑定的权威 handoff 标识（幂等键）")


class ContinuationSettleRequest(BaseModel):
    """接续项「已承接结清」（POST /api/v1/chat/queue/continuation/settle body）.

    人工授权后把**终态 HOLD** 且无未结算面的接续项记为由新 run 承接（absorbed 终态）：
    不签发凭据、不启动 run、不重放、不重算预算、不删除任何事实（审计保留）。
    机械前置（fail-closed，任一不满足即 409 拒绝零写入）在账本层核验：终态 HOLD、
    handoff_id/facts_sha 精确匹配、无未结算面、承接代次 ≠ 原代次、goal 绑定一致。
    """

    session_id: str = Field(description="目标会话 ID")
    queue_id: str = Field(description="接续项 ID")
    handoff_id: str = Field(min_length=1, description="接续项绑定的权威 handoff 标识（幂等键）")
    absorbed_by_run_generation: str = Field(
        min_length=1,
        description="承接未完成工作的新 run 代次（必须 ≠ 原 run 代次）",
    )
    absorbed_goal_id: str = Field(
        min_length=1,
        description="承接 run 绑定的 goal ID（必须与接续项 facts.goal_id 一致）",
    )
    absorbed_evidence: str = Field(
        default="",
        max_length=512,
        description="人工核验证据摘要（可选；如 goal frontier 快照摘要）",
    )


class QueueInterjectRequest(BaseModel):
    """立即插入（POST /api/v1/chat/queue/interject body）."""

    session_id: str = Field(description="目标会话 ID")
    queue_id: str = Field(description="要交给当前 live run 的排队项 ID")
    run_generation: str = Field(
        min_length=1,
        description="用户点击立即插入时看到的 exact live-run generation",
    )


class QueueDispatchRequest(BaseModel):
    """派发领取（POST /api/v1/chat/queue/dispatch body）：原子领取队首 queued 项."""

    session_id: str = Field(description="目标会话 ID")


class QueueReleaseRequest(BaseModel):
    """领取方回滚（POST /api/v1/chat/queue/release body）：claimed→queued."""

    session_id: str = Field(description="目标会话 ID")
    queue_id: str = Field(description="要回滚的排队项 ID")


class SessionMetaItem(BaseModel):
    """会话元数据条目（对齐 CLI list 输出语义）."""

    session_id: str
    title: str
    created_at: str
    updated_at: str
    message_count: int
    status: str
    last_message_preview: str = ""
    pinned: bool = False   # M56: 置顶（Web 端列表置顶优先）
    channel: str = "web"   # M56: 展示/跨端来源（web / feishu:* / wecom:* / cli）
    origin_channel: str = ""  # 第一条真实 human ingress 的机械来源（web/feishu/cli/wecom）
    web_reusable: bool = True  # Web 是否可继续写入（人类入口为 true；测试/评测/未知来源为 false）
    model: str | None = None  # 该会话当前有效模型（override 或装配默认）；只读事实


class SessionListResponse(BaseModel):
    """会话列表响应."""

    sessions: list[SessionMetaItem]
    count: int


class AttachmentFactItem(BaseModel):
    """历史/UI 可见的附件事实；明确不含宿主机路径与提取正文。"""

    ref: str
    filename: str
    content_type: str = ""
    media_type: str = ""
    size_bytes: int = 0
    sha256: str = ""
    created_at: float = 0.0


class HistoryPreviewRef(BaseModel):
    offset: int
    sha256: str
    bytes: int
    revision: str | None = None


class MessageItem(BaseModel):
    """会话消息条目（刷新后恢复对话用）."""

    role: str
    content: str
    tool_call_id: str | None = None  # M52: tool 消息透出（web 端"展开原文"精确定位档案）
    status: str | None = None  # tool receipt 结构化终态；非 tool/旧消息缺省 None
    tool_name: str | None = None  # tool receipt 机械工具名；不从正文反推
    duration_ms: float = 0.0  # tool receipt 机械耗时；旧消息缺省 0
    reasoning_content: str | None = None  # P1-1: assistant 消息思考链透传（历史会话恢复渲染）
    model_used: str = ""  # M51: assistant 消息模型标签透传（页脚显示）
    tokens_in: int = 0  # M52: assistant 消息 prompt tokens 透传
    tokens_out: int = 0  # M52: assistant 消息 completion tokens 透传
    tokens_cache_hit: int = 0  # M58: 前缀缓存命中 token
    # UI-only durable runtime receipt. These fields are projected from provider-invisible
    # Message.metadata and never become conversational/prompt content.
    fallback_receipt: dict[str, str] | None = None
    reasoning_mode: str | None = None
    reasoning_capable: bool | None = None
    reasoning_control: str | None = None
    reasoning_supported: bool | None = None
    reasoning_effective: bool | None = None
    reasoning_tokens: int | None = None
    ts: float = 0.0  # 消息时间戳（epoch 秒；web 端时间显示，旧消息缺省 0）
    tool_calls: list[dict] | None = None  # assistant 工具声明透传（历史恢复出产物/正文链接）
    attachments: list[AttachmentFactItem] = Field(default_factory=list)
    history_preview: HistoryPreviewRef | None = None
    # UI-only provenance labels projected from provider-invisible Message.metadata.
    # Never alter role/content; they only let Web display program injections and
    # cross-channel human messages without misreading who actually spoke.
    origin_layer: str = ""  # user_instruction / status / program_recovery / reference
    program_origin: bool = False  # true = non-human injection/delegated task
    ingress_channel: str = ""  # web / feishu / cli / wecom for genuine user messages


class SessionMessagesResponse(BaseModel):
    """会话历史消息响应."""

    session_id: str
    messages: list[MessageItem]
    has_more: bool = False  # D2: 是否还有更早消息（分页用，旧客户端忽略）
    total: int = 0  # D2: 会话消息总数（分页用，旧客户端忽略）
    revision: str | None = None  # optional source-change hint, not a paging cursor
    verified_sha256: str | None = None  # explicit original read only


class WorkspaceRequest(BaseModel):
    """工作区注册请求（Open 语义：注册即切换）."""

    path: str = Field(min_length=1, description="要打开的目录绝对路径")


class WorkspaceSwitchRequest(BaseModel):
    """工作区切换请求."""

    id: str = Field(min_length=1, description="已注册工作区 id")


class ErrorResponse(BaseModel):
    """错误响应（错误类型 + 原因/引导建议，如实可检索）."""

    error: str
    detail: str


class UploadRequest(BaseModel):
    """上传请求（POST /api/v1/upload body，JSON/base64 传输）."""

    filename: str = Field(min_length=1, max_length=512, description="文件名（含扩展名）")
    data: str = Field(min_length=1, description="文件内容（base64 编码）")


class WorkspaceAttachmentImportRequest(BaseModel):
    """Import one existing current-workspace file as a durable attachment ref."""

    path: str = Field(min_length=1, max_length=2048, description="当前工作区内文件路径")


class FeedbackRequest(BaseModel):
    """消息反馈（POST /api/v1/sessions/{id}/feedback，2026-08-15 对齐 DSH ui-message-feedback）."""

    message_index: int = Field(ge=0, description="会话内消息下标（含 user/assistant 全部角色）")
    feedback: str = Field(description="up / down")
    note: str = Field(default="", max_length=500, description="可选补充说明")


class UploadResponse(BaseModel):
    """上传处理响应（来源可追溯 + durable opaque ref + 兼容提取文本）."""

    source_filename: str
    content_type: str
    status: str  # ok / degraded / pending / error
    result_text: str = ""
    detail: str = ""
    truncated: bool = False
    attachment_ref: str = ""
    size_bytes: int = 0
    sha256: str = ""
    excerpt: str = ""
    # DSH 对齐补充事实（可选；旧端点不填，客户端按缺省处理）
    media_type: str = ""
    image_width: int | None = None
    image_height: int | None = None
    image_format: str = ""
    exif_orientation: int = 1
    deduplicated: bool = False


def _validate_http_base_url(value: str) -> str:
    """model-admin design §5.3/§5.7: base_url 仅 http/https、必须有 hostname、禁止 userinfo."""
    from urllib.parse import urlsplit

    parsed = urlsplit(value.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("base_url 仅接受带主机名的 http/https URL")
    if parsed.username or parsed.password:
        raise ValueError("base_url 不得内嵌用户名/密码")
    return value.strip().rstrip("/")


class ProviderModelAdminInput(BaseModel):
    """Strict operator-supplied model registry entry; no semantic capability inference.

    model-admin design §5.2/§6.1.2：输入只收配置事实（含 note/name/input_modalities）；
    运行时事实（effective/credential_*/loaded/runtime）仍 extra_forbidden，
    快照回写形态由此得到带字段路径的 422（design §9.1 R3 契约保留）。
    """

    model_config = ConfigDict(extra="forbid")
    id: str = Field(min_length=1, max_length=160)
    enabled: bool = True
    context: int = Field(default=131072, ge=1024, le=8_000_000)
    max_input_tokens: int | None = Field(default=None, ge=1, le=8_000_000)
    max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    cost_tier: str = Field(default="mid", min_length=1, max_length=32)
    thinking: bool = False
    reasoning_capable: bool = False
    reasoning_control: Literal[
        "legacy", "unknown", "none", "thinking_type", "chat_template", "always_on_effort"
    ] = "unknown"
    reasoning: bool = False
    long_context: bool = False
    multimodal: bool = False
    wire_protocol: Literal["openai", "anthropic", "google", "lms-chat"] = "openai"
    capability_tier: Literal["strong", "weak", "unknown"] = "unknown"
    send_tool_choice: bool = True
    reasoning_split: bool = False
    reasoning_replay: Literal["configured", "none", "tool_calls", "full"] = "configured"
    reasoning_effort_map: dict[str, str] = Field(default_factory=dict)
    reasoning_efforts: list[Literal["low", "medium", "high", "max", "xhigh"]] = Field(
        default_factory=list,
        max_length=5,
    )
    reasoning_default_effort: Literal["low", "medium", "high", "max", "xhigh"] | None = None
    runtime_identity: str = Field(default="", max_length=256)
    temperature: float | None = Field(default=None, ge=0)
    top_p: float | None = Field(default=None, gt=0, le=1)
    top_k: int | None = Field(default=None, ge=0)
    min_p: float | None = Field(default=None, ge=0, le=1)
    # model-admin design §5.3/§6.1.2/§6.3.2：配置事实（展示名/备注/输入模态）。
    name: str = Field(default="", max_length=256, description="模型显示名；空串回退模型 id")
    note: str = Field(default="", max_length=4096, description="操作者备注；不参与路由")
    input_modalities: list[Literal["text", "image"]] | None = Field(
        default=None,
        max_length=4,
        description="输入模态声明；缺省时按 multimodal 推导（保存时与 multimodal 同步）",
    )

    @field_validator("id")
    @classmethod
    def _model_id_is_wire_safe(cls, value: str) -> str:
        if value != value.strip() or any(ord(ch) < 32 or ch.isspace() for ch in value):
            raise ValueError("model id 不得包含空白/控制字符")
        # model-admin design §5.3: env-safe 约束（id 可被写入 .env 的 LLM_MODEL 行）
        if any(ch in "#='\"" for ch in value):
            raise ValueError("model id 不得包含 # = ' \" 字符（避免破坏 .env LLM_MODEL 写入）")
        return value

    @field_validator("input_modalities")
    @classmethod
    def _modalities_present_and_unique(
        cls, value: list[Literal["text", "image"]] | None
    ) -> list[Literal["text", "image"]] | None:
        if value is None:
            return None
        if not value:
            raise ValueError("input_modalities 至少需要一项（text/image）")
        if len(value) != len(set(value)):
            raise ValueError("input_modalities 不得重复")
        return value

    @field_validator("reasoning_effort_map")
    @classmethod
    def _effort_map_is_bounded(cls, value: dict[str, str]) -> dict[str, str]:
        allowed = {"low", "medium", "high", "max", "xhigh"}
        if len(value) > len(allowed):
            raise ValueError("reasoning_effort_map 条目过多")
        out: dict[str, str] = {}
        for key, mapped in value.items():
            k = str(key).strip().lower()
            v = str(mapped).strip().lower()
            if k not in allowed or not v or len(v) > 32 or any(ch.isspace() for ch in v):
                raise ValueError("reasoning_effort_map 含非法条目")
            out[k] = v
        return out

    @field_validator("reasoning_efforts")
    @classmethod
    def _reasoning_efforts_unique(cls, value: list[str]) -> list[str]:
        if len(value) != len(set(value)):
            raise ValueError("reasoning_efforts 不得重复")
        return value

    @model_validator(mode="after")
    def _default_effort_must_be_supported(self) -> "ProviderModelAdminInput":
        if self.reasoning_default_effort and self.reasoning_default_effort not in self.reasoning_efforts:
            raise ValueError("reasoning_default_effort 必须属于 reasoning_efforts")
        # model-admin design §6.3.2：input_modalities 与 multimodal 双向兼容——
        # 声明了模态时保存态以模态为准同步 multimodal；未声明则保留调用方值。
        if self.input_modalities is not None:
            object.__setattr__(self, "multimodal", "image" in self.input_modalities)
        return self


class ProviderAdminProviderInput(BaseModel):
    """Strict provider config persisted to the local snapshot; credential plaintext is separate."""

    model_config = ConfigDict(extra="forbid")
    id: str = Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")
    enabled: bool = True
    base_url: str = Field(min_length=8, max_length=2048)
    api_key_env: str = Field(default="", max_length=128)
    default_model: str = Field(default="", max_length=160)
    # model-admin design §5.3：Provider 展示名（配置事实；空串回退 id）
    display_name: str = Field(default="", max_length=128)
    timeout_s: float | None = Field(default=None, gt=0, le=7200)
    history_budget_chars: int | None = Field(default=None, ge=1000, le=100_000_000)
    max_input_tokens: int | None = Field(default=None, ge=1, le=8_000_000)
    max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    chars_per_token: float | None = Field(default=None, gt=0, le=16)
    models: list[ProviderModelAdminInput] = Field(default_factory=list, max_length=200)

    @field_validator("base_url")
    @classmethod
    def _base_url_http_only(cls, value: str) -> str:
        return _validate_http_base_url(value)

    @field_validator("api_key_env")
    @classmethod
    def _api_key_env_name(cls, value: str) -> str:
        import re

        value = value.strip()
        if value and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,127}", value) is None:
            raise ValueError("api_key_env 必须是合法环境变量名")
        return value

    @model_validator(mode="after")
    def _provider_model_contract(self) -> "ProviderAdminProviderInput":
        ids = [item.id for item in self.models]
        if len(ids) != len(set(ids)):
            raise ValueError("同一 provider 下 model id 不得重复")
        if self.enabled and not any(item.enabled for item in self.models):
            raise ValueError("启用的 provider 至少需要一个启用模型")
        if self.default_model:
            matching = next((item for item in self.models if item.id == self.default_model), None)
            if matching is None:
                raise ValueError("default_model 必须存在于 models")
            if self.enabled and not matching.enabled:
                raise ValueError("启用 provider 的 default_model 不能指向停用模型")
        return self


class ProviderCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: str = Field(min_length=1, max_length=128)
    provider: ProviderAdminProviderInput
    api_key: SecretStr | None = None


class ProviderReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: str = Field(min_length=1, max_length=128)
    provider: ProviderAdminProviderInput


class ProviderCredentialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    api_key: SecretStr = Field(description="仅写入本机 .env；永不回显/日志化")


class ProviderModelMutationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_version: str = Field(min_length=1, max_length=128)
    model: ProviderModelAdminInput


class ProviderDefaultModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(min_length=3, max_length=256)

    @field_validator("model")
    @classmethod
    def _canonical_model_ref(cls, value: str) -> str:
        value = value.strip()
        if "/" not in value or any(ch.isspace() for ch in value):
            raise ValueError("默认模型必须使用 provider/model 全限定引用")
        return value


class ProviderTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    model: str = Field(default="", max_length=160)


class ProviderPatchRequest(BaseModel):
    """行级 PATCH（model-admin design §6.1.3/§7.2）：expected_version + 允许字段子集.

    只允许 Provider 级标量配置；id/models 不可经 PATCH 修改（用模型级端点）。
    未提供的字段保持原值；None = 未提供（不是清空语义）。
    """

    model_config = ConfigDict(extra="forbid")
    expected_version: str = Field(min_length=1, max_length=128)
    enabled: bool | None = None
    default_model: str | None = Field(default=None, max_length=160)
    display_name: str | None = Field(default=None, max_length=128)
    timeout_s: float | None = Field(default=None, gt=0, le=7200)
    history_budget_chars: int | None = Field(default=None, ge=1000, le=100_000_000)
    max_input_tokens: int | None = Field(default=None, ge=1, le=8_000_000)
    max_tokens: int | None = Field(default=None, ge=1, le=1_000_000)
    chars_per_token: float | None = Field(default=None, gt=0, le=16)

    @model_validator(mode="after")
    def _patch_requires_one_field(self) -> "ProviderPatchRequest":
        provided = {
            name
            for name in (
                "enabled",
                "default_model",
                "display_name",
                "timeout_s",
                "history_budget_chars",
                "max_input_tokens",
                "max_tokens",
                "chars_per_token",
            )
            if getattr(self, name) is not None
        }
        if not provided:
            raise ValueError("PATCH 至少提供一个要修改的字段")
        return self


class SessionModelRequest(BaseModel):
    """会话模型覆盖（model-admin design §7.6）：provider/model 全限定引用或 null（清除）."""

    model_config = ConfigDict(extra="forbid")
    model: str | None = Field(default=None, max_length=256)

    @field_validator("model")
    @classmethod
    def _model_ref_shape(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip()
        if not value:
            return None
        if "/" not in value or any(ch.isspace() for ch in value):
            raise ValueError("会话模型必须使用 provider/model 全限定引用")
        return value


class ProviderDiscoverRequest(BaseModel):
    """模型发现（model-admin design §6.3.1/§7.5）：只返回候选，不写任何配置.

    api_key 只进内存请求头，不落盘；provider_id 提供时复用其已保存凭据。
    """

    model_config = ConfigDict(extra="forbid")
    base_url: str = Field(min_length=8, max_length=2048)
    wire_protocol: Literal["openai", "anthropic", "google", "lms-chat"] = "openai"
    api_key: SecretStr | None = None
    provider_id: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_-]{0,31}$")

    @field_validator("base_url")
    @classmethod
    def _base_url_http_only(cls, value: str) -> str:
        return _validate_http_base_url(value)


class EvolutionReviewRequest(BaseModel):
    """web 演进建议审批（POST /api/v1/evolution/review，EVO-20260818）."""

    id: str = Field(min_length=4, description="演进建议 ID（EVO-xxx）")
    decision: str = Field(pattern="^(accepted|rejected)$", description="accepted / rejected")
    reason: str = Field(default="", max_length=500, description="拒绝理由（拒绝必填）")
    expected_status: str = Field(
        default="", description="乐观锁: 客户端当前看到的 status，CAS 校验（Approval UX v2 批 1）"
    )
    extra_confirm: bool = Field(
        default=False,
        description="涉边界项（requires_human）单条批准额外确认标志（Approval UX v2 批 1，验证清单 #9）",
    )
    exec_override: bool = Field(
        default=False,
        description="人工显式授权自动执行（方案A EVO-20260929）: 越过边界拦截，仍过权限级别；等价并强于 extra_confirm",
    )


class HumanFileObserveRequest(BaseModel):
    """Explicit authenticated-human physical file observation."""

    model_config = ConfigDict(extra="forbid")
    path: str = Field(min_length=1, max_length=1024, description="当前工作区内相对路径")
    offset: int = Field(default=0, ge=0)
    limit: int | None = Field(default=None, ge=1, le=5000)


class EscalationReviewRequest(BaseModel):
    """web 提权审批（POST /api/v1/escalation/review，EVO-20260923-c58a0bb1 提权闭环）."""

    # Web approval is a task decision, NOT an OS-password collection API.
    # Reject accidental credential payloads rather than silently ignoring them.
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=6, description="提权申请 ID（ESC-xxx）")
    decision: str = Field(pattern="^(approved|denied)$", description="approved / denied")
    note: str = Field(default="", max_length=500, description="审批备注（拒绝理由等，AI 侧可见）")
    ttl_minutes: int = Field(
        default=10, ge=1, le=60, description="批准令牌有效期（分钟，默认 10）"
    )
    # P0-5（安全审查建议书 2026-10-25 S0-2）追加字段：
    expected_sha256: str = Field(
        default="",
        max_length=128,
        description=(
            "展示-审批绑定（防 TOCTOU）: 审批者看到的待审命令 sha256，"
            "来自 escalation/list 返回的 command_sha256；"
            "web 端点必填（缺失 400），与当前待审记录不一致 → 409 stale_review"
        ),
    )
    decided_by: str = Field(
        default="",
        max_length=200,
        description=(
            "已废弃（P0-5）: 审批者身份由服务端派生，本字段一律忽略、不采信；"
            "仅在审计中记为 client_claimed_by（客户端自报）"
        ),
    )
    reviewer: str = Field(
        default="",
        max_length=200,
        description="已废弃（P0-5）: 同 decided_by，忽略不采信，仅审计记录",
    )


class HumanFileEditRequest(BaseModel):
    """Version-protected authenticated-human full-text save."""

    model_config = ConfigDict(extra="forbid")
    request_id: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")
    path: str = Field(min_length=1, max_length=1024, description="当前工作区内相对路径")
    expected_snapshot_ref: str = Field(pattern=r"^artifact://v1/[0-9a-f]{32}$")
    content: str = Field(max_length=1_048_576)
    file_contract_version: Literal[1] = 1


# ── V12-C21 UI-13：GET /api/v1/runtime/budget 只读投影响应契约 ──
# 权威事实来自 D 侧既有只读函数（overload_exhausted_fact.resolve_round_budget /
# LLMClient 声明层 / resolver sources）；web 侧不重算预算、不含凭据、不提供写入口。
# 三态约定：``unknown`` = 事实不可读/不可判定；``None`` = 该层已声明为空（未声明）；
# 具体值 = 已声明事实。两者不得互相冒充。


class RuntimeBudgetMigration(BaseModel):
    """轮次预算「旧默认迁移 vs 显式限制」区分事实（由 D 语义来源派生）.

    只陈述本进程生效的来源事实；**不声称**生产配置迁移状态（Option A 仍 pending）。
    """

    model_config = ConfigDict(extra="forbid")

    state: str
    historical_default: bool
    explicit_limit: bool
    fail_closed: bool
    runtime_override: bool
    continuation_deducted: bool
    unknown: bool


class RuntimeBudgetConfigSource(BaseModel):
    """配置来源层（resolver ``sources``），与语义来源层**分列**显示."""

    model_config = ConfigDict(extra="forbid")

    LLM_MAX_ITERATIONS: str
    LLM_MAX_TOKENS: str
    state: str


class RuntimeBudgetPerRun(BaseModel):
    """每 run 轮次事实：本 settings 层端点不投影（如实标注，不以 0 冒充）."""

    model_config = ConfigDict(extra="forbid")

    rounds_used: Literal["not_projected"]
    rounds_remaining: Literal["not_projected"]
    reason: str


class RuntimeBudgetRoundBudget(BaseModel):
    """UI-13 轮次预算只读投影（13b：无 Owner 授权 Web 写面）."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["known", "no_fixed_limit", "unknown"]
    effective_round_budget: int | None | Literal["unknown"]
    source: str
    runtime_override: bool | Literal["unknown"]
    fixed_hard_stop: bool | Literal["unknown"]
    migration: RuntimeBudgetMigration
    config_source: RuntimeBudgetConfigSource
    per_run: RuntimeBudgetPerRun


class RuntimeBudgetRegistryDeclared(BaseModel):
    """注册表声明值：``None`` = 该层未声明（走 model→provider→global 继承链）."""

    model_config = ConfigDict(extra="forbid")

    state: str
    model_ref: str
    model_max_tokens: int | None | Literal["unknown"]
    provider_max_tokens: int | None | Literal["unknown"]


class RuntimeBudgetDeclaredFacts(BaseModel):
    """D15 权威声明层事实（declared_output_budget_facts 原样透传；web 不推导）。

    state=unknown 表示至少一个声明输入不可读；此时各字段一律 unknown，
    不得用 None（=该层已声明为空）冒充。
    """

    model_config = ConfigDict(extra="forbid")

    state: Literal["observed", "unknown"]
    authority: str
    model_max_tokens: int | None | Literal["unknown"]
    provider_max_tokens: int | None | Literal["unknown"]
    global_max_tokens: int | None | Literal["unknown"]
    global_explicit: bool | Literal["unknown"]
    declared_max_tokens: int | None | Literal["unknown"]
    declared_source: str
    explicit: bool | Literal["unknown"]
    historical_default_value: int | None | Literal["unknown"]
    invalid_inputs: list[str] | Literal["unknown"]


class RuntimeBudgetDeclaredOutput(BaseModel):
    """单次输出预算**声明层**（配置声明；不含每请求解析结果）.

    ``client_max_tokens_source`` 为 ``None`` 时表示 client 未带来源标签
    （client.py 注释：调用方直接构造时显式给定）；``unknown`` 表示事实不可读。
    """

    model_config = ConfigDict(extra="forbid")

    scope: str
    model: str | None
    client_max_tokens: int | None | Literal["unknown"]
    client_max_tokens_source: str | None
    wire_protocol: str | None
    protocol_field_required: bool | Literal["unknown"]
    registry: RuntimeBudgetRegistryDeclared
    declared_facts: RuntimeBudgetDeclaredFacts


class RuntimeBudgetActualRequestParse(BaseModel):
    """单次输出预算**实际请求解析层**（每请求事实；本端点不重算、不冒充）."""

    model_config = ConfigDict(extra="forbid")

    observed: bool
    state: str
    reason: str
    carrier: list[str]
    fields_when_observed: list[str]


class RuntimeBudgetContext(BaseModel):
    """物理窗口事实：声明层窗口 + 每请求占用（未持久化 → unknown）."""

    model_config = ConfigDict(extra="forbid")

    declared_context_window: int | None | Literal["unknown"]
    per_request_input_tokens: Literal["unknown"]
    per_request_remaining: Literal["unknown"]
    window_unverified: Literal["unknown"]


class RuntimeBudgetCostCap(BaseModel):
    """费用上限：仓库无事实源 → 不虚构."""

    model_config = ConfigDict(extra="forbid")

    state: Literal["no_fact_source"]
    tokens: Literal["unknown"]


class RuntimeBudgetOutputBudget(BaseModel):
    """单次输出预算只读投影：声明层与实际请求解析层分列."""

    model_config = ConfigDict(extra="forbid")

    declared: RuntimeBudgetDeclaredOutput
    actual_request_parse: RuntimeBudgetActualRequestParse
    context: RuntimeBudgetContext
    blocked: Literal["unknown"]
    cost_cap: RuntimeBudgetCostCap
    unknown: bool


class RuntimeBudgetWriteControls(BaseModel):
    """本端点不提供任何写入口（如实声明事实，不冒充安全保证）."""

    model_config = ConfigDict(extra="forbid")

    provided_by_this_endpoint: Literal[False]
    adjust: Literal["not_provided"]
    save: Literal["not_provided"]
    cancel: Literal["not_provided"]
    restore_default: Literal["not_provided"]
    provider_model_max_tokens_write_surface: str
    round_budget_write_surface: str


class RuntimeBudgetProjection(BaseModel):
    """``GET /api/v1/runtime/budget`` 响应契约（V12-C21 UI-13 后端只读投影）."""

    model_config = ConfigDict(extra="forbid")

    read_only: Literal[True]
    observed_at: str
    round_budget: RuntimeBudgetRoundBudget
    output_budget: RuntimeBudgetOutputBudget
    write_controls: RuntimeBudgetWriteControls
