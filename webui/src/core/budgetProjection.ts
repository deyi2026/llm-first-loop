// UI-13（L02.3 / L05）：运行配置/预算「只读投影」前端消费层。
//
// 权威契约 = C21 的 src/llm_loop/web/schemas.py::RuntimeBudgetProjection：
//   GET /api/v1/runtime/budget → { read_only, observed_at, round_budget, output_budget, write_controls }
// 只消费契约字段：不新增预算算法、不新增权限、不提供任何预算写入口、不回显凭据。
// 三态约定（不得互相冒充）：具体值 = 已声明事实；null = 该层已声明为空（未声明）；
//   "unknown" = 事实不可读/不可判定。
// 端点未交付（404/405/501）时如实显示「未接入」，绝不显示任何预算数值。

import { fetchRead } from "./api";

export const RUNTIME_BUDGET_PATH = "/api/v1/runtime/budget";

export type Unknown = "unknown";
export type DeclaredInt = number | null | Unknown;
export type DeclaredBool = boolean | Unknown;

export interface RuntimeBudgetMigration {
  state: string;
  historical_default: boolean;
  explicit_limit: boolean;
  fail_closed: boolean;
  runtime_override: boolean;
  continuation_deducted: boolean;
  unknown: boolean;
}

export interface RuntimeBudgetConfigSource {
  LLM_MAX_ITERATIONS: string;
  LLM_MAX_TOKENS: string;
  state: string;
}

export interface RuntimeBudgetPerRun {
  rounds_used: "not_projected";
  rounds_remaining: "not_projected";
  reason: string;
}

export interface RuntimeBudgetRoundBudget {
  status: "known" | "no_fixed_limit" | "unknown";
  effective_round_budget: DeclaredInt;
  source: string;
  runtime_override: DeclaredBool;
  fixed_hard_stop: DeclaredBool;
  migration: RuntimeBudgetMigration;
  config_source: RuntimeBudgetConfigSource;
  per_run: RuntimeBudgetPerRun;
}

export interface RuntimeBudgetRegistryDeclared {
  state: string;
  model_ref: string;
  model_max_tokens: DeclaredInt;
  provider_max_tokens: DeclaredInt;
}

export interface RuntimeBudgetDeclaredFacts {
  state: "observed" | "unknown";
  authority: string;
  model_max_tokens: DeclaredInt;
  provider_max_tokens: DeclaredInt;
  global_max_tokens: DeclaredInt;
  global_explicit: DeclaredBool;
  declared_max_tokens: DeclaredInt;
  declared_source: string;
  explicit: DeclaredBool;
  historical_default_value: DeclaredInt;
  invalid_inputs: string[] | Unknown;
}

export interface RuntimeBudgetDeclaredOutput {
  scope: string;
  model: string | null;
  client_max_tokens: DeclaredInt;
  client_max_tokens_source: string | null;
  wire_protocol: string | null;
  protocol_field_required: DeclaredBool;
  registry: RuntimeBudgetRegistryDeclared;
  declared_facts: RuntimeBudgetDeclaredFacts;
}

export interface RuntimeBudgetActualRequestParse {
  observed: boolean;
  state: string;
  reason: string;
  carrier: string[];
  fields_when_observed: string[];
}

export interface RuntimeBudgetContext {
  declared_context_window: DeclaredInt;
  per_request_input_tokens: Unknown;
  per_request_remaining: Unknown;
  window_unverified: Unknown;
}

export interface RuntimeBudgetCostCap {
  state: "no_fact_source";
  tokens: Unknown;
}

export interface RuntimeBudgetOutputBudget {
  declared: RuntimeBudgetDeclaredOutput;
  actual_request_parse: RuntimeBudgetActualRequestParse;
  context: RuntimeBudgetContext;
  blocked: Unknown;
  cost_cap: RuntimeBudgetCostCap;
  unknown: boolean;
}

