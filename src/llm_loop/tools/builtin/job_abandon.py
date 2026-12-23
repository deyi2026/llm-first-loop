"""Human-authorized disposition for an orphaned background execution."""

from __future__ import annotations

from llm_loop.core.message import ToolResult, ToolResultStatus
from llm_loop.core.run_context import current_session_id
from llm_loop.tools.builtin.job_registry import JobRegistry


class JobAbandonTool:
    name = "job_abandon"
    description = (
        "人工处置入口：把本会话『仅剩 durable orphan 事实、本进程无句柄』的后台任务"
        "按结果未知（abandoned）登记终态，解除未验证句柄阻塞。"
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
            "confirm": {
                "type": "boolean",
                "description": "必须为 true：确认该任务结果未知，按 abandoned 登记终态",
            },
        },
        "required": ["job_id", "reason", "confirm"],
    }

    def execute(self, **kwargs) -> ToolResult:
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
        if kwargs.get("confirm") is not True:
            return ToolResult(
                status=ToolResultStatus.FAILURE,
                content="[未授权] 需 confirm=true 确认：该任务结果未知，按 abandoned 登记终态",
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
