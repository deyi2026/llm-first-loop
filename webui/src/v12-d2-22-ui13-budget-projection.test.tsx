import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { BudgetProjectionPanel } from "./components/layout/BudgetProjectionPanel";
import {
  RUNTIME_BUDGET_PATH,
  describeOutputBudget,
  describeRoundBudget,
  describeWriteControls,
  type RuntimeBudgetProjection,
} from "./core/budgetProjection";

function stubFetch(status: number, payload: unknown): string[] {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: RequestInfo | URL) => {
      calls.push(String(input));
      return { status, json: async () => payload } as unknown as Response;
    })
  );
  return calls;
}

// 契约形状取自 C21 schemas.py::RuntimeBudgetProjection（字段名/三态），非自造 schema。
const BASE: RuntimeBudgetProjection = {
  read_only: true,
  observed_at: "2026-12-05T19:00:00+08:00",
  round_budget: {
    status: "known",
    effective_round_budget: 45,
    source: "explicit_env",
    runtime_override: false,
    fixed_hard_stop: true,
    migration: {
      state: "explicit_limit_in_effect",
      historical_default: false,
      explicit_limit: true,
      fail_closed: false,
      runtime_override: false,
      continuation_deducted: false,
      unknown: false,
    },
    config_source: { LLM_MAX_ITERATIONS: "env", LLM_MAX_TOKENS: "env", state: "observed" },
    per_run: {
      rounds_used: "not_projected",
      rounds_remaining: "not_projected",
      reason: "settings_level_projection_no_authoritative_active_run",
    },
  },
  output_budget: {
    declared: {
      scope: "engine_default_client",
      model: "minimax/MiniMax-M3-Pro",
      client_max_tokens: 8000,
      client_max_tokens_source: "model",
      wire_protocol: "anthropic",
      protocol_field_required: true,
      registry: {
        state: "observed",
        model_ref: "minimax/MiniMax-M3-Pro",
        model_max_tokens: 8000,
        provider_max_tokens: 16000,
      },
      declared_facts: {
        state: "observed",
        authority: "llm_loop.llm.output_budget.declared_output_budget_facts",
        model_max_tokens: 8000,
        provider_max_tokens: 16000,
        global_max_tokens: 16000,
        global_explicit: true,
        declared_max_tokens: 8000,
        declared_source: "model",
        explicit: true,
        historical_default_value: null,
        invalid_inputs: [],
      },
    },
    actual_request_parse: {
      observed: false,
      state: "not_observed",
      reason: "per_request_facts_not_persisted",
      carrier: ["llm_request"],
      fields_when_observed: ["output_budget_source", "output_budget_blocked_reason"],
    },
    context: {
      declared_context_window: 262144,
      per_request_input_tokens: "unknown",
      per_request_remaining: "unknown",
      window_unverified: "unknown",
    },
    blocked: "unknown",
    cost_cap: { state: "no_fact_source", tokens: "unknown" },
    unknown: true,
  },
  write_controls: {
    provided_by_this_endpoint: false,
    adjust: "not_provided",
    save: "not_provided",
    cancel: "not_provided",
    restore_default: "not_provided",
    provider_model_max_tokens_write_surface: "/api/v1/providers",
    round_budget_write_surface: "none_owner_authorized",
  },
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("UI-13 预算只读投影（真实契约 /api/v1/runtime/budget）", () => {
  it("请求真实端点并显示 known 轮次预算与分列事实", async () => {
    const calls = stubFetch(200, BASE);
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-round")).toBeTruthy());
    expect(calls[0]).toBe(RUNTIME_BUDGET_PATH);
    expect(screen.getByText("已知（存在固定硬停）")).toBeTruthy();
    expect(screen.getByText("45 轮")).toBeTruthy();
    expect(screen.getByText("显式配置（原样生效，可大于 500）")).toBeTruthy();
    expect(screen.getByText("生效")).toBeTruthy();
    expect(screen.getByText("显式限制生效")).toBeTruthy();
    expect(screen.getByText(/已观测（resolver sources）/)).toBeTruthy();
    expect(screen.getByText(/未投影，不以 0 冒充/)).toBeTruthy();
  });

  it("历史默认（status=no_fixed_limit / effective=null）不显示任何数值上限", async () => {
    stubFetch(200, {
      ...BASE,
      round_budget: {
        ...BASE.round_budget,
        status: "no_fixed_limit",
        effective_round_budget: null,
        source: "historical_default",
        fixed_hard_stop: false,
        migration: {
          state: "historical_default_no_fixed_hard_stop",
          historical_default: true,
          explicit_limit: false,
          fail_closed: false,
          runtime_override: false,
          continuation_deducted: false,
          unknown: false,
        },
      },
    });
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-round")).toBeTruthy());
    expect(screen.getByText("无固定硬停")).toBeTruthy();
    expect(screen.getByText("无固定硬停（不设固定上限；轮次仍计数/展示/审计）")).toBeTruthy();
    expect(screen.getByText("历史默认已迁移，不设固定总轮次硬停")).toBeTruthy();
    expect(screen.getByText("不生效")).toBeTruthy();
    expect(screen.queryByText("45 轮")).toBeNull();
  });

  it("非法值回退如实标注来源与 fail-closed", async () => {
    stubFetch(200, {
      ...BASE,
      round_budget: {
        ...BASE.round_budget,
        effective_round_budget: 200,
        source: "invalid_fallback",
        migration: {
          state: "bounded_fallback_fail_closed",
          historical_default: false,
          explicit_limit: false,
          fail_closed: true,
          runtime_override: false,
          continuation_deducted: false,
          unknown: false,
        },
      },
    });
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByText("200 轮")).toBeTruthy());
    expect(screen.getByText("非法值有界回退（fail-closed）")).toBeTruthy();
    expect(screen.getByText("有界回退（fail-closed）")).toBeTruthy();
    expect(screen.getByText(/fail-closed 是/)).toBeTruthy();
  });

  it("unknown 三态不冒充能力（status/effective/fixed_hard_stop 皆 unknown）", async () => {
    stubFetch(200, {
      ...BASE,
      round_budget: {
        ...BASE.round_budget,
        status: "unknown",
        effective_round_budget: "unknown",
        source: "unknown",
        runtime_override: "unknown",
        fixed_hard_stop: "unknown",
        migration: {
          state: "unknown",
          historical_default: false,
          explicit_limit: false,
          fail_closed: true,
          runtime_override: false,
          continuation_deducted: false,
          unknown: true,
        },
      },
    });
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-round")).toBeTruthy());
    expect(screen.getByText("未知（不可判定，不冒充能力）")).toBeTruthy();
    expect(screen.getAllByText("未知").length).toBeGreaterThan(0);
    expect(screen.getByText(/来源未知/)).toBeTruthy();
    expect(screen.getByText("来源不明，有限上限继续生效（fail-closed）")).toBeTruthy();
    expect(screen.getByText(/有效轮次上限不可判定/)).toBeTruthy();
    expect(screen.queryByText("45 轮")).toBeNull();
  });
});