export interface RuntimeBudgetWriteControls {
  provided_by_this_endpoint: false;
  adjust: "not_provided";
  save: "not_provided";
  cancel: "not_provided";
  restore_default: "not_provided";
  provider_model_max_tokens_write_surface: string;
  round_budget_write_surface: string;
}

export interface RuntimeBudgetProjection {
  read_only: true;
  observed_at: string;
  round_budget: RuntimeBudgetRoundBudget;
  output_budget: RuntimeBudgetOutputBudget;
  write_controls: RuntimeBudgetWriteControls;
}

export type BudgetProjectionState =
  | { kind: "loading" }
  | { kind: "not_wired"; status: number }
  | { kind: "error"; reason: string }
  | { kind: "ready"; projection: RuntimeBudgetProjection };

const NOT_WIRED_STATUS = new Set([404, 405, 501]);

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null ? (value as Record<string, unknown>) : null;
}

export async function fetchBudgetProjection(signal?: AbortSignal): Promise<BudgetProjectionState> {
  const result = await fetchRead<RuntimeBudgetProjection>(RUNTIME_BUDGET_PATH, { signal });
  if (result.status === 0) return { kind: "error", reason: result.error ?? "network" };
  if (NOT_WIRED_STATUS.has(result.status)) return { kind: "not_wired", status: result.status };
  if (result.status !== 200) return { kind: "error", reason: `http_${result.status}` };
  const data: unknown = result.data;
  const root = asRecord(data);
  if (
    root === null ||
    root.read_only !== true ||
    asRecord(root.round_budget) === null ||
    asRecord(root.output_budget) === null ||
    asRecord(root.write_controls) === null
  ) {
    return { kind: "error", reason: "malformed_payload" };
  }
  return { kind: "ready", projection: data as RuntimeBudgetProjection };
}

// ── 展示语义（纯函数；不推断能力、不补默认值、三态不互相冒充） ───────────────

const UNKNOWN: Unknown = "unknown";

const ROUND_STATUS_LABEL: Record<string, string> = {
  known: "已知（存在固定硬停）",
  no_fixed_limit: "无固定硬停",
  unknown: "未知",
};

const ROUND_SOURCE_LABEL: Record<string, string> = {
  historical_default: "历史默认已迁移，不设固定总轮次硬停",
  explicit_env: "显式配置（原样生效，可大于 500）",
  invalid_fallback: "非法值有界回退（fail-closed）",
  runtime_override: "运行时覆盖（AI 会话级动态值）",
  continuation_remaining: "续跑剩余（自原始预算扣减）",
  unknown: "来源不明，有限上限继续生效（fail-closed）",
};

const MIGRATION_STATE_LABEL: Record<string, string> = {
  historical_default_no_fixed_hard_stop: "历史默认：无固定硬停",
  explicit_limit_in_effect: "显式限制生效",
  bounded_fallback_fail_closed: "有界回退（fail-closed）",
  unknown_source_fail_closed: "来源未知（fail-closed）",
  runtime_override_in_effect: "运行时覆盖生效",
  continuation_deducted_from_original: "自原始预算扣减（续跑）",
  unknown: "未知",
};

const CONFIG_STATE_LABEL: Record<string, string> = {
  observed: "已观测（resolver sources）",
  unknown: "未知",
  not_configured: "未配置",
};

const DECLARED_SOURCE_LABEL: Record<string, string> = {
  model: "模型级声明",
  provider: "服务商级声明",
  global_explicit: "全局显式声明",
  global_default: "全局默认（未施加历史默认）",
  none: "无声明",
  unknown: "未知",
};

function label(map: Record<string, string>, key: unknown): string {
  const text = typeof key === "string" ? key : UNKNOWN;
  return map[text] ?? `未识别（${text}）`;
}

function isNumber(value: unknown): value is number {
  return typeof value === "number" && Number.isFinite(value);
}

