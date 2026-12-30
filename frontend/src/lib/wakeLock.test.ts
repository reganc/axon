import { afterEach, describe, expect, it, vi } from "vitest";
import { keepAwake } from "./wakeLock";

const flush = () => new Promise((r) => setTimeout(r, 0));

function withLock(request: () => Promise<{ release: () => Promise<void> }>) {
  Object.defineProperty(navigator, "wakeLock", { value: { request }, configurable: true });
}

afterEach(() => {
  Object.defineProperty(navigator, "wakeLock", { value: undefined, configurable: true });
});

describe("keepAwake", () => {
  it("takes the lock again when the page comes back, and lets go at the end", async () => {
    const release = vi.fn(() => Promise.resolve());
    const request = vi.fn(() => Promise.resolve({ release }));
    withLock(request);
    const stop = keepAwake();
    await flush();
    document.dispatchEvent(new Event("visibilitychange"));
    await flush();
    expect(request).toHaveBeenCalledTimes(2);
    stop();
    expect(release).toHaveBeenCalledTimes(1);
    document.dispatchEvent(new Event("visibilitychange"));
    expect(request).toHaveBeenCalledTimes(2);
  });

  it("does not hold on when it was stopped while still asking", async () => {
    const release = vi.fn(() => Promise.resolve());
    withLock(() => Promise.resolve({ release }));
    keepAwake()();
    await flush();
    expect(release).toHaveBeenCalledTimes(1);
  });

  it("is harmless where it is missing or refused", async () => {
    keepAwake()();
    withLock(() => Promise.reject(new Error("no")));
    keepAwake()();
    await flush();
  });
});
