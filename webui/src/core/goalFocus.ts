// V12-D2-04（UI-01）：接续行「跳转目标」→ 任务中心目标详情的真实接线（粘性聚焦请求）。
//
// 只读核验的事实来源：
//   - 任务中心已有鉴权详情入口 GET /api/v1/task-center/goals/{goal_id}
//     （web/task_center_routes.py:55；未知目标 404 goal_not_found；不可用 503）。
//   - 应用无路由（单页）：主区视图由 mainViewStore 切换；任务中心子视图与目标选中态
//     是组件本地 state —— 跳转必须经既有入口，不能靠 URL 或假按钮假装可达。
// 本模块只承载「粘性」聚焦请求（seq 递增）：请求先于组件挂载到达也不会丢。
// 不新增后端入口、不写 URL、不伪造可达性；目标是否存在由详情入口按 id 权威回答。
//
// V12-C55（P1 修复：remount 重复消费）：每个消费方用稳定身份 id 在模块级持久记录
// 已消费的 seq（跨卸载/重挂存活）。同一请求对每个消费方只消费一次：快速或慢速
// remount 都不会重放旧跳转；卸载期间到达的新请求在挂载后照常补消费（不丢真实请求）；
// 「先发请求后挂载」契约保留。不引入时间窗——不以时限掩盖真实缺陷。
import { useEffect, useRef } from "react";

export type GoalFocusState = { goalId: string; seq: number };

let state: GoalFocusState = { goalId: "", seq: 0 };
const listeners = new Set<() => void>();
/** 消费者身份 → 已消费 seq（模块级持久，跨 remount 存活；每个请求对每个消费方只消费一次）。 */
const consumedSeqBy: Record<string, number> = {};

function notify(): void {
  listeners.forEach((listener) => listener());
}

export const goalFocusStore = {
  getState: (): GoalFocusState => state,
  /** 请求任务中心打开该目标详情；同一目标重复请求也会重新读取（seq 递增）。 */
  request: (goalId: string): void => {
    state = { goalId, seq: state.seq + 1 };
    notify();
  },
  /** 复位（测试/卸载）：seq 继续递增、消费记录清空；空 goalId 不触发读取。 */
  reset: (): void => {
    state = { goalId: "", seq: state.seq + 1 };
    for (const key of Object.keys(consumedSeqBy)) delete consumedSeqBy[key];
    notify();
  },
  subscribe: (listener: () => void): (() => void) => {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },
};

/**
 * 订阅聚焦请求（consumerId=稳定消费者身份，如 "tasks-center"/"goal-progress"）。
 * 挂载时先消费该身份尚未消费的请求（先切视图、后挂载的组件不会丢请求）；
 * remount 后同一身份不重放已消费请求；同一请求对每个消费方各消费一次。
 */
export function useGoalFocus(consumerId: string, consume: (goalId: string) => void): void {
  const handler = useRef(consume);
  useEffect(() => {
    handler.current = consume;
  });
  useEffect(() => {
    const apply = (): void => {
      const current = goalFocusStore.getState();
      const consumed = consumedSeqBy[consumerId] ?? 0;
      // 空 goalId（复位）不消费、不触发任何视图动作。
      if (current.seq <= consumed || !current.goalId) return;
      consumedSeqBy[consumerId] = current.seq;
      handler.current(current.goalId);
    };
    apply();
    return goalFocusStore.subscribe(apply);
  }, [consumerId]);
}