/** 声明层整数：具体值 / null=未声明（已声明为空） / "unknown"=不可判定。 */
function declaredIntText(value: unknown, unit: string): string {
  if (isNumber(value)) return `${value} ${unit}`;
  if (value === null) return "未声明（已声明为空，走继承链）";
  return "未知（不可判定）";
}

/** 轮次上限：null = D 侧「不设固定硬停」原样透传，不得显示为数值。 */
function roundLimitText(value: unknown): string {
  if (isNumber(value)) return `${value} 轮`;
  if (value === null) return "无固定硬停（不设固定上限；轮次仍计数/展示/审计）";
  return "未知（不可判定，不冒充能力）";
}

function declaredStrText(value: unknown): string {
  if (typeof value === "string" && value.length > 0) {
    return value === UNKNOWN ? "未知（不可判定）" : value;
  }
  if (value === null) return "未声明（已声明为空）";
  return "未知（不可判定）";
}

function triBoolText(value: unknown, yes: string, no: string): string {
  if (value === true) return yes;
  if (value === false) return no;
  return "未知（不可判定）";
}

function unknownLiteralText(value: unknown): string {
  return value === UNKNOWN ? "未知（不可判定）" : declaredStrText(value);
}

export interface RoundBudgetView {
  statusText: string;
  effectiveText: string;
  sourceText: string;
  hardStopText: string;
  runtimeOverrideText: string;
  migrationStateText: string;
  migrationFactsText: string;
  configSourceText: string;
  perRunText: string;
  warning: string | null;
}

export function describeRoundBudget(round: RuntimeBudgetRoundBudget): RoundBudgetView {
  const status: unknown = round.status;
  const source: unknown = round.source;
  const effective: unknown = round.effective_round_budget;
  const warnings: string[] = [];

  if (status === "known" && !isNumber(effective)) {
    warnings.push("后端上报不自洽：status=known 但未给出有效轮次上限。");
  }
  if (status === "no_fixed_limit" && isNumber(effective)) {
    warnings.push("后端上报不自洽：status=no_fixed_limit 但给出了数值上限。");
  }
  if (effective === UNKNOWN) warnings.push("有效轮次上限不可判定：不以任何数值冒充能力。");
  if (source === UNKNOWN) warnings.push("来源未知：上报值不作为能力承诺。");

  const migration = asRecord(round.migration);
  const migrationFactsText = migration
    ? [
        `历史默认 ${triBoolText(migration.historical_default, "是", "否")}`,
        `显式限制 ${triBoolText(migration.explicit_limit, "是", "否")}`,
        `fail-closed ${triBoolText(migration.fail_closed, "是", "否")}`,
        `运行时覆盖 ${triBoolText(migration.runtime_override, "是", "否")}`,
        `续跑扣减 ${triBoolText(migration.continuation_deducted, "是", "否")}`,
        `未知 ${triBoolText(migration.unknown, "是", "否")}`,
      ].join("；")
    : "未知（不可判定）";

  const configSource = asRecord(round.config_source);
  const configSourceText = configSource
    ? `LLM_MAX_ITERATIONS=${declaredStrText(configSource.LLM_MAX_ITERATIONS)}；LLM_MAX_TOKENS=${declaredStrText(configSource.LLM_MAX_TOKENS)}；状态 ${label(CONFIG_STATE_LABEL, configSource.state)}`
    : "未知（不可判定）";

  const perRun = asRecord(round.per_run);
  const perRunText = perRun
    ? `已用 ${String(perRun.rounds_used)} / 剩余 ${String(perRun.rounds_remaining)}（未投影，不以 0 冒充；原因 ${declaredStrText(perRun.reason)}）`
    : "未知（不可判定）";

  return {
    statusText: label(ROUND_STATUS_LABEL, status),
    effectiveText: roundLimitText(effective),
    sourceText: label(ROUND_SOURCE_LABEL, source),
    hardStopText: triBoolText(round.fixed_hard_stop, "生效", "不生效"),
    runtimeOverrideText: triBoolText(round.runtime_override, "是", "否"),
    migrationStateText: label(MIGRATION_STATE_LABEL, migration ? migration.state : UNKNOWN),
    migrationFactsText,
    configSourceText,
    perRunText,
    warning: warnings.length > 0 ? warnings.join(" ") : null,
  };
}

