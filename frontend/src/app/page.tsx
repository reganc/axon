"use client";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useRef, useState } from "react";
import { AuthGuard } from "@/components/AuthGuard";
import { DocumentView } from "@/components/jarvis/DocumentView";
import { Household } from "@/components/jarvis/Household";
import { Orb, type OrbMode } from "@/components/jarvis/Orb";
import { ThemeToggle } from "@/components/ThemeToggle";
import { clearSession, getSession } from "@/lib/auth";
import { queueLesson } from "@/lib/lesson";
import { useJarvis } from "@/lib/useJarvis";

const IDEAS = {
  adult: [
    "What's my day look like?",
    "Add milk and eggs to the shopping list",
    "Help me design an app for tracking chores",
    "How are my apps doing?",
  ],
  child: [
    "Teach me about volcanoes",
    "Why is the sky blue?",
    "Set a ten minute timer",
    "Help me write a story about a dragon",
  ],
};

function Jarvis() {
  const router = useRouter();
  const [text, setText] = useState("");
  const [profile] = useState(() => getSession()?.profile);
  const signOut = useCallback(() => {
    clearSession();
    router.replace("/login");
  }, [router]);

  const j = useJarvis({
    onNavigate: ({ href, id, subject }) => {
      queueLesson(id, subject);
      router.push(href);
    },
    onRefused: signOut,
  });
  const { state } = j;

  const mode: OrbMode = !j.connected
    ? "offline"
    : state.phase === "listening"
      ? "listening"
      : j.speaking
        ? "speaking"
        : state.phase === "thinking"
          ? "thinking"
          : j.handsFree
            ? "waiting"
            : "off";
  const onOrb = () => (mode === "off" || mode === "waiting" ? void j.talk() : j.stop());

  const end = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    // Braces matter: Chrome 159 returns a promise here, which React would try to
    // call as the effect's cleanup, taking the page down on the second message.
    end.current?.scrollIntoView({ block: "nearest" });
  }, [state.lines]);

  const submit = () => {
    j.say(text);
    setText("");
  };

  return (
    <div className="flex min-h-screen flex-col">
      <header className="flex flex-wrap items-center justify-between gap-2 px-4 py-3">
        <span className="font-semibold text-fg">AXON</span>
        <nav className="flex items-center gap-4 text-sm text-muted">
          <Link href="/library" className="hover:text-fg">
            Library
          </Link>
          {profile?.kind === "adult" && (
            <Link href="/people" className="hover:text-fg">
              People
            </Link>
          )}
          <button type="button" onClick={signOut} className="hover:text-fg">
            Sign out {profile?.name}
          </button>
          <ThemeToggle />
        </nav>
      </header>

      <main className="mx-auto grid w-full max-w-6xl flex-1 gap-10 px-4 pb-10 lg:grid-cols-[minmax(0,1fr)_18rem]">
        <div className="flex min-w-0 flex-col">
          {state.open ? (
            <DocumentView doc={state.open} onClose={j.closeDocument} />
          ) : (
            <div className="pt-8">
              <Orb mode={mode} doing={state.tool} onTap={onOrb} />
            </div>
          )}

          {state.brain === "none" && (
            <Notice>
              I can&apos;t answer yet. A grown-up needs to add a working Claude key
              (AXON_ANTHROPIC_API_KEY) on the server.
            </Notice>
          )}
          {state.brain === "local" && (
            <Notice>Running on the local model: Claude isn&apos;t connected. Double-check facts.</Notice>
          )}
          {j.micError && <Notice>{j.micError} You can still type.</Notice>}

          <div className="mx-auto mt-8 w-full max-w-2xl flex-1">
            {state.lines.length === 0 ? (
              <ul className="flex flex-wrap justify-center gap-2">
                {IDEAS[profile?.kind ?? "adult"].map((idea) => (
                  <li key={idea}>
                    <button
                      type="button"
                      onClick={() => j.say(idea)}
                      className="rounded-full border border-border px-3 py-1.5 text-sm text-muted hover:border-accent hover:text-fg"
                    >
                      {idea}
                    </button>
                  </li>
                ))}
              </ul>
            ) : (
              <div
                className="max-h-[38vh] space-y-3 overflow-y-auto"
                role="log"
                aria-label="Conversation"
              >
                {state.lines.map((l) => (
                  <p
                    key={l.id}
                    className={
                      l.who === "you"
                        ? "ml-auto w-fit max-w-[85%] rounded-2xl bg-surface-2 px-4 py-2 text-fg"
                        : "max-w-[90%] text-lg leading-relaxed text-fg"
                    }
                  >
                    {l.text}
                  </p>
                ))}
                <div ref={end} />
              </div>
            )}
          </div>

          <form
            className="mx-auto mt-6 flex w-full max-w-2xl flex-wrap items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              submit();
            }}
          >
            <input
              value={text}
              onChange={(e) => setText(e.target.value)}
              aria-label="Message to Jarvis"
              autoComplete="off"
              placeholder="Or type to Jarvis"
              className="min-w-0 basis-full rounded-full border border-border bg-surface px-4 sm:flex-1 sm:basis-0 py-2 text-fg outline-none focus:border-accent"
            />
            <button
              type="submit"
              disabled={!text.trim() || !j.connected}
              className="rounded-full bg-accent px-5 py-2 text-sm font-medium text-accent-fg disabled:opacity-50"
            >
              Send
            </button>
            <button
              type="button"
              onClick={j.toggleHandsFree}
              aria-pressed={j.handsFree}
              className={`rounded-full border px-4 py-2 text-sm ${
                j.handsFree ? "border-accent text-fg" : "border-border text-muted hover:text-fg"
              }`}
            >
              “Hey Jarvis” {j.handsFree ? "on" : "off"}
            </button>
          </form>
        </div>

        <aside className="lg:border-l lg:border-border lg:pl-8">
          <Household state={state} onTap={j.tap} />
        </aside>
      </main>
    </div>
  );
}

function Notice({ children }: { children: React.ReactNode }) {
  return <p className="mx-auto mt-5 max-w-xl text-center text-sm text-warn">{children}</p>;
}

export default function Home() {
  return (
    <AuthGuard profile>
      <Jarvis />
    </AuthGuard>
  );
}
