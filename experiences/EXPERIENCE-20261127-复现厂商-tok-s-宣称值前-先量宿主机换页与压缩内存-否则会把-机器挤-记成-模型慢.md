---
title: "复现厂商 tok/s 宣称值前，先量宿主机换页与压缩内存，否则会把\"机器挤\"记成\"模型慢\""
scenario: 用户要求在本机实测某个本地推理引擎的宣称速度（宣称 M5 Max 128GB 上 108.9–114.5 tok/s）。
root_cause: "同一台机器上 decode 速度受宿主机内存压力影响极大：当 sysctl vm.swapusage 显示 swap 已用 72GB/72GB、vm_stat 压缩内存 30GB、loadavg 7–10 时，GPU 推理会被拖到宣称值的 1/4，而模型本身是全额常驻的（引擎自报 TotalAlloc 21.77GiB，GPU 占用 19%），容易被误判为\"引擎/量化有问题\"。"
solution: "测速流程里固定加一条前置采样：sysctl -n vm.swapusage、vm_stat（看 compressor/inactive）、sysctl -n vm.loadavg、kern.memorystatus_vm_pressure_level，并与引擎自报的常驻足迹对照。若 swap 接近占满，先声明\"本数字是当前负载下的实测值、不是硬件上限\"，再决定是否清场重测。测速同时避免并发跑自己的探测命令（会污染 min–max）。"
evidence: "实测：Strata 0.2.22 + Inkling-2-Mini SQ-20，engine 自报 build=SQ-20 18.02GiB、TotalAlloc 21.77GiB、GPU 23.2/107.5GiB(19%)；strata bench standard-v1 decode 中位数 short 45.1（13.6–58.3）、4k 20.5、16k 14.2，单请求峰值 74.8 tok/s，200-token 稳定段约 23–27 tok/s；同期 sysctl vm.swapusage used=72443MB/73728MB、compressor 29.8GB、loadavg 6.7–11.1。宣称值 108.9–114.5（v0.2.19 release notes, Apple M5 Max 128GB）。因果归因（压力导致降速）为推断，未做清场对照。"
tags: [benchmark, tok/s, memory-pressure, swap, measurement-integrity]
source: {}
status: invalid
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T17:54:35.849295+08:00"
updated_at: "2026-11-27T20:15:21.975323+08:00"
---