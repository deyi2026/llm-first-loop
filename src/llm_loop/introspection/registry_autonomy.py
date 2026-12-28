"""Autonomous Mandate 工具注册（autonomy_grant / autonomy_revoke / autonomy_status）."""

from __future__ import annotations

from llm_loop.core.message import ToolResult
from llm_loop.introspection.registry_host import RegistryHost
from llm_loop.introspection.tools_autonomy import AUTONOMY_TOOL_DEFS


def tool_defs() -> list[dict]:
    return AUTONOMY_TOOL_DEFS


def execute(name: str, args: dict, host: RegistryHost) -> ToolResult | None:
    if name == "autonomy_grant":
        from llm_loop.introspection.tools_autonomy import run_autonomy_grant

        return run_autonomy_grant(host.ctx, host, args)
    if name == "autonomy_revoke":
        from llm_loop.introspection.tools_autonomy import run_autonomy_revoke

        return run_autonomy_revoke(host.ctx, host, args)
    if name == "autonomy_status":
        from llm_loop.introspection.tools_autonomy import run_autonomy_status

        return run_autonomy_status(host.ctx, host, args)
    if name == "autonomy_authorize":
        from llm_loop.introspection.tools_autonomy import run_autonomy_authorize

        return run_autonomy_authorize(host.ctx, host, args)
    return None
