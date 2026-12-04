import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { startSharedEventStream } from "./sharedEventStream";
import type { SharedEvent } from "./sharedEventStream";

type Waiter = { signal: AbortSignal; run: () => Promise<void>; resolve: () => void; reject: (error: unknown) => void };
let queue: Waiter[];
let held: boolean;
let sockets: FakeSource[];
let maxSockets: number;
let channels: Set<FakeChannel>;
let stops: (() => void)[];

function drain(): void {
  if (held) return;
  const next = queue.shift();
  if (!next) return;
  if (next.signal.aborted) {
    next.reject(new DOMException("aborted", "AbortError"));
    drain();
    return;
  }
  held = true;
  void next.run().then(next.resolve, next.reject).finally(() => {
    held = false;
    drain();
  });
}

class FakeSource extends EventTarget {
  closed = false;
  constructor(public url: string) {
    super();
    sockets.push(this);
    maxSockets = Math.max(maxSockets, sockets.filter((s) => !s.closed).length);
  }
  close() { this.closed = true; }
}
class FakeChannel {
  onmessage: ((event: MessageEvent) => void) | null = null;
  constructor(public name: string) { channels.add(this); }
  postMessage(data: SharedEvent) {
    for (const peer of channels) {
      if (peer !== this && peer.name === this.name) peer.onmessage?.(new MessageEvent("message", { data }));
    }
  }
  close() { channels.delete(this); }
}

function tab() {
  const receive = vi.fn();
  const unavailable = vi.fn();
  const stop = startSharedEventStream(receive, unavailable);
  stops.push(stop);
  return { receive, unavailable, stop };
}
async function settle() {
  for (let i = 0; i < 20; i++) await Promise.resolve();
}

describe("shared browser SSE ownership", () => {
  beforeEach(() => {
    queue = [];
    held = false;
    sockets = [];
    maxSockets = 0;
    channels = new Set();
    stops = [];
    vi.stubGlobal("EventSource", FakeSource);
    vi.stubGlobal("BroadcastChannel", FakeChannel);
    Object.defineProperty(navigator, "locks", {
      configurable: true,
      value: {
        request: (_name: string, options: { signal: AbortSignal }, run: () => Promise<void>) =>
          new Promise<void>((resolve, reject) => {
            queue.push({ signal: options.signal, run, resolve, reject });
            drain();
          }),
      },
    });
  });

  afterEach(async () => {
    stops.forEach((stop) => stop());
    await settle();
    Reflect.deleteProperty(navigator, "locks");
    vi.unstubAllGlobals();
  });

  it("eight tabs share one socket and receive each named event exactly once", () => {
    const tabs = Array.from({ length: 8 }, tab);
    expect(sockets).toHaveLength(1);
    expect(sockets[0].url).toBe("/api/v1/events");
    sockets[0].dispatchEvent(new Event("connected"));
    sockets[0].dispatchEvent(new Event("sessions_updated"));
    sockets[0].dispatchEvent(new MessageEvent("providers_updated", { data: '{"catalog_version":"v2"}' }));
    for (const t of tabs) {
      expect(t.receive.mock.calls.map(([event]) => event)).toEqual([
        { type: "connected" },
        { type: "sessions_updated" },
        { type: "providers_updated", data: '{"catalog_version":"v2"}' },
      ]);
    }
    expect(maxSockets).toBe(1);
  });

  it("closing the owner transfers the socket, skips a cancelled waiter and ignores stale events", async () => {
    const owner = tab();
    const cancelled = tab();
    const follower = tab();
    cancelled.stop();
    owner.stop();
    expect(sockets[0].closed).toBe(true);
    await settle();
    expect(sockets).toHaveLength(2);
    expect(maxSockets).toBe(1);
    sockets[0].dispatchEvent(new Event("sessions_updated"));
    expect(follower.receive).not.toHaveBeenCalled();
    sockets[1].dispatchEvent(new Event("sessions_updated"));
    expect(follower.receive).toHaveBeenCalledTimes(1);
    expect(cancelled.receive).not.toHaveBeenCalled();
    expect(owner.receive).not.toHaveBeenCalled();
    follower.stop();
    await settle();
    expect(sockets.every((s) => s.closed)).toBe(true);
    expect(channels.size).toBe(0);
  });

  it("pagehide releases the socket; BFCache restore reacquires and catches up", async () => {
    const t = tab();
    window.dispatchEvent(new Event("pagehide"));
    await settle();
    expect(sockets[0].closed).toBe(true);
    window.dispatchEvent(new PageTransitionEvent("pageshow", { persisted: true }));
    await settle();
    expect(sockets).toHaveLength(2);
    expect(t.receive).toHaveBeenCalledWith({ type: "connected" });
    expect(maxSockets).toBe(1);
  });

  it("unsupported coordination falls back without opening a socket", () => {
    Reflect.deleteProperty(navigator, "locks");
    const tabs = Array.from({ length: 8 }, tab);
    expect(sockets).toHaveLength(0);
    expect(tabs.every((t) => t.unavailable.mock.calls.length === 1)).toBe(true);
  });

  it("a rejected lock request degrades without leaking a channel or socket", async () => {
    Object.defineProperty(navigator, "locks", {
      configurable: true,
      value: { request: () => Promise.reject(new Error("unavailable")) },
    });
    const t = tab();
    await settle();
    expect(t.unavailable).toHaveBeenCalledTimes(1);
    expect(sockets).toHaveLength(0);
    expect(channels.size).toBe(0);
  });
});
