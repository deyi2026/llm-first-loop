---
title: 本机 oMLX 新模型登记进注册表前必须实测可加载（/v1/models 列出 ≠ 可用）
scenario: "把本机 oMLX(127.0.0.1:8088) 上新出现的模型登记进 data/providers.local.json 的 omlx.models 时，用 /v1/models 列表判断“这个模型可用”，据此直接写 enabled:true 条目并填能力字段。"
root_cause: "2026-12-19：Qwen4-35B-A3B-DFlash2 出现在 8088 的 /v1/models（model_type=llm, max_model_len=1048576），但 4 个不同请求形态的 chat 请求均在 10ms 内返回 HTTP 409，服务端报 81 个参数不在模型定义中，属服务端加载失败后的缓存状态，与请求形态无关。"
solution: 登记前先对目标模型发最小 chat 探测（普通对话 / 带 tools / enable_thinking=false / 流式+include_usage），按实测结果填 reasoning*、send_tool_choice、multimodal；context 与文本/多模态可用服务端声明（max_model_len、model_type）。若返回 409 “unavailable after a previous load failure”，说明权重与架构定义不匹配、omlx 已缓存失败态，此时不要写 enabled 条目（会向会话与 web 暴露一选就失败的模型，且能力字段无法实测只能瞎填），先让用户修文件并 reload。
evidence: "本会话工具回执：curl POST http://127.0.0.1:8088/v1/chat/completions ×4（t1 普通 / t2 tools+tool_choice=auto / t3 chat_template_kwargs.enable_thinking=false / t4 stream+include_usage）→ http=409，t=0.0073/0.0026/0.0025/0.0009 s；响应体 error.type=invalid_request_error，message=“Model 'Qwen4-35B-A3B-DFlash2' is unavailable after a previous load failure: Received 81 parameters not in model: candidate_selector.hidden_projection.weight, candidate_selector.predecessor_codebook, candidate_selector.successor_codebook, fc.weight, hidden_norm.weight, layers.0..4.{attention_conv,mlp,mlp_conv,self_attn}.*, norm.weight.. Reload models after fixing the files to retry.”；未写注册表：data/providers.local.json sha256 仍为 cb45ae765c159279fdf46193497b6d63a13bfc909cb8eb6492690b9746de53c8（19619 B, mtime 2026-12-19 11:18:53）。"
tags: [omlx, model-registry, providers.local.json, probe-before-register, fail-closed]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-19T14:43:09.185455+08:00"
updated_at: "2026-12-19T14:43:09.185455+08:00"
supersedes: [EXPERIENCE-20261026-修改-lfl-运行时模型注册表的正道-web-服务-api-v1-providers-管理-api]
---