describe("UI-13 输出预算：声明层与实际请求解析层分列", () => {
  it("实际层未观测时不以声明值冒充实际解析值", async () => {
    stubFetch(200, BASE);
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-output")).toBeTruthy());
    expect(screen.getByText("engine_default_client")).toBeTruthy();
    expect(screen.getAllByText("8000 tokens").length).toBe(1);
    expect(screen.getByText(/未观测（不重算、不以声明值冒充实际解析值）/)).toBeTruthy();
    expect(screen.getByText(/声明层 ≠ 实际请求解析层/)).toBeTruthy();
    expect(screen.getByText(/本层存在未知事实/)).toBeTruthy();
    expect(screen.getByText(/declared_source=模型级声明/)).toBeTruthy();
    expect(screen.getByText(/authority=llm_loop/)).toBeTruthy();
  });

  it("三态区分：null=未声明（已声明为空） vs unknown=不可判定", async () => {
    stubFetch(200, {
      ...BASE,
      output_budget: {
        ...BASE.output_budget,
        declared: {
          ...BASE.output_budget.declared,
          client_max_tokens: null,
          client_max_tokens_source: null,
          wire_protocol: null,
          protocol_field_required: "unknown",
          registry: {
            state: "observed",
            model_ref: "minimax/MiniMax-M3-Pro",
            model_max_tokens: null,
            provider_max_tokens: "unknown",
          },
        },
      },
    });
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-output")).toBeTruthy());
    expect(screen.getAllByText("未声明（已声明为空，走继承链）").length).toBeGreaterThan(0);
    expect(screen.getAllByText("未声明（已声明为空）").length).toBeGreaterThan(0);
    expect(screen.getByText(/model_max_tokens=未声明（已声明为空，走继承链）/)).toBeTruthy();
    expect(screen.getByText(/provider_max_tokens=未知（不可判定）/)).toBeTruthy();
    expect(screen.getByText("未知（不可判定）")).toBeTruthy();
  });

  it("context 每请求占用 / blocked / cost_cap 如实为未知，不虚构", async () => {
    stubFetch(200, BASE);
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-output")).toBeTruthy());
    expect(screen.getByText("262144 tokens")).toBeTruthy();
    expect(screen.getByText(/输入 未知（不可判定）/)).toBeTruthy();
    expect(screen.getByText("未知（本端点不判定 blocked）")).toBeTruthy();
    expect(screen.getByText(/state=no_fact_source/)).toBeTruthy();
    expect(screen.getByText(/tokens=未知（不可判定）/)).toBeTruthy();
  });

  it("写入口事实如实显示，且不提供任何写控件（13b 无 Owner 授权写面）", async () => {
    stubFetch(200, BASE);
    const { container } = render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-write-controls")).toBeTruthy());
    expect(screen.getByText("本端点不提供任何写入口（provided_by_this_endpoint=false）")).toBeTruthy();
    expect(screen.getByText(/adjust=未提供；save=未提供；cancel=未提供；restore_default=未提供/)).toBeTruthy();
    expect(screen.getByText(/\/api\/v1\/providers（13a 既有写面，不在本面板）/)).toBeTruthy();
    expect(screen.getByText(/13b：无 Owner 授权写面，仍 BLOCKED；本面板不新增权限/)).toBeTruthy();
    expect(container.querySelectorAll("input, select, textarea").length).toBe(0);
    const labels = Array.from(container.querySelectorAll("button")).map((button) => button.textContent ?? "");
    expect(labels).toEqual(["重新读取预算"]);
  });
});

