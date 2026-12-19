# 方案评估：图片作为 provider 原生图像块直送多模态模型

- 日期：2026-12-19（宿主本地时区）
- 状态：评估结论，只出设计，不动代码
- 范围：llm-first-loop-mirror 主链路（web 会话 → LLMClient → provider）

## 1. 结论

推荐 **方案 A（线上展开）** 作为第一步，并保留今天的文本投影作为非图像模型与失败回落路径；**不做** 方案 C（把 `Message.content` 改成 block 列表）。实施前必须先补齐 §6 的外部核验。

## 2. 现状（已核验）

用户图片今天不会作为图像块进入主链路模型：

- `Message.content` 恒为 `str`（`src/llm_loop/core/message.py:110`），`to_llm_dict()` 只产出 `{role, content}`（同文件 132-169）。
- 用户附件以 `metadata.attachments` 承载，`_project_user_attachments` 把它投影成 `[attachment_facts]` JSON 文本块（同文件 21-59）。
- 模型需要看图时自行调用 `read_image`，由 `_run_vision` 调视觉后端转录成文本（`src/llm_loop/tools/builtin/read_image.py`）。
- 视觉旁路里已经存在两种 provider 原生图像块编码：OpenAI 兼容 `{"type": "image_url", "image_url": {"url": "data:…;base64,…"}}`（`src/llm_loop/web/vision.py:150`）、Anthropic 兼容 `"type": "image"` 块（`src/llm_loop/web/vision.py:266`）。编码器可复用。

## 3. 硬约束（已核验；标注"未逐行复核"的条目来自只读研究子代理报告）

1. **线上格式是字符串，且有机械闸**：非 str content 记 `content_not_string` 违规（`src/llm_loop/llm/client.py:664`），随后抛 `LLMProjectionError`（未逐行复核：656-665、2101-2139）。把 content 换成 block 列表会直接撞这条闸。
2. **各 provider 适配层对 content 的处理不同**：
   - OpenAI 兼容：请求体直接带 `messages`（未逐行复核：`client.py:2562-2568`）。
   - Anthropic：经 `_to_anthropic_messages(msgs)` 转换（`src/llm_loop/llm/client.py:3162`）；非 tool 消息在转换函数内被字符串化（未逐行复核：4084-4126）。
   - Google：恒 `{"text": str(m.get("content") or "")}`（`src/llm_loop/llm/client.py:4190`）。
   - MiniMax：无独立请求体，走 `wire_protocol` 分发（未逐行复核：`providers.py:127`、`client.py:2275-2303`）。
3. **`input_modalities` 已声明但没有运行时消费者**：字段 `src/llm_loop/llm/providers.py:157`、解析 838、装配 920；本次检索到的其余命中在 web 管理/展示面（`src/llm_loop/web/schemas.py:413-437`），`llm/` 与 `core/` 内除声明与解析外无消费点。
4. **指纹与护栏假设字符串**：
   - 载荷指纹对请求对象 `json.dumps` 后 sha256（`src/llm_loop/llm/client.py:1146-1159`）。
   - `dict_wire_chars` 用 `len(str(content))`（未逐行复核：`src/llm_loop/core/message.py:330`）。
   - cache_guard 用 `len(c)`、把 content join 成 blob、submit_ratio 用 `dict_wire_chars`（未逐行复核：`cache_guard/guard.py:211-212,328,254`）。
   - `estimate_input_tokens` 对整个 messages `json.dumps` 后折算（未逐行复核：`llm/output_budget.py:122-129`）。
   - `stable_digest` 以 `{role, content, metadata}` 哈希（未逐行复核：`core/history.py:1998-2013`）。
5. **持久化与事件日志假设字符串**：durable human 事件硬校验 `isinstance(payload.get("content"), str)`（`src/llm_loop/event_log/store.py:438`）；会话落盘写 `content` 与 `metadata`（未逐行复核：`core/session.py:207-251`）。
6. **仓库内没有 provider 侧图像限制/计费声明**：本地只有附件准入上限（单图 50MiB / 64MP / 单边 65535；每条消息 ≤20 张、≤200MiB，`src/llm_loop/web/attachment_admission.py:60-65`）。

## 4. 方案对比

### A. 线上展开（推荐）

保持 `Message.content: str`；图片仍以 `metadata.attachments` 引用（ref + sha256 + 几何事实，字节已在内容寻址存储里）。只在最后的线上投影点，为 `input_modalities` 含 `image` 的模型把引用展开成 provider 原生图像块；其余模型保持今天的文本投影。

