// Everything about hearing: streams the microphone to WS /ws/assistant, where the
// wake word, end-of-speech detection and transcription run on our own server.
// (The browser's SpeechRecognition would send the open mic to its vendor.)
import { wsBase } from "./api";
import { getToken } from "./auth";
import type { JarvisEvent } from "./jarvisEvents";

const SAMPLE_RATE = 16_000;
const RETRY_MS = 1500;
const POLICY_VIOLATION = 1008;
/** Stop queueing audio on a stalled connection; stale speech is useless. */
const MAX_BUFFERED = 256_000;

// Averages whatever rate the device runs at down to 16 kHz, in 80 ms packets.
const WORKLET = `
class Pcm extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / ${SAMPLE_RATE};
    this.sum = 0; this.count = 0; this.pos = 0;
    this.out = new Int16Array(1280); this.n = 0;
  }
  process(inputs) {
    const ch = inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      this.sum += ch[i]; this.count++; this.pos++;
      if (this.pos < this.ratio) continue;
      this.pos -= this.ratio;
      const v = Math.max(-1, Math.min(1, this.sum / this.count));
      this.sum = 0; this.count = 0;
      this.out[this.n++] = v * 32767;
      if (this.n === this.out.length) {
        this.port.postMessage(this.out.buffer, [this.out.buffer]);
        this.out = new Int16Array(1280); this.n = 0;
      }
    }
    return true;
  }
}
registerProcessor("pcm", Pcm);`;

/** Why the microphone can't be used here, or null if it can. */
export function micProblem(): string | null {
  if (typeof window === "undefined") return null;
  if (!window.isSecureContext)
    return "This browser only allows the microphone over https (or on localhost).";
  if (!navigator.mediaDevices?.getUserMedia) return "No microphone support here.";
  return null;
}

export class Microphone {
  private stream: MediaStream | null = null;
  private context: AudioContext | null = null;
  private closed = false;

  constructor(private readonly onAudio: (pcm: ArrayBuffer) => void) {}

  async open(): Promise<void> {
    const problem = micProblem();
    if (problem) throw new Error(problem);
    const stream = await navigator.mediaDevices
      .getUserMedia({
        // Echo cancellation is what lets "Hey Jarvis" interrupt his own voice.
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      })
      .catch(() => {
        throw new Error("The microphone is blocked or missing.");
      });
    const context = new AudioContext();
    this.stream = stream;
    this.context = context;
    const url = URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" }));
    try {
      await context.audioWorklet.addModule(url);
    } finally {
      URL.revokeObjectURL(url);
    }
    if (this.closed) return this.close(); // turned off while it was opening
    const node = new AudioWorkletNode(context, "pcm", {
      channelCount: 1,
      channelCountMode: "explicit",
      numberOfOutputs: 0,
    });
    node.port.onmessage = (e: MessageEvent<ArrayBuffer>) => this.onAudio(e.data);
    context.createMediaStreamSource(stream).connect(node);
    await context.resume();
  }

  /** A short tone, so you know he's listening without looking. */
  chime(): void {
    const ctx = this.context;
    if (!ctx || ctx.state !== "running") return;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.frequency.setValueAtTime(660, ctx.currentTime);
    osc.frequency.setValueAtTime(880, ctx.currentTime + 0.07);
    gain.gain.setValueAtTime(0.06, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.0001, ctx.currentTime + 0.18);
    osc.connect(gain).connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.2);
  }

  close(): void {
    this.closed = true;
    this.stream?.getTracks().forEach((t) => t.stop());
    void this.context?.close().catch(() => {});
    this.stream = null;
    this.context = null;
  }
}

export interface LinkOptions {
  /** Only turn speech into `heard` text; don't answer it. */
  dictate: boolean;
  onEvent: (ev: JarvisEvent) => void;
  onConnected: (up: boolean) => void;
  /** The server refused this sign-in; it won't be retried. */
  onRefused: (reason: string) => void;
}

/** The socket: signs in, reconnects, carries JSON one way and audio the other. */
export class JarvisLink {
  private ws: WebSocket | null = null;
  private retry: ReturnType<typeof setTimeout> | null = null;
  private closed = false;
  private wake = false;

  constructor(private readonly o: LinkOptions) {
    this.connect();
  }

  private connect(): void {
    const token = getToken();
    if (!token) return this.o.onRefused("Please sign in.");
    const ws = new WebSocket(`${wsBase()}/ws/assistant`);
    this.ws = ws;
    ws.onopen = () => {
      const timezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
      ws.send(JSON.stringify({ type: "auth", token, timezone, dictate: this.o.dictate }));
      this.setWake(this.wake);
    };
    ws.onmessage = (e: MessageEvent<string>) => {
      const ev = JSON.parse(e.data) as JarvisEvent;
      if (ev.type === "error") {
        this.closed = true;
        this.o.onRefused(ev.data.reason);
        return;
      }
      if (ev.type === "hello") this.o.onConnected(true);
      this.o.onEvent(ev);
    };
    ws.onclose = (e) => {
      if (this.ws !== ws) return;
      this.o.onConnected(false);
      if (e.code === POLICY_VIOLATION) this.closed = true;
      if (!this.closed) this.retry = setTimeout(() => this.connect(), RETRY_MS);
    };
  }

  private get open(): boolean {
    return this.ws?.readyState === WebSocket.OPEN;
  }

  send(msg: Record<string, unknown>): void {
    if (this.open) this.ws?.send(JSON.stringify(msg));
  }

  setWake(enabled: boolean): void {
    this.wake = enabled;
    this.send({ type: "wake", enabled });
  }

  sendAudio(pcm: ArrayBuffer): void {
    if (this.open && (this.ws?.bufferedAmount ?? 0) < MAX_BUFFERED) this.ws?.send(pcm);
  }

  close(): void {
    this.closed = true;
    if (this.retry) clearTimeout(this.retry);
    this.ws?.close();
    this.ws = null;
  }
}