describe("UI-13 失败/未接入路径不显示任何预算数值", () => {
  it("端点未接入（404）", async () => {
    stubFetch(404, {});
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-not-wired")).toBeTruthy());
    expect(screen.queryByTestId("budget-round")).toBeNull();
    expect(screen.queryByText("45 轮")).toBeNull();
  });

  it("读取失败（500）", async () => {
    stubFetch(500, {});
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-error")).toBeTruthy());
    expect(screen.queryByTestId("budget-round")).toBeNull();
  });

  it("契约不完整（缺 write_controls）按 malformed 处理", async () => {
    const { write_controls: _omitted, ...incomplete } = BASE;
    stubFetch(200, incomplete);
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-error")).toBeTruthy());
    expect(screen.getByText(/malformed_payload/)).toBeTruthy();
    expect(screen.queryByTestId("budget-round")).toBeNull();
  });

  it("不回显未知字段（凭据）", async () => {
    stubFetch(200, {
      ...BASE,
      api_key: "sk-secret-value",
      round_budget: { ...BASE.round_budget, api_key: "sk-secret-value" },
      output_budget: { ...BASE.output_budget, api_key: "sk-secret-value" },
      write_controls: { ...BASE.write_controls, api_key: "sk-secret-value" },
    });
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-round")).toBeTruthy());
    expect(screen.queryByText(/sk-secret-value/)).toBeNull();
  });
});

describe("投影展示语义（纯函数）", () => {
  it("status=known 但无有效值 → 不自洽警告", () => {
    const view = describeRoundBudget({ ...BASE.round_budget, effective_round_budget: null });
    expect(view.warning).toContain("不自洽");
  });

  it("status=no_fixed_limit 但给出数值 → 不自洽警告", () => {
    const view = describeRoundBudget({ ...BASE.round_budget, status: "no_fixed_limit" });
    expect(view.warning).toContain("不自洽");
  });

  it("实际层已观测时如实显示 state（本面板不重算）", () => {
    const view = describeOutputBudget({
      ...BASE.output_budget,
      actual_request_parse: { ...BASE.output_budget.actual_request_parse, observed: true, state: "observed" },
    });
    expect(view.actualParseText).toContain("已观测");
    expect(view.warning).not.toContain("声明层 ≠ 实际请求解析层");
    expect(view.warning).toContain("本层存在未知事实");
  });

  it("后端若声称本端点提供写入口 → 警告", () => {
    const view = describeWriteControls({
      ...BASE.write_controls,
      provided_by_this_endpoint: true,
    } as unknown as typeof BASE.write_controls);
    expect(view.warning).toContain("与契约不符");
  });
});

