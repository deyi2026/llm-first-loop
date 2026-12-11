---
title: 隔离实例启动 exit=2 缺 LLM_API_KEY/LLM_BASE_URL 的最小修复：LFL_ENV_FILE 指向的 .env 补假凭据+独立 loopback stub
scenario: "用 env -i + LFL_ENV_FILE 启动隔离 web 实例（python -m llm_loop.runtime.launch web --config runtime.toml）时 exit=2，日志先打印 identity_ok=True 与 manifest 写入隔离根，随后报「缺少必填环境变量: LLM_API_KEY, LLM_BASE_URL」。原因是 stage 脚本生成的隔离 .env 只含 WEB_* 三项，而 LLM 两项是后来手工追加的；缺 key 的校验发生在 launch 的 --dry-run 分支之前，所以 dry-run 也复现。"
root_cause: ""
solution: "最小修复=只改 LFL_ENV_FILE 指向的 .env（保持 0600），追加两行：随机生成的假 key（进程内生成，值不落任何回执/命令行）与 LLM_BASE_URL=http://127.0.0.1:<独立 stub 端口>/v1；stub 用既有 loopback_stub.py 的逐字节副本，--port 独立、--log 独立证据 JSONL；launch 命令本身零改动。启动顺序必须 stub 先、web 后。验证链：①修复前 dry-run 复现 exit=2；②修复后 dry-run EXIT=0 且 sources 只含 dotenv/runtime_toml/launch_default、ignored_shell_env={}、LLM_API_KEY 被启动器自脱敏为 <secret:Nchars>；③C4 预检 ok=true；④实机：web 仅 127.0.0.1 监听、stub 仅 127.0.0.1 且日志 auth_scheme=Bearer auth_len=7+len(key) 证明假 key 生效；⑤生产五 manifest 哈希与基线一致。"
evidence: "2026-12-05 本机实测：修复前 dry-run 退出码 127(命令拼错)/错误文本「缺少必填环境变量: LLM_API_KEY, LLM_BASE_URL」；修复后 dry-run EXIT=0（effective config 全落 iso-b18 根）；precheck_c4_b18_venv_llm.json ok=true exit_code=0（19 pass + C05b warn 与修复前一致）；实机 PID 91916 仅 127.0.0.1:8918 + 5 条 127.0.0.1 ESTABLISHED，stub PID 91886 仅 127.0.0.1:18918；stub_18918.jsonl seq3 auth_scheme=Bearer auth_len=36；生产 manifest fae362ad…/9cf0b466…/c81cde89…/c8490a71… 未变；回执中假 key grep 计数 0。"
tags: [isolation, launch, env-file, loopback-stub, fake-credentials, dry-run]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-05T12:12:51.628374+08:00"
updated_at: "2026-12-05T12:12:51.628374+08:00"
---