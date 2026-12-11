---
title: HTTP 可用性探针必须跟随重定向读最终状态码，并把首跳码当跳板而非结论
scenario: "LFL 推广第 132 期（2026-12-02 晚班）复核 arXiv export API 状态：先 curl 不带 -L 得到 301（http→https 传输层跳板），若据此判断\"API 可用\"或\"被封\"都会错；改用 -sL 跟随重定向后拿到最终 403（134 字节错误页），与午班结论一致。已有卡 EXPERIENCE-20260917-HTTP-303-200 讲的是相反方向——验收\"期望 303 跳登录\"的入口时必须禁用自动重定向，否则链尾 200 会造成假绿；两者方向相反但同源。"
root_cause: ""
solution: "探第三方端点的可用性时：①首跳 301/302 只说明存在跳板，不是结论；②用 -L 跟随后取链尾状态码作为事实；③跟随后仍要按场景排除链尾假绿（验收期望重定向的服务时禁止跟随）。当前性验证：curl -sL -o /dev/null -w '%{http_code}' 'http://export.arxiv.org/api/query?search_query=all:agent&max_results=1' 本班实测 403；不跟随只带 -s 时会看到 301。"
evidence: "docs/promotion/STATUS-20261202-daily132.md 的调研与未核验项小节（20:2x CST 复验记录：不跟随 301、跟随后 403、134 字节错误页）；与已有卡 experience:EXPERIENCE-20260917-HTTP-303-200 的区别已在本卡写明"
tags: [HTTP探针, 重定向, arXiv, 调研]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T20:34:22.061970+08:00"
updated_at: "2026-12-02T20:34:22.061970+08:00"
---