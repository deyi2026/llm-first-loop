// One SSE socket per origin, not per tab. HTTP/1.1 has a small per-origin
// connection pool; idle EventSource sockets must not starve page/API requests.
export type SharedEvent = {
  type: "connected" | "sessions_updated" | "providers_updated";
  data?: string;
};

const name = "lfl-web-v2-events-v1";
const eventTypes = ["connected", "sessions_updated", "providers_updated"] as const;

function isSharedEvent(value: unknown): value is SharedEvent {
  if (!value || typeof value !== "object") return false;
  const event = value as SharedEvent;
  return eventTypes.includes(event.type) &&
    (event.data === undefined || typeof event.data === "string");
}

/** Web Locks provides atomic ownership, BroadcastChannel relays invalidations.
 * Unsupported browsers use the caller's bounded polling, never per-tab SSE.
 */
export function startSharedEventStream(
  onEvent: (event: SharedEvent) => void,
  onUnavailable: () => void,
): () => void {
  if (typeof EventSource === "undefined" || typeof BroadcastChannel === "undefined" ||
      !navigator.locks?.request) {
    onUnavailable();
    return () => {};
  }

  let disconnect: (() => void) | null = null;
  let stopped = false;
  function connect(): void {
    if (stopped || disconnect) return;
    let channel: BroadcastChannel;
    try {
      channel = new BroadcastChannel(name);
    } catch {
      onUnavailable();
      return;
    }
    const controller = new AbortController();
    let closed = false;
    let source: EventSource | null = null;
    let release: (() => void) | undefined;
    channel.onmessage = (message) => {
      if (!closed && isSharedEvent(message.data)) onEvent(message.data);
    };
    disconnect = () => {
      if (closed) return;
      closed = true;
      // Close the socket before releasing ownership to a waiting tab.
      source?.close();
      source = null;
      controller.abort();
      release?.();
      channel.close();
      disconnect = null;
    };

    const acquire = async () => navigator.locks.request(name, { signal: controller.signal }, async () => {
      if (closed) return;
      try {
        source = new EventSource("/api/v1/events");
        for (const type of eventTypes) {
          source.addEventListener(type, (event) => {
            if (closed) return;
            const data = (event as MessageEvent).data;
            const fact: SharedEvent = { type, ...(typeof data === "string" ? { data } : {}) };
            channel.postMessage(fact);
            onEvent(fact);
          });
        }
        await new Promise<void>((resolve) => { release = resolve; });
      } finally {
        source?.close();
        source = null;
      }
    });
    void acquire().catch(() => {
      if (!closed) {
        disconnect?.();
        onUnavailable();
      }
    });
  }

  // Release on pagehide, including BFCache; a restored page queues again.
  const onPageHide = () => disconnect?.();
  const onPageShow = (event: PageTransitionEvent) => {
    connect();
    if (event.persisted && !stopped) onEvent({ type: "connected" });
  };
  window.addEventListener("pagehide", onPageHide);
  window.addEventListener("pageshow", onPageShow);
  connect();
  return () => {
    stopped = true;
    window.removeEventListener("pagehide", onPageHide);
    window.removeEventListener("pageshow", onPageShow);
    disconnect?.();
  };
}
