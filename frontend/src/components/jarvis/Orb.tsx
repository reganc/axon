"use client";

export type OrbMode = "offline" | "off" | "waiting" | "listening" | "thinking" | "speaking";

const LABEL: Record<OrbMode, string> = {
  offline: "Reconnecting…",
  off: "Tap to talk",
  waiting: "Say “Hey Jarvis”, or tap",
  listening: "Listening…",
  thinking: "Thinking…",
  speaking: "Tap to stop",
};

interface Props {
  mode: OrbMode;
  /** What he's busy with, shown instead of "Thinking…". */
  doing: string | null;
  onTap: () => void;
}

/** The one control that matters: shows what Jarvis is doing, and tapping it does
 *  the obvious next thing (talk, or stop). */
export function Orb({ mode, doing, onTap }: Props) {
  const label = mode === "thinking" && doing ? `${doing}…` : LABEL[mode];
  return (
    <div className="flex flex-col items-center gap-5">
      <button
        type="button"
        onClick={onTap}
        disabled={mode === "offline"}
        aria-label={label}
        data-mode={mode}
        className="orb"
      >
        <span className="orb-core" />
      </button>
      <p role="status" className="text-base text-muted">
        {label}
      </p>
    </div>
  );
}
