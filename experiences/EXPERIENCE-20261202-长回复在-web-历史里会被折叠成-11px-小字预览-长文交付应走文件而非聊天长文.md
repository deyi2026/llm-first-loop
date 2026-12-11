---
title: 长回复在 Web 历史里会被折叠成 11px 小字预览——长文交付应走文件而非聊天长文
scenario: 在 LFL Web 端输出超过约 8KB 的长篇报告（Markdown 宽表格为主）作为聊天回复时，用户看到的是「长消息预览 · N KB」折叠行：展开后是 11px 等宽字体的 pre 块，表格被压成窄列、行高压缩，文档完全不可读；用户在 Web 聊天里读不到内容。
root_cause: Web 历史加载路径存在按字节阈值的折叠分支（compact 投影 >8192 字节即降级为 512 字符预览 + 引用），而该预览的样式是为「工具活动明细」设计的 11px 等宽 pre，不是为长文档阅读设计的；长文一旦落在聊天消息里就必然被降级。
solution: "长文不要只放在聊天回复里。正确姿势：(1) 把完整正文写成 Markdown 文件落到工作区（本地一次性产物放 deliverables/，该目录已被 .gitignore 覆盖，不污染仓库）；(2) 调用 present_files 声明交付物，用户从 Web 会话「出产物」面板点击打开——FilePreviewView 对 .md 走 renderMarkdown 正常排版，字号与表格宽度正常；(3) 聊天回复只留结论摘要 + 文件指针，正文不要复述。判定依据（本次实测）：src/llm_loop/web/routes.py 的 compact 投影对 model_dump_json 超过 8192 字节的消息改写为 content[:512] + history_preview 引用；webui/src/components/conversation/MessageItem.tsx 把 history_preview 行渲染成「长消息预览」；webui/src/tokens/conversation.css 的 .v2-tool-activity-detail 为 font-size:11px 等宽 pre。实测一条 9892 字节的中文长回复被折叠，一条 6662 字节正文+1100 字节 reasoning 的回复约 8022 字节、勉强未触发折叠——阈值取决于序列化后总长而非纯正文长度。"
evidence: "实测记录：本次会话两条长回复的 UTF-8 字节数（content/reasoning 分别计数）为 9892B（被折叠）与 6662B+1100B（未折叠）；代码位置 src/llm_loop/web/routes.py compact 投影分支（8192 阈值）、webui/src/components/conversation/MessageItem.tsx history_preview 渲染分支、webui/src/tokens/conversation.css .v2-tool-activity-detail（font-size:11px; font-family: code; max-height:min(50vh,360px)）；FilePreviewView.tsx:25 MD_EXT=/\.(md|markdown)$/i 且 519-522 对 md 走 renderMarkdown；.gitignore:125 覆盖 /deliverables/；本次已用 present_files 成功声明并由出产物面板渲染。"
tags: [web-ui, 长文交付, present_files, 历史折叠, markdown]
source: {}
status: active
record_kind: lesson
verification_state: verified
created_at: "2026-12-02T18:22:07.923897+08:00"
updated_at: "2026-12-02T18:22:07.923897+08:00"
---