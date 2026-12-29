import { describe, expect, it } from "vitest";
import { countdown, INITIAL, reduce, type JarvisEvent } from "./jarvisEvents";
import { splitDiagrams } from "./markdown";

const run = (...events: JarvisEvent[]) => events.reduce(reduce, INITIAL);
const say = (text: string): JarvisEvent => ({ type: "say", data: { text } });
const bare = (type: "thinking" | "done" | "wake" | "stopped"): JarvisEvent => ({ type, data: {} });

describe("reduce", () => {
  it("joins the sentences of one answer and separates answers", () => {
    const s = run(
      { type: "heard", data: { text: "hi" } },
      bare("thinking"),
      say("Hello."),
      say("How are you?"),
      bare("done"),
      say("Your document is ready."),
    );
    expect(s.lines.map((l) => [l.who, l.text])).toEqual([
      ["you", "hi"],
      ["jarvis", "Hello. How are you?"],
      ["jarvis", "Your document is ready."],
    ]);
    expect(new Set(s.lines.map((l) => l.id)).size).toBe(3);
  });

  it("tracks what he is doing", () => {
    expect(run(bare("wake")).phase).toBe("listening");
    const busy = run(bare("thinking"), { type: "tool", data: { label: "Searching the web" } });
    expect([busy.phase, busy.tool]).toEqual(["thinking", "Searching the web"]);
    expect(reduce(busy, bare("stopped"))).toMatchObject({ phase: "idle", tool: null });
  });

  it("keeps a reminder apart from the answer around it", () => {
    const s = run(say("Done."), bare("done"), {
      type: "reminder",
      data: { id: 1, kind: "timer", text: "Pasta is done." },
    }, say("Next answer."));
    expect(s.lines).toHaveLength(3);
  });

  it("forgets a half-finished turn when the connection comes back", () => {
    const s = reduce(run(bare("thinking")), { type: "hello", data: { brain: "local" } });
    expect([s.phase, s.brain]).toEqual(["idle", "local"]);
  });
});

it("counts down to a due time", () => {
  const due = "2027-01-01T00:00:00Z";
  const at = (s: number) => new Date(due).getTime() - s * 1000;
  expect(countdown(due, at(245))).toBe("4:05");
  expect(countdown(due, at(3661))).toBe("1:01:01");
  expect(countdown(due, at(0))).toBeNull();
});

it("splits mermaid blocks out of markdown", () => {
  const parts = splitDiagrams("# A\n```mermaid\ngraph LR\n```\ntext\n```js\n1\n```\n");
  expect(parts.map((p) => p.kind)).toEqual(["text", "diagram", "text"]);
  expect(parts[1].text).toBe("graph LR\n");
});
