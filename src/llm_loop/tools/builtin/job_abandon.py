"""Human-authorized disposition for an orphaned background execution.

授权边界：``abandoned`` 是人工处置事实；模型自报参数（例如从前的 ``confirm=true``）
不构成人工批准。本工具声明 ``requires_human_approval = True``：只有宿主安装的
交互式审批回调（CLI ApprovalBridge）实际批准后，ToolRegistry 才会在本次调用
上下文授予 ``current_human_approval_grant``；web/feishu/单条模式无审批回调 →
fail-closed（BLOCKED，不执行）。绕过 registry 直接调用本工具而缺宿主授予同样拒绝。
"""

from __future__ import annotations

from llm_loop.core.message import ToolResult, ToolResultStatus
from llm_loop.core.run_context import current_human_approval_grant, current_session_id
from llm_loop.tools.builtin.job_registry import JobRegistry


class JobAbandonTool:
    name = "job_abandon"
    requires_human_approval = True
    description = (
        "人工处置入口：把本会话『仅剩 durable orphan 事实、本进程无句柄』的后台任务"
        "按结果未知（abandoned）登记终态，解除未验证句柄阻塞。"
        "授权: 需宿主侧人工批准（CLI 交互式审批确认）；模型参数不构成授权，"
        "无审批通道的会话（web/feishu/单条模式）会被 fail-closed 拒绝。"
        "何时用: 用户明确授权放弃/接受结果未知，且 job_output 显示 state=orphaned、"
        "local_handle=false；不用于仍在本进程运行的任务。"
        "语义: 不宣称完成或失败，不重连/kill/重启/重放；只记录人工处置事实。"
        "失败对策: 本进程仍持有句柄（请用 wait/job_kill）、已终态或非当前会话时如实拒绝。"
    )
    parameters = {
        "type": "object",
        "properties": {
            "job_id": {
                "type": "string",
                "description": "后台任务 ID（后台启动回执中的 job_id）",
            },
            "reason": {
                "type": "string",
                "description": "人工处置依据（用户明确授权的原话/原因）",
            },
        },
        "required": ["job_id", "reason"],
    }

    def execute(self, **kwargs) -> ToolResult:
        grant = current_human_approval_grant.get()
        if not (isinstance(grant, tuple) and len(grant) == 2 and grant[0] == self.name):
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content=(
                    "[未授权] job_abandon 需要宿主侧人工批准（交互式审批确认）；"
                    "模型参数不构成授权，本次未执行。"
                ),
                tool_call_id="",
                tool_name=self.name,
            )
        job_id = str(kwargs.get("job_id", "") or "").strip()
        if not job_id:
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content="[参数错误] 缺少必填参数 'job_id'",
                tool_call_id="",
                tool_name=self.name,
            )
        reason = str(kwargs.get("reason", "") or "").strip()
        if not reason:
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content="[参数错误] 缺少必填参数 'reason'（人工处置依据）",
                tool_call_id="",
                tool_name=self.name,
            )
        requester = current_session_id.get() or ""
        ok, detail = JobRegistry.instance().abandon(
            job_id,
            requester_session_id=requester,
            reason=reason,
        )
        if not ok:
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content=f"[无法登记 abandoned] job_id={job_id}: {detail}",
                tool_call_id="",
                tool_name=self.name,
            )
        return ToolResult(
            status=ToolResultStatus.SUCCESS,
            content=f"[已登记 abandoned] job_id={job_id}（{detail}）",
            tool_call_id="",
            tool_name=self.name,
        )