describe("UI-13 D15 声明层权威事实（declared_facts）", () => {
  it("state=unknown 时一律 unknown，不得以未声明（null）冒充", async () => {
    stubFetch(200, {
      ...BASE,
      output_budget: {
        ...BASE.output_budget,
        declared: {
          ...BASE.output_budget.declared,
          declared_facts: {
            state: "unknown",
            authority: "llm_loop.llm.output_budget.declared_output_budget_facts",
            model_max_tokens: "unknown",
            provider_max_tokens: "unknown",
            global_max_tokens: "unknown",
            global_explicit: "unknown",
            declared_max_tokens: "unknown",
            declared_source: "unknown",
            explicit: "unknown",
            historical_default_value: "unknown",
            invalid_inputs: "unknown",
          },
        },
      },
    });
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-output")).toBeTruthy());
    expect(screen.getByText(/声明层权威事实不可读/)).toBeTruthy();
    expect(screen.getByText(/declared_max_tokens=未知（不可判定）/)).toBeTruthy();
    expect(screen.queryByText(/declared_max_tokens=未声明/)).toBeNull();
  });

  it("非法声明输入与未施加历史默认如实显示", async () => {
    stubFetch(200, {
      ...BASE,
      output_budget: {
        ...BASE.output_budget,
        declared: {
          ...BASE.output_budget.declared,
          declared_facts: {
            ...BASE.output_budget.declared.declared_facts,
            declared_max_tokens: null,
            declared_source: "global_default",
            explicit: false,
            historical_default_value: 16000,
            invalid_inputs: ["global_max_tokens"],
          },
        },
      },
    });
    render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-output")).toBeTruthy());
    expect(screen.getByText(/声明值非法，已按未声明处理：global_max_tokens/)).toBeTruthy();
    expect(screen.getByText(/未施加的历史默认 16000 tokens/)).toBeTruthy();
    expect(screen.getByText(/declared_source=全局默认/)).toBeTruthy();
  });
});

// ── UI-13 真实响应样例（C22 fixture）定向用例 ────────────────────────────────
// fixture 来源：候选组合树 tests/fixtures/ui13_runtime_budget_projection.response.json
// 字节 SHA256 = e34454b4a794f4ad9282b21ca5e4d264a5509df874071755893aa03c15b45633（C22 真实响应样例，非生产配置）。
// 本 Lane 不复制、不改写该文件：按字节 SHA 绑定后渲染验证；文件缺失时整组跳过（绝不以假数据静默通过）。
// 路径缺省相对 vitest cwd（webui/ 或仓库根），可用 LFL_UI13_FIXTURE_PATH 覆盖。
// @ts-expect-error 本 tsconfig 的 types 未含 node；本文件仅在 vitest(node) 下运行
import { createHash } from "node:crypto";
// @ts-expect-error 同上
import { existsSync, readFileSync } from "node:fs";
// @ts-expect-error 同上
import { resolve } from "node:path";

// @ts-expect-error 同上（process 未声明）
const fixtureCwd = process.cwd();
const FIXTURE_SHA256 = "e34454b4a794f4ad9282b21ca5e4d264a5509df874071755893aa03c15b45633";
const fixtureCandidates = [
  // @ts-expect-error 同上（process 未声明）
  process.env.LFL_UI13_FIXTURE_PATH,
  resolve(fixtureCwd, "../tests/fixtures/ui13_runtime_budget_projection.response.json"),
  resolve(fixtureCwd, "tests/fixtures/ui13_runtime_budget_projection.response.json"),
].filter((p): p is string => Boolean(p));
const fixturePath =
  fixtureCandidates.find((p) => existsSync(p)) ?? fixtureCandidates[fixtureCandidates.length - 1];
const fixtureAvailable = existsSync(fixturePath);

