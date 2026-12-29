"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState, type ReactNode } from "react";
import { getSession } from "@/lib/auth";

interface Props {
  children: ReactNode;
  /** Needs a household profile, not just any token. */
  profile?: boolean;
}

/** Client-side guard: redirect to /login when there is no session. */
export function AuthGuard({ children, profile = false }: Props) {
  const router = useRouter();
  const [ok, setOk] = useState(false);

  useEffect(() => {
    const session = getSession();
    if (session && (session.profile || !profile)) setOk(true);
    else router.replace("/login");
  }, [router, profile]);

  if (!ok) return null;
  return <>{children}</>;
}
