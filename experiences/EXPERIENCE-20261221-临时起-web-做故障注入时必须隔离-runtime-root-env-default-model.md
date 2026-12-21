---
title: 临时起 web 做故障注入时必须隔离 runtime root/.env（default-model 接口会持久化 .env）
scenario: 为 N3 be8d2942 缺项③做可控故障注入：用本地 mock provider 起临时 llm_loop.web（-m llm_loop.web），通过 POST /api/v1/providers/default-model 切换默认模型来跑 429/超时/fallback 场景。
root_cause: ""
solution: "不要以仓库根作为临时实例的 runtime root（否则 provider_admin._dotenv_value_source 在 .env 已含 LLM_MODEL 时走 dotenv 持久化分支，把生产 .env 的 LLM_MODEL 改成 mock 模型）。为临时实例构造隔离 runtime root：复制 .env 与 runtime.toml 并改写 data_dir 到 ~/.cache 临时目录，设置 LFL_RUNTIME_ROOT=隔离根、LFL_ENV_FILE=副本 .env、LFL_WORKSPACE_ROOT=仓库根、cwd=隔离根；运行前后比对 .env mtime 以确认未触碰生产配置。若已误写，恢复为 runtime.toml/[llm] model 与注释一致的默认值并用 GET /api/v1/providers 复核 configured/runtime default。"
evidence: 实测 2026-12-21：首轮 harness（runtime root=repo）运行后 .env 第 12 行为 LLM_MODEL=mock-refused/m-refused；恢复为 glm/glm-5.3-flash 后 GET /api/v1/providers 显示 configured_default_model/runtime_default_model 均 glm/glm-5.3-flash；改为隔离 runtime root 的末次运行前后 .env mtime 均为 1797819174（未变）。证据：data/verification/n3-gap3-fault-injection-20261221/evidence.md §4。
tags: [fault-injection, provider-admin, dotenv, isolated-runtime, n3-be8d2942]
source:
  session_id: 92e0a995-8245-4ace-a79b-97f9011d3902
  task_id: TASK-a7d707b0-006
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-21T10:17:43.700855+08:00"
updated_at: "2026-12-21T10:17:43.700855+08:00"
---

根因：web/provider_admin.py::set_default_model 在 LLM_MODEL 键存在于 .env 时判定 source=dotenv，直接 _set_dotenv_value 持久化该键并更新进程运行默认。隔离实例若沿用仓库根的 .env（LFL_ENV_FILE 未改）就会写生产配置。修复姿势：_isolated_runtime_root(tag) 复制 .env+runtime.toml 到 ~/.cache/.../runtime-<tag>，改写 data_dir/lfl_data_dir 与 port，设置 LFL_ENV_FILE 指向副本；每次运行前记录 .env mtime 并在运行后断言不变。