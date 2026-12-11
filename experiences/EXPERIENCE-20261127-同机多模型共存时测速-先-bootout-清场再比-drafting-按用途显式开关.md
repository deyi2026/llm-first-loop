---
title: 同机多模型共存时测速：先 bootout 清场再比，drafting 按用途显式开关
scenario: "本机多模型共存时给某一个模型测速/评估，需要判断\"慢\"是模型/配置问题还是宿主机内存被别的模型占满。"
root_cause: 同机其他模型服务（llama-server 54.8GB mmap、35B/27B MLX 常驻）把统一内存压到换页：swap 满、compressor 30GB，GPU 推理每步等页，decode 掉到 1/2；且 launchd KeepAlive 会让 kill -TERM 立刻复活（实测 omlx 3 秒内换新 PID），必须 bootout 才真停。
solution: 测速前先清场并记住两件事：①停止方式用 launchctl bootout gui/$(id -u)/<label>（kill 会被 KeepAlive 复活），事后 bootstrap 回去；②记录前后 vm.swapusage/compressor 作为对照证据，再比较同提示词同 max_tokens 的中位数。另：引擎自带的 drafting 探针按 code+chat 混合判断，chat 拖后腿时会把明明对代码有 +87% 的草稿关掉，代码用途要显式 --drafting on。
evidence: 清场前（四个本地模型服务在跑）：swap used 72443MB/73728MB、compressor 29.9GB、loadavg 6.7-11.1 → 同一请求 200 token decode 中位 26.8 tok/s。用 launchctl bootout 卸掉 homebrew.mxcl.omlx / local.llama.qwen8901 / local.mlx.qwen8901 / local.startlux.decision8091 后：swap used 1584MB、compressor 2.4GB → 同一请求 55.3-55.8 tok/s（n=5，2.08x）。矩阵：中文散文 off 55.5 / on 51.7；Python 代码 off 40.0 / on 74.9（n=3）。
tags: [benchmark, memory-pressure, launchctl, drafting, local-llm]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T18:24:06.801805+08:00"
updated_at: "2026-11-27T18:24:06.801805+08:00"
---