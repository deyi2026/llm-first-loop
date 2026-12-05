// V12-D2-04（UI-01）：接续行「跳转目标」→ 任务中心目标详情的真实接线（粘性聚焦请求）。
//
// 只读核验的事实来源：
//   - 任务中心已有鉴权详情入口 GET /api/v1/task-center/goals/{goal_id}
//     （web/task_center_routes.py:55；未知目标 404 goal_not_found；不可用 503）。
//   - 应用无路由（单页）：主区视图由 mainViewStore 切换；任务中心子视图与目标选中态
//     是组件本地 state —— 跳转必须经既有入口，不能靠 URL 或假按钮假装可达。
// 本模块只承载「粘性」聚焦请求（seq 递增）：请求先于组件挂载到达也不会丢。
// 不新增后端入口、不写 URL、不伪造可达性；目标是否存在由详情入口按 id 权威回答。
import { useEffect, useRef } from "react";

let state: { goalId: string; seq: number } = { goalId: "", seq: 0 };
const listeners = new Set<() => void>();

function notify(): void {
  listeners.forEach((listener) => listener());
}

export const goalFocusStore = {
  getState: (): { goalId: string; seq: number } => state,
  /** 请求任务中心打开该目标详情；同一目标重复请求也会重新读取（seq 递增）。 */
  request: (goalId: string): void => {
    state = { goalId, seq: state.seq + 1 };
    notify();
  },
  /** 复位（测试/卸载）：seq 继续递增，已挂载组件不会重放旧请求；空 goalId 不触发读取。 */
  reset: (): void => {
    state = { goalId: "", seq: state.seq + 1 };
    notify();
  },
  subscribe: (listener: () => void): (() => void) => {
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  },
};

/** 订阅聚焦请求；挂载时先消费已到达的请求（先切视图、后挂载的组件不会丢请求）。 */
export function useGoalFocus(consume: (goalId: string) => void): void {
  const consumed = useRef(0);
  const handler = useRef(consume);
  useEffect(() => {
    handler.current = consume;
  });
  useEffect(() => {
    const apply = (): void => {
      const current = goalFocusStore.getState();
      // 空 goalId（复位）不消费、不触发任何视图动作。
      if (current.seq <= consumed.current || !current.goalId) return;
      consumed.current = current.seq;
      handler.current(current.goalId);
    };
    apply();
    return goalFocusStore.subscribe(apply);
  }, []);
}