export interface OutputBudgetView {
  scopeText: string;
  modelText: string;
  clientMaxTokensText: string;
  clientSourceText: string;
  wireProtocolText: string;
  protocolFieldRequiredText: string;
  registryText: string;
  actualParseText: string;
  actualFieldsText: string;
  contextWindowText: string;
  perRequestText: string;
  blockedText: string;
  costCapText: string;
  declaredFactsStateText: string;
  declaredFactsText: string;
  historicalDefaultText: string;
  invalidInputsText: string;
  warning: string | null;
}

export function describeOutputBudget(output: RuntimeBudgetOutputBudget): OutputBudgetView {
  const declared = asRecord(output.declared);
  const actual = asRecord(output.actual_request_parse);
  const context = asRecord(output.context);
  const costCap = asRecord(output.cost_cap);
  const warnings: string[] = [];

  const registry = declared ? asRecord(declared.registry) : null;
  const registryText = registry
    ? `state=${declaredStrText(registry.state)}；model_ref=${declaredStrText(registry.model_ref)}；model_max_tokens=${declaredIntText(registry.model_max_tokens, "tokens")}；provider_max_tokens=${declaredIntText(registry.provider_max_tokens, "tokens")}`
    : "未知（不可判定）";

  const observed = actual ? actual.observed === true : false;
  const actualParseText = actual
    ? observed
      ? `已观测：state=${declaredStrText(actual.state)}（本面板不重算）`
      : `未观测（不重算、不以声明值冒充实际解析值）：state=${declaredStrText(actual.state)}；reason=${declaredStrText(actual.reason)}`
    : "未知（不可判定）";

  const fields = actual && Array.isArray(actual.fields_when_observed) ? actual.fields_when_observed : [];
  const carrier = actual && Array.isArray(actual.carrier) ? actual.carrier : [];
  const actualFieldsText =
    fields.length > 0 || carrier.length > 0
      ? `载体 ${carrier.join("、") || "无"}；观测时字段 ${fields.join("、") || "无"}${observed ? "" : "（当前未观测）"}`
      : "无";

  if (!observed) {
    warnings.push("声明层 ≠ 实际请求解析层：实际层未观测，声明值不作为本请求能力承诺。");
  }
  if (output.unknown === true) {
    warnings.push("本层存在未知事实（output_budget.unknown=true）。");
  }

  const declaredFacts = declared ? asRecord(declared.declared_facts) : null;
  if (declaredFacts && declaredFacts.state === UNKNOWN) {
    warnings.push("声明层权威事实不可读（state=unknown）：不得以 null/未声明冒充。");
  }
  const declaredFactsStateText = declaredFacts
    ? `state=${declaredStrText(declaredFacts.state)}；authority=${declaredStrText(declaredFacts.authority)}`
    : "未知（不可判定）";
  const declaredFactsText = declaredFacts
    ? `declared_max_tokens=${declaredIntText(declaredFacts.declared_max_tokens, "tokens")}；declared_source=${label(DECLARED_SOURCE_LABEL, declaredFacts.declared_source)}；explicit=${triBoolText(declaredFacts.explicit, "是", "否")}；model=${declaredIntText(declaredFacts.model_max_tokens, "tokens")}；provider=${declaredIntText(declaredFacts.provider_max_tokens, "tokens")}；global=${declaredIntText(declaredFacts.global_max_tokens, "tokens")}；global_explicit=${triBoolText(declaredFacts.global_explicit, "是", "否")}`
    : "未知（不可判定）";
  const historicalDefaultText = declaredFacts
    ? isNumber(declaredFacts.historical_default_value)
      ? `未施加的历史默认 ${String(declaredFacts.historical_default_value)} tokens（仅作历史默认显示，不作为本请求能力）`
      : declaredIntText(declaredFacts.historical_default_value, "tokens")
    : "未知（不可判定）";
  const invalidInputs = declaredFacts ? declaredFacts.invalid_inputs : undefined;
  const invalidInputsText = !declaredFacts
    ? "未知（不可判定）"
    : invalidInputs === UNKNOWN
      ? "未知（不可判定）"
      : Array.isArray(invalidInputs) && invalidInputs.length > 0
        ? `声明值非法，已按未声明处理：${invalidInputs.join("、")}`
        : "无";

  return {
    scopeText: declared ? declaredStrText(declared.scope) : "未知（不可判定）",
    modelText: declared ? declaredStrText(declared.model) : "未知（不可判定）",
    clientMaxTokensText: declared ? declaredIntText(declared.client_max_tokens, "tokens") : "未知（不可判定）",
    clientSourceText: declared ? declaredStrText(declared.client_max_tokens_source) : "未知（不可判定）",
    wireProtocolText: declared ? declaredStrText(declared.wire_protocol) : "未知（不可判定）",
    protocolFieldRequiredText: declared
      ? triBoolText(declared.protocol_field_required, "必需", "非必需")
      : "未知（不可判定）",
    registryText,
    actualParseText,
    actualFieldsText,
    contextWindowText: context ? declaredIntText(context.declared_context_window, "tokens") : "未知（不可判定）",
    perRequestText: context
      ? `输入 ${unknownLiteralText(context.per_request_input_tokens)} / 剩余 ${unknownLiteralText(context.per_request_remaining)} / 窗口未核实 ${unknownLiteralText(context.window_unverified)}`
      : "未知（不可判定）",
    blockedText: output.blocked === UNKNOWN ? "未知（本端点不判定 blocked）" : declaredStrText(output.blocked),
    costCapText: costCap
      ? `state=${declaredStrText(costCap.state)}；tokens=${unknownLiteralText(costCap.tokens)}`
      : "未知（不可判定）",
    declaredFactsStateText,
    declaredFactsText,
    historicalDefaultText,
    invalidInputsText,
    warning: warnings.length > 0 ? warnings.join(" ") : null,
  };
}

