---
title: Strata 的 prompt 缓存是精确整串匹配：真前缀都不复用，尾巴不变更不可能
scenario: "判断某本地推理引擎（Strata）的 prompt 缓存能否复用\"改过前面、尾巴不变\"的请求，以及在多轮/共享系统提示场景能否吃到缓存收益。"
root_cause: Strata 走 tokens 级精确整串匹配：只有本次 prompt 与缓存条目完全一致才命中（且仍重算末 5 个 token）。它不做 llama.cpp 式 common-prefix 复用，更无后缀复用。更根本的是 KV cache 因果性——尾巴的 KV 由旧前缀决定，前缀一变全部失效，后缀复用在因果 transformer 上结构性不可能。
solution: "测缓存时要分开量三件事：①原串重放是否命中（cache_n = prompt_tokens−5）；②真前缀能否复用（前缀缓存判据）；③尾巴不变、前面改料能否复用（后缀判据）。判据只认引擎自报 timings.cache_n/prompt_n，不用 wall 或 TTFT 推断。设计上：不要把\"多轮对话/共享长系统提示/同文档多问\"当成能吃缓存的场景，在 Strata 上这类都是全量 prefill（1.3–1.6k token ≈ 1.1s）；只有逐字节相同的重放能从 ~1.1s 掉到 30–70ms。另注意首次请求的 13s 是权重冷触，不可当作 prefill 基线。复现：起服务 `strata launch --family qwen --model iq3_s --yes --no-tui`，再跑 `python3 .strata/lab/cache5.py`，应看到 C/D/E 三条 cache_n=0 而 B/B2/B3/B4 为 1334。"
evidence: "实测（qwen3.8-flash-next-iq3_s, 64K ctx, strata 0.2.22）：P=H+T+Q 1339 token；B_hit_P cache_n=1334(重算5, 32.5ms)；C=X+T+Q(尾巴逐字节不变、前缀换成新料) cache_n=0/重算1535/1130ms；D=H+M+T+Q(头尾都逐字节不变、中间插400字) cache_n=0/重算1627/1094ms；E=H+Q(710 token, 是 P 的字节级真前缀) cache_n=0/重算710/479ms；B2/B3/B4 三次复验均 1334 命中(65-67ms)，排除容量淘汰。脚本 .strata/lab/cache5.py。"
tags: [strata, prompt-cache, kv-cache, prefix-cache, benchmark-judgement]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T20:05:13.270139+08:00"
updated_at: "2026-11-27T20:05:13.270139+08:00"
---