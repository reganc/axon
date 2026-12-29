"use client";
import { useRef } from "react";
import { useJarvis } from "@/lib/useJarvis";

interface Props {
  /** Whether Jarvis speaks `say` events aloud (TTS output). */
  speakEnabled: boolean;
  onToggleSpeak: () => void;
  /** Receives each spoken request as text. */
  onText: (text: string) => void;
}

/** Speaker toggle (TTS), "Hey Jarvis" toggle, and a talk button. Listening is the
 *  same server-side ear as the home screen, here only turning speech into text. */
export function VoiceControls({ speakEnabled, onToggleSpeak, onText }: Props) {
  const onTextRef = useRef(onText);
  onTextRef.current = onText;
  const j = useJarvis({ onHeard: (text) => onTextRef.current(text) });
  const listening = j.state.phase === "listening";

  return (
    <div className="flex items-center gap-1">
      <button
        type="button"
        onClick={onToggleSpeak}
        aria-pressed={speakEnabled}
        title={speakEnabled ? "Jarvis voice: on" : "Jarvis voice: off"}
        className={`rounded-md p-1.5 hover:bg-surface-2 ${
          speakEnabled ? "text-accent" : "text-muted"
        }`}
      >
        <SpeakerIcon muted={!speakEnabled} />
      </button>

      <button
        type="button"
        onClick={j.toggleHandsFree}
        aria-pressed={j.handsFree}
        title={
          j.handsFree ? "Listening for “Hey Jarvis”" : "Turn on “Hey Jarvis”"
        }
        className={`rounded-md p-1.5 hover:bg-surface-2 ${
          j.handsFree ? "text-accent" : "text-muted"
        }`}
      >
        <WakeIcon />
      </button>

      <button
        type="button"
        onClick={() => (listening ? j.stop() : void j.talk())}
        aria-pressed={listening}
        title={j.micError ?? (listening ? "Listening — click to cancel" : "Click to talk")}
        className={`rounded-md p-1.5 ${
          listening
            ? "animate-pulse bg-accent text-accent-fg"
            : j.micError
              ? "text-warn"
              : "text-muted hover:bg-surface-2"
        }`}
      >
        <MicIcon />
      </button>
    </div>
  );
}

function MicIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <rect x="9" y="2" width="6" height="12" rx="3" />
      <path d="M5 10a7 7 0 0 0 14 0" />
      <line x1="12" y1="17" x2="12" y2="22" />
    </svg>
  );
}

function SpeakerIcon({ muted }: { muted: boolean }) {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M11 5 6 9H3v6h3l5 4V5z" />
      {muted ? <line x1="22" y1="9" x2="16" y2="15" /> : <path d="M15.5 8.5a5 5 0 0 1 0 7" />}
    </svg>
  );
}

function WakeIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="2.5" />
      <path d="M6.3 6.3a8 8 0 0 0 0 11.4M17.7 6.3a8 8 0 0 1 0 11.4" />
    </svg>
  );
}
