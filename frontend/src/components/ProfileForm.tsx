"use client";
import { useState } from "react";
import { NO_AUTOFILL, PinInput } from "@/components/PinInput";
import { createProfile, errorMessage, type SignIn } from "@/lib/api";
import { field, primary } from "@/lib/formStyles";
import type { ProfileKind } from "@/lib/types";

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
      onCreated(await createProfile(name.trim(), kind, pin, first));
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
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={40}
          {...NO_AUTOFILL}
          className={field}
        />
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
        <PinInput value={pin} onChange={setPin} />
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
