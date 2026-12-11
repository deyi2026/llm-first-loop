---
title: 共享 Mac 上 tok/s 能差 2–4 倍：短样本与外部负载是主要假象源，稳态必须报窗口曲线+loadavg
scenario: "在共享 Mac 上复现厂商 tok/s 宣称值，需要判断\"数字低\"是模型/引擎问题还是宿主机负载问题。"
root_cause: "三类偏差叠在一起：①外部负载——loadavg 4 vs 18 时同一配置 decode 差约 2 倍，且窗口速度在一次生成内单调爬升（先慢后稳）；②样本太短——max_tokens=8 的请求被 MTP 草稿的少数 verify 步骤放大，能报出 77–109 tok/s 这种不可复现的数；③真正的冷启动——模型刚加载后首个请求 prompt 会被权重首次触达拖慢（2731 tok 用 13844ms vs 热态 1807ms），把它计入\"冷 prefill\"会高估 7 倍。"
solution: "测速脚本固定三件事：①在测量同窗口记录 sysctl vm.loadavg 与 vm.swapusage，数字必须带负载上下文；②稳态 decode 用 ≥512 token 且报告 64-token 窗口曲线，短样本只作上界参考不进入结论；③把\"冷\"拆成两种：模型刚加载后首个请求（权重首次触达）与\"权重热但内容未命中缓存\"，分别记录 prompt_ms。判据：如果 64-token 窗口单调爬升或随 loadavg 反向变化，就先判宿主环境，不要改模型配置。"
evidence: 同一台 M5 Max 128GB、同一份 Strata 0.2.22 + Qwen3.8-Flash-Next IQ3_S 配置下：loadavg 4.3 时 192-token 生成报 53.4/53.5/54.4 tok/s；loadavg 15.4–18.8 时 512-token 生成报 22.3/27.8/28.0/28.6 tok/s（同一次 run 内 64-token 窗口 17.6→24.0 单调爬升）；max_tokens=8 的短请求报 33.7/41.0/77.6/95.9/109.3 tok/s。swap 从 72GB 回落到 1.5GB/3GB 后数字整体上移。官方宣称 108.9–114.5 tok/s。
tags: [benchmark, tok/s, load-average, measurement-integrity, ttft]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T19:58:22.446746+08:00"
updated_at: "2026-11-27T19:58:22.446746+08:00"
---