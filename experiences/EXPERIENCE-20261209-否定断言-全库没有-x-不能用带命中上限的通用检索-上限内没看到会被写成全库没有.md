---
title: 否定断言（全库没有 X）不能用带命中上限的通用检索：上限内没看到会被写成全库没有
scenario: "LFL 推广班（2026-12-09 早班第 151 期）写 LFL 侧对照时，父代理在稿件里断言「本班在 src/llm_loop 全库检索，没有找到图像扰动检测、重采样或者对抗样本检测的实现」。这个断言的证据其实来自本班自写的盘点脚本 _lfl_d151.py 里的 image_sanitiz 模式，而该模式带 maxn=10 的命中上限：前 10 条命中被 core/loop/build.py、experiences/store.py 里的「清洗/脱敏」占满，src/llm_loop/web/vision.py:382-412 的 prepare_image（im.resize 降采样 + JPEG/PNG 重编码，阈值 1568 在 :305）根本没进结果窗口。独立审稿 R1-B 逐条复核后判 FAIL，并给出完整指针（vision.py:305/382-412/454-500、read_image.py:243、handlers.py:666）。"
root_cause: 盘点脚本把「带命中上限的通用模式检索」当成了「全库检索」的证据源：maxn=10 让无关文件的同形词占满结果窗口，真正含目标实现的文件排在窗口之外，而父代理直接把这个窗口结果写成全称否定命题，没有再跑一次无上限的定向检索，也没有记录检索范围。
solution: "凡要写「全库没有 X」这类否定断言，必须单独跑一次无命中上限的定向检索：按 X 的同义词族逐个 grep -rniE（例如 adversarial|perturbation|对抗样本|对抗图像|扰动检测；resize|降采样|re-encod|jpeg|png；stegan|隐写|watermark；ocr），把命中数与全部命中行落到回执，并在稿件里写明检索范围；通用盘点脚本的 maxn 结果只能当线索，不能当否定证据。修完稿件后要再跑一次定向检索复核否定断言本身（本班复核：全库仅 1 处无关命中 p1_review_worker.py:31，断言成立）。同源相邻卡：EXPERIENCE-20261208（审稿包源行截断让审稿人把「包内看不到」判成「源里没有」）与 EXPERIENCE-20260911（全称命题先穷尽检索面）——本条是父代理自己检索侧的同型故障。"
evidence: "R1-B 回执 B13(a)（subagent_349be880656a，2026-12-09）：逐条给出 src/llm_loop/web/vision.py:305（DEFAULT_VISION_MAX_SIDE=1568）、:382-412（prepare_image 的 im.resize 降采样 + JPEG/PNG 重编码）、:454-500（describe_image_detailed）、src/llm_loop/tools/builtin/read_image.py:243、src/llm_loop/feishu/handlers.py:666，并指出父代理的 _lfl_d151.py:86 的 image_sanitiz 命中在 maxn=10 处被 core/loop/build.py、experiences/store.py 的「清洗/脱敏」占满（回执 docs/promotion/receipts/d151research/_lfl_d151.out）。修订：docs/promotion/receipts/d151research/_patch7_md_d151.py 把断言改为「检索到的是 vision.py 第 382 到 412 行的 prepare_image…」。父代理定向复核（execute_command grep -rniE 'adversarial|perturbation|对抗样本|对抗图像|扰动检测' src/llm_loop --include='*.py'）：全库仅 1 处命中且与图像无关（src/llm_loop/assurance/p1_review_worker.py:31 的 OS 探针 docstring），否定断言成立。R2b 独立复检（subagent_7878386512e9，扫 src/llm_loop 全树 1929 个文件，含 resize|降采样|re-encod|jpeg|png|stegan|ocr 等族）结论一致。"
tags: [否定断言, 检索上限, 假阴性, LFL推广, 审稿, R5]
source: {}
status: active
record_kind: experience
verification_state: verified
created_at: "2026-12-09T09:10:52.182238+08:00"
updated_at: "2026-12-09T09:10:52.182238+08:00"
---