- 优点：不碰持久化、事件日志、回放、压缩与撤回；按模型门控；开关关闭即回到现状。
- 代价：每轮回放都要重读字节并重发 base64（体积约 +33%）；需要为每种 wire 写一处块映射；指纹语义必须显式决定。

### B. 工具中介（现状增强）

保留 `read_image` 的"模型按需看图"语义，把视觉后端换成主模型自身的图像块（tool_result 图像块）。

- 优点：只在需要时付费；改动面最小。
- 代价：OpenAI 兼容线的 tool 消息不支持图像块（需另接一条 user 消息，未核验）；仍是二次描述，不是真正的多模态输入。

### C. 全面多模态消息模型（content: list[blocks]）

持久化、事件日志、压缩、护栏、指纹、回放、撤回全部要改；本次不建议。

## 5. 建议的落地边界（方案 A）

1. **门控**：`input_modalities` 含 `image` ∧ 显式开关 ∧ 图片数/字节在保守上限内。上限必须先按 provider 实测确认（见 §6）。
2. **投影点**：只在 `LLMClient` 送出前的最后一层展开；`Message.content` 与落盘内容保持字符串；绝不把 base64 写进会话或事件日志。
3. **指纹**：对展开后的线上形态计算缓存/护栏指纹，使缓存命中与提交比如实反映实际请求；紧凑形态继续用于历史身份，但必须记录二者差异，以及开关切换会打断前缀缓存这一事实。
4. **失败路径**：provider 拒绝图像块时回落到文本投影并给出可见降级说明，不静默丢图。
5. **可观测**：每轮记录实际走的路径（文本投影 / 图像块）与图片数量，供成本核算。

## 6. 实施前必须先核验（当前未核验）

- 各 provider 的图像块尺寸/字节上限、单图 token 计费、是否支持带图像的前缀缓存。
- MiniMax `wire_protocol` 实际落到哪个请求体构造分支、是否接受图像块。
- 压缩/截断应如何处理图片引用：随消息一起丢弃，还是保留引用但不再展开。
- 工具结果图像块在 OpenAI 兼容线的可行性（方案 B 的前提）。

## 7. 触点清单（按文件，仅位置；由只读研究子代理采集，未逐条复核）

- core/message.py：`Message.content`(110)、`to_llm_dict`(132-169)、`_project_user_attachments`(21-59)、`dict_wire_chars`(314-340)
- llm/client.py：`provider_structure_violations`(638-746)、`_validate_and_strip_provider_structure`(2101-2148)、`chat_stream`(2150-2303)、`_project_provider_replay`(2426-2484)、`_stream_openai`(2552-2592)、`_trace_payload_fingerprint`(1116-1282)、`_stream_anthropic`(3139-3187)、`_to_anthropic_messages`(4064-4145)、`_to_google_contents`(4162-4191)、`_stream_google`(3441)、`_stream_lms_chat`(3697)
- llm/output_budget.py：`estimate_input_tokens`(107-129)；llm/providers.py：`ModelSpec.input_modalities`(157)、`_parse_input_modalities`(838-868)
- cache_guard/guard.py：`_check_tool_results`(207-218)、`_check_submit_ratio`(233-318)、`_check_privacy`(321-348)；cache_guard/outbound_privacy.py：`redact_provider_request`(33-96)
- core/history.py：`_wire_size`(52-80)、`_provider_message_dict`(155-166)、压缩截断(1329-1348)、`stable_digest`(1998-2013)
- core/episode_history.py：`_human_anchor_digest`(589-601)、`_human_ingress_wire_identity`(1130-1146)、计量(918-1087)、legacy 迁移(1394-1410)
- core/recent_continuity.py：(150-175,217-232,255-295,316-339)
- core/session.py：`Session.to_dict`(207-251)、`_message_from_dict`(254-281)、trim(2164-2175)
- core/loop/events.py：`_append_message_event`(216-248)；event_log/store.py：`append_durable_human_message`(428-443)；event_log/replay.py：`_build_message`(242-255)
- core/message_retraction.py：`project_retracted_metadata`(19-34)；core/loop/engine.py：user Message 构造(2276-2301)
- web/routes.py：`_resolve_chat_attachment_facts`(580-591)、`_persist_upload_response`(594-643)；memory/attachments.py：`public_facts`(51-70)、`create`(121-180)
- tools/builtin/read_image.py：`_run_vision`(232-247)；web/vision.py：`_describe_provider`(126-179)、`_describe_minimax`(240-297)

## 8. 工作量判断

- A：中等（client 4-5 处适配 + 门控 + 指纹语义 + 测试 + 文档）。
- B：小（受 OpenAI 兼容线限制）。
- C：大（跨层，不建议）。
