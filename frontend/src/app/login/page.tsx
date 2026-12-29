"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { DevSignIn } from "@/components/DevSignIn";
import { field, primary, ProfileForm } from "@/components/ProfileForm";
import { ThemeToggle } from "@/components/ThemeToggle";
import { errorMessage, getProfiles, signIn } from "@/lib/api";
import { saveSession, sessionFrom, type Session } from "@/lib/auth";
import type { Profile } from "@/lib/types";

export default function LoginPage() {
  const router = useRouter();
  const [people, setPeople] = useState<Profile[] | null>(null);
  const [devOpen, setDevOpen] = useState(false);
  const [who, setWho] = useState<Profile | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    getProfiles()
      .then((r) => {
        setPeople(r.profiles);
        setDevOpen(r.open_tokens);
      })
      .catch((e) => setError(errorMessage(e, "could not load the profiles")));
  }, []);

  const enter = (session: Session) => {
    saveSession(session);
    router.push(session.profile ? "/" : "/library");
  };

  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <div className="absolute right-4 top-4">
        <ThemeToggle />
      </div>
      <div className="w-full max-w-sm rounded-xl border border-border bg-surface p-6">
        <h1 className="text-2xl font-semibold text-fg">AXON</h1>
        {error && <p className="mt-3 text-sm text-warn">{error}</p>}

        {people?.length === 0 && (
          <>
            <p className="mb-4 mt-1 text-sm text-muted">
              Set up your household. Create your own profile first; you can add the others after.
            </p>
            <ProfileForm first onCreated={(s) => enter(sessionFrom(s))} />
          </>
        )}

        {people && people.length > 0 && !who && (
          <>
            <p className="mt-1 text-sm text-muted">Who&apos;s there?</p>
            <ul className="mt-4 space-y-2">
              {people.map((p) => (
                <li key={p.id}>
                  <button
                    type="button"
                    onClick={() => setWho(p)}
                    className="w-full rounded-md border border-border px-4 py-3 text-left text-fg hover:border-accent"
                  >
                    {p.name}
                  </button>
                </li>
              ))}
            </ul>
          </>
        )}

        {who && (
          <PinForm
            person={who}
            onBack={() => setWho(null)}
            onSignedIn={enter}
          />
        )}

        {devOpen && <DevSignIn onSignedIn={enter} />}
      </div>
    </main>
  );
}

interface PinProps {
  person: Profile;
  onBack: () => void;
  onSignedIn: (s: Session) => void;
}

function PinForm({ person, onBack, onSignedIn }: PinProps) {
  const [pin, setPin] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      onSignedIn(sessionFrom(await signIn(person.id, pin)));
    } catch (e) {
      setError(errorMessage(e, "could not sign in"));
      setPin("");
      setBusy(false);
    }
  };

  return (
    <form
      className="mt-4 space-y-4"
      onSubmit={(e) => {
        e.preventDefault();
        if (pin && !busy) void submit();
      }}
    >
      <label className="block text-sm text-muted">
        PIN for {person.name}
        <input
          value={pin}
          onChange={(e) => setPin(e.target.value.replace(/\D/g, "").slice(0, 12))}
          type="password"
          inputMode="numeric"
          autoComplete="current-password"
          autoFocus
          className={field}
        />
      </label>
      {error && <p className="text-sm text-warn">{error}</p>}
      <button type="submit" disabled={!pin || busy} className={primary}>
        {busy ? "Checking…" : "Unlock"}
      </button>
      <button type="button" onClick={onBack} className="w-full text-sm text-muted hover:text-fg">
        Someone else
      </button>
    </form>
  );
}
