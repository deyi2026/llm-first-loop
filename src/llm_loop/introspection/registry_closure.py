"""交付闭环检查工具注册（delivery_closure_check，RULE-AI-39）."""

from __future__ import annotations

from llm_loop.core.message import ToolResult
from llm_loop.introspection.registry_host import RegistryHost
from llm_loop.introspection.tools_closure import DELIVERY_CLOSURE_CHECK_TOOL_DEF


def tool_defs() -> list[dict]:
    return [DELIVERY_CLOSURE_CHECK_TOOL_DEF]


def execute(name: str, args: dict, host: RegistryHost) -> ToolResult | None:
    if name == "delivery_closure_check":
        from llm_loop.introspection.tools_closure import run_delivery_closure_check

        return run_delivery_closure_check(host.ctx, host, args)
    return None