describe.skipIf(!fixtureAvailable)("UI-13 真实响应样例（C22 fixture，字节 SHA 绑定）", () => {
  it("fixture 字节 SHA256 与 C22 权威样例一致（防替换/改写）", () => {
    const bytes = readFileSync(fixturePath);
    expect(createHash("sha256").update(bytes).digest("hex")).toBe(FIXTURE_SHA256);
  });

  it("真实样例契约不变量：只读、端点不提供写入口、轮次无固定硬停、D15 权威层在位", () => {
    const payload = JSON.parse(readFileSync(fixturePath, "utf8")) as RuntimeBudgetProjection;
    expect(payload.read_only).toBe(true);
    expect(payload.write_controls.provided_by_this_endpoint).toBe(false);
    expect(payload.round_budget.status).toBe("no_fixed_limit");
    expect(payload.round_budget.effective_round_budget).toBeNull();
    expect(payload.round_budget.fixed_hard_stop).toBe(false);
    expect(payload.output_budget.declared.declared_facts.authority).toBe(
      "llm_loop.llm.output_budget.declared_output_budget_facts"
    );
  });

  it("真实样例渲染：历史默认不显示任何轮次数值 + 声明/实际分列 + 无任何写控件", async () => {
    const payload = JSON.parse(readFileSync(fixturePath, "utf8")) as RuntimeBudgetProjection;
    const calls = stubFetch(200, payload);
    const { container } = render(<BudgetProjectionPanel />);
    await waitFor(() => expect(screen.getByTestId("budget-round")).toBeTruthy());
    expect(calls[0]).toBe(RUNTIME_BUDGET_PATH);

    // 轮次：历史默认迁移后不设固定上限 → 轮次分组内不得出现任何「N 轮」数值
    expect(screen.getByText("无固定硬停")).toBeTruthy();
    expect(screen.getByText("历史默认已迁移，不设固定总轮次硬停")).toBeTruthy();
    expect(screen.getByTestId("budget-round").textContent ?? "").not.toMatch(/\d+\s*轮/);
    expect(screen.getByText(/未投影，不以 0 冒充/)).toBeTruthy();

    // 输出：真实模型/数值 + D15 声明层事实（值取自样例，不硬编码）
    const outputText = screen.getByTestId("budget-output").textContent ?? "";
    const facts = payload.output_budget.declared.declared_facts;
    expect(outputText).toContain(payload.output_budget.declared.model);
    expect(outputText).toContain(String(payload.output_budget.declared.client_max_tokens));
    expect(outputText).toContain(`provider_max_tokens=${facts.provider_max_tokens}`);
    // 注册表块用完整键名（model_max_tokens=/provider_max_tokens=）；D15 声明层事实块用短键（model=/provider=/global=）
    expect(outputText).toContain(`model=${facts.model_max_tokens} tokens`);
    expect(outputText).toContain(`provider=${facts.provider_max_tokens} tokens`);
    expect(outputText).toContain(`global=${facts.global_max_tokens} tokens`);
    expect(outputText).toContain(`global_explicit=${facts.global_explicit ? "是" : "否"}`);
    expect(outputText).toContain(`declared_max_tokens=${facts.declared_max_tokens}`);
    expect(outputText).toContain(`authority=${facts.authority}`);
    expect(screen.getByText(/declared_source=模型级声明/)).toBeTruthy();
    expect(screen.queryByText(/声明值非法/)).toBeNull();

    // 实际层未观测：不得以声明值冒充实际解析值
    expect(screen.getByText(/未观测（不重算、不以声明值冒充实际解析值）/)).toBeTruthy();
    expect(screen.getByText(/声明层 ≠ 实际请求解析层/)).toBeTruthy();
    expect(screen.getByText(/本层存在未知事实/)).toBeTruthy();

    // 未知事实如实显示
    expect(
      screen.getByText(`${payload.output_budget.context.declared_context_window} tokens`)
    ).toBeTruthy();
    expect(screen.getByText("未知（本端点不判定 blocked）")).toBeTruthy();
    expect(screen.getByText(/state=no_fact_source/)).toBeTruthy();

    // 写入口：真实样例确认本端点不提供写面 → 面板不得出现任何写控件
    expect(screen.getByText("本端点不提供任何写入口（provided_by_this_endpoint=false）")).toBeTruthy();
    expect(screen.getByText(/13b：无 Owner 授权写面，仍 BLOCKED；本面板不新增权限/)).toBeTruthy();
    expect(container.querySelectorAll("input, select, textarea").length).toBe(0);
    expect(Array.from(container.querySelectorAll("button")).map((b) => b.textContent ?? "")).toEqual([
      "重新读取预算",
    ]);

    // 观测时间原样回显
    expect(screen.getByTestId("budget-observed-at").textContent ?? "").toContain(payload.observed_at);
  });
});
