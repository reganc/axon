"use client";
import { useEffect, useState } from "react";
import { countdown, type JarvisState, type Reminder } from "@/lib/jarvisEvents";

interface Props {
  state: JarvisState;
  onTap: (action: string, id?: number) => void;
}

/** Timers, reminders, lists and documents. Sections appear once they hold something. */
export function Household({ state, onTap }: Props) {
  const timers = state.reminders.filter((r) => r.kind === "timer");
  const reminders = state.reminders.filter((r) => r.kind === "reminder");
  const names = [...new Set(state.lists.map((i) => i.list_name))];
  return (
    <div className="space-y-7">
      {timers.length > 0 && <Timers timers={timers} onTap={onTap} />}

      {reminders.length > 0 && (
        <Section title="Reminders">
          {reminders.map((r) => (
            <li key={r.id} className="flex items-start justify-between gap-3 py-1.5">
              <span className="min-w-0">
                <span className="block text-fg">{r.text}</span>
                <span className="text-sm text-muted">
                  {when(r.due_at)}
                  {r.repeat !== "none" && `, ${r.repeat}`}
                </span>
              </span>
              <Remove label={`Cancel ${r.text}`} onClick={() => onTap("cancel_reminder", r.id)} />
            </li>
          ))}
        </Section>
      )}

      {names.map((name) => {
        const items = state.lists.filter((i) => i.list_name === name);
        return (
          <Section key={name} title={`${name} list`}>
            {items.map((i) => (
              <li key={i.id}>
                <label className="flex cursor-pointer items-center gap-3 py-1.5">
                  <input
                    type="checkbox"
                    checked={i.done}
                    onChange={() => onTap("toggle_item", i.id)}
                    className="size-4 accent-[var(--accent)]"
                  />
                  <span className={i.done ? "text-muted line-through" : "text-fg"}>{i.text}</span>
                </label>
              </li>
            ))}
          </Section>
        );
      })}
      {state.lists.some((i) => i.done) && (
        <button
          type="button"
          onClick={() => onTap("clear_done")}
          className="text-sm text-muted hover:text-fg"
        >
          Clear checked items
        </button>
      )}

      {state.documents.length > 0 && (
        <Section title="Documents">
          {state.documents.map((d) => (
            <li key={d.id}>
              <button
                type="button"
                onClick={() => onTap("open_document", d.id)}
                className="py-1.5 text-left text-fg hover:text-accent"
              >
                {d.title}
              </button>
            </li>
          ))}
        </Section>
      )}
    </div>
  );
}

function Timers({ timers, onTap }: { timers: Reminder[]; onTap: Props["onTap"] }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const tick = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(tick);
  }, []);
  return (
    <Section title="Timers">
      {timers.map((t) => (
        <li key={t.id} className="flex items-center justify-between gap-3 py-1">
          <span className="text-fg">{t.text}</span>
          <span className="flex items-center gap-3">
            <span className="text-xl tabular-nums text-fg">{countdown(t.due_at, now) ?? "Done"}</span>
            <Remove label={`Cancel ${t.text}`} onClick={() => onTap("cancel_reminder", t.id)} />
          </span>
        </li>
      ))}
    </Section>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section aria-label={title}>
      <h2 className="mb-1 font-medium text-fg first-letter:uppercase">{title}</h2>
      <ul>{children}</ul>
    </section>
  );
}

function Remove({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      onClick={onClick}
      className="rounded px-2 text-lg leading-7 text-muted hover:bg-surface-2 hover:text-fg"
    >
      ×
    </button>
  );
}

function when(iso: string): string {
  const d = new Date(iso);
  const time = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  const today = new Date();
  if (d.toDateString() === today.toDateString()) return `Today at ${time}`;
  const day = d.toLocaleDateString([], { weekday: "long", month: "short", day: "numeric" });
  return `${day} at ${time}`;
}
