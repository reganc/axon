"use client";
import { useState } from "react";
import { createProfile, errorMessage, type SignIn } from "@/lib/api";
import type { ProfileKind } from "@/lib/types";

export const field =
  "mt-1 w-full rounded-md border border-border bg-bg px-3 py-2 text-sm text-fg outline-none focus:border-accent";
export const primary =
  "w-full rounded-md bg-accent px-3 py-2 text-sm font-medium text-accent-fg disabled:opacity-50";
const PIN_LENGTH: Record<ProfileKind, number> = { adult: 6, child: 4 };

interface Props {
  /** The household's first profile, which has to be an adult. */
  first: boolean;
  onCreated: (created: SignIn) => void;
}

export function ProfileForm({ first, onCreated }: Props) {
  const [name, setName] = useState("");
  const [kind, setKind] = useState<ProfileKind>(first ? "adult" : "child");
  const [pin, setPin] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const ready = name.trim() !== "" && pin.length >= PIN_LENGTH[kind];

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      onCreated(await createProfile(name.trim(), kind, pin));
    } catch (e) {
      setError(errorMessage(e, "could not create the profile"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      className="space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (ready && !busy) void submit();
      }}
    >
      <label className="block text-sm text-muted">
        Name
        <input value={name} onChange={(e) => setName(e.target.value)} maxLength={40} className={field} />
      </label>
      {!first && (
        <div className="grid grid-cols-2 gap-2" role="group" aria-label="Kind of profile">
          {(["child", "adult"] as const).map((k) => (
            <button
              key={k}
              type="button"
              aria-pressed={kind === k}
              onClick={() => setKind(k)}
              className={`rounded-md border px-3 py-2 text-sm capitalize ${
                kind === k ? "border-accent text-fg" : "border-border text-muted"
              }`}
            >
              {k}
            </button>
          ))}
        </div>
      )}
      <label className="block text-sm text-muted">
        PIN (at least {PIN_LENGTH[kind]} digits)
        <input
          value={pin}
          onChange={(e) => setPin(e.target.value.replace(/\D/g, "").slice(0, 12))}
          type="password"
          inputMode="numeric"
          autoComplete="new-password"
          className={field}
        />
      </label>
      {kind === "child" && (
        <p className="text-xs text-muted">
          Children get strict web search, no access to your apps or saved files, and are only
          ever answered by Claude, never by the unfiltered local model.
        </p>
      )}
      {error && <p className="text-sm text-warn">{error}</p>}
      <button type="submit" disabled={!ready || busy} className={primary}>
        {busy ? "Creating…" : "Create profile"}
      </button>
    </form>
  );
}
