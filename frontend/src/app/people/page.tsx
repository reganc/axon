"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { AuthGuard } from "@/components/AuthGuard";
import { PhoneAlerts } from "@/components/PhoneAlerts";
import { ProfileForm } from "@/components/ProfileForm";
import { errorMessage, getProfiles } from "@/lib/api";
import type { Profile } from "@/lib/types";

function People() {
  const [people, setPeople] = useState<Profile[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = () =>
    getProfiles()
      .then((r) => setPeople(r.profiles))
      .catch((e) => setError(errorMessage(e, "could not load the profiles")));
  useEffect(() => void load(), []);

  return (
    <main className="mx-auto max-w-sm p-6">
      <Link href="/" className="text-sm text-muted hover:text-fg">
        ← Jarvis
      </Link>
      <h1 className="mt-3 text-2xl font-semibold text-fg">People</h1>
      {error && <p className="mt-3 text-sm text-warn">{error}</p>}
      <ul className="my-5 divide-y divide-border">
        {people.map((p) => (
          <li key={p.id} className="flex justify-between py-2 text-fg">
            {p.name} <span className="text-sm text-muted">{p.kind}</span>
          </li>
        ))}
      </ul>
      <PhoneAlerts />
      <h2 className="mb-3 font-medium text-fg">Add someone</h2>
      {/* a new key empties the form after each person */}
      <ProfileForm key={people.length} first={false} onCreated={() => void load()} />
    </main>
  );
}

export default function PeoplePage() {
  return (
    <AuthGuard profile>
      <People />
    </AuthGuard>
  );
}