export interface WriteControlsView {
  providedText: string;
  actionsText: string;
  providerSurfaceText: string;
  roundSurfaceText: string;
  warning: string | null;
}

function actionText(value: unknown): string {
  return value === "not_provided" ? "未提供" : declaredStrText(value);
}

export function describeWriteControls(controls: RuntimeBudgetWriteControls): WriteControlsView {
  const warnings: string[] = [];
  if (controls.provided_by_this_endpoint !== false) {
    warnings.push("后端上报与契约不符：本端点应不提供任何写入口。");
  }
  const roundSurface = controls.round_budget_write_surface;
  return {
    providedText:
      controls.provided_by_this_endpoint === false
        ? "本端点不提供任何写入口（provided_by_this_endpoint=false）"
        : `provided_by_this_endpoint=${String(controls.provided_by_this_endpoint)}`,
    actionsText: `adjust=${actionText(controls.adjust)}；save=${actionText(controls.save)}；cancel=${actionText(controls.cancel)}；restore_default=${actionText(controls.restore_default)}`,
    providerSurfaceText: `${declaredStrText(controls.provider_model_max_tokens_write_surface)}（13a 既有写面，不在本面板）`,
    roundSurfaceText:
      roundSurface === "none_owner_authorized"
        ? "none_owner_authorized（13b：无 Owner 授权写面，仍 BLOCKED；本面板不新增权限）"
        : declaredStrText(roundSurface),
    warning: warnings.length > 0 ? warnings.join(" ") : null,
  };
}
