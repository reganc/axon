import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

let { isSpeaking, speak, stopSpeaking, subscribeSpeaking, unlockSpeech } =
  {} as typeof import("./voice");

// Minimal HTMLAudioElement stand-in: jsdom doesn't implement media playback, and
// we only need to observe whether a clip was ever constructed/played.
class FakeAudio {
  static instances: FakeAudio[] = [];
  static plays = 0;
  static blocked = false; // as a phone does before the first tap
  paused = true;
  played = false;
  onended: (() => void) | null = null;
  onerror: (() => void) | null = null;
  constructor(public src = "") {
    FakeAudio.instances.push(this);
  }
  play(): Promise<void> {
    this.played = true;
    if (FakeAudio.blocked) return Promise.reject(new DOMException("", "NotAllowedError"));
    this.paused = false;
    FakeAudio.plays += 1;
    return Promise.resolve();
  }
  pause(): void {
    this.paused = true;
  }
}

const tick = () => new Promise((r) => setTimeout(r, 0));

beforeEach(async () => {
  FakeAudio.instances = [];
  FakeAudio.plays = 0;
  FakeAudio.blocked = false;
  vi.resetModules(); // each test gets its own player
  ({ isSpeaking, speak, stopSpeaking, subscribeSpeaking, unlockSpeech } = await import("./voice"));
  vi.stubGlobal("Audio", FakeAudio);
  // jsdom has no object-URL support — provide just enough for speak().
  globalThis.URL.createObjectURL = vi.fn(() => "blob:fake");
  globalThis.URL.revokeObjectURL = vi.fn();
});

afterEach(async () => {
  stopSpeaking();
  await tick();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("voice barge-in", () => {
  it("flips the speaking signal synchronously on speak/stop", () => {
    globalThis.fetch = vi.fn(() => new Promise(() => {})) as typeof fetch; // never settles
    const seen: boolean[] = [];
    const unsub = subscribeSpeaking((v) => seen.push(v));

    expect(isSpeaking()).toBe(false);
    speak("hello there");
    expect(isSpeaking()).toBe(true);
    stopSpeaking();
    expect(isSpeaking()).toBe(false);

    unsub();
    expect(seen).toEqual([false, true, false]);
  });

  it("aborts the in-flight TTS fetch when stopped", async () => {
    let signal: AbortSignal | undefined;
    globalThis.fetch = vi.fn((_url: string, opts: RequestInit) => {
      signal = opts.signal ?? undefined;
      return new Promise((_resolve, reject) => {
        opts.signal?.addEventListener("abort", () =>
          reject(new DOMException("aborted", "AbortError")),
        );
      });
    }) as unknown as typeof fetch;

    speak("explain backprop");
    await tick(); // let the chain body issue the fetch
    expect(signal).toBeInstanceOf(AbortSignal);
    expect(signal?.aborted).toBe(false);

    stopSpeaking();
    expect(signal?.aborted).toBe(true);
  });

  it("prefetches queued clips while the current one plays", async () => {
    const requested: string[] = [];
    globalThis.fetch = vi.fn((_url: string, opts: RequestInit) => {
      requested.push((JSON.parse(opts.body as string) as { text: string }).text);
      return Promise.resolve({
        ok: true,
        blob: () => Promise.resolve(new Blob(["x"])),
      } as Response);
    }) as unknown as typeof fetch;

    speak("first sentence");
    speak("second sentence");
    // Both TTS fetches go out immediately — synthesis overlaps playback instead
    // of stalling at every sentence boundary.
    expect(requested).toEqual(["first sentence", "second sentence"]);

    await tick();
    expect(FakeAudio.plays).toBe(1); // second waits for the first
    FakeAudio.instances[0].onended?.();
    await tick();
    await tick();
    expect(FakeAudio.plays).toBe(2); // then starts instantly
    expect(FakeAudio.instances).toHaveLength(1); // on the same, unlocked element
  });

  it("speaks through the element that the first tap unlocked", async () => {
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({ ok: true, blob: () => Promise.resolve(new Blob(["x"])) } as Response),
    ) as unknown as typeof fetch;
    unlockSpeech();
    window.dispatchEvent(new Event("pointerup"));
    await tick();
    window.dispatchEvent(new Event("pointerup")); // only the first one counts
    expect(FakeAudio.plays).toBe(1);
    speak("an answer, well after the tap");
    await tick();
    expect(FakeAudio.plays).toBe(2);
    expect(FakeAudio.instances).toHaveLength(1);
    expect(FakeAudio.instances[0].src).toBe("blob:fake");
  });

  it("says when it was not heard, and a later tap still unlocks it", async () => {
    globalThis.fetch = vi.fn(() =>
      Promise.resolve({ ok: true, blob: () => Promise.resolve(new Blob(["x"])) } as Response),
    ) as unknown as typeof fetch;
    unlockSpeech();
    FakeAudio.blocked = true;
    expect(await speak("a reminder, on a page nobody has touched")).toBe(false);
    FakeAudio.blocked = false;
    window.dispatchEvent(new Event("pointerup"));
    expect(FakeAudio.plays).toBe(1);
    expect(await speak("the same reminder again")).toBe(true);
    expect(FakeAudio.instances).toHaveLength(1);
  });

  it("never plays a clip whose fetch resolves after the stop", async () => {
    let resolveFetch!: (blob: Blob) => void;
    globalThis.fetch = vi.fn(
      () =>
        new Promise((resolve) => {
          resolveFetch = (blob) =>
            resolve({ ok: true, blob: () => Promise.resolve(blob) } as Response);
        }),
    ) as unknown as typeof fetch;

    speak("a late clip");
    await tick(); // fetch is now in flight
    stopSpeaking(); // generation bumped while the fetch is still pending
    resolveFetch(new Blob(["x"])); // fetch finishes *after* the stop
    await tick();

    // The stale generation must refuse to construct/play the audio.
    expect(FakeAudio.instances).toHaveLength(0);
    expect(isSpeaking()).toBe(false);
  });
});
