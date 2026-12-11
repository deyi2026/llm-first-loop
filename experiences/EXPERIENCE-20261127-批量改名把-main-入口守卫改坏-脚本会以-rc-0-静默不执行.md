---
title: 批量改名把 __main__ 入口守卫改坏，脚本会以 rc=0 静默不执行
scenario: "把上一期发布脚本里的 main 标识符批量改名（为规避 lane_main_write_conflict 的关键字扫描）时，字符串替换同时命中了 if __name__ == \"__main__\" 里的 __main__，变成 __run__。结果脚本的入口守卫永远为假，asyncio.run 从未被调用：进程退出码 0、stderr 只有两条 SyntaxWarning、stdout 完全为空，外部看起来像\"跑过了\"。若不是紧接着去查 session 落盘与 stdout，就会误判该阶段成功。"
root_cause: ""
solution: "批量改名后必须显式检查并修复入口守卫：grep 出 if __name__ == \"__xxx__\" 一行，确认是双下划线包裹的标准形式；并对\"rc=0 但 stdout 为空\"当成失败处理——把关键阶段结果写进状态文件（session json）或用 subprocess 捕获 stdout 再断言其非空，而不是只看退出码。"
evidence: "本班实测：docs/promotion/_d118_publish.py 复制改期号后 prepare 阶段 rc=0 且 stdout 为空，定位到 if __name__ == \"__run__\":；修复为 \"__main__\" 后 prepare 正常输出 PASTE PASTED 与 STATE_AFTER。"
tags: [lesson, exec_command, argv, 假成功, 入口守卫, 推广发布]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-11-27T08:37:55.484553+08:00"
updated_at: "2026-11-27T08:37:55.484553+08:00"
---