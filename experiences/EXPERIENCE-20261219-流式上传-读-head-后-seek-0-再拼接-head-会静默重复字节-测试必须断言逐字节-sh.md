---
title: 流式上传「读 head 后 seek(0) 再拼接 head」会静默重复字节；测试必须断言逐字节/sha256 而非仅几何
scenario: multipart 流式上传先读 64KiB 头窗口做类型嗅探，随后 seek(0) 复位，再把 head 拼到后续读取结果前面（head + file.read(...)）。
root_cause: head 窗口与后续读取都从字节 0 开始，拼接后前段重复；而解码型校验（几何、读回）只看能否解码，不看字节是否与上传一致。
solution: "上传流只消费一次：不要 rewind。让下游先回放 head（如 _iter_upload_chunks(upload, head) 先 yield head 再续读），图片路径从当前位置续读。测试必须断言存储字节与上传字节逐字节相等且 sha256 一致，并覆盖 head 窗口两侧（小图与 >head 大图各一例）；只断言宽高/格式会让这类损坏静默通过。当前性验证：grep -n \"_iter_upload_chunks\" src/llm_loop/web/routes.py 确认 head 回放仍在、_prepare_upload 内无 upload.file.seek(0)。复现：跑 pytest tests/web/test_upload_stream.py::test_image_bytes_are_stored_verbatim_across_the_head_window 应 passed；若把 head 回放改回 seek(0) 后拼接，该用例应失败。"
evidence: "独立合并审查 subagent_2f6e0c7d9fe3 判 P0：≤64KiB 的图被整份复制两份仍可解码，sha256/size 记录在损坏字节上，读回完整性+几何校验全绿；修复提交 0c42ca339 后 tests/web/test_upload_stream.py::test_image_bytes_are_stored_verbatim_across_the_head_window（小图与 >64KiB 大图各一例，断言 size/sha256/存储字节）通过。"
tags: [upload, streaming, bug, testing, sha256]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-19T16:37:08.027409+08:00"
updated_at: "2026-12-19T16:37:08.027409+08:00"
---