import { useCallback, useEffect, useRef, useState } from "react";
import {
  describeOutputBudget,
  describeRoundBudget,
  describeWriteControls,
  fetchBudgetProjection,
  type BudgetProjectionState,
  type RuntimeBudgetProjection,
} from "../../core/budgetProjection";

function Body({ projection }: { projection: RuntimeBudgetProjection }) {
  const round = describeRoundBudget(projection.round_budget);
  const output = describeOutputBudget(projection.output_budget);
  const write = describeWriteControls(projection.write_controls);
  return (
    <div className="v2-budget-projection-body">
      <div className="v2-budget-projection-group" data-testid="budget-round">
        <h4>轮次预算（只读投影）</h4>
        <dl className="v2-budget-projection-facts">
          <div><dt>状态</dt><dd>{round.statusText}</dd></div>
          <div><dt>有效值</dt><dd>{round.effectiveText}</dd></div>
          <div><dt>来源</dt><dd>{round.sourceText}</dd></div>
          <div><dt>固定硬停</dt><dd>{round.hardStopText}</dd></div>
          <div><dt>运行时覆盖</dt><dd>{round.runtimeOverrideText}</dd></div>
          <div><dt>迁移状态</dt><dd>{round.migrationStateText}</dd></div>
          <div><dt>迁移事实</dt><dd>{round.migrationFactsText}</dd></div>
          <div><dt>配置来源层</dt><dd>{round.configSourceText}</dd></div>
          <div><dt>每 run 轮次</dt><dd>{round.perRunText}</dd></div>
        </dl>
        {round.warning ? <p className="v2-budget-projection-warning" role="status">{round.warning}</p> : null}
      </div>
      <div className="v2-budget-projection-group" data-testid="budget-output">
        <h4>输出预算（声明层 / 实际请求解析层分列）</h4>
        <dl className="v2-budget-projection-facts">
          <div><dt>声明范围</dt><dd>{output.scopeText}</dd></div>
          <div><dt>声明模型</dt><dd>{output.modelText}</dd></div>
          <div><dt>声明 client_max_tokens</dt><dd>{output.clientMaxTokensText}</dd></div>
          <div><dt>声明来源标签</dt><dd>{output.clientSourceText}</dd></div>
          <div><dt>wire_protocol</dt><dd>{output.wireProtocolText}</dd></div>
          <div><dt>协议字段必需</dt><dd>{output.protocolFieldRequiredText}</dd></div>
          <div><dt>注册表声明</dt><dd>{output.registryText}</dd></div>
          <div><dt>实际请求解析</dt><dd>{output.actualParseText}</dd></div>
          <div><dt>观测字段</dt><dd>{output.actualFieldsText}</dd></div>
          <div><dt>声明上下文窗口</dt><dd>{output.contextWindowText}</dd></div>
          <div><dt>每请求占用</dt><dd>{output.perRequestText}</dd></div>
          <div><dt>blocked</dt><dd>{output.blockedText}</dd></div>
          <div><dt>费用上限</dt><dd>{output.costCapText}</dd></div>
          <div><dt>声明层权威（D15）</dt><dd>{output.declaredFactsStateText}</dd></div>
          <div><dt>声明层事实</dt><dd>{output.declaredFactsText}</dd></div>
          <div><dt>历史默认值</dt><dd>{output.historicalDefaultText}</dd></div>
          <div><dt>非法声明输入</dt><dd>{output.invalidInputsText}</dd></div>
        </dl>
        {output.warning ? <p className="v2-budget-projection-warning" role="status">{output.warning}</p> : null}
      </div>
      <div className="v2-budget-projection-group" data-testid="budget-write-controls">
        <h4>写入口事实（只读）</h4>
        <dl className="v2-budget-projection-facts">
          <div><dt>本端点</dt><dd>{write.providedText}</dd></div>
          <div><dt>写动作</dt><dd>{write.actionsText}</dd></div>
          <div><dt>13a 写面</dt><dd>{write.providerSurfaceText}</dd></div>
          <div><dt>13b 轮次预算写面</dt><dd>{write.roundSurfaceText}</dd></div>
        </dl>
        {write.warning ? <p className="v2-budget-projection-warning" role="status">{write.warning}</p> : null}
      </div>
      <p className="v2-budget-projection-footnote" data-testid="budget-observed-at">
        观测时间：{projection.observed_at}
      </p>
    </div>
  );
}

/** UI-13 只读投影面板：复用设置面，不新增仪表盘、不新增任何预算写控件。 */
export function BudgetProjectionPanel() {
  const [state, setState] = useState<BudgetProjectionState>({ kind: "loading" });
  const controllerRef = useRef<AbortController | null>(null);

  const load = useCallback(async () => {
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    setState({ kind: "loading" });
    const next = await fetchBudgetProjection(controller.signal);
    if (controller.signal.aborted) return;
    setState(next);
  }, []);

  useEffect(() => {
    void load();
    return () => controllerRef.current?.abort();
  }, [load]);

  return (
    <section className="v2-budget-projection" aria-label="预算有效值与来源（只读）">
      <header className="v2-budget-projection-head">
        <h3>预算有效值与来源</h3>
        <button type="button" onClick={() => void load()}>重新读取预算</button>
      </header>
      {state.kind === "loading" ? <p role="status">读取中…</p> : null}
      {state.kind === "not_wired" ? (
        <p role="status" data-testid="budget-not-wired">
          未接入：后端预算投影端点尚未交付（HTTP {state.status}）。不显示任何预算数值。
        </p>
      ) : null}
      {state.kind === "error" ? (
        <p role="alert" data-testid="budget-error">读取失败：{state.reason}。不显示任何预算数值。</p>
      ) : null}
      {state.kind === "ready" ? <Body projection={state.projection} /> : null}
      <p className="v2-budget-projection-footnote">
        只读投影：声明值请用既有服务商/模型配置入口（13a）修改；13b 轮次预算无 Owner 授权写面；本面板不提供任何预算写控件。
      </p>
    </section>
  );
}
