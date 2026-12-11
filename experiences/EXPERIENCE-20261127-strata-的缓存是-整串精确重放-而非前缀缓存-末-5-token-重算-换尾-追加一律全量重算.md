---
title: "Strata 的缓存是\"整串精确重放\"而非前缀缓存：末 5 token 重算，换尾/追加一律全量重算"
scenario: "评估\"把 StateBraid/llama.cpp 式前缀缓存策略用在 Strata 上\"是否成立，需要判定 Strata 自身缓存的命中语义。"
root_cause: "Strata 的 Qwen 引擎把 KV 复用做成\"整串精确匹配\"的多条目缓存（LRU 至少 3 条），命中后仍重算末 5 个 token；它不维护前缀树，因而无法对\"共享前缀 + 不同后缀\"或\"已缓存串 + 追加内容\"复用。文档只谈 expert cache（内存层），不描述 KV 缓存语义，容易让人按 llama.cpp 的 prefix cache 心智模型误判。"
solution: "把 Strata 缓存当\"重放缓存\"用：只有逐字节相同的请求重放才值得（2731 tok 的 prefill 从 1807ms 降到 37ms，wall 2.0s→0.2s）。判断命中只看 timings 的 cache_n：等于 prompt_tokens−5 才算命中，等于 0 就是全量重算；不要用 wall 或 TTFT 推断命中。多轮/共享系统提示场景别指望它，必要时应用层裁前缀或换引擎。当前性验证：起服务后跑 python3 .strata/lab/cache3.py &lt;model&gt;，X1_base_exact 应报 cache_n=prompt_tokens−5，X2_extended（追加 8 token）应报 cache_n=0、prompt_n=prompt_tokens。"
evidence: "Strata 0.2.22 + Qwen3.8-Flash-Next IQ3_S（engine 0.1.69, 64K ctx, macOS 26.5.1, M5 Max 128GB），OpenAI 兼容端点 /v1/chat/completions 的 timings 字段实测：①同串重放 1760 tok → cache_n=1755, prompt_n=5, prompt_ms 78（wall 0.18s）；②同前缀换尾（P+S1 vs P+S2）→ cache_n=0, 全量 1760 tok 重算 1109ms；③已缓存串追加 4/8 tok → cache_n=0, 1768 tok 全算 1153ms；④短前缀（898 tok，是 P 的前缀）→ cache_n=0；⑤高熵随机串 A/B/A/A+后缀/A：A=0、B=0、A 再放=1043/1048、A+后缀=0、A 再放=1043；⑥另一次运行 r1/r2/r3 三个不同串各自重放都命中 → 缓存保留 ≥3 条。末 token 重算量恒为 5（1760−1755、1544−1539、1048−1043）。"
tags: [strata, kv-cache, prefix-cache, statebraid, inference-semantics]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T19:58:27.672080+08:00"
updated_at: "2026-11-27T19:58:27.672080+08:00"
---