"use client";
import { useState } from "react";
import { field, primary } from "@/lib/formStyles";
import { errorMessage, issueToken } from "@/lib/api";
import type { Session } from "@/lib/auth";
import type { Role } from "@/lib/types";

const randomUuid = (): string =>
  typeof crypto !== "undefined" && crypto.randomUUID
    ? crypto.randomUUID()
    : "00000000-0000-4000-8000-000000000000";

/** Any role, no password. The API only allows it before the first profile exists,
 *  or with AXON_OPEN_TOKENS=true. */
export function DevSignIn({ onSignedIn }: { onSignedIn: (s: Session) => void }) {
  const [userId, setUserId] = useState(randomUuid);
  const [role, setRole] = useState<Role>("learner");
  const [error, setError] = useState<string | null>(null);

  const signIn = async () => {
    setError(null);
    try {
      onSignedIn({ token: await issueToken(userId, role), userId, role });
    } catch (e) {
      setError(errorMessage(e, "could not reach the API"));
    }
  };

  return (
    <details className="mt-6 border-t border-border pt-4">
      <summary className="cursor-pointer text-xs text-muted">
        Development sign-in (library only, no Jarvis)
      </summary>
      <input
        aria-label="User id"
        autoComplete="off"
        value={userId}
        onChange={(e) => setUserId(e.target.value)}
        className={field}
      />
      <select
        aria-label="Role"
        value={role}
        onChange={(e) => setRole(e.target.value as Role)}
        className={field}
      >
        <option value="learner">learner</option>
        <option value="author">author</option>
        <option value="admin">admin</option>
      </select>
      {error && <p className="mt-2 text-sm text-warn">{error}</p>}
      <button type="button" onClick={signIn} className={`mt-3 ${primary}`}>
        Sign in
      </button>
    </details>
  );
}
