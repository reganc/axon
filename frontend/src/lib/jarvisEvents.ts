// What WS /ws/assistant sends, and the pure state it adds up to on screen.

export interface ListItem {
  id: number;
  list_name: string;
  text: string;
  done: boolean;
}
export interface Reminder {
  id: number;
  text: string;
  kind: "reminder" | "timer";
  due_at: string;
  repeat: string;
}
export interface DocumentRef {
  id: number;
  title: string;
}
export interface JarvisDocument extends DocumentRef {
  body: string;
}
export type BrainName = "claude" | "local" | "none";

type Bare = "wake" | "speech_start" | "nothing_heard" | "thinking" | "stopped" | "done";
type Event<T extends string, D> = { type: T; data: D };
export type JarvisEvent =
  | Event<Bare, Record<string, never>>
  | Event<"hello", { name?: string; kind?: string; brain?: BrainName }>
  | Event<"error", { reason: string }>
  | Event<"listening", { follow_up: boolean }>
  | Event<"heard", { text: string }>
  | Event<"say", { text: string }>
  | Event<"reminder", { id: number; kind: Reminder["kind"]; text: string }>
  | Event<"tool", { label: string }>
  | Event<"lists", { items: ListItem[] }>
  | Event<"reminders", { items: Reminder[] }>
  | Event<"documents", { items: DocumentRef[] }>
  | Event<"document", JarvisDocument>
  | Event<"navigate", { href: string; id: string; subject: string }>;

export type Phase = "idle" | "listening" | "thinking";

export interface Line {
  id: number;
  who: "you" | "jarvis";
  text: string;
}

export interface JarvisState {
  phase: Phase;
  brain: BrainName | null;
  lines: Line[];
  /** The next `say` starts a new bubble instead of continuing the last one. */
  newReply: boolean;
  tool: string | null;
  lists: ListItem[];
  reminders: Reminder[];
  documents: DocumentRef[];
  open: JarvisDocument | null;
}

export const INITIAL: JarvisState = {
  phase: "idle",
  brain: null,
  lines: [],
  newReply: true,
  tool: null,
  lists: [],
  reminders: [],
  documents: [],
  open: null,
};

const MAX_LINES = 60;

function addLine(s: JarvisState, who: Line["who"], text: string): JarvisState {
  const last = s.lines.at(-1);
  const joins = who === "jarvis" && last?.who === "jarvis" && !s.newReply;
  const lines = joins
    ? [...s.lines.slice(0, -1), { ...last, text: `${last.text} ${text}` }]
    : [...s.lines, { id: (last?.id ?? 0) + 1, who, text }];
  return { ...s, lines: lines.slice(-MAX_LINES), newReply: who === "you" };
}

export function reduce(s: JarvisState, ev: JarvisEvent): JarvisState {
  switch (ev.type) {
    case "hello":
      return { ...s, phase: "idle", brain: ev.data.brain ?? null, tool: null };
    case "wake":
    case "listening":
      return { ...s, phase: "listening", tool: null, newReply: true };
    case "heard":
      return { ...addLine(s, "you", ev.data.text), phase: "thinking" };
    case "thinking":
      return { ...s, phase: "thinking", tool: null, newReply: true };
    case "tool":
      return { ...s, tool: ev.data.label };
    case "say":
      return { ...addLine(s, "jarvis", ev.data.text), tool: null };
    case "reminder":
      // Said again because it wasn't heard: once on screen is enough.
      if (s.lines.at(-1)?.text === ev.data.text) return s;
      if (s.phase !== "idle") return addLine(s, "jarvis", ev.data.text);
      return { ...addLine({ ...s, newReply: true }, "jarvis", ev.data.text), newReply: true };
    case "nothing_heard":
    case "stopped":
    case "done":
      return { ...s, phase: "idle", tool: null, newReply: true };
    case "lists":
      return { ...s, lists: ev.data.items };
    case "reminders":
      return { ...s, reminders: ev.data.items };
    case "documents":
      return { ...s, documents: ev.data.items };
    case "document":
      return { ...s, open: ev.data };
    default:
      return s;
  }
}

/** "4:05" until `due`, or null once it has passed. */
export function countdown(due: string, now: number): string | null {
  const left = Math.ceil((new Date(due).getTime() - now) / 1000);
  if (left <= 0) return null;
  const h = Math.floor(left / 3600);
  const m = Math.floor((left % 3600) / 60);
  const ss = String(left % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${ss}` : `${m}:${ss}`;
}
