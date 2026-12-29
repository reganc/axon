"use client";
import { field } from "@/lib/formStyles";

interface Props {
  value: string;
  onChange: (pin: string) => void;
  autoFocus?: boolean;
}

/** A masked PIN box that browsers leave alone. Not type="password": that brings up
 *  the password manager, which would save one person's PIN on a shared device. */
export function PinInput({ value, onChange, autoFocus = false }: Props) {
  return (
    <input
      value={value}
      onChange={(e) => onChange(e.target.value.replace(/\D/g, "").slice(0, 12))}
      type="text"
      inputMode="numeric"
      {...NO_AUTOFILL}
      autoFocus={autoFocus}
      className={`pin-mask ${field}`}
    />
  );
}

/** No browser suggestions. "off" is ignored for names and addresses, and Brave 1.101
 *  crashed outright while showing suggestions on the sign-in page (2026-12-29). */
export const NO_AUTOFILL = {
  autoComplete: "one-time-code",
  autoCorrect: "off",
  spellCheck: false,
} as const;
