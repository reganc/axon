"use client";
import { useEffect, useState } from "react";
import { errorMessage, getAlerts, setAlerts } from "@/lib/api";

/** The switch for getting my reminders on my phone as well. */
export function PhoneAlerts() {
  const [on, setOn] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);

  useEffect(() => {
    getAlerts()
      .then((r) => setOn(r.on))
      .catch((e) => setNote(errorMessage(e, "could not load this setting")));
  }, []);

  const change = async (want: boolean) => {
    setBusy(true);
    setNote(null);
    try {
      setOn((await setAlerts(want)).on);
      if (want) setNote("On. A test message is on its way to your phone.");
    } catch (e) {
      setNote(errorMessage(e, "could not change this setting"));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="my-6">
      <h2 className="mb-2 font-medium text-fg">Phone</h2>
      <label className="flex items-start gap-3 text-fg">
        <input
          type="checkbox"
          checked={on ?? false}
          disabled={on === null || busy}
          onChange={(e) => void change(e.target.checked)}
          className="mt-1 size-4 accent-[var(--accent)]"
        />
        <span>
          Send my reminders to Telegram
          <span className="block text-sm text-muted">
            Timers go too, if no open Jarvis is there to announce them.
          </span>
        </span>
      </label>
      <p role="status" className="mt-2 text-sm text-muted">
        {note}
      </p>
    </section>
  );
}
